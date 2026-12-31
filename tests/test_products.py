"""Items you have several of: sealed products and supplies."""

import sqlite3
from contextlib import closing
from datetime import date
from decimal import Decimal as D

import pytest

from liveledger.core.importer import CARD_FIELDS, REPORT_FIELDS, guess_mapping, parse_cards, read_csv
from liveledger.core.matching import CardRef, SaleRef, match_sales
from liveledger.data import migrations
from liveledger.data.lineups import Lineups
from liveledger.data.models import Card
from liveledger.data.store import Store
from liveledger.ui.main_window import MainWindow

BOX = CardRef(1, "BX-1", "Skyforge Base Booster Box", left=3)


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path)
    store.save_card(Card(name="Booster Box", item_id="BX-1", cost=D(50), quantity=5))
    yield store
    store.close()


def box(store):
    return store.cards()[0]


def report(store, text, lineup=None):
    headers, rows = read_csv(text.encode())
    return store.import_report(rows, guess_mapping(headers, REPORT_FIELDS), "Show", date(2026, 11, 14), None, lineup)


def test_quantity_column():
    headers, rows = read_csv(b"product name,cost,qty\nBox,50,12\nSleeves,2,\nHalf,2,1.5\nNone,2,0\n")
    cards, errors = parse_cards(rows, guess_mapping(headers, CARD_FIELDS))
    assert [(c.name, c.quantity) for c in cards] == [("Box", 12), ("Sleeves", 1)]
    assert [e.row for e in errors] == [4, 5]


def test_matching_stops_at_the_stock():
    def matched(*quantities, title="Box BX-1"):
        return [m.card_id for m in match_sales([SaleRef(title, "", q) for q in quantities], [BOX])]

    assert matched(1, 1, 1) == matched(1, 2)[:1] * 3 == [1, 1, 1]
    assert matched(1, 1, 1, 1) == [None] * 4
    assert matched(2, 2) == [None] * 2
    assert matched(1, 2, title="Skyforge Base Booster Box") == [1, 1]
    assert matched(2, 2, title="Skyforge Base Booster Box") == [None] * 2
    # One by ID leaves two, so three by title are too many.
    sales = [SaleRef("BX-1")] + [SaleRef("Skyforge Base Booster Box")] * 3
    assert [m.card_id for m in match_sales(sales, [BOX])] == [1, None, None, None]


@pytest.mark.parametrize("title", ["Skyforge Base Booster Pack", "Skyforge Base Booster Box Case", "Lot Skyforge Base Booster Box"])
def test_another_size_is_never_matched_by_title(title):
    assert match_sales([SaleRef(title)], [BOX])[0].card_id is None


def test_cost_counts_for_every_piece(store):
    show = report(store, "order id,title,price,fees,quantity\n1,BX-1,80,8,1\n2,BX-1,150,15,2\n").show_id
    result = store.report(show)
    assert (result.items[0].quantity, result.cost, result.profit) == (3, D(150), D(57))
    assert (box(store).left, box(store).status) == (2, "in stock")
    report(store, "order id,title,price,fees,quantity\n3,BX-1,150,15,2\n")
    assert (box(store).left, box(store).status) == (0, "sold")
    assert report(store, "order id,title,price,fees\n4,BX-1,80,8\n").review == 1


def test_refunds_return_the_right_number_of_pieces(store):
    sales = "order id,type,title,price,fees\n1,sale,BX-1,80,8\n2,sale,BX-1,80,8\n2,sale,BX-1,80,8\n"
    show = report(store, sales).show_id
    report(store, "order id,type,title,price,fees\n1,refund,BX-1,80,8\n")
    assert box(store).left == 3
    report(store, "order id,type,title,price,fees\n2,refund,BX-1,80,8\n")  # one of two in the same order
    assert box(store).left == 4
    report(store, "order id,type,title,price,fees\n2,refund,BX-1,10,0\n")  # a discount returns nothing
    assert box(store).left == 4
    assert store.report(show).cost == D(50)


def test_a_lot_can_be_set_by_hand_but_not_above_the_stock(store):
    show = report(store, "order id,title,price,fees\n1,Three of them,200,20\n").show_id
    sale = store.sales(show)[0]
    store.assign(sale.id, box(store).id, quantity=3)
    assert (box(store).left, store.report(show).cost) == (2, D(150))
    with pytest.raises(ValueError, match="Not enough"):
        store.assign(sale.id, box(store).id, quantity=6)
    assert (box(store).left, store.sales(show)[0].quantity) == (2, 3)
    store.delete_show(show)
    assert box(store).left == 5


def test_editing_the_quantity(store):
    report(store, "order id,title,price,fees,quantity\n1,BX-1,150,15,2\n")
    card = box(store)
    card.quantity = 1
    with pytest.raises(ValueError, match="already sold"):
        store.save_card(card)
    card.quantity = 2
    assert store.save_card(card).status == "sold"
    card.quantity = 6
    card = store.save_card(card)
    assert (card.status, card.left) == ("in stock", 4)


def test_lineup_sells_piece_by_piece(store):
    lineups = Lineups(store)
    lineup = lineups.create("Friday")
    lineups.add(lineup, [1])
    assert lineups.planned(lineup)[0].quantity == 5
    with pytest.raises(ValueError, match="from 1 to 5"):
        lineups.set_quantity(lineup, 1, 6)
    lineups.set_quantity(lineup, 1, 2)
    lineups.start(lineup)
    lineups.sell(lineup, 1, D(80))
    state = lineups.state(lineup)
    assert (state.current.card_id, state.sold, state.planned) == (1, 1, 2)
    lineups.sell(lineup, 1, D(90))
    state = lineups.state(lineup)
    assert (state.current, state.sold, state.revenue) == (None, 2, D(170))
    assert state.profit == D(170) - state.fees - D(100)
    lineups.undo(lineup)
    assert (lineups.state(lineup).current.sold, lineups.state(lineup).revenue) == (1, D(80))
    lineups.redo(lineup)
    lineups.end(lineup)
    assert box(store).status == "in stock"  # three are left for the next show
    lineups.undo(lineup)
    assert box(store).status == "in lineup"
    lineups.redo(lineup)
    show = report(store, "order id,title,price,fees\n1,BX-1,80,8\n2,BX-1,90,9\n", lineup).show_id
    assert store.sell_through(show) == (2, 2)


def test_a_sold_out_product_waits_for_the_report(store):
    lineups = Lineups(store)
    lineup = lineups.create("Friday")
    lineups.add(lineup, [1])
    lineups.start(lineup)
    for _ in range(5):
        lineups.sell(lineup, 1, D(80))
    lineups.end(lineup)
    assert box(store).status == "in lineup"
    lineups.delete(lineup)
    assert box(store).status == "in stock"


def test_a_lineup_with_too_many_cannot_start(store):
    lineups = Lineups(store)
    lineup = lineups.create("Friday")
    lineups.add(lineup, [1])
    report(store, "order id,title,price,fees\n1,BX-1,80,8\n")
    with pytest.raises(ValueError, match="4 left"):
        lineups.start(lineup)


def test_database_of_the_last_release(tmp_path):
    path = tmp_path / "liveledger.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("CREATE TABLE schema_version (version INTEGER NOT NULL); INSERT INTO schema_version VALUES (4);"
                         + "".join(migrations.MIGRATIONS[:4]) + """
            INSERT INTO card VALUES (1, 'X-1', 'Sold', '', '', '', '', '4', '', 'sold', NULL);
            INSERT INTO card VALUES (2, 'X-2', 'Live', '', '', '', '', '5', '', 'in lineup', NULL);
            INSERT INTO lineup VALUES (1, 'Friday', '0');
            INSERT INTO lineup_item VALUES (1, 1, 2, 1, '9');
            INSERT INTO live_event VALUES (1, 1, 'start', '2026-11-14T19:00:00+00:00', '{"goal": "0", "currency": "EUR",
                "items": [{"card_id": 2, "title": "Live", "cost": "5", "start_price": "9", "floor": null}]}');
            INSERT INTO live_event VALUES (2, 1, 'sold', '2026-11-14T19:05:00+00:00', '{"card_id": 2, "price": "20", "fee": "2"}');
        """)
    store = Store(tmp_path)
    assert [(card.left, card.status) for card in store.cards()] == [(0, "sold"), (1, "in lineup")]
    lineups = Lineups(store)
    assert (lineups.state(1).sold, lineups.state(1).profit) == (1, D(13))
    lineups.end(1)
    assert store.cards()[1].status == "in lineup"
    store.close()


def test_pieces_in_the_review_screen(store, qtbot):
    report(store, "order id,title,price,fees\n1,All of them,400,40\n")
    window = MainWindow(store)
    qtbot.addWidget(window)
    sales = window.sales
    sales.table.selectRow(0)
    sales.quantity.setValue(5)
    sales.actions[0].click()
    assert (box(store).left, sales.table.item(0, 2).text()) == (0, "5")
    # The item is sold out now, but the number can still be corrected.
    sales.table.selectRow(0)
    assert (sales.card_box.currentData(), sales.quantity.value()) == (1, 5)
    sales.quantity.setValue(4)
    sales.actions[0].click()
    assert box(store).left == 1
