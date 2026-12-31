"""A run says how it ended, also when its process was ended from outside."""

import json
import os
import sqlite3
import subprocess
import sys
import time

import pytest

from neural_swarms import ending, github, swarm

WINDOWS = sys.platform == "win32"


@pytest.fixture
def runs(tmp_path, monkeypatch):
    home = tmp_path / "engine"
    for module in (ending, swarm, github):
        monkeypatch.setattr(module, "RUNS", home / "runs")
    monkeypatch.setattr(github, "HOME", home)
    monkeypatch.setattr(swarm, "supervisor", lambda: None)
    (home / "runs").mkdir(parents=True)
    return home / "runs"


@pytest.fixture
def start(runs):
    """A run whose harness is a program that only waits."""
    started = []

    def go(run_id="a-1", events=("run_start",)):
        (runs / run_id).mkdir()
        db = swarm.open_db(run_id)
        for type_ in events:
            swarm.log(db, None, type_, stopped=False, outcome="quiescent")
        db.close()
        process = subprocess.Popen([sys.executable, "-c", "import os, time; print(os.getpid(), flush=True); time.sleep(60)"],
                                   stdout=subprocess.PIPE, text=True)
        started.append(process)
        (runs / run_id / "harness.pid").write_text(process.stdout.readline().strip())  # a venv's python starts another
        return process
    yield go
    for process in started:
        process.kill()
        process.wait()


def last(runs, run_id="a-1"):
    db = sqlite3.connect(runs / run_id / "events.db")
    try:
        type_, data = db.execute("select type, data from events order by id desc limit 1").fetchone()
        return type_, json.loads(data)
    finally:
        db.close()


def end(runs, process, code, run_id="a-1"):
    """From outside, and with this exit code where the system lets us choose."""
    os.kill(int((runs / run_id / "harness.pid").read_text()), code)
    return process.wait(10)


def test_a_run_that_was_killed_is_over_and_says_with_which_code(runs, start, capsys):
    code = end(runs, start(), 9)
    assert swarm.status("a-1").startswith("running")
    said = ending.record("a-1", code)
    assert f"exit code {code}" in said and "from outside" in said
    assert last(runs) == ("run_done", {"stopped": False, "outcome": "died", "why": said, "exit_code": code})
    assert swarm.status("a-1") == "finished" and not (runs / "a-1" / "harness.pid").exists()
    log = (runs / "a-1" / "harness.log").read_text(encoding="utf-8")
    assert log.startswith(time.strftime("%Y-%m-%d ")) and said in log
    assert swarm.wait("a-1", 0)[0] == 1 and said in swarm.show(swarm.summary("a-1"))
    assert "died" in swarm.describe(*last(runs))


def test_a_run_that_ended_by_itself_keeps_its_own_word(runs, start):
    process = start(events=("run_start", "run_done"))
    before = last(runs)
    said = ending.record("a-1", 0)
    assert last(runs) == before and said == "it ended by itself: quiescent (exit code 0)"
    assert said in (runs / "a-1" / "harness.log").read_text(encoding="utf-8")
    assert process.poll() is None


@pytest.mark.skipif(not WINDOWS, reason="elsewhere a run that is stopped says so itself")
def test_a_stopped_run_is_told_from_a_killed_one(runs, start):
    process = start()
    swarm.stop("a-1")
    process.wait(10)
    kind, data = last(runs)
    assert kind == "run_done" and data["stopped"] and data["outcome"] == "stopped" and "neural-swarm stop" in data["why"]
    assert not (runs / "a-1" / ".stopping").exists()
    with pytest.raises(SystemExit, match="isn't running"):
        swarm.stop("a-1")


@pytest.mark.skipif(not WINDOWS, reason="only Windows says when a process started")
def test_a_number_that_belongs_to_another_program_now_is_left_alone(runs, start):
    process = start()
    old = time.time() - 3600
    os.utime(runs / "a-1" / "harness.pid", (old, old))  # written long before this program started
    assert ending.find("a-1") is None
    with pytest.raises(SystemExit, match="isn't running"):
        swarm.stop("a-1")
    assert process.poll() is None


def test_a_new_supervisor_follows_the_runs_that_go_on_and_closes_the_others(runs, start):
    going, gone = start("going-1"), start("gone-1")
    end(runs, gone, 9, "gone-1")
    running = ending.at_start()
    assert list(running) == ["going-1"] and running["going-1"].poll() is None
    assert last(runs, "gone-1")[1]["outcome"] == "died" and last(runs, "going-1")[0] == "run_start"
    code = end(runs, going, 9, "going-1")
    assert running["going-1"].wait() == (code if WINDOWS else -1)


@pytest.mark.skipif(not WINDOWS, reason="the GitHub login is for Windows")
def test_a_new_supervisor_takes_the_login_of_dead_runs_only(runs, start, monkeypatch):
    gone = start("gone-1")
    start("going-1")
    end(runs, gone, 9, "gone-1")
    (runs / "old-1").mkdir()
    files = {name: runs / name / "homes" / "me" / "github" for name in ("gone-1", "going-1", "old-1")}
    for folder in files.values():
        folder.mkdir(parents=True)
        for name in ("hosts.yml", "git.config", ".hosts.yml.7.tmp", "config.yml"):
            (folder / name).write_text("made up")
    (files["old-1"] / "hosts.yml").unlink()  # half of it is enough
    for name in ("REQUESTS", "HEARTBEAT", "LOCK"):
        monkeypatch.setattr(swarm, name, runs.parent / name.lower())
    monkeypatch.setattr("neural_swarms.web.serve", lambda port: None)
    monkeypatch.setattr(swarm.signal, "signal", lambda *_: None)
    followed = []
    monkeypatch.setattr(swarm, "supervise", lambda url, running: followed.extend(running))
    swarm.up()
    assert followed == ["going-1"]
    assert sorted(f.name for f in files["going-1"].iterdir()) == [".hosts.yml.7.tmp", "config.yml", "git.config", "hosts.yml"]
    for name in ("gone-1", "old-1"):
        assert [f.name for f in files[name].iterdir()] == ["config.yml"]
