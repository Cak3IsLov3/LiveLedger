"""Whatnot ledger lines and the payout check."""

import json
from dataclasses import dataclass
from decimal import Decimal

from sqlmodel import select

from ..core.fees import ZERO
from ..core.importer import Mapping, RowError, parse_ledger
from ..core.reconcile import Booking, Earning, OrderCheck, reconcile
from .models import LedgerLine
from .store import Store


@dataclass(frozen=True)
class LedgerImport:
    added: int
    updated: int
    errors: list[RowError]


@dataclass(frozen=True)
class PayoutCheck:
    orders: list[OrderCheck]
    without_order: list[LedgerLine]  # tips, charges and other lines; only for all shows together
    unchecked: int  # sales without an order ID in the report
    paid_out: Decimal


class Ledger:
    def __init__(self, store: Store):
        self._store = store
        self._session = store._session

    def import_lines(self, rows: list[tuple[int, dict[str, str]]], mapping: Mapping) -> LedgerImport:
        """Periods may overlap: a known line is not added twice, but can go from processing to completed."""
        parsed, errors = parse_ledger(rows, mapping)
        added = updated = 0
        with self._session() as db:
            known = {line.key: line for line in db.exec(select(LedgerLine))}
            for row in parsed:
                if row.key not in known:
                    db.add(LedgerLine(**vars(row)))
                    added += 1
                elif row.completed and not known[row.key].completed:
                    known[row.key].completed = True
                    updated += 1
            db.commit()
        if parsed:
            self._store.put("ledger_mapping", json.dumps(mapping))
        return LedgerImport(added, updated, errors)

    def lines(self) -> list[LedgerLine]:
        with self._session() as db:
            return list(db.exec(select(LedgerLine).order_by(LedgerLine.id)))

    def clear(self) -> None:
        with self._session() as db:
            for line in db.exec(select(LedgerLine)).all():
                db.delete(line)
            db.commit()

    def check(self, show_id: int | None = None) -> PayoutCheck:
        lines = self.lines()
        sales = [s for s in self._store.sales() if s.kind != "other"]
        earnings = [Earning(s.show_id, s.order_id, s.title, s.price - s.fee if s.net is None else s.net) for s in sales]
        bookings = [Booking(l.kind, l.order_id, l.message, l.amount, l.completed) for l in lines]
        orders = reconcile(earnings, bookings, self._store.number("tolerance"))
        everything = show_id is None
        return PayoutCheck(
            orders=[o for o in orders if everything or o.show_id == show_id],
            without_order=[l for l in lines if not l.order_id and l.kind != "payout"] if everything else [],
            unchecked=sum(not e.order_id for e in earnings if everything or e.show_id == show_id),
            # The sign of a payout is not documented and differs between sources, so only its size counts.
            paid_out=sum((abs(l.amount) for l in lines if l.kind == "payout" and l.completed), ZERO),
        )
