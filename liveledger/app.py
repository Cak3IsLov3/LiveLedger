"""Start the app. --self-test runs the demo data through the whole app in a temporary folder."""

import argparse
import json
import logging
import os
import sys
import tempfile
import urllib.request
from datetime import date
from decimal import Decimal
from logging.handlers import RotatingFileHandler
from pathlib import Path

from platformdirs import user_data_path
from PySide6.QtCore import QLockFile
from PySide6.QtWidgets import QApplication, QMessageBox

from .core.importer import CARD_FIELDS, LEDGER_FIELDS, REPORT_FIELDS, guess_mapping, read_csv
from .core.reconcile import TO_CHECK
from .data.ledger import Ledger
from .data.lineups import Lineups
from .data.store import Store
from .demo_data import load_demo
from .ui.main_window import MainWindow

DEMO = Path(__file__).parent / "demo"


def set_up_logging(folder: Path) -> None:
    handler = RotatingFileHandler(folder / "liveledger.log", maxBytes=500_000, backupCount=3, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler], format="%(asctime)s %(levelname)s %(message)s")


def report_crash(kind, error, trace) -> None:
    logging.error("Unexpected error", exc_info=(kind, error, trace))
    QMessageBox.critical(None, "LiveLedger", f"Something went wrong: {error}\n\nDetails are in liveledger.log.")


def self_test(folder: Path) -> None:
    store = Store(folder)
    try:
        headers, rows = read_csv((DEMO / "inventory.csv").read_bytes())
        added, errors = store.import_cards(rows, guess_mapping(headers, CARD_FIELDS))
        assert (added, errors) == (7, []), errors
        lineups = Lineups(store)
        lineup = lineups.create("Self-test")
        lineups.add(lineup, [card.id for card in store.cards()])
        lineups.start(lineup)
        lineups.sell(lineup, 1, Decimal(80))
        lineups.end(lineup)
        headers, rows = read_csv((DEMO / "livestream_report.csv").read_bytes())
        result = store.import_report(rows, guess_mapping(headers, REPORT_FIELDS), "Self-test", date(2026, 11, 14),
                                     lineup_id=lineup)
        assert (result.matched, result.review) == (4, 1), result
        headers, rows = read_csv((DEMO / "ledger.csv").read_bytes())
        ledger = Ledger(store)
        assert ledger.import_lines(rows, guess_mapping(headers, LEDGER_FIELDS)).added == 8
        assert len([o for o in ledger.check().orders if o.result in TO_CHECK]) == 3
        from websockets.sync.client import connect

        from .overlay.remote import Remote
        from .overlay.server import Overlay

        overlay = Overlay(store.overlay_css)
        overlay.start(0)
        address = f"127.0.0.1:{overlay.port}"
        with connect(f"ws://{address}/ws", origin=f"http://{address}", proxy=None) as client:
            assert json.loads(client.recv(timeout=5))["live"] is False
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://{address}/", timeout=5) as page:
            assert b"LiveLedger overlay" in page.read()
        overlay.stop()
        remote = Remote("code", lambda message, reply: reply({"done": True}))
        remote.start(0)
        address = f"127.0.0.1:{remote.port}"
        with connect(f"ws://{address}/ws", origin=f"http://{address}", proxy=None) as client:
            client.send(json.dumps({"token": "code"}))
            assert json.loads(client.recv(timeout=5)) == {"state": {"live": False}}
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://{address}/", timeout=5) as page:
            assert b"LiveLedger remote" in page.read()
        remote.stop()
        window = MainWindow(store)
        window.show()
        QApplication.processEvents()
        assert window.report.totals["Profit"].text() == "€59.71", window.report.totals["Profit"].text()
        assert window.report.totals["Sold from lineup"].text() == "3 of 16 items"
        assert lineups.state(lineup).revenue == 80
        window.close()
        demo = Store(folder / "demo")
        load_demo(demo)
        assert len(demo.shows()) == 3
        demo.close()
    finally:
        store.close()


def main() -> int:
    parser = argparse.ArgumentParser(prog="LiveLedger")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--demo", action="store_true", help="try the app with made-up data; nothing is kept")
    parser.add_argument("--data-dir", type=Path, default=None)
    args = parser.parse_args()

    if args.self_test:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication(sys.argv[:1])
        with tempfile.TemporaryDirectory() as folder:
            self_test(Path(folder))
        return 0

    if args.demo:
        app = QApplication(sys.argv[:1])
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder))
            load_demo(store)
            window = MainWindow(store)
            window.setWindowTitle("LiveLedger - demo, nothing is kept")
            window.show()
            code = app.exec()
            store.close()
        return code

    app = QApplication(sys.argv[:1])
    folder = args.data_dir or user_data_path("LiveLedger", appauthor=False)
    folder.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(folder / "liveledger.lock"))
    lock.setStaleLockTime(0)  # a lock is stale only when its process is gone, however long it runs
    if not lock.tryLock(100):
        QMessageBox.information(None, "LiveLedger", "LiveLedger is already open.")
        return 0
    set_up_logging(folder)
    sys.excepthook = report_crash
    try:
        store = Store(folder)
        window = MainWindow(store)
    except Exception as error:
        logging.exception("Could not start")
        QMessageBox.critical(None, "LiveLedger", f"LiveLedger could not start: {error}\n\nYour data is in {folder}")
        return 1
    window.show()
    code = app.exec()
    store.close()
    return code
