"""Compare what the reports say you earned with what the ledger says was booked, per order."""

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from .fees import ZERO

OK = "ok"
PROCESSING = "processing"
CHANGED = "refund or adjustment"
DIFFERENT = "different amount"
MISSING = "not in ledger"
UNKNOWN = "not in your reports"
NO_LEDGER = "no ledger for this show"
TO_CHECK = {CHANGED, DIFFERENT, MISSING, UNKNOWN}


@dataclass(frozen=True)
class Earning:
    """One sale or refund from an imported report."""

    show_id: int
    order_id: str
    title: str
    amount: Decimal


@dataclass(frozen=True)
class Booking:
    """One ledger line. The amount is its effect on the balance."""

    kind: str  # sale, refund, adjustment, tip, payout or other
    order_id: str
    message: str
    amount: Decimal
    completed: bool


@dataclass(frozen=True)
class OrderCheck:
    order_id: str
    title: str
    show_id: int | None
    expected: Decimal | None
    recorded: Decimal | None
    result: str
    note: str = ""

    @property
    def difference(self) -> Decimal | None:
        return None if self.expected is None or self.recorded is None else self.recorded - self.expected


def reconcile(earnings: list[Earning], ledger: list[Booking], tolerance: Decimal) -> list[OrderCheck]:
    expected: dict[str, list[Earning]] = defaultdict(list)
    booked: dict[str, list[Booking]] = defaultdict(list)
    for earning in earnings:
        if earning.order_id:
            expected[earning.order_id].append(earning)
    for booking in ledger:
        if booking.order_id and booking.kind != "payout":
            booked[booking.order_id].append(booking)
    # Without any line of a show, its ledger period was probably not exported yet.
    covered = {earning.show_id for order_id in booked for earning in expected.get(order_id, [])}

    checks = []
    for order_id in [*expected, *(o for o in booked if o not in expected)]:
        sold, lines = expected.get(order_id, []), booked.get(order_id, [])
        want = sum((e.amount for e in sold), ZERO) if sold else None
        got = sum((b.amount for b in lines), ZERO) if lines else None
        special = sorted({b.kind for b in lines if b.kind in ("refund", "adjustment")})
        if want is None:
            result = UNKNOWN
        elif got is None:
            result = MISSING if sold[0].show_id in covered else NO_LEDGER
        elif abs(got - want) > tolerance:
            result = DIFFERENT
        elif special:
            result = CHANGED
        elif not all(b.completed for b in lines):
            result = PROCESSING
        else:
            result = OK
        checks.append(OrderCheck(
            order_id, sold[0].title if sold else lines[0].message, sold[0].show_id if sold else None, want, got, result,
            f"has {' and '.join(special)}" if special else "",
        ))
    return checks
