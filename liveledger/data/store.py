"""Inventory, shows, reports and settings. Lineups and live shows are in lineups.py."""

import csv
import io
import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import event, func
from sqlmodel import Session, create_engine, select

from ..core.fees import ZERO, Drift, FeeCheck, FeeProfile, add_profile, check_drift, fees_on_total, load_profiles, profile_on
from ..core.floor import floor_price
from ..core.importer import CardRow, Mapping, ReportRow, RowError, parse_cards, parse_report
from ..core.matching import CardRef, SaleRef, match_sales, rank
from ..core.report import Line, ShowReport, build_report, units_sold
from .migrations import migrate
from .models import Card, LineupItem, Sale, Setting, Show

DEFAULT_FEES = Path(__file__).parent.parent / "fees.yaml"
DEFAULTS = {
    "profile": "",  # empty = the first profile in the fee file
    "margin_pct": "20",
    "shipping": "3.50",
    "tax_pct": "0",
    "tolerance": "0.05",
    "retention_days": "0",  # 0 = keep buyer names
    "report_mapping": "{}",
    "ledger_mapping": "{}",
    "overlay": "off",
    "overlay_port": "8765",
    "remote": "off",
    "remote_port": "80",  # Safari can try https first, and on another port it may not go back to http
    "remote_token": "",  # made when the remote is turned on
}
EXPORT_COLUMNS = {
    "Item ID": "item_id", "Name": "name", "Set": "set_name", "Number": "number", "Category": "category",
    "Grade": "grade", "Cost": "cost", "Quantity": "quantity", "Sold": "sold", "Shipping": "shipping", "Location": "location", "Status": "status",
}


@dataclass(frozen=True)
class ImportResult:
    show_id: int | None  # None = nothing new in the file
    added: int
    matched: int
    review: int
    duplicates: int
    errors: list[RowError]


class Store:
    def __init__(self, folder: Path):
        folder.mkdir(parents=True, exist_ok=True)
        self.overlay_css = folder / "overlay.css"
        self.fee_file = folder / "fees.yaml"
        if not self.fee_file.exists():
            self.fee_file.write_bytes(DEFAULT_FEES.read_bytes())
        self.profiles: list[FeeProfile] = []
        path = folder / "liveledger.db"
        migrate(path)
        self.engine = create_engine(f"sqlite:///{path.as_posix()}")
        event.listen(self.engine, "connect", lambda db, _: db.execute("PRAGMA foreign_keys = ON"))
        self.reload_fees()
        self._apply_retention()

    def close(self) -> None:
        self.engine.dispose()

    def _session(self) -> Session:
        return Session(self.engine, expire_on_commit=False)

    # Settings and fees

    def get(self, key: str) -> str:
        with self._session() as db:
            setting = db.get(Setting, key)
            return setting.value if setting else DEFAULTS[key]

    def number(self, key: str) -> Decimal:
        return Decimal(self.get(key))

    def put(self, key: str, value: str) -> None:
        with self._session() as db:
            db.merge(Setting(key=key, value=value))
            db.commit()

    def reload_fees(self) -> None:
        self.profiles = load_profiles(self.fee_file.read_text(encoding="utf-8"))

    def save_fees(self, profile: FeeProfile) -> None:
        """Add new rates to the fee file and use that profile. Older rates stay, for older shows."""
        for value in (profile.commission_pct, profile.processing_pct, profile.vat_pct):
            if value >= 100:
                raise ValueError("Percentages must be below 100")
        text = add_profile(self.fee_file.read_text(encoding="utf-8"), profile)
        profiles = load_profiles(text)
        profile_on(profiles, profile.name, date.today())  # a new profile must be usable today
        new = self.fee_file.with_suffix(".tmp")
        new.write_text(text, encoding="utf-8")
        new.replace(self.fee_file)
        self.profiles = profiles
        self.put("profile", profile.name)

    @property
    def profile_name(self) -> str:
        names = [p.name for p in self.profiles]
        chosen = self.get("profile")
        return chosen if chosen in names else names[0]

    def profile(self, day: date | None = None) -> FeeProfile:
        return profile_on(self.profiles, self.profile_name, day or date.today())

    def floor(self, card: Card) -> Decimal:
        shipping = self.number("shipping") if card.shipping is None else card.shipping
        return floor_price(self.profile(), card.cost, self.number("margin_pct"), shipping, self.number("tax_pct"))

    # Inventory

    def cards(self) -> list[Card]:
        with self._session() as db:
            return list(db.exec(select(Card).order_by(Card.id)))

    def _add_card(self, db: Session, card: Card) -> None:
        wanted = card.item_id.strip()
        if not wanted:
            number = (db.exec(select(func.max(Card.id))).one() or 0) + 1
            while self._id_taken(db, wanted := f"LL-{number:04}"):
                number += 1
        elif self._id_taken(db, wanted):
            raise ValueError(f"item ID '{wanted}' already exists")
        card.item_id = wanted
        db.add(card)
        db.flush()

    @staticmethod
    def _id_taken(db: Session, item_id: str, but: int | None = None) -> bool:
        found = db.exec(select(Card).where(func.lower(Card.item_id) == item_id.lower())).first()
        return found is not None and found.id != but

    def save_card(self, card: Card) -> Card:
        """Add a new card or update an existing one."""
        if not card.name.strip():
            raise ValueError("the name is empty")
        if card.quantity < 1:
            raise ValueError("the quantity must be 1 or more")
        with self._session() as db:
            if card.id is None:
                self._add_card(db, card)
            else:
                if not card.item_id.strip():
                    raise ValueError("the item ID is empty")
                if self._id_taken(db, card.item_id.strip(), card.id):
                    raise ValueError(f"item ID '{card.item_id}' already exists")
                card.sold = db.get(Card, card.id).sold  # only the reports decide that
                if card.quantity < card.sold:
                    raise ValueError(f"{card.sold} of these are already sold, so the quantity cannot be lower")
                if card.left == 0:
                    card.status = "sold"
                elif card.status == "sold":
                    card.status = "in stock"
                card = db.merge(card)
            db.commit()
            return card

    def delete_card(self, card_id: int) -> None:
        with self._session() as db:
            if db.exec(select(Sale).where(Sale.card_id == card_id)).first():
                raise ValueError("This item has sales. Unmatch those first, or its profit would disappear.")
            if db.exec(select(LineupItem).where(LineupItem.card_id == card_id)).first():
                raise ValueError("This item is in a lineup. Remove it there, or delete the lineup, first.")
            db.delete(db.get(Card, card_id))
            db.commit()

    def import_cards(self, rows: list[tuple[int, dict[str, str]]], mapping: Mapping) -> tuple[int, list[RowError]]:
        """Good rows are added, bad rows come back with a reason."""
        added, errors = 0, []
        with self._session() as db:
            for number, row in rows:
                parsed, row_errors = parse_cards([(number, row)], mapping)
                errors += row_errors
                for card in parsed:
                    try:
                        self._add_card(db, self._card(card))
                        added += 1
                    except ValueError as error:
                        errors.append(RowError(number, str(error)))
            db.commit()
        return added, errors

    @staticmethod
    def _card(row: CardRow) -> Card:
        return Card(**vars(row))

    def export_cards(self) -> bytes:
        out = io.StringIO(newline="")
        writer = csv.writer(out)
        writer.writerow(EXPORT_COLUMNS)
        for card in self.cards():
            values = (getattr(card, field) for field in EXPORT_COLUMNS.values())
            writer.writerow("" if value is None else str(value) for value in values)
        return out.getvalue().encode("utf-8-sig")

    # Shows and sales

    def shows(self) -> list[Show]:
        with self._session() as db:
            return list(db.exec(select(Show).order_by(Show.day.desc(), Show.id.desc())))

    def sales(self, show_id: int | None = None) -> list[Sale]:
        with self._session() as db:
            query = select(Sale).order_by(Sale.id)
            return list(db.exec(query if show_id is None else query.where(Sale.show_id == show_id)))

    def import_report(self, rows: list[tuple[int, dict[str, str]]], mapping: Mapping,
                      name: str, day: date, hours: Decimal | None = None,
                      lineup_id: int | None = None) -> ImportResult:
        """Import a report as one show. Lines that were imported before are skipped."""
        parsed, errors = parse_report(rows, mapping)
        profile = self.profile(day)
        default_shipping, tax_pct = self.number("shipping"), self.number("tax_pct")
        with self._session() as db:
            known = set(db.exec(select(Sale.key)))
            fresh = [row for row in parsed if row.key not in known]
            if not fresh:
                return ImportResult(None, 0, 0, 0, len(parsed), errors)
            show = Show(name=name.strip() or day.isoformat(), day=day.isoformat(), hours=hours, lineup_id=lineup_id)
            db.add(show)
            db.flush()
            sales = [self._sale(row, show.id, profile, default_shipping, tax_pct) for row in fresh]
            to_match = [sale for sale in sales if sale.kind == "sale"]
            cards = db.exec(select(Card)).all()
            for sale, match in zip(to_match, match_sales([SaleRef(s.title, s.sku, s.quantity) for s in to_match], self._refs(cards))):
                sale.card_id, sale.method, sale.score = match.card_id, match.method, match.score
            db.add_all(sales)
            db.flush()
            self._link_refunds(db)
            self._refresh_cards(db, {sale.card_id for sale in sales})
            if all(sale.show_id != show.id for sale in sales):  # only refunds of earlier shows
                db.delete(show)
            db.commit()
            matched = sum(sale.card_id is not None for sale in to_match)
            self.put("report_mapping", json.dumps(mapping))
            return ImportResult(sales[0].show_id, len(sales), matched, len(to_match) - matched, len(parsed) - len(fresh), errors)

    @staticmethod
    def _sale(row: ReportRow, show_id: int, profile: FeeProfile, default_shipping: Decimal, tax_pct: Decimal) -> Sale:
        price = abs(row.price)
        total = row.buyer_total
        if total is None:
            shipping = default_shipping if row.shipping is None else row.shipping
            total = price + shipping + ((price + shipping) * tax_pct / 100 if row.tax is None else row.tax)
        fee = row.fee
        if fee is None:
            fee = fees_on_total(profile, price, total).total if price else ZERO
            fee = -fee if row.kind == "refund" else fee
        return Sale(
            show_id=show_id, key=row.key, kind=row.kind, order_id=row.order_id, title=row.title, sku=row.sku,
            buyer=row.buyer, sold_at=row.sold_at, price=row.price, order_total=total, fee=fee,
            fee_estimated=row.fee is None, net=row.net, quantity=row.quantity, method="none" if row.kind == "other" else "review",
        )

    @staticmethod
    def _refs(cards: Iterable[Card]) -> list[CardRef]:
        return [CardRef(c.id, c.item_id, c.description, c.left) for c in cards]

    @staticmethod
    def _link_refunds(db: Session) -> None:
        """A refund follows the sale it cancels: same card and same show."""
        for refund in db.exec(select(Sale).where(Sale.kind == "refund", Sale.order_id != "")).all():
            originals = db.exec(select(Sale).where(Sale.kind == "sale", Sale.order_id == refund.order_id)).all()
            same = [s for s in originals if (s.title, s.sku) == (refund.title, refund.sku)] or originals
            if len({(s.card_id, s.show_id) for s in same}) == 1:  # one sale, or equal pieces in one order
                refund.card_id, refund.show_id, refund.method = same[0].card_id, same[0].show_id, same[0].method
                db.add(refund)
        db.flush()

    @staticmethod
    def _refresh_cards(db: Session, card_ids: set[int | None]) -> None:
        for card_id in card_ids - {None}:
            card = db.get(Card, card_id)
            lines = db.exec(select(Sale).where(Sale.card_id == card_id)).all()
            card.sold = units_sold(lines)
            if card.left <= 0:
                card.status = "sold"
            elif card.status == "sold":
                card.status = "in stock"
            db.add(card)
        db.flush()

    def candidates(self, sale: Sale) -> list[tuple[Card, int]]:
        """Every item that can still be sold, best title match first."""
        cards = [card for card in self.cards() if card.status != "sold"]
        by_id = {card.id: card for card in cards}
        return [(by_id[card_id], score) for card_id, score in rank(sale.title, self._refs(cards), len(cards))]

    def assign(self, sale_id: int, card_id: int | None, method: str = "manual", quantity: int | None = None) -> None:
        """Give a sale an item. No item with method 'none' = not in inventory, 'review' = decide later.

        The quantity is for a listing that sells several pieces at once. None keeps what the report says."""
        with self._session() as db:
            sale = db.get(Sale, sale_id)
            if sale.kind != "sale":
                raise ValueError("Only sales get an item. A refund follows its sale.")
            before = sale.card_id
            sale.card_id, sale.method, sale.score = card_id, method, 0
            sale.quantity = quantity or sale.quantity
            db.add(sale)
            db.flush()
            self._link_refunds(db)
            self._refresh_cards(db, {before, card_id})
            if card_id is not None and (card := db.get(Card, card_id)).left < 0:
                raise ValueError(f"Not enough in stock: {card.item_id} would be sold {card.sold} times, and you had {card.quantity}")
            db.commit()

    def delete_show(self, show_id: int) -> None:
        """Undo an import. Its cards go back in stock."""
        with self._session() as db:
            sales = db.exec(select(Sale).where(Sale.show_id == show_id)).all()
            card_ids = {sale.card_id for sale in sales}
            for sale in sales:
                db.delete(sale)
            db.flush()
            db.delete(db.get(Show, show_id))
            self._refresh_cards(db, card_ids)
            db.commit()

    def report(self, show_id: int | None = None) -> ShowReport:
        """One show, or all shows together."""
        cards = {card.id: card for card in self.cards()}
        lines = [
            Line(s.kind, card.description if (card := cards.get(s.card_id)) else s.title, s.price, s.fee, s.net,
                 s.card_id, card.category if card else "", card.cost if card else ZERO, s.quantity, s.order_id)
            for s in self.sales(show_id)
        ]
        hours = [show.hours for show in self.shows() if show_id in (None, show.id)]
        return build_report(lines, sum(hours, ZERO) if hours and all(hours) else None)

    def show_reports(self) -> list[tuple[Show, ShowReport]]:
        """Every show with its own report, newest first."""
        return [(show, self.report(show.id)) for show in self.shows()]

    def sell_through(self, show_id: int) -> tuple[int, int] | None:
        """Pieces of the lineup that sold in this show, and pieces in the lineup. None without a lineup."""
        with self._session() as db:
            show = db.get(Show, show_id)
            if show.lineup_id is None:
                return None
            items = db.exec(select(LineupItem).where(LineupItem.lineup_id == show.lineup_id)).all()
        planned = {item.card_id: item.quantity for item in items}
        lines: dict[int, list[Sale]] = {card_id: [] for card_id in planned}
        for sale in self.sales(show_id):
            if sale.card_id in lines:
                lines[sale.card_id].append(sale)
        return sum(min(units_sold(lines[card_id]), count) for card_id, count in planned.items()), sum(planned.values())

    def drift(self, show_id: int) -> Drift | None:
        """Real fees against the profile of that day. Estimated fees prove nothing, so they are left out."""
        show = next(show for show in self.shows() if show.id == show_id)
        checks = [
            FeeCheck(s.title, s.price, s.order_total, s.fee)
            for s in self.sales(show_id) if s.kind == "sale" and not s.fee_estimated
        ]
        return check_drift(self.profile(date.fromisoformat(show.day)), checks, self.number("tolerance"))

    # Privacy

    def delete_buyers(self, show_id: int) -> None:
        self._clear_buyers(Sale.show_id == show_id)

    def _apply_retention(self) -> None:
        days = int(self.get("retention_days"))
        if days > 0:
            limit = (date.today() - timedelta(days=days)).isoformat()
            self._clear_buyers(Sale.show_id.in_(select(Show.id).where(Show.day < limit)))

    def _clear_buyers(self, condition) -> None:
        with self._session() as db:
            for sale in db.exec(select(Sale).where(condition, Sale.buyer != "")).all():
                sale.buyer = ""
                db.add(sale)
            db.commit()
