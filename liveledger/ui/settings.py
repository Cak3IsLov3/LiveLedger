from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QWidget,
)

from ..data.store import Store
from .common import button, read_amount, warn

WHOLE = ("retention_days", "overlay_port")
NUMBERS = {
    "margin_pct": "Target margin (% of the item price)",
    "shipping": "Default shipping the buyer pays",
    "tax_pct": "Tax added for the buyer (%, 0 if prices include tax)",
    "tolerance": "Fee difference that gives a warning",
    "retention_days": "Delete buyer names after this many days (0 = keep)",
    "overlay_port": "Overlay port",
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
        self.overlay = QCheckBox("Show the live card in OBS")
        self.overlay_help = QLabel()
        self.overlay_help.setWordWrap(True)
        self.overlay_help.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        for key, label in NUMBERS.items():
            if key == "overlay_port":
                form.addRow("Overlay", self.overlay)
            form.addRow(label, self.inputs[key])
        form.addRow("", self.overlay_help)
        buttons = QHBoxLayout()
        buttons.addWidget(button("Save", self.save))
        buttons.addWidget(button("Open fee file", self.open_fees))
        buttons.addWidget(button("Reload fee file", self.reload_fees))
        self.style_button = button("Open overlay style", lambda: self._open(self._store.overlay_css))
        buttons.addWidget(self.style_button)
        buttons.addStretch()
        form.addRow(buttons)

    def refresh(self) -> None:
        self.profile_box.clear()
        self.profile_box.addItems(list(dict.fromkeys(p.name for p in self._store.profiles)))
        self.profile_box.setCurrentText(self._store.profile_name)
        for key, box in self.inputs.items():
            box.setText(self._store.get(key))
        on = self._store.get("overlay") == "on"
        self.overlay.setChecked(on)
        self.style_button.setEnabled(on)
        self.overlay_help.setText(
            f"In OBS, add a Browser source with the address http://127.0.0.1:{self._store.get('overlay_port')}/ and the "
            "width and height of your canvas. Portrait and landscape both work. Viewers see the card, the next cards and "
            "the goal bar, never your cost, floor price or profit." if on
            else "Off. Turn it on and save to get the address for OBS."
        )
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
            if values["overlay_port"] % 1 or not 1024 <= values["overlay_port"] <= 65535:
                raise ValueError("The overlay port must be a whole number from 1024 to 65535")
            if values["margin_pct"] >= 100:
                raise ValueError("The margin must be below 100%")
        except ValueError as error:
            warn(self, error)
            return
        for key, value in values.items():
            self._store.put(key, str(int(value)) if key in WHOLE else str(value))
        self._store.put("overlay", "on" if self.overlay.isChecked() else "off")
        self._store.put("profile", self.profile_box.currentText())
        self.changed.emit()
        QMessageBox.information(self, "LiveLedger", "Settings saved. Buyer names are cleaned up when the app starts.")

    def open_fees(self) -> None:
        self._open(self._store.fee_file)

    def _open(self, file: Path) -> None:
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(file))):
            warn(self, f"Open this file in a text editor: {file}")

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
