"""Made-up data to try the app with. Opened with --demo, never mixed with your own data."""

from datetime import date
from decimal import Decimal
from pathlib import Path

from .core.fees import calculate_fees
from .core.importer import CARD_FIELDS, LEDGER_FIELDS, REPORT_FIELDS, guess_mapping, read_csv
from .data.ledger import Ledger
from .data.lineups import Lineups
from .data.models import Card
from .data.store import Store

FILES = Path(__file__).parent / "demo"
SHIPPING = Decimal("3.50")

# Name, set, number, category, grade, cost and sold price (None = did not sell in that show)
OLDER_SHOWS = [
    ("Halloween show", date(2026, 10, 31), "2.5", [
        ("Cinderowl", "Skyforge Base", "9/102", "Monster TCG", "PSA 10", "88", "141"),
        ("Pebblecrab", "Deep Current", "31/150", "Monster TCG", "NM", "3.10", "9"),
        ("Lee Placeholder Auto", "Court Kings Demo 2024", "14", "Basketball", "PSA 9", "47", "52"),
        ("Max Mustercard", "Pitch Demo 2023", "77", "Football", "Raw NM", "6", "21"),
        ("Glimmermoth", "Deep Current", "88/150", "Monster TCG", "LP", "2.40", None),
    ]),
    ("Sunday cards", date(2026, 11, 8), "2", [
        ("Thornback Holo", "Skyforge Base", "15/102", "Monster TCG", "PSA 8", "33", "58"),
        ("Ada Specimen Rookie", "Court Kings Demo 2024", "101", "Basketball", "Raw NM", "12.50", "31"),
        ("Noa Fictional Refractor", "Pitch Demo 2023", "8", "Football", "PSA 9", "39", "36"),
        ("Frostlynx", "Deep Current", "2/150", "Monster TCG", "NM", "5.20", "17"),
    ]),
]


def _read(name: str, fields: dict[str, tuple[str, ...]]):
    headers, rows = read_csv((FILES / name).read_bytes())
    return rows, guess_mapping(headers, fields)


def load_demo(store: Store) -> None:
    """Three finished shows, one ledger, and a lineup that is live."""
    lineups = Lineups(store)
    store.import_cards(*_read("inventory.csv", CARD_FIELDS))
    order = 900000000
    for name, day, hours, entries in OLDER_SHOWS:
        profile, rows, card_ids = store.profile(day), [], []
        for card_name, set_name, number, category, grade, cost, sold_for in entries:
            card = store.save_card(Card(name=card_name, set_name=set_name, number=number, category=category, grade=grade,
                                        cost=Decimal(cost), location="Box D"))
            card_ids.append(card.id)
            if sold_for:
                order += 1
                price = Decimal(sold_for)
                rows.append((order, {
                    "Order ID": str(order), "Listing Title": card.description, "SKU": card.item_id, "Price": sold_for,
                    "Buyer": f"demo_buyer_{order % 7}", "Buyer Paid": str(price + SHIPPING),
                    "Fees": str(calculate_fees(profile, price, SHIPPING).total),
                }))
        lineup = lineups.create(name)
        lineups.add(lineup, card_ids)
        store.import_report(rows, guess_mapping(list(rows[0][1]), REPORT_FIELDS), name, day, Decimal(hours), lineup)
    store.import_report(*_read("livestream_report.csv", REPORT_FIELDS), "Friday night", date(2026, 11, 14), Decimal(2))
    Ledger(store).import_lines(*_read("ledger.csv", LEDGER_FIELDS))

    tonight = lineups.create("Tonight")
    lineups.add(tonight, [card.id for card in store.cards() if card.status == "in stock"])
    lineups.set_goal(tonight, Decimal(15))
    lineups.start(tonight)
