import sqlite3

import pytest

from fabsim.seed import build, minutes_per_lot, planned_load, product_route
from fabsim.settings import MAX_LAYERS, PRODUCTS, Settings


@pytest.fixture
def db():
    return build(":memory:")


def one(db, sql):
    return db.execute(sql).fetchone()[0]


def test_sizes(db):
    assert [n for n, in db.execute("SELECT COUNT(*) FROM operation GROUP BY route_id")] == [48, 66, 189]
    assert one(db, "SELECT COUNT(*) FROM tool") == 72
    assert one(db, "SELECT COUNT(*) FROM lot") == 500
    assert one(db, "SELECT COUNT(*) FROM lot WHERE is_hot") == 50


def test_harder_products_have_harder_routes():
    usual = Settings().layers
    exposures = [sum(s[2] == "Exposure" for s in product_route(p, n)) for p, n in usual.items()]
    assert exposures == [5, 7, 22]
    hours = [sum(minutes_per_lot(p, n).values()) for p, n in usual.items()]
    assert hours == sorted(hours)


def test_exposure_is_the_bottleneck_and_the_plan_fits():
    (busiest, load), *_ = planned_load(Settings())
    assert busiest == "Exposure" and 0.7 < load < 0.9


def test_twice_the_tools_halve_the_load():
    one, two = (dict(planned_load(Settings(tools={"Exposure": n})))["Exposure"] for n in (10, 20))
    assert two == pytest.approx(one / 2)


@pytest.mark.parametrize("product", PRODUCTS)
def test_every_layer_adds_the_same_kind_of_steps(product):
    for n in range(1, MAX_LAYERS + 1):
        steps = product_route(product, n)
        assert [s[1] for s in steps if s[0] is None] == ["Final clean", "Electrical test", "Ship"]
        for layer in range(1, n + 1):
            names = [s[1] for s in steps if s[0] == layer]
            twice = product == "Thistle" and layer > n - 2
            assert (names[0], names[-1], len(names)) == ("Clean", "Inspect layer", 12 if twice else 9)


def test_due_dates_and_first_deliveries_follow_the_layers():
    def work(layers):
        db = build(":memory:", Settings(days=2, layers={"Bluebird": layers}))
        return (sum(minutes_per_lot("Bluebird", layers).values()), one(db, "SELECT lead_days FROM product WHERE name = 'Bluebird'"),
                one(db, "SELECT due_min - release_min FROM lot WHERE route_id = 1"))
    few, many = work(2), work(8)
    assert many[1] / few[1] == pytest.approx(many[0] / few[0])
    assert many[2] / few[2] == pytest.approx(many[0] / few[0], rel=0.01)


def test_same_seed_same_data():
    rows = lambda s: build(":memory:", Settings(seed=s)).execute("SELECT * FROM lot").fetchall()
    assert rows(1) == rows(1)
    assert rows(1) != rows(2)


@pytest.mark.parametrize("sql", [
    "UPDATE lot SET state = 'lost' WHERE id = 1",
    "UPDATE lot SET step = 190 WHERE id = 1",
    "INSERT INTO hold (lot_id, operation_id, reason, start_min, end_min) VALUES (1, 3, 'x', 0, 5)",
])
def test_bad_data_is_refused(db, sql):
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(sql)


def test_rebuild_replaces_the_file(tmp_path):
    path = tmp_path / "fab.db"
    build(path).close()
    assert one(build(path), "SELECT COUNT(*) FROM lot") == 500
