from datetime import date
from decimal import Decimal as D

import pytest

from liveledger.app import DEMO
from liveledger.core.importer import LEDGER_FIELDS, REPORT_FIELDS, guess_mapping, parse_ledger, read_csv
from liveledger.core.reconcile import Booking, Earning, reconcile
from liveledger.data.ledger import Ledger
from liveledger.data.store import Store


def sale(amount, order="1", show=1):
    return Earning(show, order, "Card", D(amount))


def booked(amount, order="1", kind="sale", completed=True):
    return Booking(kind, order, "message", D(amount), completed)


def results(earnings, ledger):
    return {c.order_id: c.result for c in reconcile(earnings, ledger, D("0.05"))}


@pytest.mark.parametrize("ledger, result", [
    ([booked("8.61")], "ok"),
    ([booked("8.56")], "ok"),  # inside the tolerance
    ([booked("8.55")], "different amount"),
    ([booked("8.61", completed=False)], "processing"),
    ([booked("8.61"), booked("-1", kind="adjustment")], "different amount"),
    ([], "no ledger for this show"),
])
def test_one_order(ledger, result):
    assert results([sale("8.61")], ledger) == {"1": result}


def test_missing_only_when_the_show_is_in_the_ledger():
    earnings = [sale(5, "1"), sale(6, "2"), sale(7, "3", show=2)]
    assert results(earnings, [booked(5, "1")]) == {"1": "ok", "2": "not in ledger", "3": "no ledger for this show"}


def test_refund_in_both_files_is_flagged_and_adds_up():
    check = reconcile([sale(8), sale(-8)], [booked(8), booked(-8, kind="refund")], D("0.05"))[0]
    assert (check.result, check.difference, check.note) == ("refund or adjustment", 0, "has refund")


def test_refund_only_in_the_ledger_is_a_difference():
    check = reconcile([sale(8)], [booked(8), booked(-8, kind="refund")], D("0.05"))[0]
    assert (check.result, check.difference) == ("different amount", -8)


def test_ledger_order_that_no_report_has_and_payouts_are_no_order():
    assert results([], [booked(5, "9"), booked(5, "8", kind="payout")]) == {"9": "not in your reports"}


def ledger_rows(text: str):
    headers, rows = read_csv(text.encode())
    return parse_ledger(rows, guess_mapping(headers, LEDGER_FIELDS))


HEAD = "Created Date,Amount,Listing ID,Order ID,Message,Status,Transaction Type,Completed Date\n"


def test_ledger_formats():
    rows, errors = ledger_rows(
        HEAD + '"Jan 1, 2027, 8:15:00 PM","($3.50) ",-,-,Payout,COMPLETED,PAYOUT,x\n'
        'x,$2.00,-,—,Tip from ann,Processing,TIP,\n'
        'x,-1,-,5,Refund for order,COMPLETED,ADJUSTMENT,x\nx,1,-,5,Promo,COMPLETED,AD_CREDIT,x\n'
    )
    assert not errors
    assert [(r.kind, r.amount, r.order_id, r.completed) for r in rows] == [
        ("payout", D("-3.50"), "", True), ("tip", D(2), "", False), ("refund", D(-1), "5", True), ("other", D(1), "5", True),
    ]
    assert rows[1].message == ""  # may name the buyer


def test_row_that_split_wrongly_is_an_error():
    rows, errors = ledger_rows(HEAD + "x,1,-,5,a title, with a comma,COMPLETED,SALES,x\n")
    assert rows == []
    assert "more cells" in errors[0].message


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path)
    yield store
    store.close()


def load_ledger(store, data=None):
    headers, rows = read_csv(data or (DEMO / "ledger.csv").read_bytes())
    return Ledger(store).import_lines(rows, guess_mapping(headers, LEDGER_FIELDS))


def test_demo_ledger_against_the_demo_report(store):
    headers, rows = read_csv((DEMO / "livestream_report.csv").read_bytes())
    show = store.import_report(rows, guess_mapping(headers, REPORT_FIELDS), "Demo", date(2026, 11, 14)).show_id
    assert load_ledger(store).errors == []
    check = Ledger(store).check(show)
    assert {o.order_id[-1]: o.result for o in check.orders} == {
        "1": "ok", "2": "processing", "3": "not in ledger", "4": "different amount", "5": "refund or adjustment",
    }
    assert next(o for o in check.orders if o.order_id.endswith("4")).difference == D("-1.25")
    everything = Ledger(store).check()
    assert everything.paid_out == D("107.74")
    assert [line.kind for line in everything.without_order] == ["tip"]


def test_overlapping_ledgers_update_instead_of_double(store):
    load_ledger(store)
    text = (DEMO / "ledger.csv").read_text(encoding="utf-8").replace("PROCESSING", "COMPLETED")
    again = load_ledger(store, text.encode())
    assert (again.added, again.updated) == (0, 1)
    assert all(line.completed for line in Ledger(store).lines())
    assert load_ledger(store).updated == 0  # an older file does not turn it back
    assert all(line.completed for line in Ledger(store).lines())


def test_sales_without_order_id_are_counted(store):
    headers, rows = read_csv(b"title,price,fees\nCard,10,1\n")
    store.import_report(rows, guess_mapping(headers, REPORT_FIELDS), "x", date(2026, 11, 14))
    assert Ledger(store).check().unchecked == 1
