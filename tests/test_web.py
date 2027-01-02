"""The browser view's server: what it answers about the runs, also about one that is still starting."""

import json
import sqlite3
import urllib.request

import pytest

from neural_swarms import swarm, web


@pytest.fixture
def runs(tmp_path, monkeypatch):
    monkeypatch.setattr(web, "RUNS", tmp_path)
    monkeypatch.setattr(swarm, "RUNS", tmp_path)
    return tmp_path


@pytest.fixture
def address():
    server = web.ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    server.daemon_threads = True
    web.threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def add_run(runs, run_id, spec='{"name": "x", "agents": [{"id": "a"}]}'):
    (runs / run_id).mkdir()
    (runs / run_id / "swarm.json").write_text(spec)


def add_log(run_id, *types):
    db = swarm.open_db(run_id)
    for type_ in types:
        swarm.log(db, None, type_)
    db.close()


def add_log_without_tables(runs, run_id):
    """As open_db leaves it between its first statement and its second."""
    db = sqlite3.connect(runs / run_id / "events.db")
    db.execute("pragma journal_mode=wal")
    db.close()


def test_runs_that_are_still_starting_do_not_hide_the_others(runs, address):
    add_run(runs, "done")
    add_log("done", "run_start", "run_done")
    add_run(runs, "no-table")
    add_log_without_tables(runs, "no-table")
    add_run(runs, "half-written", spec='{"name": "x", "age')
    with urllib.request.urlopen(f"{address}/api/runs", timeout=5) as answer:
        states = {run["id"]: run["state"] for run in json.load(answer)}
    assert states == {"done": "finished", "no-table": "waiting", "half-written": "waiting"}


def test_the_page_of_a_run_that_is_still_starting_waits_for_its_events(runs, address):
    add_run(runs, "new")
    add_log_without_tables(runs, "new")
    with urllib.request.urlopen(f"{address}/api/runs/new/events", timeout=5) as answer:
        assert answer.readline() == b": still here\n"
        add_log("new", "run_start")
        lines = iter(answer.readline, b"")
        assert next(line for line in lines if line.startswith(b"id:")) == b"id: 1\n"


def test_a_run_past_its_start_still_reports_what_is_broken(runs):
    add_run(runs, "bad-log")
    (runs / "bad-log" / "events.db").write_bytes(b"not a database, whatever its name says" * 30)
    with pytest.raises(sqlite3.DatabaseError):
        web.run_info("bad-log")
    add_run(runs, "bad-swarm", spec="{")
    add_log("bad-swarm", "run_start")
    with pytest.raises(ValueError):
        web.run_info("bad-swarm")
