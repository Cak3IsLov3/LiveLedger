from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHeaderView, QLabel, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..core.importer import Mapping, RowError, guess_mapping, parse_money, read_csv, whole

SYMBOLS = {"EUR": "€", "USD": "$", "GBP": "£"}
SORT_ROLE = Qt.ItemDataRole.UserRole + 1


def show_money(amount: Decimal, currency: str) -> str:
    return f"{'-' if amount < 0 else ''}{SYMBOLS.get(currency, currency + ' ')}{abs(amount):,.2f}"


def read_amount(text: str, label: str) -> Decimal:
    try:
        amount = parse_money(text)
    except ValueError as error:
        raise ValueError(f"{label}: {error}") from error
    if amount < 0:
        raise ValueError(f"{label} cannot be negative")
    return amount


def read_quantity(text: str) -> int:
    try:
        return whole(parse_money(text))
    except ValueError as error:
        raise ValueError(f"Quantity: {error}") from error


def button(text: str, action: Callable[[], object]) -> QPushButton:
    result = QPushButton(text)
    result.clicked.connect(lambda: action())
    return result


def confirm(parent: QWidget, question: str) -> bool:
    return QMessageBox.question(parent, "LiveLedger", question) == QMessageBox.StandardButton.Yes


def warn(parent: QWidget, message: object) -> None:
    QMessageBox.warning(parent, "LiveLedger", str(message))


class _Item(QTableWidgetItem):
    def __lt__(self, other):
        mine, theirs = self.data(SORT_ROLE), other.data(SORT_ROLE)
        if mine is not None and theirs is not None:
            return mine < theirs
        return self.text().casefold() < other.text().casefold()


class Table(QTableWidget):
    """Read-only table. Every row remembers the id of its record."""

    def __init__(self, headers: list[str], name: str, wide_column: int = 0, sortable: bool = True):
        super().__init__(0, len(headers))
        self._wide_column, self._sortable = wide_column, sortable
        self.setHorizontalHeaderLabels(headers)
        self.setAccessibleName(name)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setTabKeyNavigation(False)
        self.verticalHeader().hide()
        self.setSortingEnabled(sortable)
        self.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)

    def fill(self, rows: list[tuple[int | None, list[str | tuple[str, Decimal]]]]) -> None:
        """A cell is a text, or a (text, amount) pair that sorts by the amount."""
        selected = self.current_id()
        self.setSortingEnabled(False)
        self.setRowCount(len(rows))
        for r, (record_id, cells) in enumerate(rows):
            for c, cell in enumerate(cells):
                text, amount = cell if isinstance(cell, tuple) else (cell, None)
                item = _Item(text)
                item.setData(Qt.ItemDataRole.UserRole, record_id)
                if amount is not None:
                    item.setData(SORT_ROLE, float(amount))
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.setItem(r, c, item)
        self.setSortingEnabled(self._sortable)
        header = self.horizontalHeader()
        header.resizeSections(QHeaderView.ResizeMode.ResizeToContents)
        for column in range(self.columnCount()):
            self.setColumnWidth(column, self.columnWidth(column) + 12)  # the style cuts off an exact fit
        header.setSectionResizeMode(self._wide_column, QHeaderView.ResizeMode.Stretch)
        self.clearSelection()
        self.setCurrentItem(None)
        self.select(selected)

    def current_id(self) -> int | None:
        item = self.item(self.currentRow(), 0)
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def selected_ids(self) -> list[int]:
        return [self.item(index.row(), 0).data(Qt.ItemDataRole.UserRole) for index in self.selectionModel().selectedRows()
                if not self.isRowHidden(index.row())]

    def select(self, record_id: int | None) -> None:
        for row in range(self.rowCount() if record_id is not None else 0):
            if self.item(row, 0).data(Qt.ItemDataRole.UserRole) == record_id:
                self.selectRow(row)
                return


def filter_rows(table: Table, search: str) -> None:
    """Show only the rows that contain every word."""
    words = search.casefold().split()
    for row in range(table.rowCount()):
        text = " ".join(table.item(row, c).text() for c in range(table.columnCount())).casefold()
        table.setRowHidden(row, not all(word in text for word in words))


def choose_csv(parent: QWidget) -> tuple[list[str], list[tuple[int, dict[str, str]]], Path] | None:
    name, _ = QFileDialog.getOpenFileName(parent, "Choose a CSV file", "", "CSV files (*.csv);;All files (*)")
    if not name:
        return None
    try:
        headers, rows = read_csv(Path(name).read_bytes())
    except (OSError, ValueError) as error:
        warn(parent, error)
        return None
    return headers, rows, Path(name)


def errors_text(errors: list[RowError], limit: int = 15) -> str:
    lines = [f"Row {error.row}: {error.message}" for error in errors[:limit]]
    if len(errors) > limit:
        lines.append(f"and {len(errors) - limit} more")
    return "\n".join(lines)


class MappingDialog(QDialog):
    """Pick the CSV column for each field. Starts from a guess, or from the last import."""

    def __init__(self, parent: QWidget | None, headers: list[str], first_row: dict[str, str],
                 fields: dict[str, tuple[str, ...]], required: tuple[str, ...], saved: Mapping | None = None):
        super().__init__(parent)
        self.setWindowTitle("Match the columns")
        self._required = required
        guess = saved if saved and set(saved.values()) <= set(headers) else guess_mapping(headers, fields)
        self.form = QFormLayout()
        self._boxes: dict[str, QComboBox] = {}
        for field in fields:
            box = QComboBox()
            box.addItem("(not in this file)", "")
            for header in headers:
                example = first_row.get(header, "")
                box.addItem(f"{header}  (e.g. {example[:30]})" if example else header, header)
            box.setCurrentIndex(max(0, box.findData(guess.get(field, ""))))
            label = field.replace("_", " ").capitalize().replace(" id", " ID").replace("vat", "VAT")
            self.form.addRow(f"{label}{' (required)' if field in required else ''}", box)
            self._boxes[field] = box
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Import")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Check which column holds what. Amounts may use a point or a comma."))
        layout.addLayout(self.form)
        layout.addWidget(buttons)

    def mapping(self) -> Mapping:
        return {field: box.currentData() for field, box in self._boxes.items() if box.currentData()}

    def accept(self) -> None:
        missing = [field for field in self._required if field not in self.mapping()]
        if missing:
            warn(self, f"Choose a column for: {', '.join(missing)}")
            return
        super().accept()
