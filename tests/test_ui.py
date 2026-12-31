import json
import socket
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal as D

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
from websockets.sync.client import connect

from liveledger.app import DEMO, self_test
from liveledger.core.importer import CARD_FIELDS, REPORT_FIELDS, guess_mapping, read_csv
from liveledger.data.store import Store
from liveledger.ui.lineup import PickCardsDialog
from liveledger.ui.common import MappingDialog
from liveledger.ui.inventory import CardDialog
from liveledger.ui.main_window import MainWindow
from liveledger.ui.sales import ReportDialog
from liveledger.ui.settings import FeeDialog


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    for box in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, box, lambda *args: messages.append(args[2]))
    messages = []
    store = Store(tmp_path)
    headers, rows = read_csv((DEMO / "inventory.csv").read_bytes())
    store.import_cards(rows, guess_mapping(headers, CARD_FIELDS))
    window = MainWindow(store)
    window.messages, window.store = messages, store
    qtbot.addWidget(window)
    yield window
    store.close()


def import_demo(window, monkeypatch, path=DEMO / "livestream_report.csv"):
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(path), ""))
    monkeypatch.setattr(ReportDialog, "exec", lambda self: self.day.setDate(date(2026, 11, 14)) or True)
    window.sales.import_report()


def test_self_test(qapp, tmp_path):
    self_test(tmp_path)


def test_import_review_and_report(window, monkeypatch):
    import_demo(window, monkeypatch)
    assert "Sales matched: 4. Need review: 1." in window.messages[-1]
    sales = window.sales
    sales.only_review.setChecked(True)
    assert sales.table.rowCount() == 1
    sales.table.selectRow(0)
    assert sales.card_box.currentText().startswith("LL-0002")
    sales.actions[0].click()
    assert sales.table.rowCount() == 0
    assert window.report.totals["Profit"].text() == "€69.91"  # 59.71 + 35.20 - 25.00
    assert not window.report.notes.isVisibleTo(window.report)


def test_drift_warning_is_shown(window, monkeypatch, tmp_path):
    path = tmp_path / "cheap.csv"
    path.write_text("title,price,buyer paid,fees\nCard,100,103.50,8.17\n")
    import_demo(window, monkeypatch, path)
    assert "about 4.00%" in window.report.notes.text()


def test_add_card_and_refuse_bad_input(window):
    dialog = CardDialog(window, window.store)
    dialog.inputs["name"].setText("New card")
    dialog.cost.setText("abc")
    dialog.accept()
    assert "Cost" in window.messages[-1] and dialog.result() == 0
    dialog.cost.setText("1.234,50")
    dialog.accept()
    assert dialog.result() == 1
    assert window.store.cards()[-1].cost == D("1234.50")


def test_editing_keeps_the_status(window, monkeypatch):
    import_demo(window, monkeypatch)
    card = window.store.cards()[0]
    dialog = CardDialog(window, window.store, card)
    dialog.inputs["location"].setText("Shelf")
    dialog.accept()
    after = window.store.cards()[0]
    assert (after.location, after.status, after.item_id) == ("Shelf", "sold", "LL-0001")


def test_search_hides_other_cards(window):
    table = window.inventory.table
    window.inventory.search.setText("psa 9")
    assert [table.item(r, 0).text() for r in range(table.rowCount()) if not table.isRowHidden(r)] == ["LL-0001"]


def test_settings_change_the_floor_price(window):
    before = window.store.floor(window.store.cards()[0])
    window.settings.inputs["margin_pct"].setText("30")
    window.settings.save()
    assert window.store.floor(window.store.cards()[0]) > before


def test_broken_fee_file_keeps_the_old_rates(window):
    window.store.fee_file.write_text("- name: x")
    window.settings.reload_fees()
    assert "not valid" in window.messages[-1]
    assert len(window.store.profiles) == 3


def test_edit_fees(window, monkeypatch):
    store, before = window.store, window.store.fee_file.read_text(encoding="utf-8")
    old = store.profile()

    def edit(**texts):
        def fill(self):
            for key, text in texts.items():
                {**self.rates, "name": self.name, "cap": self.cap}[key].setText(text)
            self.accept()
            return self.result()
        monkeypatch.setattr(FeeDialog, "exec", fill)
        window.settings.edit_fees()

    edit(commission_pct="5,5", cap="")
    assert (store.profile().commission_pct, store.profile().commission_cap) == (D("5.5"), None)
    assert "Commission 5.5%" in window.settings.rates.text()
    assert store.profile(old.valid_from) == old  # shows from before keep their rates
    assert store.fee_file.read_text(encoding="utf-8").startswith(before.rstrip())
    edit(commission_pct="6")  # a correction on the same day
    assert store.profile().commission_pct == 6
    edit(name="Vintage: été", commission_pct="4")
    assert (store.profile_name, store.profile().commission_pct) == ("Vintage: été", 4)
    saved = store.fee_file.read_bytes()
    for wrong in ({"commission_pct": "100"}, {"processing_pct": "abc"}, {"vat_pct": "-1"}, {"name": " "}):
        count = len(window.messages)
        edit(**wrong)
        assert len(window.messages) == count + 1 and store.fee_file.read_bytes() == saved
    store.reload_fees()
    assert store.profile().commission_pct == 4


def test_new_fee_profile_must_be_valid_today(window):
    future = replace(window.store.profile(), name="Later", valid_from=date.today() + timedelta(days=1))
    with pytest.raises(ValueError, match="Later"):
        window.store.save_fees(future)
    assert "Later" not in window.store.fee_file.read_text(encoding="utf-8")


def test_from_lineup_to_live_show_and_report(window, monkeypatch, qtbot):
    answers = []
    monkeypatch.setattr(QMessageBox, "question", lambda *args: answers.pop(0))
    monkeypatch.setattr(QInputDialog, "getText", lambda *args: ("Friday", True))
    monkeypatch.setattr(PickCardsDialog, "exec", lambda self: self.table.selectAll() or True)
    window.show()
    lineup, live = window.lineup, window.live
    window.tabs.setCurrentWidget(lineup)
    lineup.create()
    lineup.add()
    assert "Pieces to sell: 16. Start price under the floor: 0." in lineup.status.text()
    lineup.table.selectRow(1)
    lineup.price.setText("1")
    lineup.price_button.click()
    assert lineup.table.item(1, 6).text() == "under floor"
    lineup.goal.setText("100")
    lineup.goal.editingFinished.emit()
    lineup.start()
    assert window.tabs.currentWidget() is live
    assert not lineup.start_button.isEnabled()

    live.price.setText("80")
    qtbot.keyClick(live.price, Qt.Key.Key_Return)
    assert live.totals["Revenue"].text() == "€80.00"
    assert live.goal.format().endswith("(28%)")

    live.price.setText("5")
    answers.append(QMessageBox.StandardButton.No)
    live.sell()  # under the floor and not confirmed
    assert live.totals["Sold"].text() == "1 of 16"
    answers.append(QMessageBox.StandardButton.Yes)
    live.sell()
    assert live.totals["Sold"].text() == "2 of 16"

    live.undo_button.click()
    assert live.totals["Sold"].text() == "1 of 16"
    live.redo_button.click()
    assert live.totals["Sold"].text() == "2 of 16"
    live.no_sale_button.click()
    live.table.selectRow(2)
    live.jump()
    assert live.title.text().startswith("Tidewhale")

    again = MainWindow(window.store)  # as after a crash
    qtbot.addWidget(again)
    assert again.tabs.currentWidget() is again.live
    assert again.live.title.text() == live.title.text()

    answers.append(QMessageBox.StandardButton.Yes)
    live.end()
    assert live.title.text() == "Show ended"
    assert not live.price.isEnabled()
    monkeypatch.setattr(ReportDialog, "exec", lambda self: self.lineup.setCurrentIndex(1) or True)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(DEMO / "livestream_report.csv"), ""))
    window.sales.import_report()
    assert window.report.totals["Sold from lineup"].text() == "3 of 16 items"


def test_payouts_tab(window, monkeypatch):
    import_demo(window, monkeypatch)
    tab = window.payouts
    assert "No ledger yet" in tab.status.text()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(DEMO / "ledger.csv"), ""))
    monkeypatch.setattr(MappingDialog, "exec", lambda self: True)
    tab.import_ledger()
    assert "Lines added: 8" in window.messages[-1]
    assert "Orders to check: 3 of 5." in tab.status.text()
    tab.only_check.setChecked(True)
    assert tab.orders.rowCount() == 3
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    tab.delete()
    assert "No ledger yet" in tab.status.text()


def test_overlay_follows_the_settings_and_the_show(window):
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    settings = window.settings
    settings.overlay.setChecked(True)
    settings.inputs["overlay_port"].setText("80")
    settings.save()
    assert "1024" in window.messages[-1] and window._overlay is None
    settings.inputs["overlay_port"].setText(str(port))
    settings.save()
    assert window._overlay.running and f":{port}/" in settings.overlay_help.text()

    lineups = window._lineups
    lineups.create("Friday")
    lineups.add(1, [1, 2])
    lineups.start(1)
    window.refresh()
    origin = f"http://127.0.0.1:{port}"
    with connect(f"ws://127.0.0.1:{port}/ws", origin=origin, proxy=None) as client:
        assert json.loads(client.recv(timeout=5))["current"].endswith("PSA 9")
        window.live.no_sale()
        assert json.loads(client.recv(timeout=5))["current"].endswith("PSA 8")

    settings.overlay.setChecked(False)
    settings.save()
    assert window._overlay is None


def test_taken_overlay_port_gives_a_message(window):
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        window.settings.overlay.setChecked(True)
        window.settings.inputs["overlay_port"].setText(str(taken.getsockname()[1]))
        window.settings.save()
    assert any("another port" in str(message) for message in window.messages)
    assert window._overlay is None
