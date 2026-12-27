import pytest

from fabsim import queries
from fabsim.settings import Settings
from fabsim.simulate import simulate


@pytest.fixture(scope="module", params=[3, 42])
def db(request):
    return simulate(":memory:", Settings(days=16, seed=request.param))


def test_every_hour_of_a_tool_is_accounted_for(db):
    for window in ((0, 384), (100, 130.5), (383, 384)):
        for t in queries.get_tool_history(db, "Deposition", *window)["tools"]:
            assert min(t["hours"].values()) >= 0
            assert sum(t["hours"].values()) == pytest.approx(window[1] - window[0], abs=0.04)


def test_a_whole_run_matches_the_events(db):
    h = queries.get_tool_history(db, "Exposure", 0, 384, limit=100_000)
    count = lambda kind: db.execute("SELECT COUNT(*) FROM event e JOIN tool t ON t.id = e.tool_id"
                                    " WHERE t.name LIKE 'Exposure%' AND kind = ?", (kind,)).fetchone()[0]
    assert h["total_runs"] == len(h["runs"]) == count("start")
    assert sum(s["kind"] == "breakdown" for s in h["stops"]) == count("tool_down")
    assert sum(s["kind"] == "maintenance" for s in h["stops"]) == count("pm_start") > 0
    assert all(r["queued_h"] <= r["started_h"] for r in h["runs"])


def test_a_window_shows_only_what_overlaps_it(db):
    h = queries.get_tool_history(db, "exposure 1", 100, 110)
    assert {t["tool"] for t in h["tools"]} == {"Exposure 1"} and h["runs"]
    assert all(r["started_h"] <= 110 and (r["finished_h"] is None or r["finished_h"] >= 100) for r in h["runs"])


def test_lots_that_went_ahead_were_hot_or_due_sooner(db):
    """Lots that queued after this one but started before it had a reason to."""
    waits = [r for r in queries.get_tool_history(db, "Exposure", 0, 384, limit=100_000)["runs"] if not r["hot"]]
    slow = max(waits, key=lambda r: r["started_h"] - r["queued_h"])
    ahead = [r for r in queries.get_tool_history(db, "Exposure", slow["queued_h"], slow["started_h"], limit=500)["runs"]
             if slow["queued_h"] < r["queued_h"] and r["started_h"] < slow["started_h"]]
    assert ahead and all(r["hot"] or r["due_h"] <= slow["due_h"] for r in ahead)


def test_schedule_and_status_agree(db):
    plan = queries.get_maintenance_schedule(db)
    assert (plan["every_days"], plan["hours_each"], len(plan["tools_soonest_first"])) == (14, 1, 72)
    busy = {t["tool"] for t in plan["tools_soonest_first"] if t["in_maintenance_now"]}
    assert busy == {t["tool"] for g in queries.get_tool_status(db)["groups"] for t in g["tools"] if t["state"] == "maintenance"}
    for t in plan["tools_soonest_first"]:
        assert t["overdue"] == (t["next_due_h"] <= plan["now_h"])
        assert t["times_done"] or t["in_maintenance_now"] or t["overdue"] or t["next_due_h"] > 384
    assert queries.get_run_summary(db)["maintenance_done"] == sum(t["times_done"] for t in plan["tools_soonest_first"])


def test_a_run_from_before_maintenance_still_answers():
    db = simulate(":memory:", Settings(days=2, maintenance=False))
    db.execute("DROP TABLE pm_plan")
    plan = queries.get_maintenance_schedule(db)
    assert plan["maintenance_in_this_run"] is False and plan["tools_soonest_first"] == []
    assert queries.get_tool_history(db, "Testing")["runs"]


def test_questions_that_have_no_answer(db):
    with pytest.raises(queries.NotFound, match="Groups: Cleaning"):
        queries.get_tool_history(db, "Laser")
    for window in ((50, 40), (400, 500), (500, None)):
        with pytest.raises(queries.NotFound, match="stretch"):
            queries.get_tool_history(db, "Exposure", *window)
