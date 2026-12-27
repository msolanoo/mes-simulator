"""Run the factory: python -m fabsim.simulate [fab.db] [--days N] [--seed N] [--tools Exposure=12,Testing=9] [--layers Thistle=6]

Without --days it runs until every lot has shipped or been scrapped. With --days it
stops there, leaving a factory with lots still in progress.
"""
import argparse
import heapq
import itertools
import random
import sqlite3
from types import SimpleNamespace

import simpy

from fabsim.dispatch import rank
from fabsim.queries import finished, people_waits, waits
from fabsim.seed import build
from fabsim.settings import BREAKDOWNS, MAX_DAYS, TIMER_URGENT_MIN, Settings

# All made up. Change these to change how the factory behaves.
RUN_BETWEEN_FAILURES_MIN = 2400   # average running time before a tool breaks
REPAIR_MIN = 180                  # average repair time
CHECK_FAIL_RATE = 0.04            # chance that a check puts the lot on hold
REVIEW_MIN = 240                  # average time a lot sits on hold
PATTERN_OUTCOMES = {"rework": 0.70, "release": 0.25, "scrap": 0.05}
OTHER_OUTCOMES = {"release": 0.90, "scrap": 0.10}
REWORK_STEPS_BACK = 2             # check pattern -> coat resist

# Starting a lot takes a person for the first LOAD_MIN minutes; then the tool runs by itself.
LOAD_MIN = 10
# time of day in hours, what is happening. Meal breaks take one person away.
SHIFTS = [
    (0, "Night shift, meal breaks"), (1, "Night shift"), (6, "Shift change"),
    (6.5, "Day shift"), (11, "Day shift, meal breaks"), (13, "Day shift"),
    (18, "Shift change"), (18.5, "Night shift"), (23, "Night shift, meal breaks"),
]


def people_on(label, settings):
    if label == "Shift change":
        return 0
    people = settings.day_people if label.startswith("Day") else settings.night_people
    return max(1, people - 1) if "meal" in label else people


class Crew:
    """The people on duty. The most urgent lot gets the next free person."""

    def __init__(self, env):
        self.env, self.on_duty, self.busy, self.waiting = env, 0, 0, []
        self.order = itertools.count()

    def ask(self, urgency):
        request = self.env.event()
        heapq.heappush(self.waiting, (urgency, next(self.order), request))
        self.assign()
        return request

    def withdraw(self, request):
        self.waiting = [w for w in self.waiting if w[2] is not request]
        heapq.heapify(self.waiting)

    def hurry(self, request, urgency):
        """Move someone already waiting for a person up the line."""
        self.waiting = [(urgency, order, r) if r is request else (u, order, r) for u, order, r in self.waiting]
        heapq.heapify(self.waiting)

    def assign(self):
        while self.waiting and self.busy < self.on_duty:
            self.busy += 1
            heapq.heappop(self.waiting)[2].succeed()

    def set_on_duty(self, people):
        self.on_duty = people        # anyone already loading a lot finishes that first
        self.assign()

    def finish_loading(self):
        yield self.env.timeout(LOAD_MIN)
        self.busy -= 1
        self.assign()


class Factory:
    def __init__(self, db, settings=None):
        db.row_factory = sqlite3.Row
        self.settings = settings or Settings()
        self.db, self.rng, self.env = db, random.Random(self.settings.seed), simpy.Environment()
        self.events, self.holds = [], []
        row = lambda sql: [SimpleNamespace(**dict(r)) for r in db.execute(sql)]
        self.ops = {(o.route_id, o.step): o for o in row("SELECT * FROM operation")}
        self.last_step = {route: step for route, step in sorted(self.ops)}
        self.tools = row("SELECT t.*, p.every_min, p.duration_min, p.first_due_min FROM tool t"
                         " LEFT JOIN pm_plan p ON p.tool_id = t.id ORDER BY t.id")
        self.lots = row("SELECT l.*, p.name product FROM lot l JOIN route r ON r.id = l.route_id"
                        " JOIN product p ON p.id = r.product_id ORDER BY l.id")
        self.queues = {t.tool_group_id: simpy.PriorityStore(self.env) for t in self.tools}
        self.crew = Crew(self.env)
        self.unfinished, self.all_done = len(self.lots), self.env.event()
        if self.settings.people_needed:
            self.env.process(self.run_shifts())
        for tool in self.tools:
            self.env.process(self.run_tool(tool))
        for lot in self.lots:
            lot.rework = False
            self.env.process(self.run_lot(lot))

    def log(self, kind, lot=None, tool=None, op=None, detail=None):
        self.events.append((round(self.env.now, 2), kind, lot and lot.id, tool and tool.id,
                            op and op.id, detail))

    def after(self, mean):
        return self.env.timeout(self.rng.expovariate(1 / mean))

    def run_shifts(self):
        day = 0
        while True:
            for hour, label in SHIFTS:
                yield self.env.timeout(day * 1440 + hour * 60 - self.env.now)
                if all(l.state in ("complete", "scrapped") for l in self.lots):
                    return
                people = people_on(label, self.settings)
                self.log("shift", detail=f"{label}: {people} people")
                self.crew.set_on_duty(people)
            day += 1

    def next_failure(self):
        rate = BREAKDOWNS[self.settings.breakdowns] / RUN_BETWEEN_FAILURES_MIN
        return self.rng.expovariate(rate) if rate else float("inf")

    def maintain(self, tool, due):
        """Do the maintenance that was due, and return when the next one is."""
        tool.state = "maintenance"
        self.log("pm_start", tool=tool, detail=f"{due:.1f}")
        yield self.env.timeout(tool.duration_min)
        tool.state = "idle"
        self.log("pm_end", tool=tool)
        while due <= self.env.now:
            due += tool.every_min
        return due

    def run_tool(self, tool):
        """Take the most urgent waiting lot, process it, repeat. Tools wear out only while running.
        Maintenance starts when it is due, or as soon as the lot on the tool is done."""
        wear_left, due = self.next_failure(), tool.first_due_min
        alarm = None if due is None else self.env.timeout(due)
        while True:
            if alarm is not None and alarm.processed:
                due = yield from self.maintain(tool, due)
                alarm = self.env.timeout(due - self.env.now)
            take = self.queues[tool.tool_group_id].get()
            if alarm is not None and not take.triggered:
                yield take | alarm
                if not take.triggered:
                    take.cancel()
                    continue
            item = yield take
            job = item.item
            if job.cancelled.triggered:
                continue
            person = job.person = self.crew.ask(job.rank) if self.settings.people_needed else None
            if person and not person.triggered:
                tool.state = "needs_person"
                self.log("needs_person", job.lot, tool, job.op)
                yield person | job.cancelled
                if job.cancelled.triggered:
                    if person.triggered:
                        self.crew.busy -= 1
                        self.crew.assign()
                    else:
                        self.crew.withdraw(person)
                    tool.state = "idle"
                    continue
            if person:
                self.env.process(self.crew.finish_loading())
            job.started.succeed()
            tool.state, job.lot.state = "running", "in_rework" if job.lot.rework else "running"
            self.log("start", job.lot, tool, job.op)
            work = job.op.process_min
            while wear_left < work:
                yield self.env.timeout(wear_left)
                work -= wear_left
                tool.state = "down"
                self.log("tool_down", job.lot, tool, job.op)
                yield self.after(REPAIR_MIN)
                tool.state = "running"
                self.log("tool_up", job.lot, tool, job.op)
                wear_left = self.next_failure()
            yield self.env.timeout(work)
            wear_left -= work
            tool.state = "idle"
            self.log("finish", job.lot, tool, job.op)
            job.finished.succeed()

    def run_lot(self, lot):
        yield from self.follow_route(lot)
        self.unfinished -= 1
        if not self.unfinished:
            self.all_done.succeed()

    def follow_route(self, lot):
        yield self.env.timeout(lot.release_min)
        self.log("release", lot)
        while True:
            op = self.ops[lot.route_id, lot.step]
            if op.tool_group_id is not None:
                if not (yield from self.process(lot, op)):
                    lot.step -= 1          # waited too long: repeat the step before
                    continue
            if op.is_check and self.settings.failed_checks:
                if self.rng.random() < CHECK_FAIL_RATE:
                    outcome = yield from self.hold(lot, op)
                    if outcome == "scrap":
                        lot.state = "scrapped"
                        self.log("scrap", lot, op=op)
                        return
                    if outcome == "rework":
                        lot.rework = True
                        lot.step -= REWORK_STEPS_BACK
                        continue
                lot.rework = False
            if lot.step == self.last_step[lot.route_id]:
                break
            lot.step += 1
        lot.state = "complete"
        self.log("complete", lot, op=op)

    def process(self, lot, op):
        """Queue for a tool and run. Returns False if the queue-time limit ran out first."""
        env = self.env
        order = lot.is_hot, lot.product == self.settings.priority_product, lot.due_min, lot.id
        job = SimpleNamespace(lot=lot, op=op, rank=rank(*order), person=None,
                              cancelled=env.event(), started=env.event(), finished=env.event())
        lot.state = "in_rework" if lot.rework else "queued"
        self.log("queue", lot, op=op)
        self.queues[op.tool_group_id].put(simpy.PriorityItem(job.rank, job))
        if op.max_queue_min is not None and self.settings.queue_limits:
            left = op.max_queue_min
            if self.settings.timers_first and left > TIMER_URGENT_MIN:
                expires = env.now + left
                yield job.started | env.timeout(left - TIMER_URGENT_MIN)
                left = TIMER_URGENT_MIN
                if not job.started.triggered:
                    self.move_up(job, rank(*order, expires))
            yield job.started | env.timeout(left)
            if not job.started.triggered:
                job.cancelled.succeed()
                self.log("queue_limit", lot, op=op)
                return False
        yield job.finished
        return True

    def move_up(self, job, new_rank):
        """Give a lot that is already waiting, for a tool or for a person, a better place in line."""
        job.rank = new_rank
        line = self.queues[job.op.tool_group_id].items
        line[:] = [simpy.PriorityItem(new_rank, job) if x.item is job else x for x in line]
        heapq.heapify(line)
        if job.person:
            self.crew.hurry(job.person, new_rank)

    def hold(self, lot, op):
        lot.state = "on_hold"
        record = [lot.id, op.id, f"{op.name} failed", round(self.env.now, 2), None, None]
        self.holds.append(record)
        self.log("hold", lot, op=op, detail=record[2])
        yield self.after(REVIEW_MIN)
        odds = PATTERN_OUTCOMES if op.name.startswith("Check pattern") else OTHER_OUTCOMES
        outcome = self.rng.choices(list(odds), list(odds.values()))[0]
        record[4:] = [round(self.env.now, 2), outcome]
        self.log("hold_end", lot, op=op, detail=outcome)
        return outcome

    def run(self):
        days = self.settings.days
        self.env.run(until=self.all_done if days is None else days * 1440)
        self.log("sim_end")
        with self.db as db:
            db.executemany("UPDATE lot SET state = ?, step = ? WHERE id = ?",
                           [(l.state, l.step, l.id) for l in self.lots])
            db.executemany("UPDATE tool SET state = ? WHERE id = ?", [(t.state, t.id) for t in self.tools])
            db.executemany("INSERT INTO hold (lot_id, operation_id, reason, start_min, end_min, outcome)"
                           " VALUES (?, ?, ?, ?, ?, ?)", self.holds)
            db.executemany("INSERT INTO event (at_min, kind, lot_id, tool_id, operation_id, detail)"
                           " VALUES (?, ?, ?, ?, ?, ?)", self.events)


def simulate(path, settings=None):
    """Build a factory, run it, and return its database."""
    settings = settings or Settings()
    db = build(path, settings)
    Factory(db, settings).run()
    return db


def report(db):
    count = lambda sql: db.execute(sql).fetchone()[0]
    mean = lambda xs: sum(xs) / len(xs) if xs else float("nan")
    done = finished(db)
    print(f"Ran {count('SELECT MAX(at_min) FROM event') / 1440:.1f} days")
    print("Lots: " + ", ".join(f"{n} {s}" for s, n in db.execute("SELECT state, COUNT(*) FROM lot GROUP BY 1")))
    if done:
        print(f"Late: {sum(r[3] > 0 for r in done)} of {len(done)} finished")
        print(f"Days to finish: normal {mean([r[2] for r in done if not r[1]]):.1f}, "
              f"hot {mean([r[2] for r in done if r[1]]):.1f}")
    print(f"Holds: {count('SELECT COUNT(*) FROM hold')}, "
          + ", ".join(f"{k} {count(q)}" for k, q in {
              "reworks": "SELECT COUNT(*) FROM hold WHERE outcome = 'rework'",
              "tool breakdowns": "SELECT COUNT(*) FROM event WHERE kind = 'tool_down'",
              "queue limits missed": "SELECT COUNT(*) FROM event WHERE kind = 'queue_limit'"}.items()))
    day, night, change = people_waits(db)
    print(f"Tools ready but nobody free: day {day:.1f} h, night {night:.1f} h, shift changes {change:.1f} h")
    print("Average wait per visit:")
    for name, minutes in waits(db):
        print(f"  {name:<11}{minutes:6.0f} min")


def counts(text):
    """Read "Exposure=12,Testing=9" from the command line."""
    try:
        return {name.strip().capitalize(): int(count) for name, count in (part.split("=") for part in text.split(","))}
    except ValueError:
        raise argparse.ArgumentTypeError("write it like Name=12,Other=9") from None


def main():
    p = argparse.ArgumentParser(description="Run the fictional factory")
    p.add_argument("path", nargs="?", default="fab.db", help="database to create (replaced if it exists)")
    p.add_argument("--days", type=float, help=f"stop after this many days, 1 to {MAX_DAYS}")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--tools", type=counts, default={}, metavar="GROUP=N,...",
                   help="tools in a group, such as Exposure=12,Testing=9; the others keep their usual number")
    p.add_argument("--layers", type=counts, default={}, metavar="PRODUCT=N,...",
                   help="layers in a product, such as Thistle=6; the others keep their usual number")
    a = p.parse_args()
    try:
        settings = Settings(days=a.days, seed=a.seed, tools=a.tools, layers=a.layers)
    except ValueError as e:
        p.error(str(e))
    report(simulate(a.path, settings))


if __name__ == "__main__":
    main()
