"""A copy of the engine to try a change in, apart from the one that is installed, and the clean-up after it.

  uv run --frozen python tests/trial.py up             start one from this folder's code; prints its address and its home
  uv run --frozen python tests/trial.py down <home>    end it: its supervisor, its runs, its folder

Each copy has a home and a free port of its own, so several can be up at once, and a few sample runs: one that is
finished, one that is going on and one whose agent failed. Their agents are played by sample_agent.py: no model is
asked, no login is needed.

`down` also works after the copy crashed or was killed, and a second time. It finds the copy's processes by what
they carry in their environment, never by a number in a file: that may be another program's by now.
It deletes only a folder that `up` made, and never the real home.
"""

import argparse
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent.parent
REAL = "~/.neural-swarms"
PREFIX, MARKER = "neural-swarms-copy-", "test-copy.json"
CARRIED = "NEURAL_SWARMS_TEST_COPY"  # every process of a copy has it in its environment, with the copy's home
ENGINE = [sys.executable, "-m", "neural_swarms.swarm"]
DETACHED = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW}
            if sys.platform == "win32" else {"start_new_session": True})
SAMPLES = {"sample-finished": ("writer", "critic"), "sample-going": ("worker", "critic"), "sample-failed": ("broken", "critic")}


# ---------------------------------------------------------------- start

def up():
    home = Path(tempfile.mkdtemp(prefix=PREFIX)).resolve()
    (home / MARKER).write_text(json.dumps({"home": str(home)}))
    print(f"home:    {home}", flush=True)  # first: whoever is cut off from here on can still clean up
    try:
        url, runs = start(home)
    except BaseException:
        down(home)
        raise
    print(f"address: {url}\nruns:    {', '.join(runs)}\n\n"
          f"To use it, set NEURAL_SWARMS_HOME to that home, in every terminal.\n"
          f'To end it:  uv run --frozen python tests/trial.py down "{home}"')


def start(home):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = {**os.environ, "NEURAL_SWARMS_HOME": str(home), CARRIED: str(home)}
    with open(home / "supervisor.log", "a") as out:  # cwd: python -m takes the code from there, whatever is installed
        engine = subprocess.Popen([*ENGINE, "up", "--port", str(port)], cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                                  stdout=out, stderr=out, **DETACHED)
    url = f"http://127.0.0.1:{port}"
    wait_for("the supervisor", lambda: (home / "supervisor.alive").exists() or engine.poll() is not None)
    if engine.poll() is not None:
        raise SystemExit("FAILED: the supervisor did not start\n" + (home / "supervisor.log").read_text(errors="replace"))
    runs = []
    for name, parts in SAMPLES.items():
        ran = subprocess.run([*ENGINE, "launch", "-"], cwd=ROOT, env={**env, "NEURAL_SWARMS_COMMANDS": Path(sys.executable).name},
                             input=sample(name, parts), capture_output=True, encoding="utf-8", timeout=60)
        if ran.returncode:
            raise SystemExit(f"FAILED: {name} was not launched\n{ran.stderr}")
        runs.append(ran.stdout.strip())

    def shown():  # also proves that the page is this copy's, and not another program's on the same port
        try:
            with urllib.request.urlopen(f"{url}/api/runs", timeout=5) as page:
                states = {run["id"]: run["state"].split()[0] for run in json.load(page)}  # "running 0/2"
        except OSError:  # the list breaks off while a run's database is being made
            return False
        return [states.get(run) for run in runs] == ["finished", "running", "finished"]
    wait_for("the sample runs", shown)
    return url, runs


def sample(name, parts):
    agents = [{"id": part, "command": [sys.executable, str(ROOT / "tests" / "sample_agent.py"), part], "model": "sample",
               "budget_tokens": 1_000_000, "turn_minutes": 180, "prompt": f"You are the {part} of a sample run."} for part in parts]
    return json.dumps({"name": name, "goal": "Something to look at. No model is asked.", "agents": agents,
                       "swarm": {"start": [parts[0]]}})  # JSON is YAML


def wait_for(what, done, seconds=30):
    until = time.monotonic() + seconds
    while not done():
        if time.monotonic() > until:
            raise SystemExit(f"FAILED: {what} did not come up in {seconds} seconds")
        time.sleep(0.2)


# ---------------------------------------------------------------- clean up

def down(home):
    home = Path(home).expanduser().resolve()
    why = refused(home)
    if why:
        sys.exit(f"refused, nothing was touched: {why}")
    end_processes(home)  # also when the folder is gone: somebody may have deleted it while the copy was up
    if not home.exists():
        print(f"already gone: {home}")
        return
    delete(home)
    print(f"ended and deleted: {home}")


def refused(home):
    """Why this folder is not ours to end and delete, or None."""
    real = Path(REAL).expanduser().resolve()
    if home == real or home in real.parents or (home.exists() and real.exists() and home.samefile(real)):
        return f"{home} is the real home, or holds it"
    if not home.exists() or (home.name.startswith(PREFIX) and home.is_dir() and not any(home.iterdir())):
        return None  # gone, or all but gone: an earlier `down` could not delete the folder itself
    try:
        if Path(json.loads((home / MARKER).read_text())["home"]) == home:
            return None
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return f"{home} was not made by `trial.py up`"


def end_processes(home):
    until = time.monotonic() + 20
    while found := processes(home):  # again until there are none: one may have been starting another
        if time.monotonic() > until:
            sys.exit(f"FAILED: still running, and nothing was deleted: {', '.join(str(p.pid) for p in found)}")
        for process in found:
            try:
                process.kill()
            except psutil.Error:
                pass  # it has just ended
        psutil.wait_procs(found, timeout=5)


def processes(home):
    """The copy's processes and what they started. Not a terminal that only has NEURAL_SWARMS_HOME set to work on it."""
    found = set()
    for process in psutil.process_iter():
        try:
            env = process.environ()
            if at(env.get(CARRIED), home) or (at(env.get("NEURAL_SWARMS_HOME"), home) and is_engine(process.cmdline())):
                found |= {process, *process.children(recursive=True)}
        except (psutil.Error, OSError):
            pass  # another user's, the system's, or gone
    me = psutil.Process()
    return found - {me, *me.parents()}


def at(path, home):
    return bool(path) and Path(path).resolve() == home


def is_engine(words):
    """A supervisor or a run that was started by hand, in a terminal that has the copy's home set."""
    return any((word == "neural_swarms.swarm" or Path(word).stem == "neural-swarm") and then in ("up", "run")
               for word, then in zip(words, words[1:]))


def delete(home):
    """The marker goes last: what is left after a delete that failed can still be cleaned up."""
    long = Path(f"\\\\?\\{home}") if sys.platform == "win32" else home  # paths over 260 characters, too
    for attempt in range(20):
        try:
            for item in sorted(long.iterdir(), key=lambda item: item.name == MARKER):
                shutil.rmtree(item, onexc=writable) if item.is_dir() and not item.is_junction() and not item.is_symlink() else item.unlink()
            long.rmdir()
            return
        except OSError as problem:  # Windows lets go of a file a moment after its process ended
            left = problem
            time.sleep(0.25)
    sys.exit(f"FAILED: its processes are ended, but the folder cannot be deleted ({left}).\n"
             "Is a terminal or an editor open in it? Close that, and run this again.")


def writable(remove, path, problem):
    """Windows does not delete a read-only file, and git makes those."""
    if not isinstance(problem, PermissionError):
        raise problem
    os.chmod(path, stat.S_IRWXU)
    remove(path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("up", help="start a copy")
    commands.add_parser("down", help="end a copy and delete its folder").add_argument("home")
    args = parser.parse_args()
    up() if args.command == "up" else down(args.home)
