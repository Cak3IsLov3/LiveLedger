from decimal import Decimal
from pathlib import Path

from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QVBoxLayout, QWidget,
)

from ..core.importer import CARD_FIELDS, CARD_REQUIRED
from ..data.models import Card
from ..data.store import Store
from .common import (
    MappingDialog, Table, button, choose_csv, confirm, errors_text, filter_rows, read_amount, read_quantity, show_money, warn,
)

TEXT_FIELDS = {
    "name": "Name", "set_name": "Set", "number": "Number", "category": "Category",
    "grade": "Grade or condition", "location": "Storage location", "item_id": "Item ID",
}


class CardDialog(QDialog):
    def __init__(self, parent: QWidget | None, store: Store, card: Card | None = None):
        super().__init__(parent)
        self.setWindowTitle("Edit item" if card else "Add item")
        self._store, self._card = store, card
        self.inputs = {field: QLineEdit(getattr(card, field) if card else "") for field in TEXT_FIELDS}
        self.inputs["item_id"].setPlaceholderText("Empty = made for you")
        self.cost = QLineEdit(str(card.cost) if card else "")
        self.quantity = QLineEdit(str(card.quantity) if card else "1")
        self.shipping = QLineEdit(str(card.shipping) if card and card.shipping is not None else "")
        self.shipping.setPlaceholderText("Empty = default from settings")
        form = QFormLayout(self)
        for field, label in TEXT_FIELDS.items():
            form.addRow(label, self.inputs[field])
        form.addRow("Cost per piece", self.cost)
        form.addRow(f"Quantity ({card.sold} sold)" if card and card.sold else "Quantity", self.quantity)
        form.addRow("Shipping the buyer pays", self.shipping)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def accept(self) -> None:
        try:
            shipping = self.shipping.text().strip()
            values = {field: box.text().strip() for field, box in self.inputs.items()}
            values |= {
                "cost": read_amount(self.cost.text(), "Cost"),
                "quantity": read_quantity(self.quantity.text()),
                "shipping": read_amount(shipping, "Shipping") if shipping else None,
            }
            old = {"id": self._card.id, "status": self._card.status} if self._card else {}
            self._store.save_card(Card(**old, **values))
        except ValueError as error:
            warn(self, error)
            return
        super().accept()


class InventoryTab(QWidget):
    def __init__(self, store: Store):
        super().__init__()
        self._store = store
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search items")
        self.search.setAccessibleName("Search items")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.table = Table(["Item ID", "Name", "Set", "Number", "Category", "Grade", "Left", "Cost", "Floor price",
                            "Location", "Status"], "Inventory", wide_column=1)
        self.table.itemDoubleClicked.connect(lambda _: self.edit())
        self.summary = QLabel()
        bar = QHBoxLayout()
        bar.addWidget(self.search, 1)
        for text, action in (("Add item", self.add), ("Edit", self.edit), ("Delete", self.delete),
                             ("Import CSV", self.import_csv), ("Export CSV", self.export_csv)):
            bar.addWidget(button(text, action))
        layout = QVBoxLayout(self)
        layout.addLayout(bar)
        layout.addWidget(self.table)
        layout.addWidget(self.summary)

    def refresh(self) -> None:
        cards = self._store.cards()
        currency = self._store.profile().currency
        rows = []
        for card in cards:
            try:
                floor = self._store.floor(card)
                floor_cell = (show_money(floor, currency), floor)
            except ValueError:
                floor_cell = "not reachable"
            rows.append((card.id, [
                card.item_id, card.name, card.set_name, card.number, card.category, card.grade,
                (str(card.left), Decimal(card.left)),
                (show_money(card.cost, currency), card.cost), floor_cell, card.location, card.status,
            ]))
        self.table.fill(rows)
        value = show_money(sum(card.cost * card.left for card in cards), currency)
        self.summary.setText(
            f"Pieces not sold: {sum(card.left for card in cards)}, {value} at cost. Floor price is for a margin of {self._store.get('margin_pct')}%."
            if cards else "Nothing here yet. Add an item, or import a CSV with at least a name and a cost column."
        )
        self._filter()

    def _filter(self) -> None:
        filter_rows(self.table, self.search.text())

    def _selected(self) -> Card | None:
        card = next((c for c in self._store.cards() if c.id == self.table.current_id()), None)
        if card is None:
            warn(self, "Select an item first")
        return card

    def add(self) -> None:
        if CardDialog(self, self._store).exec():
            self.refresh()

    def edit(self) -> None:
        if (card := self._selected()) and CardDialog(self, self._store, card).exec():
            self.refresh()

    def delete(self) -> None:
        card = self._selected()
        if card and confirm(self, f"Delete {card.description} ({card.item_id})? This cannot be undone."):
            try:
                self._store.delete_card(card.id)
            except ValueError as error:
                warn(self, error)
            self.refresh()

    def import_csv(self) -> None:
        if not (chosen := choose_csv(self)):
            return
        headers, rows, _ = chosen
        dialog = MappingDialog(self, headers, rows[0][1] if rows else {}, CARD_FIELDS, CARD_REQUIRED)
        if not dialog.exec():
            return
        added, errors = self._store.import_cards(rows, dialog.mapping())
        self.refresh()
        message = f"Items added: {added}. Rows skipped: {len(errors)}."
        QMessageBox.information(self, "LiveLedger", f"{message}\n\n{errors_text(errors)}" if errors else message)

    def export_csv(self) -> None:
        name, _ = QFileDialog.getSaveFileName(self, "Export inventory", "inventory.csv", "CSV files (*.csv)")
        if name:
            try:
                Path(name).write_bytes(self._store.export_cards())
            except OSError as error:
                warn(self, error)
