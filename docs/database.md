# The database

A run is one SQLite file. Any SQLite tool can open it. Columns ending in `_min` are minutes since the start of the run, or lengths in minutes. Day 1 starts at midnight, so `at_min / 1440` is the number of days since then.

The tables are defined in [`fabsim/schema.sql`](../fabsim/schema.sql).

## Tables

### `setting`

| Column | Meaning |
|---|---|
| `name` | The setting, as in [Configuration](configuration.md) |
| `value` | Its value, written as JSON |

### `product`

| Column | Meaning |
|---|---|
| `id` | Key |
| `name` | Bluebird, Marigold or Thistle |
| `units_per_lot` | Units in a lot of 25 wafers |
| `price` | Price of one unit |
| `demand` | Units wanted per 91-day quarter |
| `lead_days` | Days from the start of the run until its first deliveries are scheduled |

### `route`

One for each product.

| Column | Meaning |
|---|---|
| `id` | Key |
| `product_id` | The product |
| `name` | Such as `Bluebird main route` |

### `operation`

Every step of every route.

| Column | Meaning |
|---|---|
| `id` | Key |
| `route_id` | The route |
| `step` | Position in the route, from 1 |
| `layer` | The layer, or empty for the final steps |
| `name` | Such as `Expose pattern` |
| `tool_group_id` | The tools it needs, or empty for shipping |
| `process_min` | Minutes on the tool |
| `is_check` | 1 if the lot can fail here |
| `max_queue_min` | The timer: the longest wait allowed before this step, or empty |

### `tool_group`

| Column | Meaning |
|---|---|
| `id` | Key |
| `name` | Such as `Exposure` |

### `tool`

| Column | Meaning |
|---|---|
| `id` | Key |
| `tool_group_id` | The group |
| `name` | Such as `Exposure 1` |
| `state` | When the run ended: `idle`, `needs_person`, `running`, `down` or `maintenance` |

### `pm_plan`

Planned maintenance, one row for each tool. Empty when maintenance is off.

| Column | Meaning |
|---|---|
| `tool_id` | The tool |
| `every_min` | Time between due dates |
| `duration_min` | How long it takes |
| `first_due_min` | When it is first due |

### `lot`

| Column | Meaning |
|---|---|
| `id` | Key |
| `name` | Such as `LOT-001` |
| `route_id` | The route, and so the product |
| `wafers` | Always 25 |
| `is_hot` | 1 for a hot lot |
| `state` | When the run ended: `queued`, `running`, `on_hold`, `in_rework`, `complete` or `scrapped` |
| `step` | Its step when the run ended |
| `release_min` | When it enters the factory |
| `due_min` | When it is due |

A lot whose `release_min` is after the end of the run has not entered the factory yet. It is listed as `queued` at step 1 and has no events.

### `hold`

One row for each failed check.

| Column | Meaning |
|---|---|
| `id` | Key |
| `lot_id` | The lot |
| `operation_id` | The check it failed |
| `reason` | Such as `Check film failed` |
| `start_min`, `end_min` | When the hold started and ended; the end is empty if the lot is still on hold |
| `outcome` | `release`, `rework` or `scrap`, or empty if still on hold |

### `event`

Everything that happened. Sort by `id` for the right order, as several events can share a time.

| Column | Meaning |
|---|---|
| `id` | Key, in order |
| `at_min` | When it happened |
| `kind` | What happened, from the list below |
| `lot_id`, `tool_id`, `operation_id` | What it concerns, or empty |
| `detail` | Extra text for some kinds, or empty |

| Kind | What happened | Lot | Tool | Step | Detail |
|---|---|---|---|---|---|
| `release` | A lot entered the factory | yes | | | |
| `queue` | A lot joined the line for a tool | yes | | yes | |
| `needs_person` | A tool took a lot, but nobody was free to start it | yes | yes | yes | |
| `start` | Processing started | yes | yes | yes | |
| `tool_down` | The tool broke with the lot on it | yes | yes | yes | |
| `tool_up` | The tool was repaired and carried on | yes | yes | yes | |
| `finish` | Processing finished | yes | yes | yes | |
| `queue_limit` | A timer ran out, and the lot repeats the step before | yes | | yes | |
| `hold` | A check failed | yes | | yes | The reason |
| `hold_end` | The hold ended | yes | | yes | The outcome |
| `scrap` | The lot was scrapped | yes | | yes | |
| `complete` | The lot shipped | yes | | yes | |
| `pm_start` | Maintenance started | | yes | | When it was due, in minutes |
| `pm_end` | Maintenance ended | | yes | | |
| `shift` | The number of people changed | | | | Such as `Day shift: 40 people` |
| `sim_end` | The run ended | | | | |

## Example queries

The results are from `python -m fabsim.simulate --days 4`.

How many lots of each product shipped, and how long they took:

    SELECT p.name, COUNT(*) AS shipped, ROUND(AVG(e.at_min - l.release_min) / 1440, 2) AS days
    FROM lot l JOIN event e ON e.lot_id = l.id AND e.kind = 'complete'
    JOIN route r ON r.id = l.route_id JOIN product p ON p.id = r.product_id
    GROUP BY p.id;

| name | shipped | days |
|---|---|---|
| Bluebird | 42 | 1.24 |
| Marigold | 20 | 1.7 |

Thistle is missing because it needs more than four days.

What happened to lots that failed a check:

    SELECT reason, outcome, COUNT(*) AS holds, ROUND(AVG(end_min - start_min) / 60, 1) AS hours
    FROM hold WHERE outcome IS NOT NULL
    GROUP BY reason, outcome ORDER BY holds DESC, reason LIMIT 4;

| reason | outcome | holds | hours |
|---|---|---|---|
| Check film failed | release | 23 | 3.7 |
| Inspect layer failed | release | 20 | 4.6 |
| Check pattern failed | rework | 12 | 2.5 |
| Inspect layer failed | scrap | 4 | 5.3 |

The first events of one lot:

    SELECT e.at_min, e.kind, o.name AS step, t.name AS tool
    FROM event e LEFT JOIN operation o ON o.id = e.operation_id LEFT JOIN tool t ON t.id = e.tool_id
    WHERE e.lot_id = 1 ORDER BY e.id LIMIT 4;

| at_min | kind | step | tool |
|---|---|---|---|
| 14.0 | release | | |
| 14.0 | queue | Clean | |
| 14.0 | start | Clean | Cleaning 1 |
| 44.0 | finish | Clean | Cleaning 1 |

## From Python

`fabsim/queries.py` has ready-made questions. Its `connect` opens the file read-only, and its answers are in hours.

    from fabsim import queries

    with queries.connect("fab.db") as db:
        print(queries.get_lot(db, "LOT-001")["time_spent"])
