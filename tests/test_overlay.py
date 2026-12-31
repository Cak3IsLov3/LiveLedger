import json
import socket
from decimal import Decimal as D
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

from liveledger.core.show import LiveItem, LiveState
from liveledger.overlay.server import Overlay, overlay_data

ITEMS = [LiveItem(n, f"Card {n}", D("41.17"), D("52.23"), D("63.31")) for n in range(1, 5)]


def state(current=0, goal="0", hours=None):
    sold = LiveItem(9, "Sold card", D(10), D(1), D(1), "sold", D("77.77"), D("7.77"), sold=1)  # profit 60.00
    return LiveState([sold, *ITEMS], None if hours else ITEMS[current], D(goal), "EUR", hours, True, False)


@pytest.fixture
def overlay(tmp_path):
    overlay = Overlay(tmp_path / "overlay.css")
    overlay.start(0)
    yield overlay
    overlay.stop()


def client(overlay, origin=None):
    return connect(f"ws://127.0.0.1:{overlay.port}/ws", origin=origin or f"http://127.0.0.1:{overlay.port}", proxy=None)


def get(overlay, path="/", **headers):
    with urlopen(Request(f"http://127.0.0.1:{overlay.port}{path}", headers=headers), timeout=5) as answer:
        return answer.read().decode()


def test_state_change_reaches_every_client(overlay):
    with client(overlay) as first, client(overlay) as second:
        for c in (first, second):
            assert json.loads(c.recv(timeout=5))["live"] is False
        overlay.publish(state(goal="80"))
        for c in (first, second):
            assert json.loads(c.recv(timeout=5)) == {
                "live": True, "current": "Card 1", "next": ["Card 2", "Card 3"], "goal": 75,
            }
        overlay.publish(state(current=1))
        assert json.loads(first.recv(timeout=5))["current"] == "Card 2"
    with client(overlay) as late:  # OBS opened after the show started
        assert json.loads(late.recv(timeout=5))["current"] == "Card 2"


def test_viewers_never_get_amounts():
    text = json.dumps(overlay_data(state(goal="80")))
    assert not any(amount in text for amount in ("41.17", "52.23", "63.31", "77.77", "7.77", "60", "80"))


@pytest.mark.parametrize("goal, bar", [("0", None), ("30", 100), ("120", 50)])
def test_goal_bar(goal, bar):
    assert overlay_data(state(goal=goal))["goal"] == bar


def test_ended_show_is_hidden():
    assert overlay_data(state(hours=D(2)))["live"] is False


def test_binds_to_this_pc_only(overlay):
    with socket.socket() as other:  # another local address reaches nothing
        other.settimeout(1)
        assert other.connect_ex(("127.0.0.2", overlay.port)) != 0


def test_other_websites_are_refused(overlay):
    for origin in ("https://evil.example", "null"):
        with pytest.raises(InvalidStatus):
            client(overlay, origin)
    with pytest.raises(HTTPError):
        get(overlay, Host="evil.example")


def test_page_and_edited_style(overlay, tmp_path):
    assert "LiveLedger overlay" in get(overlay)
    assert "orientation: portrait" in get(overlay, "/overlay.css")
    (tmp_path / "overlay.css").write_text("body { color: red }")
    assert get(overlay, "/overlay.css") == "body { color: red }"
    Overlay(tmp_path / "overlay.css")  # a new start keeps your style
    assert get(overlay, "/overlay.css") == "body { color: red }"


def test_taken_port_and_restart(overlay, tmp_path):
    second = Overlay(tmp_path / "overlay.css")
    with pytest.raises(OSError):
        second.start(overlay.port)
    assert not second.running
    port = overlay.port
    with client(overlay):  # an open client does not block the stop
        overlay.stop()
    assert not overlay.running
    overlay.start(port)
    assert overlay.running
