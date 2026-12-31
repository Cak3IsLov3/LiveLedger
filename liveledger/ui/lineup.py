from decimal import Decimal

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QVBoxLayout, QWidget,
)

from ..data.lineups import Lineups
from ..data.store import Store
from .common import Table, button, confirm, filter_rows, read_amount, read_quantity, show_money, warn


class PickCardsDialog(QDialog):
    def __init__(self, parent: QWidget | None, store: Store):
        super().__init__(parent)
        self.setWindowTitle("Add items to the lineup")
        self.resize(700, 500)
        search = QLineEdit()
        search.setPlaceholderText("Search items")
        search.setAccessibleName("Search items")
        self.table = Table(["Item", "Item ID", "Left", "Location"], "Items in stock")
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.fill([(c.id, [c.description, c.item_id, (str(c.left), Decimal(c.left)), c.location])
                         for c in store.cards() if c.status == "in stock"])
        search.textChanged.connect(lambda text: filter_rows(self.table, text))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Add")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Hold Ctrl or Shift to choose more than one item."))
        layout.addWidget(search)
        layout.addWidget(self.table)
        layout.addWidget(buttons)


class LineupTab(QWidget):
    changed = Signal()
    started = Signal()

    def __init__(self, store: Store, lineups: Lineups):
        super().__init__()
        self._store, self._lineups = store, lineups
        self.lineup_box = QComboBox()
        self.lineup_box.setAccessibleName("Lineup")
        self.lineup_box.currentIndexChanged.connect(self._fill)
        self.goal = QLineEdit()
        self.goal.setAccessibleName("Profit goal")
        self.goal.setMaximumWidth(100)
        self.goal.editingFinished.connect(self._save_goal)
        self.table = Table(["Item", "Item ID", "Quantity", "Cost", "Floor price", "Start price", "Check"],
                           "Lineup in show order", sortable=False)
        self.table.itemSelectionChanged.connect(self._load_selected)
        self.quantity = QLineEdit()
        self.quantity.setAccessibleName("Quantity of the selected item")
        self.quantity.setMaximumWidth(60)
        self.quantity.returnPressed.connect(self._save_quantity)
        self.price = QLineEdit()
        self.price.setAccessibleName("Start price of the selected item")
        self.price.setMaximumWidth(100)
        self.price.returnPressed.connect(self._save_price)
        self.status = QLabel()
        self.start_button = button("Start show", self.start)
        self.editors = [
            button("Add items", self.add), button("Remove", self._remove),
            button("Move up", lambda: self._move(-1)), button("Move down", lambda: self._move(1)),
        ]
        self.quantity_button = button("Set quantity", self._save_quantity)
        self.price_button = button("Set start price", self._save_price)

        top = QHBoxLayout()
        top.addWidget(self.lineup_box, 1)
        top.addWidget(button("New lineup", self.create))
        self.delete_button = button("Delete lineup", self.delete)
        top.addWidget(self.delete_button)
        top.addWidget(QLabel("Profit goal"))
        top.addWidget(self.goal)
        top.addWidget(self.start_button)
        bottom = QHBoxLayout()
        for widget in (*self.editors, QLabel("Quantity"), self.quantity, self.quantity_button,
                       QLabel("Start price"), self.price, self.price_button):
            bottom.addWidget(widget)
        bottom.addStretch()
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.table)
        layout.addLayout(bottom)
        layout.addWidget(self.status)

    @property
    def lineup_id(self) -> int | None:
        return self.lineup_box.currentData()

    def refresh(self) -> None:
        current = self.lineup_id
        self.lineup_box.blockSignals(True)
        self.lineup_box.clear()
        for lineup in self._lineups.all():
            self.lineup_box.addItem(lineup.name, lineup.id)
        if self.lineup_box.count():
            self.lineup_box.setCurrentIndex(max(0, self.lineup_box.findData(current)))
        self.lineup_box.blockSignals(False)
        self._fill()

    def _fill(self) -> None:
        lineup = next((l for l in self._lineups.all() if l.id == self.lineup_id), None)
        planned = self._lineups.planned(lineup.id) if lineup else []
        state = self._lineups.state(lineup.id) if lineup else None
        currency = self._store.profile().currency
        rows = []
        for p in planned:
            floor = "not reachable" if p.floor is None else (show_money(p.floor, currency), p.floor)
            rows.append((p.card.id, [
                p.card.description, p.card.item_id, (str(p.quantity), Decimal(p.quantity)), (show_money(p.card.cost, currency), p.card.cost), floor,
                (show_money(p.start_price, currency), p.start_price), "under floor" if p.under_floor else "",
            ]))
        self.table.fill(rows)
        self.goal.setText(str(lineup.goal) if lineup else "")
        open_plan = lineup is not None and state is None
        for widget in (*self.editors, self.goal, self.quantity, self.quantity_button, self.price, self.price_button,
                       self.start_button):
            widget.setEnabled(open_plan)
        self.delete_button.setEnabled(lineup is not None)
        under = sum(p.under_floor for p in planned)
        if lineup is None:
            text = "No lineup yet. Make one, then add items from your inventory."
        elif state:
            text = "This show has ended." if state.ended else "This show is running, so its lineup is fixed."
        elif not planned:
            text = "This lineup is empty. Add items from your inventory."
        else:
            text = f"Pieces to sell: {sum(p.quantity for p in planned)}. Start price under the floor: {under}."
        self.status.setText(text)
        self._load_selected()

    def _load_selected(self) -> None:
        planned = self._lineups.planned(self.lineup_id) if self.lineup_id is not None else []
        chosen = next((p for p in planned if p.card.id == self.table.current_id()), None)
        self.price.setText(str(chosen.start_price) if chosen else "")
        self.quantity.setText(str(chosen.quantity) if chosen else "")

    def _do(self, action) -> bool:
        try:
            action()
        except ValueError as error:
            warn(self, error)
            return False
        self.changed.emit()
        return True

    def _selected(self) -> int | None:
        card_id = self.table.current_id()
        if card_id is None:
            warn(self, "Select an item first")
        return card_id

    def create(self) -> None:
        name, ok = QInputDialog.getText(self, "New lineup", "Name")
        if ok and self._do(lambda: self._lineups.create(name)):
            self.lineup_box.setCurrentIndex(0)

    def delete(self) -> None:
        question = "Delete this lineup and the log of its live show? This cannot be undone. Your items stay in the inventory."
        if confirm(self, question):
            self._do(lambda: self._lineups.delete(self.lineup_id))

    def add(self) -> None:
        dialog = PickCardsDialog(self, self._store)
        if dialog.exec():
            self._do(lambda: self._lineups.add(self.lineup_id, dialog.table.selected_ids()))

    def _remove(self) -> None:
        if (card_id := self._selected()) is not None:
            self._do(lambda: self._lineups.remove(self.lineup_id, card_id))

    def _move(self, step: int) -> None:
        if (card_id := self._selected()) is not None:
            self._do(lambda: self._lineups.move(self.lineup_id, card_id, step))

    def _save_quantity(self) -> None:
        if (card_id := self._selected()) is not None:
            self._do(lambda: self._lineups.set_quantity(self.lineup_id, card_id, read_quantity(self.quantity.text())))

    def _save_price(self) -> None:
        if (card_id := self._selected()) is not None:
            self._do(lambda: self._lineups.set_start_price(self.lineup_id, card_id, read_amount(self.price.text(), "Start price")))

    def _save_goal(self) -> None:
        lineup = next((l for l in self._lineups.all() if l.id == self.lineup_id), None)
        if lineup is None or self.goal.text() == str(lineup.goal):
            return
        if not self._do(lambda: self._lineups.set_goal(lineup.id, read_amount(self.goal.text() or "0", "Profit goal"))):
            self.goal.setText(str(lineup.goal))

    def start(self) -> None:
        if self._do(lambda: self._lineups.start(self.lineup_id)):
            self.started.emit()
