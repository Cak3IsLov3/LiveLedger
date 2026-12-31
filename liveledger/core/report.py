"""Real profit per item, per category and per show."""

from collections import defaultdict
from collections.abc import Iterable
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
    cost: Decimal = ZERO  # for one piece
    quantity: int = 1
    order_id: str = ""

    @property
    def earned(self) -> Decimal:
        return self.price - self.fee if self.net is None else self.net


@dataclass(frozen=True)
class ItemResult:
    title: str
    category: str
    quantity: int  # sold and not returned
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


def units_sold(lines: Iterable) -> int:
    """Pieces of one item that stayed sold. Takes anything with a kind, price, quantity and order_id.

    A refund of the full price returns its sale. A smaller refund is a discount, so that sale stays sold.
    """
    orders: dict[str, list] = defaultdict(list)
    for line in lines:
        orders[line.order_id].append(line)
    total = 0
    for order in orders.values():
        sales = [line for line in order if line.kind == "sale"]
        refunds = [line for line in order if line.kind == "refund"]
        if refunds and sum((line.price for line in order), ZERO) <= 0:
            continue
        for refund in refunds:
            returned = next((sale for sale in sales if sale.price == -refund.price), None)
            if returned is not None:
                sales.remove(returned)
        total += sum(sale.quantity for sale in sales)
    return total


def build_report(lines: list[Line], hours: Decimal | None = None) -> ShowReport:
    cards: dict[int, list[Line]] = defaultdict(list)
    for line in lines:
        if line.card_id is not None:
            cards[line.card_id].append(line)

    items = []
    for card_lines in cards.values():
        quantity = units_sold(card_lines)
        cost = card_lines[0].cost * quantity
        items.append(ItemResult(
            title=card_lines[0].title, category=card_lines[0].category or "No category", quantity=quantity,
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
