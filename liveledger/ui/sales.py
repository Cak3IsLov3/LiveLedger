import json
from datetime import date
from decimal import Decimal

from PySide6.QtCore import QDate, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDateEdit, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QSpinBox, QVBoxLayout, QWidget,
)

from ..core.importer import REPORT_FIELDS, REPORT_REQUIRED, Mapping
from ..data.lineups import Lineups
from ..data.models import Sale
from ..data.store import ImportResult, Store
from .common import MappingDialog, Table, button, choose_csv, confirm, errors_text, read_amount, show_money, warn

METHODS = {"exact": "item ID", "manual": "by you", "review": "needs review", "none": "no item"}


class ReportDialog(MappingDialog):
    def __init__(self, parent: QWidget | None, headers, first_row, name: str, saved: Mapping,
                 lineups: Lineups):
        super().__init__(parent, headers, first_row, REPORT_FIELDS, REPORT_REQUIRED, saved)
        self.setWindowTitle("Import a show")
        self.name = QLineEdit(name)
        self.day = QDateEdit(QDate.currentDate())
        self.day.setCalendarPopup(True)
        self.hours = QLineEdit()
        self.hours.setPlaceholderText("Optional, for profit per hour")
        self._lineups = lineups
        self.lineup = QComboBox()
        self.lineup.addItem("(none)", None)
        for lineup in lineups.all():
            self.lineup.addItem(lineup.name, lineup.id)
        self.lineup.currentIndexChanged.connect(self._load_hours)
        self.form.insertRow(0, "Show name", self.name)
        self.form.insertRow(1, "Show date (sets the fee rates)", self.day)
        self.form.insertRow(2, "Lineup (for sell-through)", self.lineup)
        self.form.insertRow(3, "Hours live", self.hours)

    def _load_hours(self) -> None:
        state = self._lineups.state(self.lineup.currentData()) if self.lineup.currentData() is not None else None
        if state and state.ended:
            self.hours.setText(str(state.hours))

    def show_hours(self) -> Decimal | None:
        text = self.hours.text().strip()
        return (read_amount(text, "Hours live") or None) if text else None

    def accept(self) -> None:
        try:
            self.show_hours()
        except ValueError as error:
            warn(self, error)
            return
        super().accept()


class SalesTab(QWidget):
    """Import a report and decide about the sales that could not be matched."""

    changed = Signal()

    def __init__(self, store: Store, lineups: Lineups):
        super().__init__()
        self._store, self._lineups = store, lineups
        self.show_box = QComboBox()
        self.show_box.setAccessibleName("Show")
        self.show_box.currentIndexChanged.connect(self._fill)
        self.only_review = QCheckBox("Only sales that need review")
        self.only_review.toggled.connect(self._fill)
        self.table = Table(["Title", "Buyer", "Quantity", "Price", "Fees", "Item", "Matched by"], "Sales")
        self.table.itemSelectionChanged.connect(self._load_candidates)
        self.card_box = QComboBox()
        self.card_box.setAccessibleName("Item for the selected sale")
        self.quantity = QSpinBox()
        self.quantity.setRange(1, 9999)
        self.quantity.setAccessibleName("Pieces in the selected sale")
        self.status = QLabel()

        top = QHBoxLayout()
        top.addWidget(button("Import report", self.import_report))
        top.addWidget(self.show_box, 1)
        top.addWidget(self.only_review)
        top.addWidget(button("Delete buyer names", self.delete_buyers))
        top.addWidget(button("Delete show", self.delete_show))
        bottom = QHBoxLayout()
        bottom.addWidget(QLabel("Item for the selected sale"))
        bottom.addWidget(self.card_box, 1)
        bottom.addWidget(QLabel("Pieces"))
        bottom.addWidget(self.quantity)
        self.actions = [
            button("Use this item", lambda: self._assign(self.card_box.currentData(), "manual", self.quantity.value())),
            button("Not in inventory", lambda: self._assign(None, "none")),
            button("Undo match", lambda: self._assign(None, "review")),
        ]
        for action in self.actions:
            bottom.addWidget(action)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.table)
        layout.addLayout(bottom)
        layout.addWidget(self.status)

    def refresh(self) -> None:
        current = self.show_box.currentData()
        self.show_box.blockSignals(True)
        self.show_box.clear()
        for show in self._store.shows():
            self.show_box.addItem(f"{show.day}  {show.name}", show.id)
        self.show_box.setCurrentIndex(max(0, self.show_box.findData(current)) if self.show_box.count() else -1)
        self.show_box.blockSignals(False)
        self._fill()

    def _fill(self) -> None:
        show_id = self.show_box.currentData()
        sales = self._store.sales(show_id) if show_id is not None else []
        cards = {card.id: card for card in self._store.cards()}
        currency = self._store.profile().currency
        review = sum(s.kind == "sale" and s.method == "review" for s in sales)
        rows = []
        for sale in sales:
            waiting = sale.kind == "sale" and sale.method == "review"
            if self.only_review.isChecked() and not waiting:
                continue
            card = cards.get(sale.card_id)
            method = f"title ({sale.score}%)" if sale.method == "fuzzy" else METHODS[sale.method]
            if sale.kind != "sale":
                method = "refund" if sale.kind == "refund" else ""
            fee = show_money(sale.fee, currency) + (" (estimate)" if sale.fee_estimated else "")
            rows.append((sale.id, [
                sale.title, sale.buyer, (str(sale.quantity), Decimal(sale.quantity)), (show_money(sale.price, currency), sale.price), (fee, sale.fee),
                f"{card.item_id}  {card.description}" if card else "", method,
            ]))
        self.table.fill(rows)
        if not sales:
            self.status.setText("No shows yet. Import the Livestream Report you downloaded from Whatnot.")
        elif review:
            self.status.setText(f"Sales that need review: {review}. Their profit is not counted yet.")
        else:
            self.status.setText("Every sale in this show is matched or marked.")
        self._load_candidates()

    def _load_candidates(self) -> None:
        self.card_box.clear()
        sale = next((s for s in self._store.sales(self.show_box.currentData()) if s.id == self.table.current_id()), None)
        can_match = sale is not None and sale.kind == "sale"
        if can_match:
            for card, score in self._store.candidates(sale):
                self.card_box.addItem(f"{card.item_id}  {card.description}  ({score}%)", card.id)
            if sale.card_id is not None:  # a sold out item is no candidate, but its own sale can still change
                self._select_own(sale)
        self.quantity.setValue(sale.quantity if can_match else 1)
        self.quantity.setEnabled(can_match)
        self.card_box.setEnabled(can_match)
        for action in self.actions:
            action.setEnabled(can_match)
        self.actions[0].setEnabled(can_match and self.card_box.count() > 0)

    def _select_own(self, sale: Sale) -> None:
        if self.card_box.findData(sale.card_id) < 0:
            card = next(card for card in self._store.cards() if card.id == sale.card_id)
            self.card_box.insertItem(0, f"{card.item_id}  {card.description}", card.id)
        self.card_box.setCurrentIndex(self.card_box.findData(sale.card_id))

    def _assign(self, card_id: int | None, method: str, quantity: int | None = None) -> None:
        try:
            self._store.assign(self.table.current_id(), card_id, method, quantity)
        except ValueError as error:
            warn(self, error)
        self.changed.emit()

    def import_report(self) -> None:
        if not (chosen := choose_csv(self)):
            return
        headers, rows, path = chosen
        dialog = ReportDialog(self, headers, rows[0][1] if rows else {}, path.stem,
                              json.loads(self._store.get("report_mapping")), self._lineups)
        if not dialog.exec():
            return
        day: date = dialog.day.date().toPython()
        try:
            result = self._store.import_report(rows, dialog.mapping(), dialog.name.text(), day, dialog.show_hours(),
                                               dialog.lineup.currentData())
        except ValueError as error:
            warn(self, error)
            return
        self.changed.emit()
        if result.show_id is not None:
            self.show_box.setCurrentIndex(self.show_box.findData(result.show_id))
        QMessageBox.information(self, "LiveLedger", self._summary(result))

    @staticmethod
    def _summary(result: ImportResult) -> str:
        lines = [f"Lines added: {result.added}. Sales matched: {result.matched}. Need review: {result.review}."]
        if result.duplicates:
            lines.append(f"Skipped, because they were imported before: {result.duplicates}.")
        if result.errors:
            lines.append(f"Rows that could not be read: {len(result.errors)}.\n{errors_text(result.errors)}")
        return "\n\n".join(lines)

    def delete_buyers(self) -> None:
        show_id = self.show_box.currentData()
        if show_id is not None and confirm(self, "Delete all buyer names of this show? This cannot be undone."):
            self._store.delete_buyers(show_id)
            self.changed.emit()

    def delete_show(self) -> None:
        show_id = self.show_box.currentData()
        if show_id is not None and confirm(self, "Delete this show and its sales? Its items go back in stock."):
            self._store.delete_show(show_id)
            self.changed.emit()
