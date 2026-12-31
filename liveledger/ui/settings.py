from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QWidget

from ..data.store import Store
from .common import button, read_amount, warn

NUMBERS = {
    "margin_pct": "Target margin (% of the item price)",
    "shipping": "Default shipping the buyer pays",
    "tax_pct": "Tax added for the buyer (%, 0 if prices include tax)",
    "tolerance": "Fee difference that gives a warning",
    "retention_days": "Delete buyer names after this many days (0 = keep)",
}


class SettingsTab(QWidget):
    changed = Signal()

    def __init__(self, store: Store):
        super().__init__()
        self._store = store
        self.profile_box = QComboBox()
        self.rates = QLabel()
        self.rates.setWordWrap(True)
        self.inputs = {key: QLineEdit() for key in NUMBERS}
        form = QFormLayout(self)
        form.addRow("Fee profile", self.profile_box)
        form.addRow("Rates today", self.rates)
        for key, label in NUMBERS.items():
            form.addRow(label, self.inputs[key])
        buttons = QHBoxLayout()
        buttons.addWidget(button("Save", self.save))
        buttons.addWidget(button("Open fee file", self.open_fees))
        buttons.addWidget(button("Reload fee file", self.reload_fees))
        buttons.addStretch()
        form.addRow(buttons)

    def refresh(self) -> None:
        self.profile_box.clear()
        self.profile_box.addItems(list(dict.fromkeys(p.name for p in self._store.profiles)))
        self.profile_box.setCurrentText(self._store.profile_name)
        for key, box in self.inputs.items():
            box.setText(self._store.get(key))
        p = self._store.profile()
        cap = f", nothing above {p.commission_cap}" if p.commission_cap is not None else ""
        self.rates.setText(
            f"Commission {p.commission_pct}% of the item price{cap}. Processing {p.processing_pct}% of the order total "
            f"+ {p.fixed_fee} {p.currency}. VAT on fees {p.vat_pct}%. Tier: {p.tier}, valid from {p.valid_from}. "
            "Check these on Whatnot's fee page."
        )

    def save(self) -> None:
        try:
            values = {key: read_amount(box.text(), NUMBERS[key]) for key, box in self.inputs.items()}
            if values["retention_days"] % 1 or values["retention_days"] > 36500:
                raise ValueError("Use a whole number of days, at most 36500")
            if values["margin_pct"] >= 100:
                raise ValueError("The margin must be below 100%")
        except ValueError as error:
            warn(self, error)
            return
        for key, value in values.items():
            self._store.put(key, str(int(value)) if key == "retention_days" else str(value))
        self._store.put("profile", self.profile_box.currentText())
        self.changed.emit()
        QMessageBox.information(self, "LiveLedger", "Settings saved. Buyer names are cleaned up when the app starts.")

    def open_fees(self) -> None:
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._store.fee_file))):
            warn(self, f"Open this file in a text editor: {self._store.fee_file}")

    def reload_fees(self) -> None:
        before = self._store.profiles
        try:
            self._store.reload_fees()
            self._store.profile()
        except (OSError, ValueError) as error:
            self._store.profiles = before
            warn(self, error)
            return
        self.changed.emit()
