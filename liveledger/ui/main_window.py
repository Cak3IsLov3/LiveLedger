from PySide6.QtWidgets import QMainWindow, QTabWidget

from ..data.ledger import Ledger
from ..data.lineups import Lineups
from ..data.store import Store
from .common import warn
from .inventory import InventoryTab
from .lineup import LineupTab
from .live import LiveTab
from .payouts import PayoutsTab
from .remote import RemoteControl
from .report import ReportTab
from .sales import SalesTab
from .settings import SettingsTab


class MainWindow(QMainWindow):
    def __init__(self, store: Store):
        super().__init__()
        self.setWindowTitle("LiveLedger")
        self.resize(1240, 760)
        self._store, self._lineups, self._overlay = store, Lineups(store), None
        self._remote, self._control = None, RemoteControl(self._lineups)
        lineups = self._lineups
        self.inventory, self.sales = InventoryTab(store), SalesTab(store, lineups)
        self.lineup, self.live = LineupTab(store, lineups), LiveTab(lineups)
        self.report, self.payouts = ReportTab(store), PayoutsTab(store, Ledger(store))
        self.settings = SettingsTab(store)
        self.tabs = QTabWidget()
        for tab, title in ((self.inventory, "Inventory"), (self.lineup, "Lineup"), (self.live, "Live"),
                           (self.sales, "Import and review"),
                           (self.report, "Report"), (self.payouts, "Payouts"),
                           (self.settings, "Settings")):
            self.tabs.addTab(tab, title)
        self.setCentralWidget(self.tabs)
        for tab in (self.lineup, self.live, self.sales, self.payouts, self.settings):
            tab.changed.connect(self.refresh)
        self._control.changed.connect(self.refresh)
        self.settings.changed.connect(self._apply_overlay)
        self.settings.changed.connect(self._apply_remote)
        self.lineup.started.connect(lambda: self.tabs.setCurrentWidget(self.live))
        self.tabs.currentChanged.connect(lambda _: self.tabs.currentWidget().refresh())
        self.refresh()
        self._apply_overlay()
        self._apply_remote()
        if lineups.running() is not None:  # the app was closed or crashed during a show
            self.tabs.setCurrentWidget(self.live)

    def refresh(self) -> None:
        for tab in (self.inventory, self.lineup, self.live, self.sales, self.report, self.payouts, self.settings):
            tab.refresh()
        self._publish()

    def _publish(self) -> None:
        if self._overlay:
            running = self._lineups.running()
            self._overlay.publish(None if running is None else self._lineups.state(running))
        if self._remote:
            self._remote.send(self._control.data())

    def _apply_overlay(self) -> None:
        """Start, stop or move the overlay server to match the settings."""
        wanted = int(self._store.get("overlay_port")) if self._store.get("overlay") == "on" else None
        if self._overlay and self._overlay.running and self._overlay.port == wanted:
            return
        self._stop_overlay()
        if wanted is None:
            return
        from ..overlay.server import Overlay  # only loaded when used, because it slows down the start

        overlay = Overlay(self._store.overlay_css)
        try:
            overlay.start(wanted)
        except OSError as error:
            warn(self, f"The overlay could not start on port {wanted}. Choose another port in Settings.\n\n{error}")
            return
        self._overlay = overlay
        self._publish()

    def _stop_overlay(self) -> None:
        if self._overlay:
            self._overlay.stop()
            self._overlay = None

    def _apply_remote(self) -> None:
        """Start, stop or move the server for the tablet to match the settings."""
        if self._store.get("remote") != "on":
            self._stop_remote()
            self.settings.show_remote(None)
            return
        from ..overlay.remote import CODE_LENGTH, Remote, lan_address, new_code

        if len(self._store.get("remote_token")) != CODE_LENGTH:
            self._store.put("remote_token", new_code())
        port, token = int(self._store.get("remote_port")), self._store.get("remote_token")
        try:
            address = lan_address()
            old = self._remote
            if not (old and old.running and (old.host, old.port, old.token) == (address, port, token)):
                self._stop_remote()
                remote = Remote(token, self._control.received.emit)
                remote.start(port, address)
                self._remote = remote
        except OSError as error:
            self._stop_remote()
            self.settings.show_remote(None)
            warn(self, "The remote control could not start. Check that this PC is connected to your network, or choose "
                       f"another remote port in Settings.\n\n{error}")
            return
        self.settings.show_remote(self._remote.url, self._remote.origin, token)
        self._publish()

    def _stop_remote(self) -> None:
        if self._remote:
            self._remote.stop()
            self._remote = None

    def closeEvent(self, event) -> None:
        self._stop_overlay()
        self._stop_remote()
        super().closeEvent(event)
