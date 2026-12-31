"""Carries out what the tablet asks, on the app's own thread."""

from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, Signal

from ..data.lineups import Lineups
from .common import read_amount, show_money
from .live import floor_question


class RemoteControl(QObject):
    changed = Signal()
    received = Signal(object, object)  # message and reply, sent from the server's thread

    def __init__(self, lineups: Lineups):
        super().__init__()
        self._lineups = lineups
        self.received.connect(self._answer, Qt.ConnectionType.QueuedConnection)

    def data(self) -> dict:
        lineup_id = self._lineups.running()
        if lineup_id is None:
            return {"live": False}
        state = self._lineups.state(lineup_id)

        def money(amount):
            return "not reachable" if amount is None else show_money(amount, state.currency)

        item = state.current
        return {
            "live": True, "version": self._lineups.version(lineup_id),
            "item": item and {
                "title": item.title, "floor": money(item.floor), "start": money(item.start_price),
                "piece": f"{item.sold + 1} of {item.quantity}" if item.quantity > 1 else "",
            },
            "next": [upcoming.title for upcoming in state.upcoming[:3]],
            "profit": money(state.profit), "revenue": money(state.revenue), "sold": f"{state.sold} of {state.planned}",
            "goal": max(0, min(100, int(state.profit / state.goal * 100))) if state.goal > 0 else None,
            "can_undo": state.can_undo, "can_redo": state.can_redo,
        }

    def _answer(self, message: dict, reply: Callable[[dict], None]) -> None:
        try:
            reply(self.run(message))
        except ValueError as error:
            reply({"error": str(error)})

    def run(self, message: dict) -> dict:
        lineup_id = self._lineups.running()
        if lineup_id is None:
            raise ValueError("No show is running")
        # A double tap, or a sale on the PC at the same moment, must never count for the next item.
        if message.get("version") != self._lineups.version(lineup_id):
            raise ValueError("The show changed in the meantime. Check the item and try again.")
        action = message.get("action")
        if action in ("undo", "redo"):
            getattr(self._lineups, action)(lineup_id)
        elif action in ("sell", "no_sale"):
            item = self._lineups.state(lineup_id).current
            if item is None:
                raise ValueError("All items are done")
            if action == "no_sale":
                self._lineups.no_sale(lineup_id, item.card_id)
            else:
                text = str(message.get("price", ""))
                price = read_amount(text, "Sold price")
                if (question := floor_question(item, price, text)) and message.get("confirmed") is not True:
                    return {"confirm": question}
                self._lineups.sell(lineup_id, item.card_id, price)
        else:
            raise ValueError("Unknown action")
        self.changed.emit()
        return {"done": True}
