"""Real profit per card, per category and per show."""

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from .fees import ZERO

MIN_SHOWS = 5  # below this, averages say little


@dataclass(frozen=True)
class Line:
    kind: str  # sale, refund or other
    title: str
    price: Decimal
    fee: Decimal
    net: Decimal | None = None  # what Whatnot says it paid; includes costs that are not fees
    card_id: int | None = None
    category: str = ""
    cost: Decimal = ZERO

    @property
    def earned(self) -> Decimal:
        return self.price - self.fee if self.net is None else self.net


@dataclass(frozen=True)
class ItemResult:
    title: str
    category: str
    price: Decimal
    fee: Decimal
    cost: Decimal
    profit: Decimal


@dataclass(frozen=True)
class ShowReport:
    revenue: Decimal
    fees: Decimal
    other: Decimal  # tips, seller-paid shipping and other amounts that are not price or fee
    cost: Decimal
    profit: Decimal  # leaves out sales without a card, because their cost is unknown
    unmatched: int
    unmatched_earned: Decimal
    items: list[ItemResult]  # best first
    by_category: dict[str, Decimal]
    profit_per_hour: Decimal | None


def is_sold(lines: list[tuple[str, Decimal]]) -> bool:
    """From a card's (kind, price) lines: sold, unless the refunds cancel the sale price."""
    kinds = [kind for kind, _ in lines]
    return "sale" in kinds and ("refund" not in kinds or sum((price for _, price in lines), ZERO) > 0)


def build_report(lines: list[Line], hours: Decimal | None = None) -> ShowReport:
    cards: dict[int, list[Line]] = defaultdict(list)
    for line in lines:
        if line.card_id is not None:
            cards[line.card_id].append(line)

    items = []
    for card_lines in cards.values():
        cost = card_lines[0].cost if is_sold([(l.kind, l.price) for l in card_lines]) else ZERO
        items.append(ItemResult(
            title=card_lines[0].title, category=card_lines[0].category or "No category",
            price=sum((l.price for l in card_lines), ZERO), fee=sum((l.fee for l in card_lines), ZERO),
            cost=cost, profit=sum((l.earned for l in card_lines), ZERO) - cost,
        ))
    items.sort(key=lambda item: -item.profit)
    by_category: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for item in items:
        by_category[item.category] += item.profit

    loose = [l for l in lines if l.card_id is None and l.kind != "other"]
    extra = sum((l.earned for l in lines if l.kind == "other"), ZERO)
    if extra:
        by_category["Tips and charges"] += extra
    trades = [l for l in lines if l.kind != "other"]
    profit = sum((item.profit for item in items), ZERO) + extra
    return ShowReport(
        revenue=sum((l.price for l in trades), ZERO),
        fees=sum((l.fee for l in trades), ZERO),
        other=extra + sum((l.earned - (l.price - l.fee) for l in trades), ZERO),
        cost=sum((item.cost for item in items), ZERO),
        profit=profit,
        unmatched=sum(l.kind == "sale" for l in loose),
        unmatched_earned=sum((l.earned for l in loose), ZERO),
        items=items,
        by_category=dict(sorted(by_category.items(), key=lambda pair: -pair[1])),
        profit_per_hour=profit / hours if hours else None,
    )
