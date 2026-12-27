"""Watch a run in the browser: python -m fabsim.replay [fab.db]"""
import json
import sys
import webbrowser
from pathlib import Path

from fabsim import queries


def render(path):
    """The page that replays the run, as HTML."""
    with queries.connect(path) as db:
        rows = lambda sql: [list(r) for r in db.execute(sql)]
        data = {
            "end": queries.clock(db) / 60,
            "steps": rows("SELECT o.id, o.name, g.name, o.layer, p.name FROM operation o"
                          " LEFT JOIN tool_group g ON g.id = o.tool_group_id JOIN route r ON r.id = o.route_id"
                          " JOIN product p ON p.id = r.product_id ORDER BY o.layer IS NULL, o.layer, o.route_id, o.step"),
            "tools": rows("SELECT id, name FROM tool ORDER BY id"),
            "lots": rows("SELECT l.id, l.name, ROUND(l.due_min / 60, 3), p.name,"
                         " (SELECT id FROM operation o WHERE o.route_id = l.route_id AND step = 1) FROM lot l"
                         " JOIN route r ON r.id = l.route_id JOIN product p ON p.id = r.product_id ORDER BY l.id"),
            "events": rows("SELECT ROUND(e.at_min / 60, 3), e.kind, e.lot_id, e.tool_id, e.operation_id, e.detail FROM event e"
                           " WHERE e.lot_id IS NOT NULL OR e.kind IN ('shift', 'pm_start', 'pm_end') ORDER BY e.id"),
        }
    page = (Path(__file__).parent / "replay.html").read_text(encoding="utf-8")
    return page.replace("/*DATA*/null", json.dumps(data, separators=(",", ":")).replace("<", "\\u003c"))


def write(path):
    """Write the replay next to the database. Returns its path."""
    out = Path(path).resolve().with_name("replay.html")
    out.write_text(render(path), encoding="utf-8")
    return out


if __name__ == "__main__":
    page = write(sys.argv[1] if len(sys.argv) > 1 else "fab.db")
    print(f"Replay: {page}")
    webbrowser.open(page.as_uri())
