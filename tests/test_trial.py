"""A test copy is apart from everything else, and its clean-up ends and deletes only that copy."""

import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

import psutil
import pytest
import trial

WINDOWS = sys.platform == "win32"


@pytest.fixture
def real(tmp_path, monkeypatch):
    """A stand-in for the real home. Even a marker in it does not make it a copy."""
    me = tmp_path / "me"
    home = me / ".neural-swarms"
    (home / "runs").mkdir(parents=True)
    (home / trial.MARKER).write_text(json.dumps({"home": str(home.resolve())}))
    monkeypatch.setenv("USERPROFILE" if WINDOWS else "HOME", str(me))
    monkeypatch.setattr(trial, "end_processes", lambda home: pytest.fail("it went on to end processes"))
    return home


def link(path, target):
    if WINDOWS:
        import _winapi
        _winapi.CreateJunction(str(target), str(path))  # a symlink needs rights there
    else:
        path.symlink_to(target, target_is_directory=True)
    return path


def test_the_real_home_is_refused_however_it_is_named(real, tmp_path, monkeypatch):
    monkeypatch.chdir(real / "runs")
    names = [real, real.parent, "~/.neural-swarms", "..", link(tmp_path / "link", real), str(real) + os.sep]
    for name in [*names, str(real).upper()] if WINDOWS else names:
        with pytest.raises(SystemExit, match="refused, nothing was touched: .* is the real home, or holds it"):
            trial.down(name)
    assert (real / "runs").is_dir()


def test_a_folder_that_is_not_a_copy_is_refused(real, tmp_path):
    other = tmp_path / "other"  # a home that somebody made by hand, or a project
    other.mkdir()
    (other / "mine.txt").write_text("keep")
    for marker in (None, "{", "[]", json.dumps({"home": str(real)})):
        if marker:
            (other / trial.MARKER).write_text(marker)
        with pytest.raises(SystemExit, match="was not made by"):
            trial.down(other)
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(SystemExit, match="was not made by"):
        trial.down(empty)
    assert (other / "mine.txt").exists() and empty.is_dir()


def test_what_a_link_in_the_copy_points_to_stays(tmp_path):
    home, outside = tmp_path / "copy", tmp_path / "outside"
    for folder in (home / "runs", outside):
        folder.mkdir(parents=True)
    (outside / "mine.txt").write_text("keep")
    link(home / "link", outside)
    link(home / "runs" / "link", outside)
    (home / "runs" / "read-only.txt").write_text("git makes those")
    (home / "runs" / "read-only.txt").chmod(0o444)
    trial.delete(home.resolve())
    assert not home.exists() and (outside / "mine.txt").exists()


def test_what_still_runs_is_ended_when_the_folder_is_already_gone(tmp_path, capsys):
    home = (tmp_path / "gone").resolve()
    left = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE, env={**os.environ, trial.CARRIED: str(home)})
    try:
        trial.down(home)
        assert left.wait(5) is not None and "already gone" in capsys.readouterr().out
    finally:
        left.kill()
        left.wait()


def begin(*words):
    return subprocess.Popen([sys.executable, trial.__file__, *map(str, words)],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def call(*words, begun=None):
    ran = begun or begin(*words)
    out, problem = ran.communicate(timeout=120)
    assert ran.returncode == 0, problem
    return out


def runs_of(address):
    with urllib.request.urlopen(f"{address}/api/runs", timeout=5) as page:
        return {run["id"] for run in json.load(page)}


def test_two_copies_are_up_at_once_and_each_is_cleaned_up_also_after_a_crash():
    copies, begun = [], [begin("up"), begin("up")]
    try:
        for said in [call(begun=up) for up in begun]:
            said = dict(line.split(":", 1) for line in said.splitlines()[:3])
            copies.append((Path(said["home"].strip()), said["address"].strip(), set(said["runs"].strip().split(", "))))
        (crashed, one, runs), (other, two, others) = copies
        assert crashed != other and one != two
        assert runs_of(one) == runs and runs_of(two) == others
        draft = next(crashed.glob("runs/sample-finished-*/agents/writer/draft.md"))
        assert "At four the lamp went out" in draft.read_text()  # the second draft: the two agents have talked

        # A terminal that is set to work on the copy is not the copy's.
        terminal = subprocess.Popen([sys.executable, "-c", "input()", "up"], stdin=subprocess.PIPE,
                                    env={**os.environ, "NEURAL_SWARMS_HOME": str(crashed)})
        try:
            supervisor = [process for process in trial.processes(crashed) if "up" in process.cmdline()]
            assert supervisor
            for process in supervisor:  # on Windows there are two: the venv's python starts the real one
                process.kill()
            psutil.wait_procs(supervisor, timeout=10)
            going = trial.processes(crashed)
            assert any("sample_agent.py" in " ".join(process.cmdline()) for process in going)  # its run goes on without it
            assert "ended and deleted" in call("down", crashed)
            assert not crashed.exists() and not any(process.is_running() for process in going)
            assert terminal.poll() is None
        finally:
            terminal.kill()
            terminal.wait()
        assert "already gone" in call("down", crashed)
        assert runs_of(two) == others and trial.processes(other)
    finally:
        for home, *_ in copies:
            call("down", home)
    assert not other.exists() and not trial.processes(other)
