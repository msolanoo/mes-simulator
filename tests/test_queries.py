import sqlite3

import pytest

from fabsim import queries
from fabsim.settings import SMALL_FACTORY, Settings
from fabsim.simulate import simulate


def make(path, days=None, seed=42):
    simulate(path, Settings(days=days, seed=seed, **SMALL_FACTORY)).close()
    return path


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    return make(tmp_path_factory.mktemp("live") / "fab.db", days=4)


def test_the_database_cannot_be_written(live):
    with queries.connect(live) as db, pytest.raises(sqlite3.OperationalError, match="readonly"):
        db.execute("DELETE FROM lot")


@pytest.mark.parametrize("seed,days", [(1, None), (2, 3), (42, 4), (42, None)])
def test_every_hour_is_accounted_for(tmp_path, seed, days):
    with queries.connect(make(tmp_path / "f.db", days, seed)) as db:
        for x in queries.list_lots(db, limit=200)["lots"]:
            if x["state"] == "not_released":
                continue
            lot = queries.get_lot(db, x["lot"])
            assert sum(lot["time_spent"]["hours"].values()) == pytest.approx(lot["hours_in_factory"], abs=0.05)


def test_late_lots_match_the_due_dates(live):
    with queries.connect(live) as db:
        expected = {r[0] for r in db.execute("""
            SELECT l.name FROM lot l LEFT JOIN event e ON e.lot_id = l.id AND e.kind = 'complete'
            WHERE l.state != 'scrapped' AND l.release_min <= 5760 AND COALESCE(e.at_min, 5760) > l.due_min""")}
        got = queries.list_lots(db, late_only=True, limit=200)["lots"]
    assert expected and {x["lot"] for x in got} == expected
    assert [x["hours_late"] for x in got] == sorted((x["hours_late"] for x in got), reverse=True)


def test_views_of_the_factory_agree(live):
    with queries.connect(live) as db:
        wip = queries.get_wip_by_operation(db)
        lots = queries.list_lots(db, limit=200)["lots"]
        groups = queries.get_tool_status(db)["groups"]
    active = {x["lot"] for x in lots if x["state"] not in ("complete", "scrapped", "not_released")}
    assert {n for s in wip["steps"] for n in s["lots"]} == active
    on_tools = [t["lot"] for g in groups for t in g["tools"] if t["lot"]]
    waiting = [n for g in groups for n in g["lots_waiting_next_first"]]
    held = [x["lot"] for x in lots if x["state"] == "on_hold"]
    assert sorted(on_tools + waiting + held) == sorted(active)


def test_history_and_forgiving_names(live):
    with queries.connect(live) as db:
        h = queries.get_lot_history(db, " lot-001 ", limit=3)
        groups = queries.get_tool_status(db, "exposure")["groups"]
    assert h["lot"] == "LOT-001" and len(h["events"]) == 3 < h["total_events"]
    assert [g["tool_group"] for g in groups] == ["Exposure"]


@pytest.mark.parametrize("question,name,says", [
    (queries.get_lot, "LOT-999", "No lot named"), (queries.get_lot, "x' OR 1=1 --", "No lot named"),
    (queries.get_tool_status, "Lasers", "Groups: Cleaning"),
])
def test_bad_questions_get_a_clear_answer(live, question, name, says):
    with queries.connect(live) as db, pytest.raises(queries.NotFound, match=says):
        question(db, name)


def test_missing_database_says_what_to_do(tmp_path):
    with pytest.raises(queries.NotFound, match="fabsim.simulate"):
        queries.connect(tmp_path / "none.db")
