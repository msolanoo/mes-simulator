-- A fictional factory. Every name and number here is made up.
CREATE TABLE setting (
  name TEXT PRIMARY KEY, value TEXT NOT NULL                 -- the switches used for this run
);
CREATE TABLE product (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE,
  units_per_lot INTEGER NOT NULL, price REAL NOT NULL,
  demand REAL NOT NULL                                       -- units the market wants per quarter
  , lead_days REAL NOT NULL                                  -- when the first deliveries are due
);
CREATE TABLE route (
  id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES product(id), name TEXT NOT NULL UNIQUE
);
CREATE TABLE tool_group (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE
);
CREATE TABLE tool (
  id INTEGER PRIMARY KEY, tool_group_id INTEGER NOT NULL REFERENCES tool_group(id),
  name TEXT NOT NULL UNIQUE,
  state TEXT NOT NULL DEFAULT 'idle' CHECK (state IN ('idle','needs_person','running','down','maintenance'))
);
CREATE TABLE pm_plan (                                       -- preventive maintenance; empty when it is off
  tool_id INTEGER PRIMARY KEY REFERENCES tool(id),
  every_min REAL NOT NULL CHECK (every_min > 0), duration_min REAL NOT NULL CHECK (duration_min > 0),
  first_due_min REAL NOT NULL                                -- then again every every_min
);
CREATE TABLE operation (
  id INTEGER PRIMARY KEY, route_id INTEGER NOT NULL REFERENCES route(id),
  step INTEGER NOT NULL, layer INTEGER, name TEXT NOT NULL,
  tool_group_id INTEGER REFERENCES tool_group(id),           -- NULL: needs no tool
  process_min REAL NOT NULL CHECK (process_min >= 0),
  is_check INTEGER NOT NULL DEFAULT 0 CHECK (is_check IN (0,1)),
  max_queue_min REAL,                                        -- NULL: no queue-time limit
  UNIQUE (route_id, step)
);
CREATE TABLE lot (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE,
  route_id INTEGER NOT NULL REFERENCES route(id),
  wafers INTEGER NOT NULL DEFAULT 25 CHECK (wafers BETWEEN 0 AND 25),
  is_hot INTEGER NOT NULL DEFAULT 0 CHECK (is_hot IN (0,1)),
  state TEXT NOT NULL DEFAULT 'queued'
    CHECK (state IN ('queued','running','on_hold','in_rework','complete','scrapped')),
  step INTEGER NOT NULL DEFAULT 1,
  release_min REAL NOT NULL, due_min REAL NOT NULL,          -- minutes from simulation start
  CHECK (due_min > release_min),
  FOREIGN KEY (route_id, step) REFERENCES operation(route_id, step)
);
CREATE TABLE hold (
  id INTEGER PRIMARY KEY, lot_id INTEGER NOT NULL REFERENCES lot(id),
  operation_id INTEGER NOT NULL REFERENCES operation(id), reason TEXT NOT NULL,
  start_min REAL NOT NULL, end_min REAL,
  outcome TEXT CHECK (outcome IN ('release','rework','scrap')),
  CHECK ((end_min IS NULL) = (outcome IS NULL))
);
CREATE TABLE event (
  id INTEGER PRIMARY KEY, at_min REAL NOT NULL, kind TEXT NOT NULL,
  lot_id INTEGER REFERENCES lot(id), tool_id INTEGER REFERENCES tool(id),
  operation_id INTEGER REFERENCES operation(id), detail TEXT
);
CREATE INDEX event_lot ON event(lot_id, at_min);
CREATE INDEX event_tool ON event(tool_id, at_min);
