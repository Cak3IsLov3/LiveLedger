import json
import re
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal as D
from urllib.request import urlopen

import pytest
from PySide6.QtWidgets import QMessageBox
from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.sync.client import connect

from liveledger.data.models import Card
from liveledger.data.store import Store
from liveledger.overlay import remote as remote_module
from liveledger.overlay.remote import Remote
from liveledger.ui.main_window import MainWindow


@pytest.fixture
def remote():
    seen = []
    remote = Remote("secret", lambda message, reply: (seen.append(message), reply({"done": True})))
    remote.seen = seen
    remote.start(0)
    yield remote
    remote.stop()


def client(remote, origin=None):
    address = f"127.0.0.1:{remote.port}"
    return connect(f"ws://{address}/ws", origin=origin or f"http://{address}", proxy=None)


def read(connection):
    return json.loads(connection.recv(timeout=5))


@pytest.mark.parametrize("hello", ['{"token": "wrong"}', '{"action": "undo"}', "[]", '{"token": 5}', "no json", '{"token": "é"}'])
def test_nothing_without_the_code(remote, hello):
    remote.send({"live": True, "profit": "123"})
    with client(remote) as c:
        c.send(hello)
        c_error = pytest.raises(ConnectionClosed, c.recv, timeout=5)
        assert c_error.value.rcvd.code in (1003, 1008)
    assert remote.seen == []


def test_code_gives_state_updates_and_answers(remote):
    with client(remote) as c:
        c.send('{"token": "secret"}')
        assert read(c) == {"state": {"live": False}}
        remote.send({"live": True})
        assert read(c) == {"state": {"live": True}}
        c.send('{"action": "undo"}')
        assert read(c) == {"answer": {"done": True}}
    assert remote.seen == [{"action": "undo"}]


def test_other_websites_and_big_messages_are_refused(remote):
    with pytest.raises(InvalidStatus):
        client(remote, "https://evil.example")
    with client(remote) as c:
        c.send(json.dumps({"token": "x" * 5000}))
        with pytest.raises(ConnectionClosed):
            c.recv(timeout=5)


def test_the_page_holds_no_code_and_the_log_neither(remote, caplog):
    caplog.set_level("INFO")
    assert re.fullmatch(r"http://127\.0\.0\.1:\d+/\?code=secret", remote.url)
    with urlopen(remote.url, timeout=5) as page:
        assert page.headers["X-Frame-Options"] == "DENY" and "secret" not in page.read().decode()
    assert "code in the address: True" in caplog.text and "secret" not in caplog.text


def test_busy_app_gives_a_message(monkeypatch):
    monkeypatch.setattr(remote_module, "ANSWER_SECONDS", 0.3)
    silent = Remote("secret", lambda message, reply: None)
    silent.start(0)
    with client(silent) as c:
        c.send('{"token": "secret"}')
        read(c)
        c.send('{"action": "undo"}')
        assert "busy" in read(c)["answer"]["error"]
    silent.stop()


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(remote_module, "lan_address", lambda: "127.0.0.1")
    monkeypatch.setattr(QMessageBox, "information", lambda *args: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    store = Store(tmp_path)
    store.put("remote_port", str(free_port()))
    for name, quantity in (("Box", 2), ("Card", 1)):
        store.save_card(Card(name=name, cost=D(10), quantity=quantity))
    window = MainWindow(store)
    qtbot.addWidget(window)
    window._lineups.create("Friday")
    window._lineups.add(1, [1, 2])
    yield window
    window.close()
    store.close()


def free_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_actions(window):
    control, lineups = window._control, window._lineups

    def run(action, **more):
        return control.run({"action": action, "version": control.data()["version"], **more})

    assert control.data() == {"live": False}
    with pytest.raises(ValueError, match="No show"):
        control.run({"action": "undo", "version": 0})
    lineups.start(1)
    assert (control.data()["item"]["title"], control.data()["item"]["piece"]) == ("Box", "1 of 2")
    old = control.data()["version"]
    assert "under the floor" in run("sell", price="5")["confirm"]
    assert lineups.state(1).sold == 0
    run("sell", price="5", confirmed=True)
    run("sell", price="20,50")
    assert (lineups.state(1).revenue, control.data()["item"]["title"]) == (D("25.50"), "Card")
    for version in (old, None):  # a double tap
        with pytest.raises(ValueError, match="changed"):
            control.run({"action": "sell", "price": "30", "version": version})
    for bad in ("", "abc", "-5", None, ["1"]):
        with pytest.raises(ValueError):
            run("sell", price=bad)
    with pytest.raises(ValueError, match="Unknown"):
        run("delete")
    run("no_sale")
    assert control.data()["item"] is None
    with pytest.raises(ValueError, match="done"):
        run("sell", price="30")
    run("undo")
    run("redo")
    assert control.data()["item"] is None


def test_from_settings_to_a_sale_on_the_tablet(window, qtbot):
    settings = window.settings
    assert window._remote is None and settings.remote_code.isHidden()
    settings.remote.setChecked(True)
    settings.save()
    assert not settings.remote_code.isHidden() and not settings.remote_code.pixmap().isNull()
    first, code = window._remote.url, window._remote.token
    assert len(code) == 8 and f"{code[:4]}-{code[4:]}" in settings.remote_help.text()
    window._lineups.start(1)
    window.refresh()
    window.live.price.setText("99")

    def tablet():
        with client(window._remote) as c:
            c.send(json.dumps({"token": window._remote.token}))
            state = read(c)["state"]
            c.send(json.dumps({"action": "sell", "price": "30", "version": state["version"]}))
            return [read(c), read(c)]

    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(tablet)
        qtbot.waitUntil(future.done, timeout=8000)
    assert {"answer": {"done": True}} in future.result()
    assert any(m.get("state", {}).get("revenue") == "€30.00" for m in future.result())
    assert window.live.totals["Revenue"].text() == "€30.00"
    assert window.live.price.text() == ""  # typed for the piece that is gone

    settings.renew_code()
    assert window._remote.running and window._remote.url != first
    settings.remote.setChecked(False)
    settings.save()
    assert window._remote is None and settings.remote_code.isHidden()


def test_ports_must_differ(window, monkeypatch):
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: shown.append(args[2]))
    window.settings.inputs["remote_port"].setText("8765")
    window.settings.save()
    assert "different ports" in shown[0]


def test_address_is_in_the_home_network(monkeypatch):
    class Probe:
        def __init__(self, *args): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def connect(self, address): pass
        def getsockname(self): return (self.address, 1)

    monkeypatch.setattr(remote_module.socket, "socket", Probe)
    Probe.address = "192.168.1.20"
    assert remote_module.lan_address() == "192.168.1.20"
    for address in ("8.8.8.8", "127.0.0.1", "169.254.3.4"):
        Probe.address = address
        with pytest.raises(OSError):
            remote_module.lan_address()


def test_port_80_is_left_out_like_browsers_do():
    remote = Remote("secret", lambda message, reply: None)
    remote.host = "127.0.0.1"
    try:
        remote.start(80)
    except OSError:
        pytest.skip("port 80 is in use on this computer")
    try:
        assert remote.url == "http://127.0.0.1/?code=secret"
        with connect("ws://127.0.0.1/ws", origin="http://127.0.0.1", proxy=None) as page:
            page.send(json.dumps({"token": "secret"}))
            assert "state" in json.loads(page.recv(timeout=5))
    finally:
        remote.stop()
