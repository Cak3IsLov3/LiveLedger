from decimal import Decimal

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFormLayout, QHBoxLayout, QLabel, QLineEdit, QProgressBar, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from ..core.show import LiveItem, LiveState
from ..data.lineups import Lineups
from .common import Table, button, confirm, read_amount, show_money, warn


def _big(widget: QWidget, points: int, bold: bool = False) -> QWidget:
    font = widget.font()
    font.setPointSize(points)
    font.setBold(bold)
    widget.setFont(font)
    return widget


def floor_question(item: LiveItem, price: Decimal, text: str) -> str | None:
    """What to ask before a sale under the floor price. None when the price is fine."""
    if item.floor is not None and price >= item.floor:
        return None
    return f"{text} is under the floor price of {item.title}. Save this sale?"


class LiveTab(QWidget):
    """The running show. Every action is saved at once, so a crash loses nothing."""

    changed = Signal()

    def __init__(self, lineups: Lineups):
        super().__init__()
        self._lineups = lineups
        self._lineup_id: int | None = None
        self._shown: tuple[int, int] | None = None  # item and pieces sold
        self.title = _big(QLabel(), 22, True)
        self.title.setWordWrap(True)
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.prices = _big(QLabel(), 16)
        self.upcoming = QLabel()
        self.upcoming.setTextFormat(Qt.TextFormat.PlainText)
        self.price = _big(QLineEdit(), 20)
        self.price.setPlaceholderText("Sold price")
        self.price.setAccessibleName("Sold price")
        self.price.returnPressed.connect(self.sell)
        # Function keys, because the price box uses Ctrl+Z for its own text.
        self.sold_button = self._action("Sold (Enter)", self.sell)
        self.no_sale_button = self._action("No sale (F2)", self.no_sale, "F2")
        self.undo_button = self._action("Undo (F3)", lambda: self._do(self._lineups.undo), "F3")
        self.redo_button = self._action("Redo (F4)", lambda: self._do(self._lineups.redo), "F4")
        self.end_button = button("End show", self.end)
        self.jump_button = button("Show selected item now", self.jump)
        self.totals = {name: _big(QLabel(), 14) for name in ("Profit", "Revenue", "Fees (estimate)", "Sold")}
        self.goal = QProgressBar()
        self.goal.setAccessibleName("Progress to the profit goal")
        self.table = Table(["Item", "Start", "Floor", "Sold", "Sold for", "Status"], "Items in this show", sortable=False)

        actions = QHBoxLayout()
        actions.addWidget(self.price, 1)
        for widget in (self.sold_button, self.no_sale_button, self.undo_button, self.redo_button):
            actions.addWidget(widget)
        totals = QFormLayout()
        for name, label in self.totals.items():
            totals.addRow(name, label)
        now = QVBoxLayout()
        for widget in (self.title, self.prices, self.upcoming):
            now.addWidget(widget)
        now.addStretch()
        head = QHBoxLayout()
        head.addLayout(now, 3)
        head.addLayout(totals, 1)
        bottom = QHBoxLayout()
        bottom.addWidget(self.jump_button)
        bottom.addStretch()
        bottom.addWidget(self.end_button)
        layout = QVBoxLayout(self)
        layout.addLayout(head)
        layout.addWidget(self.goal)
        layout.addLayout(actions)
        layout.addWidget(self.table, 1)
        layout.addLayout(bottom)

    def _action(self, text: str, action, shortcut: str = "") -> QPushButton:
        result = _big(button(text, action), 14)
        result.setMinimumHeight(52)
        result.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        if shortcut:
            result.setShortcut(shortcut)
        return result

    def refresh(self) -> None:
        running = self._lineups.running()
        if running is not None:
            self._lineup_id = running
        elif self._lineup_id not in [lineup.id for lineup in self._lineups.all()]:
            self._lineup_id = None  # an ended show stays visible until its lineup is deleted
        self._show(self._lineups.state(self._lineup_id) if self._lineup_id is not None else None)

    def _show(self, state: LiveState | None) -> None:
        live = state is not None and not state.ended
        current = state.current if state else None
        shown = (current.card_id, current.sold) if current else None
        if shown != self._shown:  # also when the tablet did it: a price typed for one item is not for the next
            self.price.clear()
            self._shown = shown
        for widget in (self.price, self.sold_button, self.no_sale_button):
            widget.setEnabled(current is not None)
        self.undo_button.setEnabled(state is not None and state.can_undo)
        self.redo_button.setEnabled(state is not None and state.can_redo)
        self.end_button.setEnabled(live)
        self.jump_button.setEnabled(live)
        if state is None:
            self.title.setText("No show running")
            self.prices.setText("Make a lineup and choose Start show.")
            self.upcoming.clear()
            self.goal.hide()
            for label in self.totals.values():
                label.setText("-")
            self.table.fill([])
            return

        def money(amount):
            return show_money(amount, state.currency)

        def floor(item):
            return "not reachable" if item.floor is None else money(item.floor)

        if current:
            self.title.setText(current.title)
            self.prices.setText(f"Floor {floor(current)}   Start {money(current.start_price)}" + (
                f"   Piece {current.sold + 1} of {current.quantity}" if current.quantity > 1 else ""))
        elif state.ended:
            self.title.setText("Show ended")
            self.prices.setText("Import the report for the real fees and profit.")
        else:
            self.title.setText("All items are done")
            self.prices.setText("End the show, or select an item without a sale to show it again.")
        coming = [item.title for item in state.upcoming[:3]] if live else []
        self.upcoming.setText("Next: " + "\nThen: ".join(coming) if coming else "")
        values = (money(state.profit), money(state.revenue), money(state.fees), f"{state.sold} of {state.planned}")
        for label, value in zip(self.totals.values(), values):
            label.setText(value)
        self.goal.setVisible(state.goal > 0)
        if state.goal > 0:
            percent = int(state.profit / state.goal * 100)
            self.goal.setValue(max(0, min(100, percent)))
            self.goal.setFormat(f"{money(state.profit)} of {money(state.goal)} profit ({percent}%)")
        self.table.fill([
            (item.card_id, [
                item.title, (money(item.start_price), item.start_price), floor(item),
                f"{item.sold} of {item.quantity}", money(item.price) if item.sold else "", "now" if item == current else item.status,
            ]) for item in state.items
        ])

    def _do(self, action, *args) -> None:
        try:
            action(self._lineup_id, *args)
        except ValueError as error:
            warn(self, error)
            return
        self.price.clear()
        self.changed.emit()
        self.price.setFocus()

    def _current(self):
        state = self._lineups.state(self._lineup_id) if self._lineup_id is not None else None
        return state and state.current

    def sell(self) -> None:
        current = self._current()
        if current is None:
            return
        try:
            price = read_amount(self.price.text(), "Sold price")
        except ValueError as error:
            warn(self, error)
            return
        question = floor_question(current, price, self.price.text())
        if question and not confirm(self, question):
            return
        self._do(self._lineups.sell, current.card_id, price)

    def no_sale(self) -> None:
        if current := self._current():
            self._do(self._lineups.no_sale, current.card_id)

    def jump(self) -> None:
        card_id = self.table.current_id()
        if card_id is None:
            warn(self, "Select an item first")
        else:
            self._do(self._lineups.select, card_id)

    def end(self) -> None:
        if confirm(self, "End this show? Items that are not sold go back in stock."):
            self._do(self._lineups.end)
