import json

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLabel, QMessageBox, QVBoxLayout, QWidget

from ..core.importer import LEDGER_FIELDS, LEDGER_REQUIRED
from ..core.reconcile import NO_LEDGER, TO_CHECK
from ..data.ledger import Ledger
from ..data.store import Store
from .common import MappingDialog, Table, button, choose_csv, confirm, errors_text, show_money


class PayoutsTab(QWidget):
    changed = Signal()

    def __init__(self, store: Store, ledger: Ledger):
        super().__init__()
        self._store, self._ledger = store, ledger
        self.show_box = QComboBox()
        self.show_box.setAccessibleName("Show")
        self.show_box.currentIndexChanged.connect(self._fill)
        self.only_check = QCheckBox("Only orders to check")
        self.only_check.toggled.connect(self._fill)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.orders = Table(["Title", "Order", "Expected", "Booked", "Difference", "Result", "Note"], "Orders")
        self.others_label = QLabel("Ledger lines without an order")
        self.others = Table(["Message", "Date", "Type", "Amount"], "Ledger lines without an order")
        top = QHBoxLayout()
        top.addWidget(button("Import ledger", self.import_ledger))
        top.addWidget(self.show_box, 1)
        top.addWidget(self.only_check)
        top.addWidget(button("Delete ledger data", self.delete))
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.status)
        layout.addWidget(self.orders, 3)
        layout.addWidget(self.others_label)
        layout.addWidget(self.others, 1)

    def refresh(self) -> None:
        current = self.show_box.currentData()
        self.show_box.blockSignals(True)
        self.show_box.clear()
        self.show_box.addItem("All shows", None)
        for show in self._store.shows():
            self.show_box.addItem(f"{show.day}  {show.name}", show.id)
        self.show_box.setCurrentIndex(max(0, self.show_box.findData(current)) if current is not None else 0)
        self.show_box.blockSignals(False)
        self._fill()

    def _fill(self) -> None:
        check = self._ledger.check(self.show_box.currentData())
        currency = self._store.profile().currency

        def money(amount):
            return "" if amount is None else (show_money(amount, currency), amount)

        rows = [o for o in check.orders if o.result in TO_CHECK or not self.only_check.isChecked()]
        self.orders.fill([
            (None, [o.title, o.order_id, money(o.expected), money(o.recorded), money(o.difference), o.result, o.note])
            for o in rows
        ])
        self.others.fill([
            (None, [line.message, line.created, line.kind, money(line.amount)]) for line in check.without_order
        ])
        for widget in (self.others, self.others_label):
            widget.setVisible(bool(check.without_order))

        if not self._ledger.lines():
            self.status.setText("No ledger yet. In Whatnot's Seller Hub, open Ledger, choose the dates and export. "
                                "Then import the file here.")
            return
        both = [o for o in check.orders if o.difference is not None]
        parts = [
            f"Orders to check: {sum(o.result in TO_CHECK for o in check.orders)} of {len(check.orders)}.",
            f"In both files: expected {show_money(sum(o.expected for o in both), currency)}, "
            f"booked {show_money(sum(o.recorded for o in both), currency)}.",
            f"Paid out in all imported ledgers: {show_money(check.paid_out, currency)}.",
        ]
        if waiting := sum(o.result == NO_LEDGER for o in check.orders):
            parts.append(f"Orders of shows without a ledger: {waiting}.")
        if check.unchecked:
            parts.append(f"Report lines without an order ID, which cannot be checked: {check.unchecked}.")
        self.status.setText(" ".join(parts))

    def import_ledger(self) -> None:
        if not (chosen := choose_csv(self)):
            return
        headers, rows, _ = chosen
        dialog = MappingDialog(self, headers, rows[0][1] if rows else {}, LEDGER_FIELDS, LEDGER_REQUIRED,
                               json.loads(self._store.get("ledger_mapping")))
        if not dialog.exec():
            return
        result = self._ledger.import_lines(rows, dialog.mapping())
        self.changed.emit()
        message = f"Lines added: {result.added}. Now completed: {result.updated}."
        if result.errors:
            message += f"\n\nRows that could not be read: {len(result.errors)}.\n{errors_text(result.errors)}"
        QMessageBox.information(self, "LiveLedger", message)

    def delete(self) -> None:
        if confirm(self, "Delete all imported ledger lines? Your shows and cards stay as they are."):
            self._ledger.clear()
            self.changed.emit()
