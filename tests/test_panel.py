import json
import threading
import urllib.error
import urllib.request

import pytest

from fabsim.panel import make_server


@pytest.fixture
def panel(tmp_path):
    server = make_server(tmp_path / "fab.db")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def ask(url, body=None, **headers):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data, {"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(request) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def test_run_then_replay(panel):
    assert ask(panel + "/")[0] == 200
    assert ask(panel + "/results")[0] == 404                 # nothing has run yet
    status, body = ask(panel + "/run", {"days": 10, "breakdowns": "off"})
    assert status == 200 and json.loads(body)["summary"]["breakdowns"] == 0
    assert ask(panel + "/run", {"days": 5})[0] == 200        # a second run replaces the first
    assert json.loads(ask(panel + "/results")[1])["summary"]["days_run"] == 5
    assert "/*DATA*/null" not in ask(panel + "/replay")[1]


@pytest.mark.parametrize("body", [{}, [], {"days": 400}, {"days": 5, "path": "x"}, {"days": "5"}])
def test_bad_settings_are_explained(panel, body):
    status, text = ask(panel + "/run", body)
    assert status == 400 and json.loads(text)["error"]


def test_other_websites_are_refused(panel):
    assert ask(panel + "/run", {"days": 5}, Origin="https://example.com")[0] == 403
    assert ask(panel + "/run", {"days": 5}, Host="example.com")[0] == 403
    assert ask(panel + "/run", {"days": 5}, **{"Content-Type": "text/plain"})[0] == 403
