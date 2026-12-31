from datetime import date
from decimal import Decimal as D

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from liveledger.core.events import Event, active, redo_target, undo_target
from liveledger.core.importer import REPORT_FIELDS, guess_mapping, read_csv
from liveledger.core.show import replay
from liveledger.data.lineups import Lineups
from liveledger.data.models import Card
from liveledger.data.store import Store


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path)
    for name in "ABC":
        store.save_card(Card(name=name, item_id=f"X-{name}1", cost=D(10)))
    yield store
    store.close()


@pytest.fixture
def lineups(store):
    lineups = Lineups(store)
    lineups.create("Friday")
    lineups.add(1, [1, 2, 3])
    return lineups


def statuses(store):
    return [card.status for card in store.cards()]


def test_undo_of_undo():
    log = [Event(1, "start", ""), Event(2, "sold", ""), Event(3, "undo", "", {"target": 2})]
    assert [e.id for e in active(log)] == [1, 3]
    assert (undo_target(log), redo_target(log)) == (None, 3)
    log.append(Event(4, "undo", "", {"target": 3}))
    assert [e.id for e in active(log)] == [1, 2, 4]
    assert undo_target(log) == 2


def test_plan_order_prices_and_warning(store, lineups):
    lineups.move(1, 3, -1)
    lineups.move(1, 1, -1)  # already first
    assert [p.card.id for p in lineups.planned(1)] == [1, 3, 2]
    assert not any(p.under_floor for p in lineups.planned(1))  # starts at the floor
    lineups.set_start_price(1, 3, D(1))
    assert [p.under_floor for p in lineups.planned(1)] == [False, True, False]
    lineups.remove(1, 2)
    assert statuses(store) == ["in lineup", "in stock", "in lineup"]


def test_card_is_in_one_lineup_only(store, lineups):
    other = lineups.create("Saturday")
    with pytest.raises(ValueError, match="in lineup"):
        lineups.add(other, [1])
    with pytest.raises(ValueError, match="in a lineup"):
        store.delete_card(1)
    lineups.delete(1)
    lineups.add(other, [1])


def test_live_show(store, lineups):
    lineups.set_goal(1, D(50))
    lineups.start(1)
    state = lineups.state(1)
    assert (state.current.card_id, [i.card_id for i in state.upcoming], state.goal) == (1, [2, 3], D(50))
    lineups.sell(1, 1, D(30))
    state = lineups.state(1)
    # 30 * 6.67% = 2.00; 33.50 * 2.42% + 0.25 = 1.06; + 21% VAT
    assert (state.revenue, state.fees, state.profit) == (D(30), D("3.70"), D("16.30"))
    lineups.select(1, 3)
    assert lineups.state(1).current.card_id == 3
    lineups.no_sale(1, 3)
    assert lineups.state(1).current.card_id == 2  # back to the skipped card
    lineups.select(1, 3)  # put up again
    assert lineups.state(1).current.card_id == 3
    with pytest.raises(ValueError, match="already"):
        lineups.sell(1, 1, D(5))
    with pytest.raises(ValueError, match="already sold"):
        lineups.select(1, 1)
    with pytest.raises(ValueError, match="fixed"):
        lineups.remove(1, 2)


def test_undo_and_redo(lineups):
    lineups.start(1)
    lineups.sell(1, 1, D(30))
    sold = lineups.state(1)
    lineups.undo(1)
    assert lineups.state(1).revenue == 0
    lineups.redo(1)
    assert lineups.state(1) == sold  # so a second redo is not possible
    lineups.undo(1)
    lineups.no_sale(1, 1)
    with pytest.raises(ValueError, match="redo"):
        lineups.redo(1)


def test_show_survives_a_crash(store, lineups, tmp_path):
    lineups.start(1)
    lineups.sell(1, 1, D(30))
    lineups.no_sale(1, 2)
    before = lineups.state(1)
    again = Lineups(Store(tmp_path))  # the first store was never closed
    assert again.running() == 1
    assert again.state(1) == before
    again._store.close()


def test_running_show_ignores_later_changes(store, lineups):
    lineups.start(1)
    before = lineups.state(1)
    card = store.cards()[0]
    card.cost = D(99)
    store.save_card(card)
    store.put("margin_pct", "50")
    assert lineups.state(1) == before


def test_end_frees_unsold_cards_and_undo_takes_them_back(store, lineups):
    lineups.start(1)
    lineups.sell(1, 1, D(30))
    lineups.end(1)
    assert lineups.running() is None
    assert statuses(store) == ["in lineup", "in stock", "in stock"]
    lineups.undo(1)
    assert statuses(store) == ["in lineup"] * 3
    lineups.redo(1)
    assert lineups.state(1).ended

    other = lineups.create("Saturday")
    lineups.add(other, [2])
    with pytest.raises(ValueError, match="another lineup"):
        lineups.undo(1)
    assert lineups.state(1).ended  # the refused undo left no event
    lineups.delete(1)
    assert statuses(store) == ["in stock", "in lineup", "in stock"]


def test_one_show_at_a_time(store, lineups):
    lineups.start(1)
    store.save_card(Card(name="D", cost=D(1)))
    other = lineups.create("Saturday")
    with pytest.raises(ValueError, match="Another show"):
        lineups.start(other)
    lineups.end(1)
    with pytest.raises(ValueError, match="Add items"):
        lineups.start(other)


def test_report_gives_sell_through_and_the_final_status(store, lineups):
    lineups.start(1)
    lineups.sell(1, 1, D(30))
    lineups.end(1)
    headers, rows = read_csv(b"title,price,fees\nCard X-A1,30,3\nCard X-B1,20,2\n")
    show = store.import_report(rows, guess_mapping(headers, REPORT_FIELDS), "Friday", date(2026, 11, 14), None, 1).show_id
    assert store.sell_through(show) == (2, 3)
    assert statuses(store) == ["sold", "sold", "in stock"]
    lineups.delete(1)
    assert store.sell_through(show) is None
    assert statuses(store) == ["sold", "sold", "in stock"]


@settings(max_examples=400)
@given(st.lists(st.sampled_from(["sold", "no_sale", "undo", "redo"]), max_size=25))
def test_undoing_everything_gives_the_start_back(actions):
    items = [{"card_id": n, "title": str(n), "cost": "1", "start_price": "1", "floor": "1"} for n in range(30)]
    log = [Event(1, "start", "2026-01-01T00:00:00+00:00", {"goal": "0", "currency": "EUR", "items": items})]

    def add(kind, data):
        log.append(Event(len(log) + 1, kind, "", data))

    done, undone = [], []  # a plain undo stack to compare with
    for action in actions:
        if action in ("undo", "redo"):
            target = (undo_target if action == "undo" else redo_target)(log)
            source, goal = (done, undone) if action == "undo" else (undone, done)
            assert (target is None) == (not source)
            if target is not None:
                add("undo", {"target": target})
                goal.append(source.pop())
        else:
            card_id = replay(log).current.card_id
            add(action, {"card_id": card_id, "price": "5", "fee": "1"})
            done.append((card_id, action.replace("_", " ")))
            undone = []
        assert [(i.card_id, i.status) for i in replay(log).items if i.status != "waiting"] == sorted(done)
