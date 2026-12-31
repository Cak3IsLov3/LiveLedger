from PySide6.QtWidgets import QMainWindow, QTabWidget

from ..data.lineups import Lineups
from ..data.store import Store
from .inventory import InventoryTab
from .lineup import LineupTab
from .live import LiveTab
from .report import ReportTab
from .sales import SalesTab
from .settings import SettingsTab


class MainWindow(QMainWindow):
    def __init__(self, store: Store):
        super().__init__()
        self.setWindowTitle("LiveLedger")
        self.resize(1100, 700)
        lineups = Lineups(store)
        self.inventory, self.sales = InventoryTab(store), SalesTab(store, lineups)
        self.lineup, self.live = LineupTab(store, lineups), LiveTab(lineups)
        self.report, self.settings = ReportTab(store), SettingsTab(store)
        self.tabs = QTabWidget()
        for tab, title in ((self.inventory, "Inventory"), (self.lineup, "Lineup"), (self.live, "Live"),
                           (self.sales, "Import and review"),
                           (self.report, "Report"), (self.settings, "Settings")):
            self.tabs.addTab(tab, title)
        self.setCentralWidget(self.tabs)
        for tab in (self.lineup, self.live, self.sales, self.settings):
            tab.changed.connect(self.refresh)
        self.lineup.started.connect(lambda: self.tabs.setCurrentWidget(self.live))
        self.tabs.currentChanged.connect(lambda _: self.tabs.currentWidget().refresh())
        self.refresh()
        if lineups.running() is not None:  # the app was closed or crashed during a show
            self.tabs.setCurrentWidget(self.live)

    def refresh(self) -> None:
        for tab in (self.inventory, self.lineup, self.live, self.sales, self.report, self.settings):
            tab.refresh()
