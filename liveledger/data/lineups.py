"""Plan a lineup and run it live. Every live action is an event that is saved at once."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlmodel import Session, select

from ..core.events import Event, redo_target, undo_target
from ..core.fees import ZERO, calculate_fees, cents
from ..core.show import LiveItem, LiveState, replay, start_data
from .models import Card, Lineup, LineupItem, LiveEvent, Show
from .store import Store


@dataclass(frozen=True)
class PlannedCard:
    card: Card
    start_price: Decimal
    floor: Decimal | None
    quantity: int = 1

    @property
    def under_floor(self) -> bool:
        return self.floor is None or self.start_price < self.floor


class Lineups:
    def __init__(self, store: Store):
        self._store = store
        self._session = store._session

    def _floor(self, card: Card) -> Decimal | None:
        try:
            return self._store.floor(card)
        except ValueError:
            return None

    # Planning

    def all(self) -> list[Lineup]:
        with self._session() as db:
            return list(db.exec(select(Lineup).order_by(Lineup.id.desc())))

    def create(self, name: str) -> int:
        if not name.strip():
            raise ValueError("Give the lineup a name")
        with self._session() as db:
            lineup = Lineup(name=name.strip())
            db.add(lineup)
            db.commit()
            return lineup.id

    def set_goal(self, lineup_id: int, goal: Decimal) -> None:
        with self._session() as db:
            self._check_not_started(db, lineup_id)
            db.get(Lineup, lineup_id).goal = goal
            db.commit()

    def delete(self, lineup_id: int) -> None:
        """Deletes the event log too. Cards that were waiting here go back in stock."""
        with self._session() as db:
            for card_id in self._held(db, lineup_id):
                self._set_status(db, card_id, "in stock")
            for show in db.exec(select(Show).where(Show.lineup_id == lineup_id)):
                show.lineup_id = None
            for table in (LineupItem, LiveEvent):
                for row in db.exec(select(table).where(table.lineup_id == lineup_id)).all():
                    db.delete(row)
            db.flush()
            db.delete(db.get(Lineup, lineup_id))
            db.commit()

    def planned(self, lineup_id: int) -> list[PlannedCard]:
        with self._session() as db:
            items = self._items(db, lineup_id)
            cards = [db.get(Card, item.card_id) for item in items]
        return [PlannedCard(card, item.start_price, self._floor(card), item.quantity) for item, card in zip(items, cards)]

    def add(self, lineup_id: int, card_ids: list[int]) -> None:
        """New items go to the end, with every piece in stock and their floor price as start price."""
        with self._session() as db:
            self._check_not_started(db, lineup_id)
            items = self._items(db, lineup_id)
            position = items[-1].position if items else 0
            for number, card_id in enumerate(card_ids, position + 1):
                card = db.get(Card, card_id)
                if card.status != "in stock":
                    raise ValueError(f"{card.item_id} is {card.status}")
                card.status = "in lineup"
                db.add(LineupItem(lineup_id=lineup_id, card_id=card_id, position=number,
                                  start_price=self._floor(card) or ZERO, quantity=card.left))
            db.commit()

    def remove(self, lineup_id: int, card_id: int) -> None:
        with self._session() as db:
            self._check_not_started(db, lineup_id)
            db.delete(self._item(db, lineup_id, card_id))
            self._set_status(db, card_id, "in stock")
            db.commit()

    def move(self, lineup_id: int, card_id: int, step: int) -> None:
        """Step -1 is one place earlier, 1 is one place later."""
        with self._session() as db:
            self._check_not_started(db, lineup_id)
            items = self._items(db, lineup_id)
            index = next(i for i, item in enumerate(items) if item.card_id == card_id)
            other = index + step
            if 0 <= other < len(items):
                items[index].position, items[other].position = items[other].position, items[index].position
                db.commit()

    def set_start_price(self, lineup_id: int, card_id: int, price: Decimal) -> None:
        with self._session() as db:
            self._check_not_started(db, lineup_id)
            self._item(db, lineup_id, card_id).start_price = price
            db.commit()

    def set_quantity(self, lineup_id: int, card_id: int, quantity: int) -> None:
        with self._session() as db:
            self._check_not_started(db, lineup_id)
            left = db.get(Card, card_id).left
            if not 1 <= quantity <= left:
                raise ValueError(f"Choose a quantity from 1 to {left}, which is what you have in stock")
            self._item(db, lineup_id, card_id).quantity = quantity
            db.commit()

    # Live

    def state(self, lineup_id: int) -> LiveState | None:
        with self._session() as db:
            return replay(self._events(db, lineup_id))

    def version(self, lineup_id: int) -> int:
        """Changes with every action in the show."""
        with self._session() as db:
            events = self._events(db, lineup_id)
            return events[-1].id if events else 0

    def running(self) -> int | None:
        """The show that has started and not ended, also after a crash or restart."""
        return next((lineup.id for lineup in self.all() if (s := self.state(lineup.id)) and not s.ended), None)

    def start(self, lineup_id: int) -> None:
        if self.running() is not None:
            raise ValueError("Another show is still running. End that one first.")
        planned = self.planned(lineup_id)
        if not planned:
            raise ValueError("Add items to the lineup first")
        if short := [f"{p.card.item_id} ({p.card.left} left)" for p in planned if p.quantity > p.card.left]:
            raise ValueError(f"Not enough in stock, change the lineup: {', '.join(short)}")
        items = [
            LiveItem(p.card.id, p.card.description, p.card.cost, p.start_price, p.floor, quantity=p.quantity, stock=p.card.left)
            for p in planned
        ]
        with self._session() as db:
            self._check_not_started(db, lineup_id)
            goal = db.get(Lineup, lineup_id).goal
            self._append(db, lineup_id, "start", start_data(items, goal, self._store.profile().currency))
            db.commit()

    def sell(self, lineup_id: int, card_id: int, price: Decimal) -> None:
        """One piece. An item with more pieces stays up until the last one."""
        with self._session() as db:
            self._check_waiting(db, lineup_id, card_id)
            card = db.get(Card, card_id)
            shipping = self._store.number("shipping") if card.shipping is None else card.shipping
            tax = cents((price + shipping) * self._store.number("tax_pct") / 100)
            fee = calculate_fees(self._store.profile(), price, shipping, tax).total if price else ZERO
            self._append(db, lineup_id, "sold", {"card_id": card_id, "price": str(price), "fee": str(fee)})
            db.commit()

    def no_sale(self, lineup_id: int, card_id: int) -> None:
        with self._session() as db:
            self._check_waiting(db, lineup_id, card_id)
            self._append(db, lineup_id, "no_sale", {"card_id": card_id})
            db.commit()

    def select(self, lineup_id: int, card_id: int) -> None:
        """Show this item now. An item that did not sell can be put up again."""
        with self._session() as db:
            item = self._live_item(db, lineup_id, card_id)
            if item.status == "sold":
                raise ValueError("This item is already sold. Use undo if that was a mistake.")
            self._append(db, lineup_id, "select", {"card_id": card_id})
            db.commit()

    def end(self, lineup_id: int) -> None:
        """Items with pieces left go back in stock. The rest wait for the report, which has the real price."""
        with self._session() as db:
            state = self._running_state(db, lineup_id)
            self._append(db, lineup_id, "end", {})
            for item in state.items:
                if item.sold < item.stock:
                    self._set_status(db, item.card_id, "in stock")
            db.commit()

    def undo(self, lineup_id: int) -> None:
        self._cancel(lineup_id, undo_target, "Nothing to undo")

    def redo(self, lineup_id: int) -> None:
        self._cancel(lineup_id, redo_target, "Nothing to redo")

    def _cancel(self, lineup_id: int, find, message: str) -> None:
        with self._session() as db:
            events = self._events(db, lineup_id)
            target = find(events)
            if target is None:
                raise ValueError(message)
            was_ended = replay(events).ended
            self._append(db, lineup_id, "undo", {"target": target})
            state = replay(self._events(db, lineup_id))
            unsold = [item.card_id for item in state.items if item.sold < item.stock]
            if was_ended and not state.ended:  # the show is open again and needs its cards back
                if self.running() is not None:
                    raise ValueError("Another show is running now, so this one stays ended")
                if any(db.get(Card, card_id).status != "in stock" for card_id in unsold):
                    raise ValueError("Some of these items are sold or in another lineup now, so this show stays ended")
                for card_id in unsold:
                    self._set_status(db, card_id, "in lineup")
            elif state.ended and not was_ended:
                for card_id in unsold:
                    self._set_status(db, card_id, "in stock")
            db.commit()

    # Helpers

    @staticmethod
    def _items(db: Session, lineup_id: int) -> list[LineupItem]:
        return list(db.exec(select(LineupItem).where(LineupItem.lineup_id == lineup_id).order_by(LineupItem.position)))

    @staticmethod
    def _item(db: Session, lineup_id: int, card_id: int) -> LineupItem:
        return db.exec(select(LineupItem).where(LineupItem.lineup_id == lineup_id, LineupItem.card_id == card_id)).one()

    @staticmethod
    def _events(db: Session, lineup_id: int) -> list[Event]:
        rows = db.exec(select(LiveEvent).where(LiveEvent.lineup_id == lineup_id).order_by(LiveEvent.id))
        return [Event(row.id, row.kind, row.at, json.loads(row.data)) for row in rows]

    @staticmethod
    def _append(db: Session, lineup_id: int, kind: str, data: dict) -> None:
        db.add(LiveEvent(lineup_id=lineup_id, kind=kind, at=datetime.now(UTC).isoformat(), data=json.dumps(data)))
        db.flush()

    @staticmethod
    def _set_status(db: Session, card_id: int, status: str) -> None:
        card = db.get(Card, card_id)
        if card.status != "sold":  # only the report decides that
            card.status = status

    def _held(self, db: Session, lineup_id: int) -> list[int]:
        """Cards that are 'in lineup' because of this lineup."""
        state = replay(self._events(db, lineup_id))
        if state and state.ended:
            return [item.card_id for item in state.items if item.sold >= item.stock]
        return [item.card_id for item in self._items(db, lineup_id)]

    def _check_not_started(self, db: Session, lineup_id: int) -> None:
        if self._events(db, lineup_id):
            raise ValueError("This show has started, so its lineup is fixed")

    def _running_state(self, db: Session, lineup_id: int) -> LiveState:
        state = replay(self._events(db, lineup_id))
        if state is None or state.ended:
            raise ValueError("This show is not running")
        return state

    def _live_item(self, db: Session, lineup_id: int, card_id: int) -> LiveItem:
        return next(item for item in self._running_state(db, lineup_id).items if item.card_id == card_id)

    def _check_waiting(self, db: Session, lineup_id: int, card_id: int) -> None:
        if self._live_item(db, lineup_id, card_id).status != "waiting":
            raise ValueError("This item is already done")
