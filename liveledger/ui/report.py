from decimal import Decimal

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QFormLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..core.report import MIN_SHOWS
from ..data.store import Store
from .common import Table, show_money


class ReportTab(QWidget):
    def __init__(self, store: Store):
        super().__init__()
        self._store = store
        self.show_box = QComboBox()
        self.show_box.setAccessibleName("Show")
        self.show_box.currentIndexChanged.connect(self._fill)
        self.notes = QLabel()
        self.notes.setWordWrap(True)
        self.notes.setTextFormat(Qt.TextFormat.PlainText)
        self.totals = {name: QLabel() for name in
                       ("Profit", "Revenue", "Whatnot fees", "Tips and other", "Cost of items", "Profit per hour",
                        "Sold from lineup", "Average profit per show")}
        self.form = form = QFormLayout()
        for name, label in self.totals.items():
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(name, label)
        bold = self.totals["Profit"].font()
        bold.setBold(True)
        bold.setPointSize(bold.pointSize() + 4)
        self.totals["Profit"].setFont(bold)
        self.categories = Table(["Category", "Profit"], "Profit per category")
        self.items = Table(["Item", "Category", "Sold", "Sold for", "Fees", "Cost", "Profit"], "Profit per item, best first")
        self.shows = Table(["Show", "Date", "Items sold", "Revenue", "Profit", "Profit per hour", "Sold from lineup",
                            "Without item"], "Shows compared")
        head = QHBoxLayout()
        head.addLayout(form, 1)
        head.addWidget(self.categories, 1)
        layout = QVBoxLayout(self)
        layout.addWidget(self.show_box)
        layout.addWidget(self.notes)
        layout.addLayout(head, 1)
        layout.addWidget(self.shows, 1)
        layout.addWidget(self.items, 2)

    def refresh(self) -> None:
        current = self.show_box.currentData()
        self.show_box.blockSignals(True)
        self.show_box.clear()
        for show in self._store.shows():
            self.show_box.addItem(f"{show.day}  {show.name}", show.id)
        self.show_box.addItem("All shows", None)
        self.show_box.setCurrentIndex(max(0, self.show_box.findData(current)) if current is not None else 0)
        self.show_box.blockSignals(False)
        self._fill()

    def _fill(self) -> None:
        show_id = self.show_box.currentData()
        report = self._store.report(show_id)
        currency = self._store.profile().currency

        def money(amount):
            return show_money(amount, currency), amount

        values = (report.profit, report.revenue, report.fees, report.other, report.cost, report.profit_per_hour)
        sold = self._store.sell_through(show_id) if show_id is not None else None
        self.totals["Sold from lineup"].setText(f"{sold[0]} of {sold[1]} items" if sold else "not known (no lineup chosen)")
        for label, value in zip(self.totals.values(), values):
            label.setText("not known (no hours entered)" if value is None else show_money(value, currency))
        self._fill_shows(show_id is None, money)
        self.categories.fill([(None, [name, money(profit)]) for name, profit in report.by_category.items()])
        self.items.fill([
            (None, [i.title, i.category, (str(i.quantity), Decimal(i.quantity)), money(i.price), money(i.fee), money(i.cost),
                    money(i.profit)]) for i in report.items
        ])

        notes = []
        if report.unmatched:
            notes.append(f"Sales without an item: {report.unmatched}. Their cost is unknown. They earned "
                         f"{show_money(report.unmatched_earned, currency)}, which is not in the profit.")
        if show_id is None:
            count = len(self._store.shows())
            if count < MIN_SHOWS:
                notes.append(f"Small sample (shows: {count}). Do not draw conclusions before {MIN_SHOWS}.")
        else:
            try:
                drift = self._store.drift(show_id)
            except ValueError as error:
                notes.append(f"Fees not checked: {error}.")
            else:
                if drift:
                    notes.append(
                        f"Your fee profile looks out of date (tier, promotion or category?). {len(drift.rows)} of "
                        f"{drift.checked} sales have another fee than expected. The real fees point to a commission of "
                        f"about {drift.observed_commission_pct}%."
                    )
            if any(sale.fee_estimated and sale.price for sale in self._store.sales(show_id)):
                notes.append("Some fees were not in the file and are estimated from your fee profile.")
        self.notes.setText("\n".join(notes))
        self.notes.setVisible(bool(notes))

    def _fill_shows(self, visible: bool, money) -> None:
        """Compare the shows with each other. Only for all shows together."""
        average = self.totals["Average profit per show"]
        self.shows.setVisible(visible)
        self.form.setRowVisible(average, visible)
        self.form.setRowVisible(self.totals["Sold from lineup"], not visible)
        if not visible:
            return
        reports = self._store.show_reports()
        rows = []
        for show, report in reports:
            sold = self._store.sell_through(show.id)
            count = sum(item.quantity for item in report.items)
            rows.append((None, [
                show.name, show.day, (str(count), Decimal(count)), money(report.revenue), money(report.profit),
                "" if report.profit_per_hour is None else money(report.profit_per_hour),
                (f"{sold[0]} of {sold[1]}", Decimal(sold[0]) / sold[1]) if sold and sold[1] else "",
                (str(report.unmatched), Decimal(report.unmatched)),
            ]))
        self.shows.fill(rows)
        average.setText(money(sum(report.profit for _, report in reports) / len(reports))[0] if reports else "-")
