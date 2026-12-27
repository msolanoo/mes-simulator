import math

import pytest

from fabsim.queries import waits
from fabsim.settings import SMALL_FACTORY, Settings
from fabsim.simulate import LOAD_MIN, finished, people_waits, simulate, counts


def run(seed=42, days=None, **settings):
    return simulate(":memory:", Settings(seed=seed, days=days, **settings))


def small(days, exposure):
    return run(days=days, **SMALL_FACTORY | {"tools": SMALL_FACTORY["tools"] | {"Exposure": exposure}})


def rows(db, sql):
    return [tuple(r) for r in db.execute(sql)]


@pytest.fixture(scope="module", params=[1, 7, 42])
def db(request):
    return run(request.param)


def test_every_lot_ends(db):
    assert {s for s, in rows(db, "SELECT DISTINCT state FROM lot")} <= {"complete", "scrapped"}
    assert rows(db, "SELECT COUNT(*) FROM hold WHERE outcome IS NULL") == [(0,)]


def test_completed_lots_did_every_tool_step(db):
    for n, needed in rows(db, "SELECT COUNT(DISTINCT e.operation_id), (SELECT COUNT(tool_group_id) FROM operation o"
                       " WHERE o.route_id = l.route_id) FROM lot l JOIN event e ON e.lot_id = l.id"
                       " AND e.kind = 'finish' WHERE l.state = 'complete' GROUP BY l.id"):
        assert n == needed


def test_a_tool_runs_one_lot_at_a_time_and_only_when_up(db):
    allowed = {None: {"start", "needs_person"}, "needs_person": {"start", "needs_person"}, "start": {"finish", "tool_down"}, "tool_down": {"tool_up"},
               "tool_up": {"finish", "tool_down"}, "finish": {"start", "needs_person"}}
    allowed = {k: v | {"pm_start"} if k in (None, "needs_person", "finish") else v for k, v in allowed.items()}
    allowed |= {"pm_start": {"pm_end"}, "pm_end": {"start", "needs_person", "pm_start"}}
    last = {}
    for tool, lot, kind in rows(db, "SELECT tool_id, lot_id, kind FROM event WHERE tool_id IS NOT NULL ORDER BY id"):
        before, owner = last.get(tool, (None, None))
        assert kind in allowed[before]
        assert kind in ("start", "needs_person", "pm_start") or lot == owner
        last[tool] = (kind, lot)


@pytest.mark.parametrize("count", [1, 2, 3])
def test_a_group_works_on_as_many_lots_at_once_as_it_has_tools(count):
    on, most = {}, 0
    for tool, lot, kind in rows(small(30, count), "SELECT e.tool_id, e.lot_id, e.kind FROM event e"
                                " JOIN tool t ON t.id = e.tool_id WHERE t.name LIKE 'Exposure%' AND e.kind IN ('start', 'finish') ORDER BY e.id"):
        if kind == "start":
            on[tool] = lot
        else:
            del on[tool]
        assert len(set(on.values())) == len(on)           # each tool has its own lot
        most = max(most, len(on))
    assert most == count


def test_more_exposure_tools_shorten_the_wait():
    one, two = (dict(tuple(r) for r in waits(small(60, n)))["Exposure"] for n in (1, 2))
    assert two < one / 2


def test_tool_counts_from_the_command_line():
    assert counts("exposure=3, Testing=1") == {"Exposure": 3, "Testing": 1}


@pytest.mark.parametrize("layers", [1, 20])
def test_lots_ship_after_every_layer(layers):
    db = run(days=25, layers={"Thistle": layers}, tools={g: 40 for g in ("Exposure", "Coating", "Testing")})
    done = rows(db, "SELECT COUNT(DISTINCT o.layer) FROM lot l JOIN event e ON e.lot_id = l.id AND e.kind = 'finish'"
                    " JOIN operation o ON o.id = e.operation_id WHERE l.route_id = 3 AND l.state = 'complete' GROUP BY l.id")
    assert done and set(done) == {(layers,)}


def test_every_tool_gets_its_maintenance_on_schedule():
    db = run(days=45)
    plan = {t: (every, first) for t, every, first in rows(db, "SELECT tool_id, every_min, first_due_min FROM pm_plan")}
    assert len(plan) == 72 and {every for every, _ in plan.values()} == {14 * 1440}
    # the longest a tool can be held up is by the lot on it, with its breakdowns
    done = rows(db, "SELECT s.tool_id, s.detail, s.at_min, (SELECT MIN(at_min) FROM event x WHERE x.tool_id = s.tool_id AND x.id > s.id)"
                    " FROM event s WHERE s.kind = 'pm_start' ORDER BY s.id")
    dues = {t: [] for t in plan}
    for tool, due, start, end in done:
        dues[tool].append(float(due))
        assert start >= float(due) - 0.1
        assert end is None or end - start == pytest.approx(60, abs=0.02)
    for tool, (every, first) in plan.items():
        assert dues[tool] == pytest.approx([first + i * every for i in range(len(dues[tool]))])
        assert len(dues[tool]) >= 3 or first + 2 * every > 44 * 1440


def test_no_lot_runs_after_its_queue_limit(db):
    slow = rows(db, """
        WITH e AS (SELECT *, LAG(at_min) OVER (PARTITION BY lot_id ORDER BY id) queued FROM event
                   WHERE lot_id IS NOT NULL AND kind != 'needs_person')
        SELECT 1 FROM e JOIN operation o ON o.id = e.operation_id
        WHERE e.kind = 'start' AND e.at_min - queued > o.max_queue_min + 0.02""")
    assert slow == []


def test_rework_goes_back_to_coating(db):
    after = rows(db, """
        WITH e AS (SELECT *, LEAD(operation_id) OVER (PARTITION BY lot_id ORDER BY id) next_op FROM event WHERE lot_id IS NOT NULL)
        SELECT DISTINCT o.name FROM e JOIN operation o ON o.id = e.next_op WHERE e.kind = 'hold_end' AND e.detail = 'rework'""")
    assert {n.split(",")[0] for n, in after} <= {"Coat resist"}


def test_same_seed_same_run():
    sql = "SELECT * FROM event"
    assert rows(run(5), sql) == rows(run(5), sql)
    assert rows(run(5), sql) != rows(run(6), sql)


def test_hot_lots_are_faster():
    lots = [r for s in range(10) for r in finished(run(s))]
    days = lambda hot: [r[2] for r in lots if r[1] == hot]
    assert sum(days(1)) / len(days(1)) < sum(days(0)) / len(days(0))


def test_stopping_early_leaves_work_in_progress():
    db = run(days=3)
    assert rows(db, "SELECT MAX(at_min) FROM event") == [(4320,)]
    assert rows(db, "SELECT COUNT(*) FROM lot WHERE state NOT IN ('complete', 'scrapped')")[0][0] > 0


def test_every_start_has_a_free_person(db):
    """At any start, the people loading lots never exceed the people on duty."""
    people, loading = 0, []
    for at, kind, detail in rows(db, "SELECT at_min, kind, detail FROM event WHERE kind IN ('shift', 'start') ORDER BY id"):
        if kind == "shift":
            people = int(detail.split(": ")[1].split()[0])
            continue
        loading = [end for end in loading if end > at + 0.01] + [at + LOAD_MIN]
        assert len(loading) <= people


def test_nothing_starts_during_a_shift_change(db):
    for at, in rows(db, "SELECT at_min FROM event WHERE kind = 'start'"):
        assert not any(h * 60 < at % 1440 < (h + 0.5) * 60 - 0.01 for h in (6, 18))


def test_nights_leave_more_tools_waiting_for_people():
    waits = [people_waits(run(s)) for s in range(10)]
    assert sum(w[1] for w in waits) > sum(w[0] for w in waits)


@pytest.mark.parametrize("switch,gone", [
    ({"people_needed": False}, ("shift", "needs_person")), ({"breakdowns": "off"}, ("tool_down",)), ({"maintenance": False}, ("pm_start",)),
    ({"failed_checks": False}, ("hold", "scrap")), ({"queue_limits": False}, ("queue_limit",)),
])
def test_each_switch_turns_its_trouble_off(switch, gone):
    kinds = {k for k, in rows(run(days=20, **switch), "SELECT DISTINCT kind FROM event")}
    assert not kinds & set(gone) and "complete" in kinds


def test_a_perfect_factory_is_never_late_when_not_overloaded():
    db = run(days=30, **SMALL_FACTORY | {"demand": {"Bluebird": 700_000, "Marigold": 270_000, "Thistle": 60_000}}, people_needed=False, breakdowns="off", failed_checks=False,
             queue_limits=False, hot_lots=False)
    assert not any(r[3] > 0 for r in finished(db))


def test_the_factory_keeps_starting_lots_for_the_whole_run():
    db = run(days=20)
    assert rows(db, "SELECT COUNT(*) FROM lot") == [(math.ceil(20 * Settings().starts_per_day),)]
    assert rows(db, "SELECT MAX(at_min) > 19 * 1440 FROM event WHERE kind = 'release'") == [(1,)]


@pytest.mark.parametrize("bad", [{"days": 366}, {"days": 0}, {"night_people": 0}, {"breakdowns": "lots"},
                                 {"demand": {"Bluebird": 5}}, {"demand": {"Bluebird": 9e7, "Marigold": 0, "Thistle": 0}}, {"priority_product": "Gold"}, {"hot_lots": 1}, {"tools": {"Exposure": 0}}, {"tools": {"Exposure": 1.5}}, {"tools": {"Lasers": 1}}, {"tools": 2}, {"layers": {"Bluebird": 0}}, {"layers": {"Bluebird": 21}}, {"layers": {"Bluebird": 2.5}}, {"layers": {"Bluebird": float("nan")}}, {"layers": {"Gold": 2}}, {"layers": 3}, {"seed": 1.5}])
def test_impossible_settings_are_refused(bad):
    with pytest.raises(ValueError):
        Settings(**bad)
