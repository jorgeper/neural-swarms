"""Every process of the engine runs the code of the command that was called, also in a folder with another copy."""

import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import venv
from pathlib import Path

import pydantic
import pytest
import trial

WINDOWS = sys.platform == "win32"
PACKAGE = Path(trial.ROOT) / "neural_swarms"

# Each copy's own __init__.py notes which process loaded it: one file per process, since several start at once.
NOTE = '''
import json, os, sys
from pathlib import Path
Path(os.environ["NOTES"], f"{os.getpid()}.json").write_text(json.dumps({"code": str(Path(__file__).parent), "words": sys.orig_argv[1:]}))
'''

# An agent that starts the helper programs it is given, as a real one does, and is done.
AGENT = '''
import json, subprocess, sys
def send(**m): print(json.dumps({"jsonrpc": "2.0", **m}), flush=True)
for line in sys.stdin:
    m = json.loads(line)
    if m.get("method") == "initialize": send(id=m["id"], result={"protocolVersion": 1})
    elif m.get("method") == "session/new":
        for server in m["params"]["mcpServers"]:
            subprocess.run([server["command"], *server["args"]], input='{"id": 1, "method": "ping"}\\n', text=True, check=True,
                           stdout=subprocess.DEVNULL)
        open("helpers.json", "w").write(json.dumps({s["name"]: s["args"][0] for s in m["params"]["mcpServers"]}))
        send(id=m["id"], result={"sessionId": "s"})
    elif m.get("method") == "session/prompt": send(id=m["id"], result={"stopReason": "end_turn"})
'''

# A team's own program. It imports a file that lies beside it, and says where it was started.
WORLD = '''
import json, sys
from pathlib import Path
import beside
for line in sys.stdin:
    m = json.loads(line)
    if "id" in m: print(json.dumps({"id": m["id"], "result": {"serverInfo": {"name": beside.NAME, "folder": str(Path.cwd())}}}), flush=True)
'''


@pytest.fixture
def copies(tmp_path, monkeypatch):
    """A clone, an installed copy, and a Python of its own for the command. Its supervisor is ended, whatever happens."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = str(probe.getsockname()[1])
    venv.create(tmp_path / "venv", with_pip=False, symlinks=not WINDOWS)
    python = tmp_path / "venv" / ("Scripts/python.exe" if WINDOWS else "bin/python")
    packages = next((tmp_path / "venv").glob("Lib/site-packages" if WINDOWS else "lib/python*/site-packages"))
    (packages / "needs.pth").write_text(str(Path(pydantic.__file__).parent.parent))
    for folder in (tmp_path / "clone", packages):
        shutil.copytree(PACKAGE, folder / "neural_swarms")
        (folder / "neural_swarms" / "__init__.py").write_text(NOTE)
        engine = folder / "neural_swarms" / "swarm.py"  # a supervisor that `launch` starts takes the usual port: not here
        engine.write_text(engine.read_text(encoding="utf-8").replace("8642", port), encoding="utf-8")
    home = (tmp_path / "home").resolve()
    for folder in (home, tmp_path / "notes", tmp_path / "team", tmp_path / "no programs"):
        folder.mkdir()
    for name in ("PYTHONPATH", "PYTHONSAFEPATH"):
        monkeypatch.delenv(name, raising=False)
    for name, value in {"NEURAL_SWARMS_HOME": home, trial.CARRIED: home, "NOTES": tmp_path / "notes",
                        "NEURAL_SWARMS_COMMANDS": python.name, "PATH": tmp_path / "no programs"}.items():
        monkeypatch.setenv(name, str(value))
    yield tmp_path / "clone", packages, python
    trial.end_processes(home)


def logged(run, kind):
    """What the run has logged of this kind. Nothing while its database is being made."""
    try:
        db = sqlite3.connect(f"{(run / 'events.db').as_uri()}?mode=ro", uri=True)
        try:
            return [json.loads(data) for (data,) in db.execute("select data from events where type = ?", [kind])]
        finally:
            db.close()
    except sqlite3.OperationalError:
        return []


@pytest.mark.slow
@pytest.mark.parametrize("which", ["installed", "clone"])
def test_every_process_runs_the_code_of_the_command_that_was_called(copies, tmp_path, which):
    clone, packages, python = copies
    code = packages / "neural_swarms"
    if which == "clone":  # as `uv run` has it: no copy, but the way to the clone
        shutil.rmtree(code)
        (packages / "clone.pth").write_text(str(clone))
        code = clone / "neural_swarms"
    command, status = python.with_name("neural-swarm.py"), python.with_name("status.py")
    command.write_text("from neural_swarms.swarm import main\nmain()\n")  # what an installer puts there
    status.write_text("from neural_swarms import providers\nproviders.logged_in('copilot')\n")
    agent, world = tmp_path / "agent.py", tmp_path / "team" / "world.py"
    agent.write_text(AGENT)
    world.write_text(WORLD)
    world.with_name("beside.py").write_text("NAME = 'beside'\n")
    swarm = json.dumps({"name": "whose", "goal": "g", "swarm": {"start": ["me"]},
                        "environment": {"name": "world", "command": [str(python), str(world)]},
                        "agents": [{"id": name, "command": [str(python), str(agent)], "model": "m", "budget_tokens": 1000,
                                    "prompt": "p"} for name in ("me", "never-woken")]})

    def call(program, *words, **more):
        ran = subprocess.run([python, program, *words], cwd=clone, capture_output=True, encoding="utf-8", timeout=60, **more)
        assert ran.returncode == 0, ran.stdout + ran.stderr
        return ran.stdout
    run = tmp_path / "home" / "runs" / call(command, "launch", "-", input=swarm).strip()
    call(status)
    trial.wait_for("the end of the run", lambda: logged(run, "run_done"), 60)

    notes = [json.loads(note.read_text()) for note in (tmp_path / "notes").iterdir()]
    for process in ("launch", "up", "run", "mailbox.py", "neural_swarms.copilot"):
        assert [Path(n["code"]) for n in notes if process in {Path(word).name for word in n["words"]}] == [code], process
    helpers = json.loads((run / "agents" / "me" / "helpers.json").read_text())
    assert {name: Path(file) for name, file in helpers.items()} == {"swarm": code / "mailbox.py", "world": code / "envlink.py"}
    [world] = logged(run, "environment_start")
    assert world["server"] == {"name": "beside", "folder": str(run / "environment")}
