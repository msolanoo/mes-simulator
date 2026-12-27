"""Build the sample factory: python -m fabsim.seed [fab.db]"""
import math
import random
import sqlite3
import sys
from pathlib import Path

from fabsim.settings import PM_EVERY_DAYS, PM_HOURS, PRODUCTS, QUARTER_DAYS, TOOLS, Settings

# Each layer: name, tool group, minutes per lot, is a check, queue-time limit in minutes
COAT_TO_EXPOSE_MIN = 180   # resist does not keep: coat again after this


def layer_steps(expose_min=45, double_pattern=False):
    """The steps of one layer. Double patterning coats and exposes a second time before etching."""
    pattern = [("Coat resist", "Coating", 30, 0, None), ("Expose pattern", "Exposure", expose_min, 0, COAT_TO_EXPOSE_MIN),
               ("Check pattern", "Measuring", 15, 1, None)]
    again = [(name + ", second pass", *rest) for name, *rest in pattern] if double_pattern else []
    return [("Clean", "Cleaning", 30, 0, None), ("Deposit film", "Deposition", 60, 0, 240),
            ("Check film", "Measuring", 15, 1, None), *pattern, *again,
            ("Etch", "Etching", 50, 0, None), ("Strip resist", "Cleaning", 30, 0, None),
            ("Inspect layer", "Measuring", 15, 1, None)]


def final_steps(test_min=90):
    return [("Final clean", "Cleaning", 30, 0, None), ("Electrical test", "Testing", test_min, 0, None),
            ("Ship", None, 0, 0, None)]


# How hard each product is: minutes to expose a layer, how many of its last layers are exposed twice, minutes to test
DIFFICULTY = {"Bluebird": (45, 0, 90), "Marigold": (45, 0, 90), "Thistle": (50, 2, 150)}


def product_route(product, layers):
    """Every step of a product with this many layers, then the final steps."""
    expose_min, exposed_twice, test_min = DIFFICULTY[product]
    return ([(n, *step) for n in range(1, layers + 1) for step in layer_steps(expose_min, n > layers - exposed_twice)]
            + [(None, *step) for step in final_steps(test_min)])


def minutes_per_lot(product, layers):
    """Tool time one lot of this product needs with this many layers, by tool group."""
    total = dict.fromkeys(TOOLS, 0)
    for _, _, group, minutes, _, _ in product_route(product, layers):
        if group:
            total[group] += minutes
    return total


def planned_load(settings):
    """Share of the day each tool in a group must run to follow the plan, before any trouble. Busiest first."""
    per_lot = {p: minutes_per_lot(p, n) for p, n in settings.layers.items()}
    load = {g: sum(settings.starts_per_quarter(p) * m[g] for p, m in per_lot.items()) / QUARTER_DAYS / 1440 / n
            for g, n in settings.tools.items()}
    return sorted(load.items(), key=lambda x: -x[1])


LOTS = 500                 # when no number of days is given
HOT_SHARE = 0.1
LEAD_FACTOR = 3            # first deliveries are due after this multiple of pure processing time
NORMAL_SLACK = (1.6, 2.4)  # time allowed, as a multiple of pure processing time
HOT_SLACK = (1.4, 1.8)


def build(path, settings=None):
    """Create a fresh database. The same settings always give the same data."""
    settings = settings or Settings()
    rng = random.Random(settings.seed)
    work = {p: sum(minutes_per_lot(p, settings.layers[p]).values()) for p in PRODUCTS}
    every = 1440 / settings.starts_per_day
    lots = LOTS if settings.days is None else math.ceil(settings.days * settings.starts_per_day)
    if str(path) != ":memory:":
        Path(path).unlink(missing_ok=True)
    db = sqlite3.connect(path)
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript((Path(__file__).parent / "schema.sql").read_text())
    with db:
        db.executemany("INSERT INTO setting VALUES (?, ?)", settings.rows())
        for i, (name, p) in enumerate(PRODUCTS.items(), 1):
            lead_days = LEAD_FACTOR * work[name] / 1440
            db.execute("INSERT INTO product VALUES (?, ?, ?, ?, ?, ?)",
                       (i, name, p["units_per_lot"], p["price"], settings.demand[name], lead_days))
            db.execute("INSERT INTO route VALUES (?, ?, ?)", (i, i, f"{name} main route"))
        ids = {}
        for name, count in settings.tools.items():
            ids[name] = db.execute("INSERT INTO tool_group (name) VALUES (?)", (name,)).lastrowid
            for n in range(1, count + 1):
                db.execute("INSERT INTO tool (tool_group_id, name) VALUES (?, ?)",
                           (ids[name], f"{name} {n}"))
        if settings.maintenance:
            # spread over the two weeks, so tools take turns
            total = sum(settings.tools.values())
            db.executemany("INSERT INTO pm_plan VALUES (?, ?, ?, ?)", [
                (tool, PM_EVERY_DAYS * 1440, PM_HOURS * 60, round(PM_EVERY_DAYS * 1440 * (tool - 0.5) / total, 1))
                for tool in range(1, total + 1)])
        for route, steps in enumerate((product_route(p, settings.layers[p]) for p in PRODUCTS), 1):
            for i, (layer, name, group, minutes, check, limit) in enumerate(steps, 1):
                db.execute(
                    "INSERT INTO operation (route_id, step, layer, name, tool_group_id, process_min,"
                    " is_check, max_queue_min) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (route, i, layer, name, ids.get(group), minutes, check, limit))
        hot = set(rng.sample(range(1, lots + 1), round(lots * HOT_SHARE))) if settings.hot_lots else set()
        plan = [settings.starts_per_quarter(p) for p in PRODUCTS]
        started = [0] * len(plan)
        for n in range(1, lots + 1):
            # start whichever product is furthest behind its share of the plan
            route = max(range(len(plan)), key=lambda i: n * plan[i] / sum(plan) - started[i])
            started[route] += 1
            release = (n - 1) * every + rng.uniform(0, 60)
            slack = rng.uniform(*(HOT_SLACK if n in hot else NORMAL_SLACK))
            db.execute(
                "INSERT INTO lot (name, route_id, is_hot, release_min, due_min) VALUES (?, ?, ?, ?, ?)",
                (f"LOT-{n:03d}", route + 1, int(n in hot), round(release, 1), round(release + slack * list(work.values())[route], 1)))
    return db


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "fab.db"
    db = build(out)
    count = lambda t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
    print(f"{out}: {count('product')} products, {count('tool')} tools, {count('lot')} lots")
    for name, load in planned_load(Settings()):
        print(f"  {name:<11}busy {load:4.0%} of the day by plan")
