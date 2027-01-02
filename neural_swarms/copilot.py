"""GitHub Copilot CLI as a swarm agent: what is its own about it.

It is driven over ACP (`copilot --acp`) by swarm.Agent, on the login it already has. Four things
differ from the other ACP agents:

  sandbox   Its shell commands run in Copilot's own sandbox, which also works on Windows. By default
            Copilot may ask to run a command again outside it, and that question looks like any other,
            so permissions.py cannot refuse it: write_settings() turns it off (allowBypass).
            Only you can switch the sandbox off (NEURAL_SWARMS_SANDBOX=off at launch): see NO_SANDBOX.
  tools     The harness's MCP servers run outside that sandbox: they write in the run, where the agent
            may not. Copilot's questions name a tool without its server, so flags() allows ours by server.
  tokens    Its totals come at the end of a turn and count from the start of its process: see Meter.
  steering  It can take a message into a running turn, when it says so (can_steer), and answers whether it did (took).

  python -m neural_swarms.copilot        is Copilot logged in? Exit code 0 or 1. No prompt is sent
"""

import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from .github import git_environment

NO_SANDBOX = ("no sandbox for GitHub Copilot agents (NEURAL_SWARMS_SANDBOX=off): only the harness's permission check limits "
              "them, and a shell command can get past it, to your files and your logins")


def settings(roots, readable=(), hide=(), network=True, local=True, off=False):
    """Copilot's settings.json for one agent: its sandbox, on and locked. off: you switched it off."""
    # Copilot adds the working directory itself. What is hidden is left out when something in it is granted:
    # a denied path wins over what is inside it, and what is not granted cannot be reached anyway.
    granted = [Path(p) for p in [*roots, *readable]]
    denied = [str(p) for p in hide if not any(g == Path(p) or Path(p) in g.parents for g in granted)]
    return {"sandbox": {
        "enabled": not off, "allowBypass": False, "sandboxMcpServers": False,
        "auth": {"git": False, "gh": False},
        "userPolicy": {
            "filesystem": {"readwritePaths": [str(p) for p in roots], "readonlyPaths": [str(p) for p in readable],
                           "deniedPaths": denied},
            "network": {"allowOutbound": bool(network), "allowLocalNetwork": bool(local)}}}}


def write_settings(home_dir, roots, readable=(), hide=(), network=True, local=True, off=False):
    """Into the agent's home in the run, which is not one of the folders it may write. local: may its commands reach
    servers on this machine? Not in a private swarm: the engine's own page shows every agent's files."""
    folder = Path(home_dir) / ".copilot"
    folder.mkdir(parents=True, exist_ok=True)
    (Path(home_dir) / "tmp").mkdir(exist_ok=True)
    (folder / "settings.json").write_text(json.dumps(settings(roots, readable, hide, network, local, off), indent=2), encoding="utf-8")


def check_settings(home_dir, roots, network=True, off=False):
    """Nothing starts without its lock: Copilot takes a settings file that is missing or broken for its defaults, and
    those let an agent ask its way out. off is what the run recorded at its launch: the file must say the same."""
    try:
        box = json.loads((Path(home_dir) / ".copilot" / "settings.json").read_text(encoding="utf-8"))["sandbox"]
        policy = box["userPolicy"]
        locked = (box["enabled"] is (not off) and box["allowBypass"] is False
                  and policy["network"]["allowOutbound"] is bool(network)
                  and set(policy["filesystem"]["readwritePaths"]) == {str(r) for r in roots})
    except (OSError, ValueError, KeyError, TypeError) as broken:
        raise RuntimeError(f"its sandbox settings cannot be read ({type(broken).__name__}), so it is not started") from None
    if not locked:
        raise RuntimeError("its sandbox settings are not what its policies say, so it is not started")


def add_github(home_dir, login, path):
    """Point the agent's commands at its GitHub login (github.py). Only its commands: Copilot itself asks `gh`
    who you are, and must find yours. path: the PATH they have otherwise. An agent without a network gets none."""
    file = Path(home_dir) / ".copilot" / "settings.json"
    saved = json.loads(file.read_text(encoding="utf-8"))
    policy = saved["sandbox"]["userPolicy"]
    if not policy["network"]["allowOutbound"]:
        return {}
    folder = login(home_dir)
    if not folder:
        return {}
    files = policy["filesystem"]
    files["readonlyPaths"] = [*(p for p in files["readonlyPaths"] if p != str(folder)), str(folder)]
    saved["env"] = {"PATH": str(folder / "bin") + os.pathsep + path}
    file.write_text(json.dumps(saved, indent=2), encoding="utf-8")
    return git_environment(folder)


def environment(home_dir):
    scratch = str(Path(home_dir) / "tmp")  # Copilot's sandbox lets a command write the temp folder: one of its own
    return {"COPILOT_HOME": str(Path(home_dir) / ".copilot"), "TMPDIR": scratch, "TEMP": scratch, "TMP": scratch,
            "COPILOT_AUTO_UPDATE": "false",
            "COPILOT_ALLOW_ALL": "false"}  # yours would let it act without asking, whatever its session is told


def author(folder):
    """Who commits in this folder, for git in the sandbox: it cannot read your own git settings there."""
    env = {}
    for key, names in (("user.name", ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME")), ("user.email", ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"))):
        try:
            value = subprocess.run(["git", "config", key], cwd=folder, capture_output=True, text=True, encoding="utf-8").stdout.strip()
        except OSError:  # no git here
            return {}
        env |= {name: os.environ.get(name) or value for name in names if os.environ.get(name) or value}
    return env


def flags(world=None, network=True, off=False):
    """--sandbox: commands fail when the sandbox cannot run here, instead of running without it.
    Without a network its own web tool, which is not a command, is not there."""
    return [*([] if off else ["--sandbox"]), "--disable-builtin-mcps", "--allow-tool=swarm", *([f"--allow-tool={world}"] if world else []),
            *([] if network else ["--excluded-tools=web_fetch"])]


def can_steer(started):
    """Does its answer to `initialize` say that it takes a message into a running turn (`_session/steering`)?"""
    meta = started.get("_meta") if isinstance(started, dict) else None
    steering = meta.get("steering") if isinstance(meta, dict) else None
    return isinstance(steering, dict) and steering.get("supported") is True


def took(answer):
    """Did it take the message? answer: the finished future of a `_session/steering`. Only "injected" is a yes: no
    turn running ("promptRequired"), an error, no answer or any other one means that it has to be sent another way.
    It reads what it took before its next call to the model; a turn that is cancelled first drops it: see read_in_turn."""
    if answer.cancelled() or answer.exception():
        return False
    said = answer.result()
    return isinstance(said, dict) and said.get("outcome") == "injected"


def read_in_turn(home_dir, session):
    """From Copilot's own record of a session: every message the model got, and whether the record of the last turn
    ends with a cancel (nothing more comes then). One that was added to a running turn is there as "steering", or as
    "queued" when it came during the last text of the turn: the model has both, so how it came is not asked."""
    read, cancelled = [], False
    try:
        lines = (Path(home_dir) / ".copilot" / "session-state" / session / "events.jsonl").read_bytes().splitlines()
    except OSError:
        return read, cancelled
    for line in lines:
        try:
            event = json.loads(line)
            kind, data = event["type"], event.get("data") or {}
            if kind == "abort":
                cancelled = True
            elif kind == "user.message":
                read.append(str(data.get("content")))
                cancelled = False  # a new turn, or more of this one
        except (ValueError, KeyError, TypeError, AttributeError):
            continue  # the last line may be half written
    return read, cancelled


class Meter:
    """The tokens of one agent, in neural-code's keys (prompt includes cached).

    At the end of a turn Copilot says what its process used since it started: exact, and it replaces what
    was there. During a turn it only says, after each model call, how large the context is: that is about
    what the call cost, so it is added up, and the budget holds before the turn ends."""

    def __init__(self, before=None):
        self.before = {k: int((before or {}).get(k) or 0) for k in ("prompt_tokens", "completion_tokens", "cached_tokens")}
        self.process, self.estimate = dict.fromkeys(self.before, 0), 0

    def total(self):
        both = {k: self.before[k] + self.process[k] for k in self.before}
        both["prompt_tokens"] += self.estimate
        return both

    def model_call(self, context):
        self.estimate += context
        return self.total()

    def turn_ended(self, usage):
        shown = self.process["prompt_tokens"] + self.process["completion_tokens"] + self.estimate
        self.process = {"prompt_tokens": usage.get("inputTokens") or 0, "completion_tokens": usage.get("outputTokens") or 0,
                        "cached_tokens": usage.get("cachedReadTokens") or 0}
        self.estimate = 0
        # A call that was cut off is not in Copilot's totals, but it was made: the count never goes down.
        self.before["prompt_tokens"] += max(0, shown - self.process["prompt_tokens"] - self.process["completion_tokens"])
        return self.total()


def sandbox_problem():
    """Why Copilot's sandbox cannot run on this Windows, or None. It needs a function that older ones lack; one that
    has it switched off is only found out when a command starts: see not_started."""
    if sys.platform != "win32":
        return None
    try:
        ctypes.WinDLL("processmodel.dll").CreateProcessSecurityEnvironment  # noqa: B018 - looked up, not called
    except (OSError, AttributeError):
        return ("Copilot's sandbox cannot run on this Windows: install the newest Windows update. "
                "Until then every command of a Copilot agent fails; none runs outside the sandbox")
    return None


def not_started(output):
    """What Copilot says in place of a command's output when its sandbox did not start the command, or None."""
    said = output.get("content") if isinstance(output, dict) else None
    if not isinstance(said, str) or not said.startswith("<error: "):
        return None
    return said.splitlines()[0].removeprefix("<error: ").removesuffix(">")[:500]


def logged_in(wait=25):
    """Does Copilot open a session? It refuses without a login."""
    program = shutil.which("copilot")
    if not program:
        return False
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        proc = subprocess.Popen([program, "--acp", "--disable-builtin-mcps"], cwd=folder, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                                env={**os.environ, "COPILOT_HOME": folder})
        def stop():
            if os.name == "nt":  # copilot.cmd starts others: end them all
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
            else:
                proc.kill()
        timer = threading.Timer(wait, stop)
        timer.start()
        try:
            for number, (method, params) in enumerate((("initialize", {"protocolVersion": 1, "clientCapabilities": {}}),
                                                       ("session/new", {"cwd": folder, "mcpServers": []})), 1):
                proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": number, "method": method, "params": params}) + "\n")
                proc.stdin.flush()
                answer = next((m for m in map(json.loads, proc.stdout) if m.get("id") == number and "method" not in m), {})
                if "result" not in answer:
                    return False
            return True
        except (OSError, ValueError):
            return False
        finally:
            timer.cancel()
            stop()
            proc.wait()


if __name__ == "__main__":
    sys.exit(0 if logged_in() else 1)
