"""Read CSV files with changing headers and number formats into typed rows."""

import csv
import hashlib
import io
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from .fees import ZERO

# Field -> header names, best first. Compared without case, spaces or punctuation, because
# Whatnot's help pages say "Order ID" while the downloaded file says ORDER_ID.
REPORT_FIELDS: dict[str, tuple[str, ...]] = {
    "title": ("listing title", "product name", "item name", "title", "item", "product"),
    "price": ("post coupon price", "sold price", "sale price", "item price", "final price", "original item price", "price"),
    "order_id": ("order id", "order number", "order numeric id", "order"),
    "line_id": ("ledger transaction id", "transaction id"),
    "sku": ("sku", "custom label"),
    "quantity": ("quantity", "product quantity", "quantity sold", "qty"),
    "buyer": ("buyer name", "buyer username", "buyer", "username"),
    "sold_at": ("order placed at utc", "sold at", "order date", "placed at", "date"),
    "type": ("transaction type", "order status", "status", "type"),
    "shipping": ("buyer shipping", "shipping price", "shipping"),
    "tax": ("sales tax", "buyer tax", "tax", "taxes"),
    "buyer_total": ("buyer paid", "order total", "total order value"),
    "fee": ("total fees", "fees", "whatnot fees", "seller fees"),
    "commission": ("commission fee", "commission"),
    "processing": ("payment processing fee", "processing fee", "payment processing"),
    "commission_vat": ("tax on commission fee", "tax on commission"),
    "processing_vat": ("tax on payment processing fee", "tax on payment processing"),
    "net": ("transaction amount", "net earnings", "earnings", "payout"),
}
REPORT_REQUIRED = ("title", "price")

CARD_FIELDS: dict[str, tuple[str, ...]] = {
    "name": ("name", "card name", "product name", "card", "product", "title"),
    "cost": ("cost", "cost per item", "cost basis", "purchase price", "paid"),
    "quantity": ("quantity", "qty", "pieces"),
    "item_id": ("item id", "id", "sku"),
    "set_name": ("set", "set name"),
    "number": ("number", "card number", "no"),
    "category": ("category", "sport", "game"),
    "grade": ("grade", "condition", "grade or condition"),
    "shipping": ("shipping", "buyer shipping"),
    "location": ("location", "storage location", "storage"),
}
CARD_REQUIRED = ("name", "cost")

LEDGER_FIELDS: dict[str, tuple[str, ...]] = {
    "created": ("created date", "created", "date"),
    "amount": ("amount", "transaction amount", "net"),
    "order_id": ("order id", "order number", "order numeric id"),
    "type": ("transaction type", "type"),
    "status": ("status",),
    "message": ("message", "transaction message", "description"),
}
LEDGER_REQUIRED = ("created", "amount", "order_id", "type")

Mapping = dict[str, str]
SPLIT_WRONG = "\0"  # key in a row that has more cells than the header


@dataclass(frozen=True)
class RowError:
    row: int  # line number in the file, header = 1
    message: str


@dataclass(frozen=True)
class ReportRow:
    key: str  # same row in a second import gives the same key
    kind: str  # sale, refund or other (tips, shipping charges)
    title: str
    price: Decimal
    order_id: str = ""
    sku: str = ""
    buyer: str = ""
    sold_at: str = ""
    shipping: Decimal | None = None
    tax: Decimal | None = None
    buyer_total: Decimal | None = None
    fee: Decimal | None = None
    net: Decimal | None = None
    quantity: int = 1


@dataclass(frozen=True)
class LedgerRow:
    key: str
    created: str
    kind: str  # sale, refund, adjustment, tip, payout or other
    order_id: str
    message: str
    amount: Decimal
    completed: bool


@dataclass(frozen=True)
class CardRow:
    name: str
    cost: Decimal
    item_id: str = ""
    set_name: str = ""
    number: str = ""
    category: str = ""
    grade: str = ""
    shipping: Decimal | None = None
    location: str = ""
    quantity: int = 1


def parse_money(text: str) -> Decimal:
    """Read 1,234.56 / 1.234,56 / € 5 / -3.00 / (3.00). Raises ValueError for anything else."""
    value = re.sub(r"[\s'’]|[€$£]|EUR|USD|GBP|CA(?=\$)|US(?=\$)", "", text.strip(), flags=re.IGNORECASE).replace("−", "-")
    negative = value.startswith(("-", "(")) or value.endswith("-")
    value = value.strip("-()+")
    if not re.fullmatch(r"\d[\d.,]*|[.,]\d+", value):
        raise ValueError(f"'{text}' is not an amount")
    last = max(value.rfind("."), value.rfind(","))
    if last >= 0:
        whole, mark, decimals = value[:last], value[last], value[last + 1 :]
        # "1.234" is a thousand in a price column; "0.123" and "1234.567" cannot be.
        grouped = re.fullmatch(rf"[1-9]\d{{0,2}}(?:{re.escape(mark)}\d{{3}})+", value)
        if grouped:
            value = value.replace(mark, "")
        elif mark in whole:
            raise ValueError(f"'{text}' is not an amount")
        else:
            other = "," if mark == "." else "."
            if other in whole and not re.fullmatch(rf"\d{{1,3}}(?:{re.escape(other)}\d{{3}})+", whole):
                raise ValueError(f"'{text}' is not an amount")
            value = f"{whole.replace(other, '') or '0'}.{decimals or '0'}"
    amount = Decimal(value)
    return -amount if negative else amount


def whole(amount: Decimal | None) -> int:
    """A number of pieces. Empty means one."""
    if amount is None:
        return 1
    if amount < 1 or amount != int(amount):
        raise ValueError("the quantity must be a whole number, 1 or more")
    return int(amount)


def read_csv(data: bytes) -> tuple[list[str], list[tuple[int, dict[str, str]]]]:
    """Headers and (line number, row) pairs. Empty rows are dropped."""
    try:
        text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    first = next((line for line in text.splitlines() if line.strip()), "")
    if not first:
        raise ValueError("The file is empty")
    delimiter = max(",;\t", key=first.count)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    headers: list[str] = []
    rows = []
    try:
        for cells in reader:
            if not any(cell.strip() for cell in cells):
                continue
            if not headers:
                headers = [cell.strip() for cell in cells]
                duplicates = [h for h, count in Counter(h for h in headers if h).items() if count > 1]
                if duplicates:
                    raise ValueError(f"The file has the column '{duplicates[0]}' twice")
            else:
                row = {h: c.strip() for h, c in zip(headers, cells) if h}
                if any(cell.strip() for cell in cells[len(headers):]):
                    row[SPLIT_WRONG] = "yes"
                rows.append((reader.line_num, row))
    except csv.Error as error:
        raise ValueError(f"The file is not a valid CSV: {error}") from error
    return [h for h in headers if h], rows


def _normal(header: str) -> str:
    return re.sub(r"[\W_]", "", header.casefold())


def guess_mapping(headers: list[str], fields: dict[str, tuple[str, ...]]) -> Mapping:
    by_name = {_normal(header): header for header in reversed(headers)}
    mapping: Mapping = {}
    for field, aliases in fields.items():
        for alias in aliases:
            header = by_name.get(_normal(alias))
            if header and header not in mapping.values():
                mapping[field] = header
                break
    return mapping


def _parse[T](rows: list[tuple[int, dict[str, str]]], mapping: Mapping, required: tuple[str, ...],
              build: Callable[[Callable[[str], str], Callable[[str], Decimal | None]], T | None]) -> tuple[list[T], list[RowError]]:
    missing = [field for field in required if field not in mapping]
    if missing:
        raise ValueError(f"Choose a column for: {', '.join(missing)}")
    parsed, errors = [], []
    for number, row in rows:
        def text(field: str, row=row) -> str:
            return row.get(mapping.get(field, ""), "") or ""

        def money(field: str, text=text) -> Decimal | None:
            value = text(field)
            try:
                return parse_money(value) if value else None
            except ValueError as error:
                raise ValueError(f"{mapping[field]}: {error}") from error

        try:
            if SPLIT_WRONG in row:
                raise ValueError("the row has more cells than the header, maybe because of a quote in a title")
            item = build(text, money)
        except ValueError as error:
            errors.append(RowError(number, str(error)))
        else:
            if item is not None:
                parsed.append(item)
    return parsed, errors


def _kind(type_text: str) -> str | None:
    """None means the row is not a sale at all (cancelled or failed)."""
    text = _normal(type_text)
    if "refund" in text:
        return "refund"
    if any(word in text for word in ("cancel", "fail", "unpaid")):
        return None
    if any(word in text for word in ("tip", "shipping", "adjust", "payout", "bonus", "credit")):
        return "other"
    return "sale"


def parse_report(rows: list[tuple[int, dict[str, str]]], mapping: Mapping) -> tuple[list[ReportRow], list[RowError]]:
    seen: Counter[str] = Counter()

    def build(text, money) -> ReportRow | None:
        kind = _kind(text("type"))
        if kind is None:
            return None
        price, net = money("price"), money("net")
        parts = [money(f) for f in ("commission", "processing", "commission_vat", "processing_vat")]
        fee = money("fee")
        if fee is None and (parts[0] is not None or parts[1] is not None):
            # Whatnot may write fees as costs (negative) or as amounts (positive).
            fee = sum((abs(part) for part in parts if part is not None), ZERO)
        if kind == "other":
            price = net = net if net is not None else price
            fee = ZERO
        if price is None:
            raise ValueError("the price is empty")
        if kind == "sale" and price < 0:
            raise ValueError("a sale cannot have a negative price")
        if not text("title") and kind == "sale":
            raise ValueError("the title is empty")
        sign = 1
        if kind == "refund":
            price = -abs(price or net or ZERO)
            net = None if net is None else -abs(net)
            sign = -1
        identity = "|".join((
            kind, text("order_id") or text("line_id") or f"{text('buyer')}/{text('sold_at')}",
            text("title"), text("sku"), f"{price:.2f}",
        ))
        seen[identity] += 1
        return ReportRow(
            key=hashlib.sha256(f"{identity}|{seen[identity]}".encode()).hexdigest(),
            kind=kind, title=text("title") or text("type"), price=price, order_id=text("order_id"), sku=text("sku"),
            buyer=text("buyer"), sold_at=text("sold_at"), shipping=money("shipping"), tax=money("tax"),
            buyer_total=money("buyer_total"), fee=None if fee is None else sign * abs(fee), net=net,
            quantity=whole(money("quantity")) if kind == "sale" else 1,
        )

    return _parse(rows, mapping, REPORT_REQUIRED, build)


def _ledger_kind(type_text: str, message: str) -> str:
    text = _normal(type_text)
    if "payout" in text or "withdraw" in text:
        return "payout"
    if "refund" in text or ("adjust" in text and "refund" in message.casefold()):
        return "refund"
    for word, kind in (("adjust", "adjustment"), ("tip", "tip"), ("sale", "sale"), ("earning", "sale")):
        if word in text:
            return kind
    return "other"


def parse_ledger(rows: list[tuple[int, dict[str, str]]], mapping: Mapping) -> tuple[list[LedgerRow], list[RowError]]:
    seen: Counter[str] = Counter()

    def build(text, money) -> LedgerRow:
        amount = money("amount")
        if amount is None:
            raise ValueError("the amount is empty")
        if not text("type"):
            raise ValueError("the type is empty")
        order_id = text("order_id").strip("-–— ")  # Whatnot writes a dash when there is none
        kind = _ledger_kind(text("type"), text("message"))
        # The export has no transaction ID. The status is left out, because it changes later.
        identity = "|".join((text("created"), text("type"), order_id, text("message"), f"{amount:.2f}"))
        seen[identity] += 1
        return LedgerRow(
            key=hashlib.sha256(f"{identity}|{seen[identity]}".encode()).hexdigest(),
            created=text("created"), kind=kind, order_id=order_id,
            message="" if kind == "tip" else text("message"),  # may name the buyer
            amount=amount, completed=text("status").casefold() != "processing",
        )

    return _parse(rows, mapping, LEDGER_REQUIRED, build)


def parse_cards(rows: list[tuple[int, dict[str, str]]], mapping: Mapping) -> tuple[list[CardRow], list[RowError]]:
    def build(text, money) -> CardRow:
        cost = money("cost")
        if not text("name"):
            raise ValueError("the name is empty")
        if cost is None:
            raise ValueError("the cost is empty")
        shipping = money("shipping")
        if cost < 0 or (shipping or ZERO) < 0:
            raise ValueError("amounts cannot be negative")
        texts = ("name", "item_id", "set_name", "number", "category", "grade", "location")
        return CardRow(cost=cost, shipping=shipping, quantity=whole(money("quantity")), **{field: text(field) for field in texts})

    return _parse(rows, mapping, CARD_REQUIRED, build)
