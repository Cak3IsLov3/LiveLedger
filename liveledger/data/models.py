from decimal import Decimal

from sqlalchemy import String
from sqlalchemy.types import TypeDecorator
from sqlmodel import Field, SQLModel


class Money(TypeDecorator):
    """Decimal stored as text: SQLite has no decimal type and would turn it into a float."""

    impl = String
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else str(value)

    def process_result_value(self, value, dialect):
        return None if value is None else Decimal(value)


# The tables themselves are created in migrations.py; these classes only map them.
class Card(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    item_id: str = ""
    name: str
    set_name: str = ""
    number: str = ""
    category: str = ""
    grade: str = ""
    cost: Decimal = Field(sa_type=Money)
    shipping: Decimal | None = Field(default=None, sa_type=Money)  # None = the default from settings
    location: str = ""
    status: str = "in stock"  # in stock, in lineup or sold

    @property
    def description(self) -> str:
        return " ".join(filter(None, (self.name, self.set_name, self.number, self.grade)))


class Show(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str
    day: str  # ISO date
    hours: Decimal | None = Field(default=None, sa_type=Money)
    lineup_id: int | None = None


class Sale(SQLModel, table=True):
    """One imported report line."""

    id: int | None = Field(default=None, primary_key=True)
    show_id: int
    card_id: int | None = None
    key: str
    kind: str
    order_id: str = ""
    title: str
    sku: str = ""
    buyer: str = ""
    sold_at: str = ""
    price: Decimal = Field(sa_type=Money)
    order_total: Decimal = Field(sa_type=Money)
    fee: Decimal = Field(sa_type=Money)
    fee_estimated: bool = False
    net: Decimal | None = Field(default=None, sa_type=Money)
    method: str = "review"  # exact, fuzzy, manual, review or none (no card in inventory)
    score: int = 0


class Setting(SQLModel, table=True):
    key: str = Field(primary_key=True)
    value: str


class Lineup(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str
    goal: Decimal = Field(default=Decimal(0), sa_type=Money)  # profit to aim for, 0 = no goal


class LineupItem(SQLModel, table=True):
    __tablename__ = "lineup_item"
    id: int | None = Field(default=None, primary_key=True)
    lineup_id: int
    card_id: int
    position: int
    start_price: Decimal = Field(sa_type=Money)


class LiveEvent(SQLModel, table=True):
    """Only ever added to, see core/events.py."""

    __tablename__ = "live_event"
    id: int | None = Field(default=None, primary_key=True)
    lineup_id: int
    kind: str
    at: str
    data: str  # JSON


class LedgerLine(SQLModel, table=True):
    __tablename__ = "ledger_line"
    id: int | None = Field(default=None, primary_key=True)
    key: str
    created: str  # as Whatnot writes it, only shown
    kind: str
    order_id: str
    message: str
    amount: Decimal = Field(sa_type=Money)
    completed: bool
