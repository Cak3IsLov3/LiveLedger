"""State of a live show, always rebuilt from its events."""

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal

from .events import Event, active, redo_target, undo_target
from .fees import ZERO, cents


@dataclass(frozen=True)
class LiveItem:
    card_id: int
    title: str
    cost: Decimal
    start_price: Decimal
    floor: Decimal | None  # None = no price reaches the target margin
    status: str = "waiting"  # waiting, sold or no sale
    price: Decimal = ZERO  # of all pieces sold so far
    fee: Decimal = ZERO  # estimate, the report brings the real fee
    quantity: int = 1  # pieces to sell in this show
    sold: int = 0
    stock: int = 1  # pieces in stock when the show started


@dataclass(frozen=True)
class LiveState:
    items: list[LiveItem]
    current: LiveItem | None
    goal: Decimal
    currency: str
    hours: Decimal | None  # known once the show has ended
    can_undo: bool
    can_redo: bool

    @property
    def ended(self) -> bool:
        return self.hours is not None

    @property
    def sold(self) -> int:
        return sum(item.sold for item in self.items)

    @property
    def planned(self) -> int:
        return sum(item.quantity for item in self.items)

    @property
    def upcoming(self) -> list[LiveItem]:
        return [item for item in self.items if item.status == "waiting" and item is not self.current]

    @property
    def revenue(self) -> Decimal:
        return sum((item.price for item in self.items), ZERO)

    @property
    def fees(self) -> Decimal:
        return sum((item.fee for item in self.items), ZERO)

    @property
    def profit(self) -> Decimal:
        return self.revenue - self.fees - sum((item.cost * item.sold for item in self.items), ZERO)


def start_data(items: list[LiveItem], goal: Decimal, currency: str) -> dict:
    """The lineup as it is at the start. Later changes to cards or fees do not change the show."""
    return {
        "goal": str(goal), "currency": currency,
        "items": [
            {"card_id": i.card_id, "title": i.title, "cost": str(i.cost), "start_price": str(i.start_price),
             "floor": None if i.floor is None else str(i.floor), "quantity": i.quantity, "stock": i.stock}
            for i in items
        ],
    }


def replay(events: list[Event]) -> LiveState | None:
    """None when the show has not started."""
    kept = active(events)
    if not kept:
        return None
    start = kept[0]
    items = {
        raw["card_id"]: LiveItem(
            raw["card_id"], raw["title"], Decimal(raw["cost"]), Decimal(raw["start_price"]),
            None if raw["floor"] is None else Decimal(raw["floor"]),
            quantity=raw.get("quantity", 1), stock=raw.get("stock", 1),  # logs of v0.2.0 have neither
        )
        for raw in start.data["items"]
    }
    chosen = hours = None
    for event in kept[1:]:
        card_id = event.data.get("card_id")
        if event.kind == "sold":
            item = items[card_id]
            items[card_id] = replace(
                item, status="sold" if item.sold + 1 == item.quantity else "waiting", sold=item.sold + 1,
                price=item.price + Decimal(event.data["price"]), fee=item.fee + Decimal(event.data["fee"]),
            )
        elif event.kind == "no_sale":
            items[card_id] = replace(items[card_id], status="no sale")
        elif event.kind == "select":  # also puts a card without a sale up again
            items[card_id] = replace(items[card_id], status="waiting")
            chosen = card_id
        elif event.kind == "end":
            seconds = (datetime.fromisoformat(event.at) - datetime.fromisoformat(start.at)).total_seconds()
            hours = cents(Decimal(max(0, seconds)) / 3600)
    waiting = [item for item in items.values() if item.status == "waiting"]
    current = next((item for item in waiting if item.card_id == chosen), waiting[0] if waiting else None)
    return LiveState(
        items=list(items.values()), current=None if hours is not None else current, goal=Decimal(start.data["goal"]),
        currency=start.data["currency"], hours=hours,
        can_undo=undo_target(events) is not None, can_redo=redo_target(events) is not None,
    )
