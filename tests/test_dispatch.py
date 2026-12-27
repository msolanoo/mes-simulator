import pytest

from fabsim import queries
from fabsim.dispatch import is_urgent, rank
from fabsim.settings import SMALL_FACTORY, TIMER_URGENT_MIN, Settings
from fabsim.simulate import simulate


class Lines:
    """Follows the events in order and knows which lots are waiting for a tool, and who goes first."""

    def __init__(self, db):
        self.lots = {r["id"]: r for r in db.execute("SELECT l.id, l.name, l.is_hot, l.due_min, p.name product FROM lot l"
                                                    " JOIN route r ON r.id = l.route_id JOIN product p ON p.id = r.product_id")}
        self.ops = {r["id"]: r for r in db.execute("SELECT o.id, o.max_queue_min, g.name tool_group FROM operation o"
                                                   " LEFT JOIN tool_group g ON g.id = o.tool_group_id")}
        used = queries.run_settings(db)
        self.protected, self.timers_first = used["priority_product"], used["queue_limits"] and used["timers_first"]
        self.visit, self.waiting = {}, set()        # each lot's latest operation and when it queued; lots waiting now

    def apply(self, event):
        if event["kind"] == "queue":
            self.visit[event["lot_id"]] = self.ops[event["operation_id"]], event["at_min"]
            self.waiting.add(event["lot_id"])
        else:
            self.waiting.discard(event["lot_id"])

    def rank(self, lot_id, now):
        lot, (op, queued) = self.lots[lot_id], self.visit[lot_id]
        urgent = self.timers_first and is_urgent(op["max_queue_min"], queued, now)
        return rank(bool(lot["is_hot"]), lot["product"] == self.protected, lot["due_min"], lot_id,
                    queued + op["max_queue_min"] if urgent else None)


def test_the_order_is_timers_hot_priority_due():
    late_timer, soon_timer = rank(False, False, 900, 1, expires_min=60), rank(False, False, 900, 2, expires_min=50)
    hot, protected, early, late = rank(True, False, 900, 3), rank(False, True, 900, 4), rank(False, False, 100, 5), rank(False, False, 900, 6)
    assert sorted([late, early, protected, hot, late_timer, soon_timer]) == [soon_timer, late_timer, hot, protected, early, late]


def test_a_timer_is_urgent_only_in_its_last_stretch():
    assert not is_urgent(None, 0, 9999)
    assert not is_urgent(180, 100, 279 - TIMER_URGENT_MIN)
    assert is_urgent(180, 100, 280 - TIMER_URGENT_MIN)


@pytest.mark.parametrize("timers_first", [True, False])
def test_the_next_lot_is_always_the_first_in_line(timers_first):
    """Follow the events and check every choice against the lots that were waiting for the same tools."""
    settings = Settings(**SMALL_FACTORY, days=60, people_needed=False, timers_first=timers_first, priority_product="Thistle")
    db = simulate(":memory:", settings)
    lines, starts, jumped = Lines(db), 0, 0
    for event in db.execute("SELECT * FROM event ORDER BY id").fetchall():
        at, lot = event["at_min"], event["lot_id"]
        if event["kind"] == "start":
            starts += 1
            group = lines.visit[lot][0]["tool_group"]

            def turning_urgent(x):
                op, queued = lines.visit[x]
                return op["max_queue_min"] is not None and abs(at - queued - op["max_queue_min"] + TIMER_URGENT_MIN) < 0.05

            others = [x for x in lines.waiting if x != lot and lines.visit[x][0]["tool_group"] == group
                      and lines.visit[x][1] < at - 0.05 and not turning_urgent(x)]     # skip ties within the rounding of the times
            if not turning_urgent(lot):
                mine = lines.rank(lot, at)
                assert all(mine < lines.rank(x, at) for x in others)
                jumped += mine[0] is False and any(lines.lots[x]["is_hot"] and not lines.lots[lot]["is_hot"] for x in others)
        lines.apply(event)
    assert starts
    assert bool(jumped) == timers_first


def test_timers_first_saves_lots_from_running_out():
    off, on = (queries.get_run_summary(simulate(":memory:", Settings(days=40, timers_first=f)))["queue_limits_missed"] for f in (False, True))
    assert on < off


def test_a_lot_that_misses_the_expose_timer_is_coated_again():
    db = simulate(":memory:", Settings(**SMALL_FACTORY, days=60))
    after = db.execute("""
        WITH e AS (SELECT *, LEAD(operation_id) OVER (PARTITION BY lot_id ORDER BY id) next_op FROM event WHERE lot_id IS NOT NULL)
        SELECT DISTINCT o.name, n.name FROM e JOIN operation o ON o.id = e.operation_id JOIN operation n ON n.id = e.next_op
        WHERE e.kind = 'queue_limit'""").fetchall()
    pairs = {(a.split(",")[0], b.split(",")[0]) for a, b in after}
    assert ("Expose pattern", "Coat resist") in pairs and pairs <= {("Expose pattern", "Coat resist"), ("Deposit film", "Clean")}


@pytest.fixture(scope="module")
def busy(tmp_path_factory):
    """A run that stops while an exposure line has timers running."""
    path = tmp_path_factory.mktemp("busy") / "fab.db"
    for days in range(5, 40):
        simulate(path, Settings(**SMALL_FACTORY, days=days)).close()
        with queries.connect(path) as db:
            if any(g["timers_running"] for g in queries.get_tool_status(db, "Exposure")["groups"]):
                return path
    pytest.fail("no run had a timer running")


def test_the_timers_now_running_can_be_read(busy):
    with queries.connect(busy) as db:
        now = queries.clock(db)
        group, = queries.get_tool_status(db, "Exposure")["groups"]
        for t in group["timers_running"]:
            assert 0 <= t["hours_left"] <= 3
            assert t["goes_first_because_of_it"] == (t["hours_left"] <= TIMER_URGENT_MIN / 60)
            assert queries.get_lot(db, t["lot"])["timer"] == {k: t[k] for k in ("must_start_by_h", "hours_left", "goes_first_because_of_it")}
        lines = Lines(db)
        for event in db.execute("SELECT * FROM event ORDER BY id"):
            lines.apply(event)
        line = sorted((x for x in lines.waiting if lines.visit[x][0]["tool_group"] == "Exposure"), key=lambda x: lines.rank(x, now))
        assert group["lots_waiting_next_first"] == [lines.lots[x]["name"] for x in line]


def test_routes_show_the_timers(busy):
    with queries.connect(busy) as db:
        steps = queries.get_routes(db, "Bluebird")["products"][0]["route"]
    assert {s["name"]: s["must_start_within_h"] for s in steps if s["must_start_within_h"]} == {"Deposit film": 4, "Expose pattern": 3}
