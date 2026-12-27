import sqlite3

import pytest

from fabsim import queries
from fabsim.settings import PRODUCTS, QUARTER_DAYS, SMALL_FACTORY, Settings
from fabsim.simulate import simulate


def performance(period="quarter", **settings):
    db = simulate(":memory:", Settings(**settings))
    return queries.get_performance_against_schedule(db, period)["periods"]


def test_the_plan_covers_demand_with_extra_for_scrap():
    s = Settings()
    assert s.starts_per_quarter("Bluebird") == 1498         # 3,600,000 / 2,500, plus 4%
    assert s.starts_per_day == pytest.approx((1498 + 1040 + 375) / QUARTER_DAYS)


def test_lots_are_started_in_the_planned_mix():
    db = simulate(":memory:", Settings(days=QUARTER_DAYS))
    mix = dict(db.execute("SELECT p.name, COUNT(*) FROM lot l JOIN route r ON r.id = l.route_id"
                          " JOIN product p ON p.id = r.product_id GROUP BY 1").fetchall())
    assert all(abs(mix[p] - Settings().starts_per_quarter(p)) <= 1 for p in PRODUCTS)


def test_volume_and_line_items_on_schedule_by_hand():
    """Volume over 100% while one product of three misses: line items on schedule is two thirds."""
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE product (id, name, units_per_lot, price, demand, lead_days); CREATE TABLE route (id, product_id);
        CREATE TABLE lot (id INTEGER PRIMARY KEY, route_id); CREATE TABLE event (kind, lot_id, at_min);
        INSERT INTO product VALUES (1,'A',100,1,9100,2),(2,'B',100,1,9100,2),(3,'C',10,50,910,2);
        INSERT INTO route VALUES (1,1),(2,2),(3,3); INSERT INTO event VALUES ('sim_end', NULL, 10*1440);""")
    for route, lots in ((1, 12), (2, 8), (3, 7)):           # 8 lots of each are due by day 10
        for _ in range(lots):
            lot = db.execute("INSERT INTO lot (route_id) VALUES (?)", (route,)).lastrowid
            db.execute("INSERT INTO event VALUES ('complete', ?, 7200)", (lot,))
    p, = queries.get_performance_against_schedule(db)["periods"]
    assert p["volume_percent"] == round(100 * 2070 / 1680, 1)
    assert p["line_items_on_schedule_percent"] == 66.7
    assert [x["units_short"] for x in p["products"]] == [0, 0, 10] and p["products"][2]["value_short"] == 500


def test_periods_add_up_to_everything_shipped():
    db = simulate(":memory:", Settings(days=200, **SMALL_FACTORY))
    totals = [sum(x["shipped_units"] for p in queries.get_performance_against_schedule(db, k)["periods"]
                  for x in p["products"]) for k in ("quarter", "week")]
    shipped = db.execute("SELECT SUM(p.units_per_lot) FROM lot l JOIN route r ON r.id = l.route_id"
                         " JOIN product p ON p.id = r.product_id WHERE l.state = 'complete'").fetchone()[0]
    assert totals == [shipped, shipped]


def test_protecting_a_product_makes_it_faster_in_a_busy_factory():
    busy = {"Bluebird": 1_100_000, "Marigold": 470_000, "Thistle": 110_000}
    days = "SELECT AVG(e.at_min - l.release_min) FROM lot l JOIN event e ON e.lot_id = l.id AND e.kind = 'complete' WHERE l.route_id = 3"
    plain, first = (simulate(":memory:", Settings(**SMALL_FACTORY | {"days": 91, "demand": busy, "priority_product": p})).execute(days).fetchone()[0] for p in ("", "Thistle"))
    assert first < plain
