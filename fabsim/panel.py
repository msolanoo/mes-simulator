"""Control panel in your browser: python -m fabsim.panel [fab.db]

Runs only on this computer. Each run replaces the database.
"""
import argparse
import json
import os
import threading
import time
import webbrowser
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from fabsim import queries, replay
from fabsim.seed import minutes_per_lot, product_route
from fabsim.settings import BREAKDOWNS, LIMITS, MAX_LAYERS, MAX_STARTS_PER_DAY, MAX_TOOLS, PM_EVERY_DAYS, PM_HOURS, PRODUCTS, QUARTER_DAYS, SMALL_FACTORY, Settings
from fabsim.simulate import LOAD_MIN, SHIFTS, simulate

HERE = Path(__file__).parent


def run(path, settings):
    """Simulate into a temporary file, then swap it in, so readers never see half a run."""
    path = Path(path).resolve()
    draft = path.with_name(path.name + ".new")
    simulate(draft, settings).close()
    for attempt in range(50):
        try:
            os.replace(draft, path)
            return
        except PermissionError:            # Windows: someone is reading the old file right now
            time.sleep(0.1)
    raise ValueError("The last run's file is in use. Close whatever has it open and try again.")


def results(path):
    with queries.connect(path) as db:
        return {"summary": queries.get_run_summary(db),
                "quarters": queries.get_performance_against_schedule(db)["periods"]}


def facts():
    return {"defaults": {**dict(json_rows(Settings(days=91))), "days": 91}, "products": {
        k: {**p, "by_layers": {n: {"steps": len(product_route(k, n)), "minutes": minutes_per_lot(k, n)}
                               for n in range(1, MAX_LAYERS + 1)}}
        for k, p in PRODUCTS.items()}, "max_tools": MAX_TOOLS, "max_layers": MAX_LAYERS,
            "load_min": LOAD_MIN, "shift_hours": shift_hours(), "small": SMALL_FACTORY, "pm": {"every_days": PM_EVERY_DAYS, "hours": PM_HOURS}, "limits": LIMITS,
            "breakdowns": list(BREAKDOWNS), "quarter_days": QUARTER_DAYS, "max_starts": MAX_STARTS_PER_DAY}


def shift_hours():
    """Hours a day that each shift can start lots, without the shift changes."""
    ends = [start for start, _ in SHIFTS[1:]] + [24]
    return {name: sum(end - start for (start, label), end in zip(SHIFTS, ends) if label.startswith(name)) for name in ("Day", "Night")}


def json_rows(settings):
    return [(k, json.loads(v)) for k, v in settings.rows()]


def make_server(path, port=0):
    busy = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def send(self, status, body, kind="application/json"):
            data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def is_local(self):
            """Refuse other websites that try to reach this page through the browser."""
            port = self.server.server_port
            hosts = (f"127.0.0.1:{port}", f"localhost:{port}")
            origin = self.headers.get("Origin")
            return self.headers.get("Host") in hosts and origin in (None, *(f"http://{h}" for h in hosts))

        def do_GET(self):
            if not self.is_local():
                return self.send(403, {"error": "Not allowed"})
            page = self.path.split("?")[0]
            try:
                if page == "/":
                    self.send(200, (HERE / "panel.html").read_text(encoding="utf-8"), "text/html")
                elif page == "/facts":
                    self.send(200, facts())
                elif page == "/results":
                    self.send(200, results(path))
                elif page == "/replay":
                    self.send(200, replay.render(path), "text/html")
                else:
                    self.send(404, {"error": "Not found"})
            except queries.NotFound as e:
                self.send(404, {"error": str(e)})

        def do_POST(self):
            if not self.is_local() or self.headers.get("Content-Type") != "application/json":
                return self.send(403, {"error": "Not allowed"})
            size = int(self.headers.get("Content-Length") or 0)
            if self.path != "/run" or not 0 < size < 10_000:
                return self.send(400, {"error": "Bad request"})
            body = self.rfile.read(size)
            if not busy.acquire(blocking=False):
                return self.send(409, {"error": "A run is already in progress."})
            try:
                data = json.loads(body)
                if not isinstance(data, dict) or data.get("days") is None:
                    raise ValueError("Choose a number of days.")
                run(path, Settings.from_dict(data))
                self.send(200, results(path))
            except (ValueError, TypeError) as e:
                self.send(400, {"error": str(e)})
            finally:
                busy.release()

        def log_message(self, *args):
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main():
    p = argparse.ArgumentParser(description="Factory control panel")
    p.add_argument("path", nargs="?", default="fab.db")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-browser", action="store_true")
    a = p.parse_args()
    url = f"http://127.0.0.1:{a.port}"
    try:
        server = make_server(a.path, a.port)
    except OSError:
        print(f"The panel already seems to be open at {url}")
    else:
        print(f"Factory control panel: {url}\nKeep this window open while you use it. Close it to stop.")
        if not a.no_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        return
    if not a.no_browser:
        webbrowser.open(url)


if __name__ == "__main__":
    main()
