"""Questions the factory database can answer. Everything here only reads. Times are hours."""
import json
import math
import sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from fabsim.dispatch import is_urgent, rank
from fabsim.settings import QUARTER_DAYS

LOT_STATES = ("not_released", "queued", "running", "on_hold", "in_rework", "complete", "scrapped")


class NotFound(Exception):
    pass


def hours(minutes):
    return None if minutes is None else round(minutes / 60, 2)


def connect(path):
    """Open the file read-only: SQLite itself refuses any write."""
    path = Path(path).resolve()
    if not path.is_file():
        raise NotFound(f"No factory database at {path}. Create one with: python -m fabsim.simulate")
    db = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    return closing(db)


def clock(db):
    now = db.execute("SELECT MAX(at_min) FROM event WHERE kind = 'sim_end'").fetchone()[0]
    if now is None:
        raise NotFound("The factory has not run yet. Run: python -m fabsim.simulate")
    return now


def run_settings(db):
    """The settings of this run. Tool and layer counts come from the factory itself, as older runs did not save them."""
    saved = {k: json.loads(v) for k, v in db.execute("SELECT name, value FROM setting")}
    return saved | {"tools": dict(db.execute("SELECT g.name, COUNT(*) FROM tool t JOIN tool_group g ON g.id = t.tool_group_id"
                                             " GROUP BY g.id ORDER BY g.id").fetchall()),
                    "layers": dict(db.execute("SELECT p.name, MAX(o.layer) FROM operation o JOIN route r ON r.id = o.route_id"
                                              " JOIN product p ON p.id = r.product_id GROUP BY p.id ORDER BY p.id").fetchall())}


LOTS = """
    SELECT l.*, (SELECT MAX(step) FROM operation x WHERE x.route_id = l.route_id) steps_in_route, p.name product, o.name op_name, o.layer, g.name group_name, e.at_min end_min
    FROM lot l JOIN route r ON r.id = l.route_id JOIN product p ON p.id = r.product_id
    JOIN operation o ON o.route_id = l.route_id AND o.step = l.step
    LEFT JOIN tool_group g ON g.id = o.tool_group_id
    LEFT JOIN event e ON e.lot_id = l.id AND e.kind IN ('complete', 'scrap')"""


def summary(lot, now):
    state = "not_released" if lot["release_min"] > now else lot["state"]
    end = now if lot["end_min"] is None else lot["end_min"]
    past_due = end - lot["due_min"]
    return {
        "lot": lot["name"], "product": lot["product"], "state": state, "hot": bool(lot["is_hot"]),
        "step": lot["step"], "steps_in_route": lot["steps_in_route"],
        "step_name": lot["op_name"], "layer": lot["layer"],
        "released_h": hours(lot["release_min"]), "due_h": hours(lot["due_min"]), "ended_h": hours(lot["end_min"]),
        "late": None if state in ("scrapped", "not_released") else past_due > 0,
        "hours_late": hours(past_due) if past_due > 0 and state not in ("scrapped", "not_released") else 0,
    }


def find(db, name):
    lot = db.execute(LOTS + " WHERE l.name = ?", (name.strip().upper(),)).fetchone()
    if lot is None:
        raise NotFound(f"No lot named {name!r}. Names look like LOT-001; list_lots shows them all.")
    return lot


def down_periods(db, now):
    """When each tool group had at least one tool down, as merged (start, end) pairs."""
    raw, since = defaultdict(list), {}
    for e in db.execute("SELECT e.*, t.tool_group_id gid FROM event e JOIN tool t ON t.id = e.tool_id"
                        " WHERE kind IN ('tool_down', 'tool_up') ORDER BY e.id"):
        if e["kind"] == "tool_down":
            since[e["tool_id"]] = (e["gid"], e["at_min"])
        else:
            gid, start = since.pop(e["tool_id"])
            raw[gid].append((start, e["at_min"]))
    for gid, start in since.values():
        raw[gid].append((start, now))
    merged = {}
    for gid, periods in raw.items():
        out = []
        for start, end in sorted(periods):
            if out and start <= out[-1][1]:
                out[-1] = (out[-1][0], max(end, out[-1][1]))
            else:
                out.append((start, end))
        merged[gid] = out
    return merged


def time_spent(db, lot, now):
    """Split every hour since release into processing, repeats, waiting, holds and breakdowns."""
    events = db.execute("""
        SELECT e.*, g.id gid, g.name group_name FROM event e
        LEFT JOIN operation o ON o.id = e.operation_id LEFT JOIN tool_group g ON g.id = o.tool_group_id
        WHERE e.lot_id = ? ORDER BY e.id""", (lot["id"],)).fetchall()
    down = down_periods(db, now)
    total, waiting, blocked, done = defaultdict(float), defaultdict(float), defaultdict(float), set()
    for i, e in enumerate(events):
        start, end = e["at_min"], events[i + 1]["at_min"] if i + 1 < len(events) else now
        if e["kind"] == "queue":
            total["waiting"] += end - start
            waiting[e["group_name"]] += end - start
            blocked[e["group_name"]] += sum(max(0, min(end, b) - max(start, a)) for a, b in down.get(e["gid"], []))
        elif e["kind"] == "needs_person":
            total["waiting_for_a_person"] += end - start
        elif e["kind"] in ("start", "tool_up"):
            total["repeated_processing" if e["operation_id"] in done else "processing"] += end - start
        elif e["kind"] == "tool_down":
            total["stuck_on_broken_tool"] += end - start
        elif e["kind"] == "hold":
            total["on_hold"] += end - start
        elif e["kind"] == "finish":
            done.add(e["operation_id"])
    return {
        "hours": {k: hours(total[k]) for k in
                  ("processing", "waiting", "waiting_for_a_person", "on_hold", "stuck_on_broken_tool", "repeated_processing")},
        "waiting_by_tool_group": [
            {"tool_group": g, "hours": hours(m), "of_which_a_tool_was_down": hours(blocked[g])}
            for g, m in sorted(waiting.items(), key=lambda x: -x[1]) if m >= 0.6],
    }


def waiting_lots(db, now):
    """Lots waiting for a tool or for a person to load it, next first, with the time left on any timer."""
    used, result = run_settings(db), []
    for r in db.execute("""
        SELECT e.kind, g.name tool_group, l.id, l.name lot, l.is_hot, l.due_min, p.name product, o.name step_name, o.max_queue_min,
               (SELECT MAX(at_min) FROM event x WHERE x.lot_id = l.id AND x.kind = 'queue') queued_min
        FROM event e JOIN lot l ON l.id = e.lot_id JOIN route r ON r.id = l.route_id JOIN product p ON p.id = r.product_id
        JOIN operation o ON o.id = e.operation_id JOIN tool_group g ON g.id = o.tool_group_id
        WHERE e.kind IN ('queue', 'needs_person') AND e.id = (SELECT MAX(id) FROM event x WHERE x.lot_id = e.lot_id)"""):
        limit = r["max_queue_min"] if used.get("queue_limits") else None
        expires = None if limit is None else r["queued_min"] + limit
        urgent = bool(used.get("timers_first")) and is_urgent(limit, r["queued_min"], now)
        result.append({"lot": r["lot"], "tool_group": r["tool_group"], "step_name": r["step_name"], "kind": r["kind"],
                       "expires": expires, "urgent": urgent,
                       "rank": rank(r["is_hot"], r["product"] == used.get("priority_product"), r["due_min"], r["id"],
                                    expires if urgent else None)})
    return sorted(result, key=lambda x: x["rank"])


def timer(x, now):
    return {"must_start_by_h": hours(x["expires"]), "hours_left": hours(x["expires"] - now), "goes_first_because_of_it": x["urgent"]}


def get_lot(db, name):
    now, lot = clock(db), find(db, name)
    result = {"now_h": hours(now), **summary(lot, now)}
    if result["state"] == "not_released":
        return result
    end = now if lot["end_min"] is None else lot["end_min"]
    result["hours_in_factory"] = hours(end - lot["release_min"])
    result["hours_allowed"] = hours(lot["due_min"] - lot["release_min"])
    result["time_spent"] = time_spent(db, lot, now)
    result["timer"] = next((timer(x, now) for x in waiting_lots(db, now) if x["lot"] == lot["name"] and x["expires"] is not None), None)
    result["holds"] = [
        {"step_name": h["name"], "reason": h["reason"], "start_h": hours(h["start_min"]),
         "end_h": hours(h["end_min"]), "outcome": h["outcome"] or "still on hold"}
        for h in db.execute("SELECT h.*, o.name FROM hold h JOIN operation o ON o.id = h.operation_id"
                            " WHERE lot_id = ? ORDER BY h.id", (lot["id"],))]
    return result


def list_lots(db, state=None, late_only=False, hot_only=False, product=None, limit=50):
    now = clock(db)
    lots = [summary(lot, now) for lot in db.execute(LOTS + " ORDER BY l.id")]
    lots = [x for x in lots if (state is None or x["state"] == state)
            and (not late_only or x["late"]) and (not hot_only or x["hot"])
            and (product is None or x["product"].lower() == product.strip().lower())]
    if late_only:
        lots.sort(key=lambda x: -x["hours_late"])
    return {"now_h": hours(now), "matching": len(lots), "lots": lots[:limit]}


def get_lot_history(db, name, limit=200):
    now, lot = clock(db), find(db, name)
    rows = db.execute("""
        SELECT e.at_min, e.kind, o.step, o.name step_name, t.name tool, e.detail FROM event e
        LEFT JOIN operation o ON o.id = e.operation_id LEFT JOIN tool t ON t.id = e.tool_id
        WHERE e.lot_id = ? ORDER BY e.id""", (lot["id"],)).fetchall()
    events = [{"at_h": hours(r["at_min"]), "event": r["kind"],
               **{k: r[k] for k in ("step", "step_name", "tool", "detail") if r[k] is not None}} for r in rows]
    return {"now_h": hours(now), "lot": lot["name"], "total_events": len(events), "events": events[-limit:]}


def get_tool_status(db, tool_group=None):
    now = clock(db)
    groups = [r[0] for r in db.execute("SELECT name FROM tool_group ORDER BY id")]
    if tool_group is not None:
        match = [g for g in groups if g.lower() == tool_group.strip().lower()]
        if not match:
            raise NotFound(f"No tool group named {tool_group!r}. Groups: {', '.join(groups)}.")
        groups = match
    down, since = defaultdict(float), {}
    last = {}
    for e in db.execute("SELECT e.*, l.name lot FROM event e JOIN lot l ON l.id = e.lot_id"
                        " WHERE tool_id IS NOT NULL ORDER BY e.id"):
        last[e["tool_id"]] = e
        if e["kind"] == "tool_down":
            since[e["tool_id"]] = e["at_min"]
        elif e["kind"] == "tool_up":
            down[e["tool_id"]] += e["at_min"] - since.pop(e["tool_id"])
    waiting = waiting_lots(db, now)
    result = []
    for g in groups:
        tools = []
        for t in db.execute("SELECT t.* FROM tool t JOIN tool_group g ON g.id = t.tool_group_id"
                            " WHERE g.name = ? ORDER BY t.id", (g,)):
            start = since.get(t["id"])
            tools.append({"tool": t["name"], "state": t["state"],
                          "lot": last[t["id"]]["lot"] if t["state"] not in ("idle", "maintenance") else None,
                          "down_since_h": hours(start),
                          "total_down_h": hours(down[t["id"]] + (now - start if start is not None else 0))})
        result.append({"tool_group": g, "tools": tools, "lots_waiting_next_first": [x["lot"] for x in waiting if x["tool_group"] == g and x["kind"] == "queue"],
                       "timers_running": [{"lot": x["lot"], "step_name": x["step_name"], **timer(x, now)} for x in sorted(
                           (x for x in waiting if x["tool_group"] == g and x["expires"] is not None), key=lambda x: x["expires"])]})
    shift = db.execute("SELECT detail FROM event WHERE kind = 'shift' ORDER BY id DESC LIMIT 1").fetchone()
    return {"now_h": hours(now), "crew": shift[0] if shift else None, "groups": result}


def pick_tools(db, name):
    """The tools meant by a tool's name, a group's name, or nothing (all of them)."""
    tools = db.execute("SELECT t.id, t.name, t.state, g.name tool_group FROM tool t JOIN tool_group g ON g.id = t.tool_group_id"
                       " ORDER BY t.id").fetchall()
    wanted = None if name is None else name.strip().lower()
    picked = [t for t in tools if wanted in (None, t["name"].lower(), t["tool_group"].lower())]
    if not picked:
        raise NotFound(f"No tool or tool group named {name!r}. Groups: {', '.join(dict.fromkeys(t['tool_group'] for t in tools))}."
                       " A tool is a group and a number, such as Exposure 1.")
    return picked


def get_tool_history(db, tool, from_h=None, to_h=None, limit=100):
    """What one tool, or every tool in a group, did in a stretch of time: lots, breakdowns, maintenance and idle time."""
    now = clock(db)
    end = now if to_h is None else min(to_h * 60, now)
    start = max(0, end - 1440) if from_h is None else from_h * 60
    if not 0 <= start < end:
        raise NotFound(f"The stretch must start before it ends, within the run's 0 to {hours(now)} h.")
    tools, runs, stops, shares = pick_tools(db, tool), [], [], []
    states = {"needs_person": "waiting_for_a_person", "start": "running", "tool_up": "running", "tool_down": "down",
              "finish": "idle", "pm_start": "maintenance", "pm_end": "idle"}
    given_up = {}         # a lot that waits too long leaves the tool that was waiting for a person
    for lot, at in db.execute("SELECT lot_id, at_min FROM event WHERE kind = 'queue_limit' ORDER BY id"):
        given_up.setdefault(lot, []).append(at)
    for t in tools:
        spent, state, since, lot, run, stop = defaultdict(float), "idle", 0, None, None, None

        def spend(until):
            left = min([at for at in given_up.get(lot, ()) if since <= at < until], default=until) if state == "waiting_for_a_person" else until
            spent[state] += max(0, min(left, end) - max(since, start))
            spent["idle"] += max(0, min(until, end) - max(left, start))

        for e in db.execute("SELECT e.at_min, e.kind, e.lot_id, e.operation_id, e.detail FROM event e"
                            " WHERE e.tool_id = ? AND e.at_min <= ? ORDER BY e.id", (t["id"], end)):
            at, kind = e["at_min"], e["kind"]
            spend(at)
            state, since, lot = states[kind], at, e["lot_id"]
            if kind == "start":
                run = {"tool": t["name"], "lot_id": lot, "operation_id": e["operation_id"], "start": at, "end": None}
                runs.append(run)
            elif kind == "finish":
                run["end"] = at
            elif kind in ("tool_down", "pm_start"):
                stop = {"tool": t["name"], "kind": "breakdown" if kind == "tool_down" else "maintenance", "start": at, "end": None}
                stops.append(stop)
            elif kind in ("tool_up", "pm_end"):
                stop["end"] = at
        spend(end)
        shares.append({"tool": t["name"], "hours": {k: hours(spent[k]) for k in
                                                    ("running", "down", "maintenance", "waiting_for_a_person", "idle")},
                       "running_percent": round(100 * spent["running"] / (end - start), 1)})
    inside = lambda x: x["end"] is None or x["end"] > start
    runs = sorted(filter(inside, runs), key=lambda x: x["start"])
    stops = sorted(filter(inside, stops), key=lambda x: x["start"])
    listed = []
    for r in runs[-limit:]:
        lot = db.execute("SELECT l.name, l.is_hot, l.due_min, p.name product, o.name step_name, o.layer,"
                         " (SELECT MAX(at_min) FROM event WHERE lot_id = l.id AND kind = 'queue' AND operation_id = o.id AND at_min <= ?) queued"
                         " FROM lot l JOIN route r ON r.id = l.route_id JOIN product p ON p.id = r.product_id, operation o"
                         " WHERE l.id = ? AND o.id = ?", (r["start"], r["lot_id"], r["operation_id"])).fetchone()
        listed.append({"tool": r["tool"], "lot": lot["name"], "product": lot["product"], "hot": bool(lot["is_hot"]),
                       "due_h": hours(lot["due_min"]), "step_name": lot["step_name"], "layer": lot["layer"],
                       "queued_h": hours(lot["queued"]), "started_h": hours(r["start"]), "finished_h": hours(r["end"])})
    return {"now_h": hours(now), "from_h": hours(start), "to_h": hours(end), "tools": shares, "total_runs": len(runs),
            "runs": listed, "total_stops": len(stops),
            "stops": [{"tool": s["tool"], "kind": s["kind"], "start_h": hours(s["start"]), "end_h": hours(s["end"])}
                      for s in stops[-limit:]]}


def get_maintenance_schedule(db, tool=None):
    """Preventive maintenance of each tool: how often, when it was last done and when it is next due."""
    now, tools = clock(db), pick_tools(db, tool)
    # runs from before maintenance was added have no plan
    has_plan = db.execute("SELECT 1 FROM sqlite_master WHERE name = 'pm_plan'").fetchone()
    plan = {p["tool_id"]: p for p in db.execute("SELECT * FROM pm_plan")} if has_plan else {}
    done = defaultdict(list)
    for e in db.execute("SELECT tool_id, at_min, kind, detail FROM event WHERE kind IN ('pm_start', 'pm_end') ORDER BY id"):
        if e["kind"] == "pm_start":
            done[e["tool_id"]].append({"due": float(e["detail"]), "start": e["at_min"], "end": None})
        else:
            done[e["tool_id"]][-1]["end"] = e["at_min"]
    result = []
    for t in tools:
        if t["id"] not in plan:
            continue
        p, past = plan[t["id"]], done[t["id"]]
        due = p["first_due_min"]
        while past and due <= (past[-1]["end"] or past[-1]["start"]):
            due += p["every_min"]
        finished = [x for x in past if x["end"] is not None]
        result.append({"tool": t["name"], "in_maintenance_now": t["state"] == "maintenance", "times_done": len(finished),
                       "last_done_h": hours(finished[-1]["end"]) if finished else None, "next_due_h": hours(due),
                       "hours_until_due": hours(due - now), "overdue": due <= now,
                       "longest_late_start_h": hours(max((x["start"] - x["due"] for x in past), default=0))})
    result.sort(key=lambda x: x["next_due_h"])
    first = next(iter(plan.values()), None)
    return {"now_h": hours(now), "maintenance_in_this_run": bool(plan),
            "every_days": first and first["every_min"] / 1440, "hours_each": first and hours(first["duration_min"]),
            "total_hours_in_maintenance": hours(sum((x["end"] or now) - x["start"] for t in tools for x in done[t["id"]])),
            "tools_soonest_first": result}


def get_wip_by_operation(db):
    now = clock(db)
    steps = {}
    for lot in db.execute(LOTS + " WHERE l.state NOT IN ('complete', 'scrapped') AND l.release_min <= ?"
                          " ORDER BY o.layer IS NULL, o.layer, l.step, l.id", (now,)):
        s = steps.setdefault((lot["layer"], lot["op_name"]), {"step_name": lot["op_name"], "layer": lot["layer"],
                                           "tool_group": lot["group_name"], "total": 0, "by_state": {}, "lots": []})
        s["total"] += 1
        s["by_state"][lot["state"]] = s["by_state"].get(lot["state"], 0) + 1
        s["lots"].append(lot["name"])
    return {"now_h": hours(now), "lots_in_factory": sum(s["total"] for s in steps.values()),
            "steps": list(steps.values())}


def waits(db):
    """Average minutes a lot waited per visit, by tool group, longest first."""
    return db.execute("""
        WITH e AS (SELECT *, LEAD(at_min) OVER w next_min, LEAD(kind) OVER w next_kind
                   FROM event WHERE lot_id IS NOT NULL AND kind != 'needs_person' WINDOW w AS (PARTITION BY lot_id ORDER BY id))
        SELECT g.name, AVG(next_min - at_min) FROM e
        JOIN operation o ON o.id = e.operation_id JOIN tool_group g ON g.id = o.tool_group_id
        WHERE e.kind = 'queue' AND next_kind IN ('start', 'queue_limit')
        GROUP BY g.name ORDER BY 2 DESC""").fetchall()


def people_waits(db):
    """Hours that ready tools stood waiting for a person: (day shift, night shift, shift changes)."""
    total = {"Day": 0, "Night": 0, "Shift": 0}
    shift, since = "Night", {}
    for at, kind, tool, detail in db.execute("SELECT at_min, kind, tool_id, detail FROM event"
                                             " WHERE kind IN ('shift', 'needs_person', 'start') ORDER BY id"):
        if kind == "shift":
            for t in since:
                total[shift] += at - since[t]
                since[t] = at
            shift = detail.split()[0]
        elif kind == "needs_person":
            since[tool] = at
        elif kind == "start" and tool in since:
            total[shift] += at - since.pop(tool)
    return tuple(m / 60 for m in total.values())


def finished(db):
    """Each completed lot: name, is_hot, days in the factory, days late (negative is early), product."""
    return db.execute("""
        SELECT l.name, l.is_hot, (e.at_min - l.release_min) / 1440, (e.at_min - l.due_min) / 1440, p.name
        FROM lot l JOIN route r ON r.id = l.route_id JOIN product p ON p.id = r.product_id JOIN event e ON e.lot_id = l.id AND e.kind = 'complete' ORDER BY l.id""").fetchall()


def get_run_summary(db):
    """The settings and results of the whole run, with lateness by day (or by week for long runs)."""
    now = clock(db)
    one = lambda sql, *a: db.execute(sql, a).fetchone()[0]
    done = finished(db)
    mean = lambda xs: round(sum(xs) / len(xs), 2) if xs else None
    size = 1 if now <= 21 * 1440 else 7
    periods = [{"from_day": i * size + 1, "shipped": 0, "late": 0} for i in range(int((now - 0.01) // 1440 // size) + 1)]
    for at, due in db.execute("SELECT e.at_min, l.due_min FROM event e JOIN lot l ON l.id = e.lot_id WHERE e.kind = 'complete'"):
        p = periods[min(int(at // 1440 // size), len(periods) - 1)]
        p["shipped"] += 1
        p["late"] += at > due
    day, night, change = people_waits(db)
    late = sum(r[3] > 0 for r in done)
    return {
        "settings": run_settings(db),
        "days_run": round(now / 1440, 2),
        "lots_started": one("SELECT COUNT(*) FROM event WHERE kind = 'release'"),
        "shipped": len(done), "late": late, "late_percent": round(100 * late / len(done), 1) if done else None,
        "scrapped": one("SELECT COUNT(*) FROM lot WHERE state = 'scrapped'"),
        "still_in_factory": one("SELECT COUNT(*) FROM lot WHERE state NOT IN ('complete', 'scrapped') AND release_min <= ?", now),
        "average_days_to_finish": {"normal": mean([r[2] for r in done if not r[1]]), "hot": mean([r[2] for r in done if r[1]])},
        "by_product": [
            {"product": name, "steps": steps, "shipped": len(mine), "scrapped": scrapped,
             "average_days_to_finish": mean([r[2] for r in mine]),
             "late_percent": round(100 * sum(r[3] > 0 for r in mine) / len(mine), 1) if mine else None}
            for name, steps, scrapped in db.execute("""
                SELECT p.name, (SELECT COUNT(*) FROM operation o WHERE o.route_id = r.id),
                       (SELECT COUNT(*) FROM lot l WHERE l.route_id = r.id AND l.state = 'scrapped')
                FROM product p JOIN route r ON r.product_id = p.id ORDER BY p.id""")
            for mine in [[r for r in done if r[4] == name]]],
        "holds": one("SELECT COUNT(*) FROM hold"),
        "reworks": one("SELECT COUNT(*) FROM hold WHERE outcome = 'rework'"),
        "breakdowns": one("SELECT COUNT(*) FROM event WHERE kind = 'tool_down'"),
        "maintenance_done": one("SELECT COUNT(*) FROM event WHERE kind = 'pm_end'"),
        "queue_limits_missed": one("SELECT COUNT(*) FROM event WHERE kind = 'queue_limit'"),
        "queue_limits_missed_by_step": dict(db.execute("SELECT o.name, COUNT(*) FROM event e JOIN operation o ON o.id = e.operation_id"
                                                       " WHERE e.kind = 'queue_limit' GROUP BY o.name ORDER BY 2 DESC").fetchall()),
        "hours_ready_tools_waited_for_people": {"day": round(day, 1), "night": round(night, 1), "shift_changes": round(change, 1)},
        "average_wait_minutes_by_tool_group": {g: round(m) for g, m in waits(db)},
        "period": "day" if size == 1 else "week", "by_period": periods,
    }


def scheduled_lots(product, day):
    """Whole lots that should have shipped by this day, spread evenly over each quarter."""
    return math.floor(product["demand"] / product["units_per_lot"] * max(0, day - product["lead_days"]) / QUARTER_DAYS + 1e-9)


def get_performance_against_schedule(db, period="quarter"):
    """Volume and line-item performance against the delivery schedule, for each quarter or week."""
    now = clock(db) / 1440
    size = {"quarter": QUARTER_DAYS, "week": 7}[period]
    products = db.execute("SELECT * FROM product ORDER BY id").fetchall()
    count = max(1, math.ceil(round(now / size, 6)))
    if count > 1 and now - (count - 1) * size < 2:     # a day or two left over joins the last period
        count -= 1
    shipped = defaultdict(int)
    for name, at in db.execute("""
        SELECT p.name, e.at_min / 1440 FROM event e JOIN lot l ON l.id = e.lot_id
        JOIN route r ON r.id = l.route_id JOIN product p ON p.id = r.product_id WHERE e.kind = 'complete'"""):
        shipped[name, min(int(at // size), count - 1)] += 1
    result = []
    for i in range(count):
        start, end = i * size, now if i == count - 1 else (i + 1) * size
        lines = []
        for p in products:
            lots = scheduled_lots(p, end) - scheduled_lots(p, start)
            want, got = lots * p["units_per_lot"], shipped[p["name"], i] * p["units_per_lot"]
            lines.append({"product": p["name"], "scheduled_units": want, "shipped_units": got,
                          "percent": round(100 * got / want, 1) if want else None, "met": got >= want if want else None,
                          "units_short": max(0, want - got), "value_short": round(max(0, want - got) * p["price"])})
        due = [x for x in lines if x["scheduled_units"]]
        want = sum(x["scheduled_units"] for x in due)
        result.append({
            period: i + 1, "from_day": i * size + 1, "to_day": math.ceil(round(end, 6)),
            "volume_percent": round(100 * sum(x["shipped_units"] for x in lines) / want, 1) if want else None,
            "line_items_on_schedule_percent": round(100 * sum(x["met"] for x in due) / len(due), 1) if due else None,
            "products": lines})
    return {"period": period, "periods": result, "product_facts": [
        {"product": p["name"], "units_per_lot": p["units_per_lot"], "price_per_unit": p["price"],
         "demand_units_per_quarter": p["demand"]} for p in products]}


def get_routes(db, product=None):
    """How each product is made, step by step."""
    result = []
    for p in db.execute("SELECT p.name, r.id FROM product p JOIN route r ON r.product_id = p.id ORDER BY p.id").fetchall():
        if product is not None and p["name"].lower() != product.strip().lower():
            continue
        steps = [dict(s) for s in db.execute("""
            SELECT o.step, o.layer, o.name, g.name tool_group, o.process_min minutes, o.max_queue_min / 60 must_start_within_h FROM operation o
            LEFT JOIN tool_group g ON g.id = o.tool_group_id WHERE o.route_id = ? ORDER BY o.step""", (p["id"],))]
        result.append({"product": p["name"], "steps": len(steps), "layers": max(s["layer"] or 0 for s in steps),
                       "exposures": sum(s["tool_group"] == "Exposure" for s in steps),
                       "processing_hours": hours(sum(s["minutes"] for s in steps)), "route": steps})
    if not result:
        raise NotFound(f"No product named {product!r}. get_routes without a product shows them all.")
    return {"products": result}
