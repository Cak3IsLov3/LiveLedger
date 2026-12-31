"""Append-only event log. Nothing is ever changed or removed: an undo is an event too."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Event:
    id: int
    kind: str  # start, select, sold, no_sale, end or undo
    at: str  # ISO time, UTC
    data: dict = field(default_factory=dict)


def active(events: list[Event]) -> list[Event]:
    """Events that still count. An undo cancels its target, and undoing that undo brings it back."""
    cancelled: set[int] = set()
    kept = []
    for event in reversed(events):
        if event.id in cancelled:
            continue
        if event.kind == "undo":
            cancelled.add(event.data["target"])
        kept.append(event)
    return kept[::-1]


def undo_target(events: list[Event]) -> int | None:
    """The last action that still counts. The start itself cannot be undone."""
    return next((e.id for e in reversed(active(events)) if e.kind not in ("undo", "start")), None)


def redo_target(events: list[Event]) -> int | None:
    """The last undo of an action, as long as nothing new happened after it. A redo itself is no target."""
    undos = {e.id for e in events if e.kind == "undo"}
    for event in reversed(active(events)):
        if event.kind != "undo":
            return None
        if event.data["target"] not in undos:
            return event.id
    return None
