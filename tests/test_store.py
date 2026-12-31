import sqlite3
from contextlib import closing
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest
from sqlmodel import SQLModel

from liveledger.core.importer import CARD_FIELDS, REPORT_FIELDS, guess_mapping, read_csv
from liveledger.data import migrations
from liveledger.data.models import Card
from liveledger.data.store import Store

DEMO = Path(__file__).parent.parent / "liveledger" / "demo"
DAY = date(2026, 11, 14)


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path)
    yield store
    store.close()


def add_cards(store, data=None):
    headers, rows = read_csv(data or (DEMO / "inventory.csv").read_bytes())
    return store.import_cards(rows, guess_mapping(headers, CARD_FIELDS))


def add_report(store, data=None, hours=None, day=DAY):
    headers, rows = read_csv(data or (DEMO / "livestream_report.csv").read_bytes())
    return store.import_report(rows, guess_mapping(headers, REPORT_FIELDS), "Demo show", day, hours)


def status(store, item_id):
    return next(card.status for card in store.cards() if card.item_id == item_id)


def test_demo_show_from_file_to_profit(store):
    assert add_cards(store) == (7, [])
    result = add_report(store, hours=D(2))
    assert (result.added, result.matched, result.review, result.errors) == (7, 4, 1, [])

    report = store.report(result.show_id)
    # Net per card minus cost: 70.79-42, 84.15-60, 10.27-6.50; the refunded card earns and costs nothing.
    assert {item.title.split()[0]: item.profit for item in report.items} == {
        "Emberfox": D("28.79"), "Jon": D("24.15"), "Tidewhale": D("3.77"), "Sam": D("0.00"),
    }
    assert report.profit == D("59.71")  # with the 3.00 tip
    assert report.profit_per_hour == D("29.855")
    assert (report.unmatched, report.unmatched_earned) == (1, D("35.20"))
    assert report.revenue - report.fees + report.other - report.cost == report.profit + report.unmatched_earned
    assert store.drift(result.show_id) is None
    assert status(store, "LL-0001") == "sold"
    assert status(store, "LL-0005") == "in stock"  # refunded


def test_second_import_of_the_same_file_adds_nothing(store):
    add_cards(store)
    add_report(store)
    again = add_report(store)
    assert (again.show_id, again.added, again.duplicates) == (None, 0, 7)
    assert len(store.shows()) == 1


def test_review_assign_and_undo(store):
    add_cards(store)
    show = add_report(store).show_id
    sale = next(s for s in store.sales(show) if s.method == "review")
    card = next(c for c in store.cards() if c.item_id == "LL-0002")
    assert card.id in [c.id for c, _ in store.candidates(sale)]
    store.assign(sale.id, card.id)
    assert status(store, "LL-0002") == "sold"
    assert store.report(show).unmatched == 0

    other = next(s for s in store.sales(show) if s.method == "exact")
    with pytest.raises(ValueError, match="Not enough"):
        store.assign(other.id, card.id)
    with pytest.raises(ValueError, match="has sales"):
        store.delete_card(card.id)

    store.delete_show(show)
    assert {c.status for c in store.cards()} == {"in stock"}
    assert store.sales() == []


def test_refund_in_a_later_report_follows_its_sale(store):
    add_cards(store, b"id,name,cost\nX-1,Card,4\n")
    first = add_report(store, b"order id,type,title,price,fees\n5,sale,Card X-1,10,1\n").show_id
    assert store.report(first).profit == D(5)
    add_report(store, b"order id,type,title,price,fees\n5,refund,Card X-1,10,1\n")
    assert status(store, "X-1") == "in stock"
    assert store.report(first).profit == D(0)
    assert [show.id for show in store.shows()] == [first]


def test_partial_refund_keeps_the_card_sold(store):
    add_cards(store, b"id,name,cost\nX-1,Card,4\n")
    show = add_report(store, b"order id,type,title,price,fees\n5,sale,Card X-1,10,1\n5,refund,Card X-1,2,0\n").show_id
    assert status(store, "X-1") == "sold"
    assert store.report(show).profit == D(3)


def test_missing_fees_are_estimated_and_never_count_as_drift(store):
    show = add_report(store, b"title,price\nCard,100\n").show_id
    sale = store.sales(show)[0]
    # (6.67 + 103.50 * 2.42% + 0.25) + 21% VAT
    assert (sale.fee, sale.fee_estimated) == (D("11.40"), True)
    assert store.drift(show) is None


def test_real_fee_that_differs_triggers_drift(store):
    show = add_report(store, b"title,price,buyer paid,fees\nCard,100,103.50,8.17\n").show_id
    assert store.drift(show).observed_commission_pct == D("4.00")


def test_inventory_import_reports_duplicates_per_row(store):
    added, errors = add_cards(store, b"id,name,cost\nX-1,One,1\nx-1,Two,2\n,Three,3\n")
    assert added == 2
    assert [(e.row, "already exists" in e.message) for e in errors] == [(3, True)]
    assert store.cards()[1].item_id == "LL-0002"


def test_inventory_export_can_be_imported_again(store, tmp_path):
    add_cards(store)
    other = Store(tmp_path / "other")
    assert add_cards(other, store.export_cards()) == (7, [])
    assert [c.model_dump() for c in other.cards()] == [c.model_dump() for c in store.cards()]
    other.close()


def test_floor_uses_the_shipping_of_the_card(store):
    default = store.save_card(Card(name="A", cost=D(10)))
    free = store.save_card(Card(name="B", cost=D(10), shipping=D(0)))
    assert store.floor(default) > store.floor(free) > D(10)


def test_delete_buyer_data(store):
    show = add_report(store).show_id
    store.delete_buyers(show)
    assert {sale.buyer for sale in store.sales(show)} == {""}


def test_retention_removes_old_buyer_names_at_startup(store, tmp_path):
    add_report(store, day=date(2026, 2, 1))
    store.put("retention_days", "30")
    store.close()
    again = Store(tmp_path)
    assert {sale.buyer for sale in again.sales()} == {""}
    again.close()


def test_old_database_is_upgraded_without_losing_rows(tmp_path):
    path = tmp_path / "liveledger.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(f"""
            CREATE TABLE schema_version (version INTEGER NOT NULL); INSERT INTO schema_version VALUES (1);
            {migrations.MIGRATIONS[0]}
            INSERT INTO card VALUES (1, 'X-1', 'Old card', '', '', '', '', '12.30', 'Box', 'in stock');
        """)
    store = Store(tmp_path)
    card = store.cards()[0]
    assert (card.name, card.cost, card.shipping) == ("Old card", D("12.30"), None)
    assert (card.quantity, card.left) == (1, 1)
    store.close()
    assert (tmp_path / "liveledger.db.bak-v1").exists()


def test_failed_migration_changes_nothing(tmp_path, monkeypatch):
    path = tmp_path / "x.db"
    migrations.migrate(path)
    version = len(migrations.MIGRATIONS)
    monkeypatch.setattr(migrations, "MIGRATIONS", [*migrations.MIGRATIONS, "CREATE TABLE extra (id INTEGER); BROKEN;"])
    with pytest.raises(sqlite3.Error):
        migrations.migrate(path)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT version FROM schema_version").fetchone() == (version,)
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'extra'").fetchone()


def test_newer_database_is_refused(tmp_path):
    path = tmp_path / "x.db"
    migrations.migrate(path)
    with closing(sqlite3.connect(path)) as db:
        db.execute("UPDATE schema_version SET version = 999")
        db.commit()
    with pytest.raises(RuntimeError, match="newer"):
        migrations.migrate(path)


def test_models_and_migrations_have_the_same_columns(store, tmp_path):
    with closing(sqlite3.connect(tmp_path / "liveledger.db")) as db:
        for table in SQLModel.metadata.sorted_tables:
            columns = {row[1] for row in db.execute(f"PRAGMA table_info({table.name})")}
            assert columns == {column.name for column in table.columns}
