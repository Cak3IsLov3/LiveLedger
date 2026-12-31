from decimal import Decimal as D

import pytest

from liveledger.data.ledger import Ledger
from liveledger.data.lineups import Lineups
from liveledger.data.store import Store
from liveledger.demo_data import load_demo
from liveledger.ui.main_window import MainWindow


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path)
    load_demo(store)
    yield store
    store.close()


def test_demo_has_something_on_every_screen(store):
    assert [show.name for show in store.shows()] == ["Friday night", "Sunday cards", "Halloween show"]
    assert [store.sell_through(show.id) for show in store.shows()] == [None, (4, 4), (4, 5)]
    assert all(store.drift(show.id) is None for show in store.shows())
    assert Lineups(store).running() is not None
    assert Ledger(store).lines()


def test_shows_together_equal_the_single_shows(store):
    reports = [report for _, report in store.show_reports()]
    together = store.report()
    assert sum(r.profit for r in reports) == together.profit
    assert sum(r.revenue for r in reports) == together.revenue
    assert sum(r.unmatched for r in reports) == together.unmatched == 1


def test_compare_shows_screen(store, qtbot):
    window = MainWindow(store)
    qtbot.addWidget(window)
    tab = window.report
    assert tab.shows.isHidden()
    tab.show_box.setCurrentIndex(tab.show_box.findText("All shows"))
    assert not tab.shows.isHidden()
    assert [tab.shows.item(row, 0).text() for row in range(3)] == ["Friday night", "Sunday cards", "Halloween show"]
    assert tab.shows.item(2, 6).text() == "4 of 5"
    average = store.report().profit / 3
    assert tab.totals["Average profit per show"].text() == f"€{average.quantize(D('0.01'))}"
    assert "Small sample" in tab.notes.text()


def test_no_shows_yet(tmp_path, qtbot):
    empty = Store(tmp_path / "empty")
    window = MainWindow(empty)
    qtbot.addWidget(window)
    assert window.report.totals["Average profit per show"].text() == "-"
    empty.close()
