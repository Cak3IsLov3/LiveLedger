from dataclasses import replace
from datetime import date
from io import BytesIO
from pathlib import Path

import segno
from PySide6.QtCore import QDate, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QWidget,
)

from ..core.fees import FeeProfile, profile_on
from ..data.store import Store
from .common import SYMBOLS, button, confirm, read_amount, warn

WHOLE = ("retention_days", "overlay_port", "remote_port")
NUMBERS = {
    "margin_pct": "Target margin (% of the item price)",
    "shipping": "Default shipping the buyer pays",
    "tax_pct": "Tax added for the buyer (%, 0 if prices include tax)",
    "tolerance": "Fee difference that gives a warning",
    "retention_days": "Delete buyer names after this many days (0 = keep)",
    "overlay_port": "Overlay port",
    "remote_port": "Remote port",
}


RATES = {
    "commission_pct": "Commission (% of the item price)",
    "processing_pct": "Processing (% of the order total)",
    "fixed_fee": "Fixed fee per order",
    "vat_pct": "VAT on the fees (%, 0 if you do not pay it)",
}


class FeeDialog(QDialog):
    """Change the rates of a fee profile from a day on, or make a new profile by changing the name."""

    def __init__(self, parent: QWidget | None, store: Store, profile: FeeProfile):
        super().__init__(parent)
        self.setWindowTitle("Edit fees")
        self._store, self._profile = store, profile
        self.name, self.tier = QLineEdit(profile.name), QLineEdit(profile.tier)
        self.currency = QComboBox()
        self.currency.addItems(list(dict.fromkeys((profile.currency, *SYMBOLS))))
        self.rates = {key: QLineEdit(str(getattr(profile, key))) for key in RATES}
        self.cap = QLineEdit("" if profile.commission_cap is None else str(profile.commission_cap))
        self.cap.setPlaceholderText("Empty = no limit")
        self.valid_from = QDateEdit(QDate.currentDate())
        self.valid_from.setCalendarPopup(True)
        note = QLabel("These rates count from the date below. Shows before it keep the older rates. Change the name to make "
                      "a new profile. Check the rates on Whatnot's fee page.")
        note.setWordWrap(True)
        form = QFormLayout(self)
        form.addRow(note)
        form.addRow("Name", self.name)
        form.addRow("Sales tier", self.tier)
        form.addRow("Currency", self.currency)
        for key, label in RATES.items():
            form.addRow(label, self.rates[key])
        form.addRow("No commission above this price", self.cap)
        form.addRow("Valid from", self.valid_from)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def accept(self) -> None:
        try:
            name, cap = self.name.text().strip(), self.cap.text().strip()
            if not name:
                raise ValueError("Give the profile a name")
            self._store.save_fees(replace(
                self._profile, name=name, tier=self.tier.text().strip(), currency=self.currency.currentText(),
                commission_cap=read_amount(cap, "No commission above this price") if cap else None,
                valid_from=self.valid_from.date().toPython(),
                **{key: read_amount(box.text(), RATES[key]) for key, box in self.rates.items()},
            ))
        except (OSError, ValueError) as error:
            warn(self, error)
            return
        super().accept()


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
        self.overlay = QCheckBox("Show the live item in OBS")
        self.overlay_help = QLabel()
        self.overlay_help.setWordWrap(True)
        self.overlay_help.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.remote = QCheckBox("Control the live show from an iPad or phone")
        self.remote_help = QLabel()
        self.remote_help.setWordWrap(True)
        self.remote_help.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.remote_code = QLabel()
        self.remote_code.setAccessibleName("QR code with the address for your iPad or phone")
        self.new_code = button("New code", self.renew_code)
        for key, label in NUMBERS.items():
            if key == "overlay_port":
                form.addRow("Overlay", self.overlay)
            elif key == "remote_port":
                form.addRow("", self.overlay_help)
                form.addRow("Remote", self.remote)
            form.addRow(label, self.inputs[key])
        scan = QHBoxLayout()
        scan.addWidget(self.remote_code)
        scan.addWidget(self.remote_help, 1)
        form.addRow("", scan)
        self.show_remote(None)
        buttons = QHBoxLayout()
        buttons.addWidget(button("Save", self.save))
        buttons.addWidget(button("Edit fees", self.edit_fees))
        buttons.addWidget(button("Open fee file", self.open_fees))
        buttons.addWidget(button("Reload fee file", self.reload_fees))
        self.style_button = button("Open overlay style", lambda: self._open(self._store.overlay_css))
        buttons.addWidget(self.style_button)
        buttons.addWidget(self.new_code)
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
        self.remote.setChecked(self._store.get("remote") == "on")
        self.overlay_help.setText(
            f"In OBS, add a Browser source with the address http://127.0.0.1:{self._store.get('overlay_port')}/ and the "
            "width and height of your canvas. Portrait and landscape both work. Viewers see the item, the next items and "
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
            for key in ("overlay_port", "remote_port"):
                if values[key] % 1 or not (1024 <= values[key] <= 65535 or (key, values[key]) == ("remote_port", 80)):
                    also = "80 or " if key == "remote_port" else ""
                    raise ValueError(f"{NUMBERS[key]} must be {also}a whole number from 1024 to 65535")
            if values["overlay_port"] == values["remote_port"]:
                raise ValueError("The overlay and the remote need different ports")
            if values["margin_pct"] >= 100:
                raise ValueError("The margin must be below 100%")
        except ValueError as error:
            warn(self, error)
            return
        for key, value in values.items():
            self._store.put(key, str(int(value)) if key in WHOLE else str(value))
        self._store.put("overlay", "on" if self.overlay.isChecked() else "off")
        self._store.put("remote", "on" if self.remote.isChecked() else "off")
        self._store.put("profile", self.profile_box.currentText())
        self.changed.emit()
        QMessageBox.information(self, "LiveLedger", "Settings saved. Buyer names are cleaned up when the app starts.")

    def show_remote(self, url: str | None, address: str = "", code: str = "") -> None:
        """The QR code holds the secret, so it is only on screen while the remote runs."""
        self.remote_code.setVisible(url is not None)
        self.new_code.setEnabled(url is not None)
        if url is None:
            self.remote_help.setText("Off. Turn it on and save to get a QR code for your iPad or phone.")
            return
        image = BytesIO()
        segno.make(url, error="m").save(image, kind="png", scale=4, border=4)
        picture = QPixmap()
        picture.loadFromData(image.getvalue())
        self.remote_code.setPixmap(picture)
        self.remote_help.setText(
            f"Scan this with the camera of your iPad or phone, or open {address} there and type the code {code[:4]}-{code[4:]}. It must be on the same network as this PC. Allow private "
            "networks if Windows asks. Anyone in your network with this code can control the show, so do not show it on "
            "stream. The connection is not encrypted: use it on your own network only. The button New code locks out every device."
        )

    def renew_code(self) -> None:
        if confirm(self, "Make a new code? Devices that use the old one stop working until they scan the new one."):
            self._store.put("remote_token", "")
            self.changed.emit()

    def edit_fees(self) -> None:
        name = self.profile_box.currentText()
        try:
            profile = profile_on(self._store.profiles, name, date.today())
        except ValueError as error:
            warn(self, error)
            return
        if FeeDialog(self, self._store, profile).exec():
            self.changed.emit()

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
