"""A test copy is apart from everything else, and its clean-up ends and deletes only that copy."""

import json
import os
import subprocess
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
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
    mark(home)
    monkeypatch.setenv("USERPROFILE" if WINDOWS else "HOME", str(me))
    monkeypatch.setattr(trial, "end_processes", lambda home: pytest.fail("it went on to end processes"))
    return home


def mark(home):
    (home / trial.MARKER).write_text(json.dumps({"home": str(home.resolve())}))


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
    empty = tmp_path / f"{trial.PREFIX}empty"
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
    mark(home)
    trial.delete(home.resolve())
    assert not home.exists() and (outside / "mine.txt").exists()


@pytest.mark.parametrize("before", [True, False])
def test_a_folder_that_appears_during_the_clean_up_stays(before, tmp_path, monkeypatch):
    home = (tmp_path / "copy").resolve()
    if before:
        home.mkdir()
        mark(home)

    def meanwhile(home):  # the copy is gone, and somebody makes a folder of that name
        if before:
            (home / trial.MARKER).unlink()
        home.mkdir(exist_ok=True)
        (home / "mine.txt").write_text("keep")
    monkeypatch.setattr(trial, "end_processes", meanwhile)
    if before:
        with pytest.raises(SystemExit, match="left as it is"):
            trial.down(home)
    else:
        trial.down(home)
    assert (home / "mine.txt").exists()


def test_a_folder_that_could_not_be_deleted_can_be_cleaned_up_later(tmp_path, monkeypatch):
    home = (tmp_path / "copy").resolve()
    home.mkdir()
    mark(home)
    with monkeypatch.context() as patch:
        patch.setattr(trial.time, "sleep", lambda seconds: None)
        patch.setattr(Path, "rmdir", lambda self: (_ for _ in ()).throw(PermissionError("a terminal is open in it")))
        with pytest.raises(SystemExit, match="a terminal is open in it"):
            trial.delete(home)
    assert trial.refused(home) is None
    trial.delete(home)
    assert not home.exists()


@pytest.mark.parametrize("words, engine", [
    ("python -m neural_swarms.swarm up --port 1", True),
    ("/venv/bin/python3.12 -u -X utf8 -m neural_swarms.swarm run a-run", True),
    ("/bin/neural-swarm up", True),
    ("python.exe /bin/neural-swarm.exe run a-run", True),
    ("python -m neural_swarms.swarm ls", False),
    ("neural-swarm wait up", False),
    ("python watch.py neural-swarm up", False),
    ("python -m watch neural_swarms.swarm up", False),
    ("python -c input() neural-swarm up", False),
    ("grep neural-swarm up", False),
    ("python", False),
    ("", False),
])
def test_only_the_engine_itself_counts_as_the_engine(words, engine):
    assert trial.is_engine(words.split()) is engine


def test_a_relative_home_starts_from_the_folder_of_its_process(tmp_path, monkeypatch):
    class Process:
        def cwd(self):
            return str(tmp_path / "theirs")
    (tmp_path / "ours").mkdir()
    monkeypatch.chdir(tmp_path / "ours")
    assert trial.at("copy", (tmp_path / "theirs" / "copy").resolve(), Process())
    assert not trial.at("copy", (tmp_path / "ours" / "copy").resolve(), Process())


def test_what_still_runs_is_ended_when_the_folder_is_already_gone(tmp_path, capsys):
    home = (tmp_path / "gone").resolve()
    left = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE, env={**os.environ, trial.CARRIED: str(home)})
    try:
        trial.down(home)
        assert left.wait(5) is not None and "already gone" in capsys.readouterr().out
    finally:
        left.kill()
        left.wait()


def call(*words):
    """Its exit code, and what it said. Never raises: the caller may have another copy to clean up."""
    ran = subprocess.Popen([sys.executable, trial.__file__, *map(str, words)],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        said = ran.communicate(timeout=60)[0]
    except subprocess.TimeoutExpired:
        for process in [*psutil.Process(ran.pid).children(recursive=True), ran]:
            process.kill()
        said = ran.communicate()[0] + "\nit took over 60 seconds"
    return ran.returncode, said


@pytest.fixture
def two_copies():
    """What the two `up` said. Each copy that was begun is cleaned up, also when the other or the test failed."""
    with ThreadPoolExecutor() as pool:
        ups = list(pool.map(call, ["up", "up"]))
        yield ups
        homes = [line.split(":", 1)[1].strip() for _, said in ups for line in said.splitlines() if line.startswith("home:")]
        downs = list(pool.map(lambda home: call("down", home), homes))
    assert [code for code, _ in downs] == [0] * len(homes), downs


def runs_of(address):
    with urllib.request.urlopen(f"{address}/api/runs", timeout=5) as page:
        return {run["id"] for run in json.load(page)}


def words_of(process):
    """Its command line. One that ended since it was listed has none."""
    try:
        return process.cmdline()
    except psutil.Error:
        return []


@pytest.mark.slow
def test_two_copies_are_up_at_once_and_each_is_cleaned_up_also_after_a_crash(two_copies):
    copies = []
    for code, said in two_copies:
        assert code == 0, said
        said = dict(line.split(":", 1) for line in said.splitlines()[:3])
        copies.append((Path(said["home"].strip()), said["address"].strip(), set(said["runs"].strip().split(", "))))
    (crashed, one, runs), (other, two, others) = copies
    assert crashed != other and one != two
    assert runs_of(one) == runs and runs_of(two) == others
    draft = next(crashed.glob("runs/sample-finished-*/agents/writer/draft.md"))
    assert "At four the lamp went out" in draft.read_text()  # the second draft: the two agents have talked

    # A program in a terminal that is set to work on the copy is not the copy's, whatever its arguments are.
    terminal = subprocess.Popen([sys.executable, "-c", "input()", "neural-swarm", "up"], stdin=subprocess.PIPE,
                                env={**os.environ, "NEURAL_SWARMS_HOME": str(crashed)})
    try:
        supervisor = [process for process in trial.processes(crashed) if "up" in words_of(process)]
        assert supervisor
        for process in supervisor:  # on Windows there are two: the venv's python starts the real one
            process.kill()
        psutil.wait_procs(supervisor, timeout=10)
        going = trial.processes(crashed)
        assert any("sample_agent.py" in " ".join(words_of(process)) for process in going)  # its run goes on without it
        code, said = call("down", crashed)
        assert code == 0 and "ended and deleted" in said, said
        assert not crashed.exists() and not any(process.is_running() for process in going)
        assert terminal.poll() is None
    finally:
        terminal.kill()
        terminal.wait()
    code, said = call("down", crashed)
    assert code == 0 and "already gone" in said, said
    assert runs_of(two) == others and trial.processes(other)
    code, said = call("down", other)
    assert code == 0 and not other.exists() and not trial.processes(other), said
