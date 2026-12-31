from PySide6.QtWidgets import QMainWindow, QTabWidget

from ..data.store import Store
from .inventory import InventoryTab
from .report import ReportTab
from .sales import SalesTab
from .settings import SettingsTab


class MainWindow(QMainWindow):
    def __init__(self, store: Store):
        super().__init__()
        self.setWindowTitle("LiveLedger")
        self.resize(1100, 700)
        self.inventory, self.sales = InventoryTab(store), SalesTab(store)
        self.report, self.settings = ReportTab(store), SettingsTab(store)
        self.tabs = QTabWidget()
        for tab, title in ((self.inventory, "Inventory"), (self.sales, "Import and review"),
                           (self.report, "Report"), (self.settings, "Settings")):
            self.tabs.addTab(tab, title)
        self.setCentralWidget(self.tabs)
        self.sales.changed.connect(self.refresh)
        self.settings.changed.connect(self.refresh)
        self.tabs.currentChanged.connect(lambda _: self.tabs.currentWidget().refresh())
        self.refresh()

    def refresh(self) -> None:
        for tab in (self.inventory, self.sales, self.report, self.settings):
            tab.refresh()
