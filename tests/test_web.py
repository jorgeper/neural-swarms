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
    web.threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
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


def test_the_paths_of_files_have_slashes_and_open(runs, address):
    add_run(runs, "r1")
    (runs / "r1" / "agents" / "writer").mkdir(parents=True)
    (runs / "r1" / "agents" / "writer" / "draft.md").write_text("At four the lamp went out.")
    with urllib.request.urlopen(f"{address}/api/runs/r1/files", timeout=5) as answer:
        assert [file["path"] for file in json.load(answer)] == ["agents/writer/draft.md", "swarm.json"]
    with urllib.request.urlopen(f"{address}/api/runs/r1/file?path=agents/writer/draft.md", timeout=5) as answer:
        assert answer.read() == b"At four the lamp went out."


def test_the_screen_of_the_feed_keeps_its_arrows(runs, address):
    add_run(runs, "r1")
    with urllib.request.urlopen(f"{address}/api/runs/r1/renderer", timeout=5) as answer:
        page = answer.read().decode("utf-8")
    assert "\u2192" in page and "\u00b7" in page and "\u00e2\u2020" not in page


@pytest.mark.parametrize("encoding", ["utf-8", None])
def test_a_page_of_the_swarms_own_opens_in_either_encoding(runs, encoding):
    """None: this machine's, in which launch writes the page."""
    add_run(runs, "r1")
    (runs / "r1" / "renderer.html").write_text("<html><p>caf\u00e9</p></html>", encoding=encoding)
    assert "caf\u00e9" in web.renderer("r1")
