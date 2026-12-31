"""GitHub Copilot CLI as a swarm agent, against a fake `copilot --acp`. No model, no login."""

import asyncio
import json
import sqlite3
import sys
from pathlib import Path

import pytest

from neural_swarms import copilot, sandbox, swarm
from neural_swarms.swarm import Agent, agent_for

FAKE = r'''
import json, os, sys
calls = open(os.environ["FAKE_CALLS"], "a")
def send(m): print(json.dumps({"jsonrpc": "2.0", **m}), flush=True)
def record(**item): calls.write(json.dumps(item) + "\n"); calls.flush()
record(argv=sys.argv[1:], home=os.environ.get("COPILOT_HOME"))
OPTIONS = [{"id": "model", "category": "model", "options": [{"value": "small"}]},
           {"id": "reasoning_effort", "category": "thought_level", "options": [{"value": "low"}]},
           {"id": "allow_all", "category": "permissions", "options": [{"value": "off"}, {"value": "on"}]}]
total = [0, 0, 0]
for raw in sys.stdin:
    m = json.loads(raw); method, rid = m.get("method"), m.get("id")
    if method == "initialize": send({"id": rid, "result": {"protocolVersion": 1, "agentCapabilities": {"loadSession": True}}})
    elif method in ("session/new", "session/load"):
        record(opened=method); send({"id": rid, "result": {"sessionId": "s1", "configOptions": OPTIONS}})
    elif method == "session/set_config_option":
        record(set=[m["params"]["configId"], m["params"]["value"]]); send({"id": rid, "result": {}})
    elif method == "session/prompt":
        for used in (100, 120):
            send({"method": "session/update", "params": {"sessionId": "s1", "update": {"sessionUpdate": "usage_update", "used": used, "size": 9}}})
        total = [total[0] + 225, total[1] + 10, total[2] + 90]      # from the start of the process; input has the cached in it
        send({"id": rid, "result": {"stopReason": "end_turn", "usage": {"inputTokens": total[0], "outputTokens": total[1],
              "cachedReadTokens": total[2], "totalTokens": total[0] + total[1]}}})
'''


@pytest.fixture
def make(tmp_path, monkeypatch):
    fake, calls = tmp_path / "fake.py", tmp_path / "calls.jsonl"
    fake.write_text(FAKE, encoding="utf-8")
    monkeypatch.setenv("FAKE_CALLS", str(calls))
    monkeypatch.setattr(swarm.github, "FILE", tmp_path / "github.json")  # not the login of whoever runs this
    run = tmp_path / "run"
    (run / "agents").mkdir(parents=True)
    db = sqlite3.connect(run / "events.db", isolation_level=None)
    db.execute("create table events (id integer primary key, ts real, agent text, type text, data text)")

    def build(**more):
        spec = {"id": "me", "model": "small", "effort": "low", "cwd": None, "adapter": "copilot", "sandbox": "copilot",
                "command": [sys.executable, str(fake), "--acp"], "budget_tokens": 100000, **more}
        agent = agent_for(spec)(spec, run, db, ["me", "you"])
        agent.world = "board"
        copilot.write_settings(sandbox.home(run, "me"), [run / "agents" / "me"])
        return agent
    build.calls = lambda: [json.loads(line) for line in calls.read_text().splitlines()]
    build.run = run
    return build


def turns(agent, count, session=None):
    async def go():
        seen = []
        agent.on_tokens = lambda: seen.append(agent.tokens)
        resumed = await agent.open(session)
        try:
            for _ in range(count):
                await agent.prompt("go")
            return resumed, seen
        finally:
            await agent.close()
    return asyncio.run(go())


def test_it_starts_sandboxed_in_its_own_home_with_its_model(make):
    agent = make()
    assert type(agent) is Agent
    turns(agent, 1)
    calls = make.calls()
    assert calls[0]["argv"] == ["--acp", "--sandbox", "--disable-builtin-mcps", "--allow-tool=swarm", "--allow-tool=board"]
    assert Path(calls[0]["home"]) == sandbox.home(make.run, "me") / ".copilot"
    assert [c["set"] for c in calls if "set" in c] == [["model", "small"], ["reasoning_effort", "low"], ["allow_all", "off"]]


def test_a_model_it_does_not_offer_is_refused(make):
    with pytest.raises(RuntimeError, match="copilot has no model 'large'"):
        turns(make(model="large"), 0)


def test_tokens_are_estimated_during_a_turn_and_exact_after_it(make):
    agent = make()
    _, seen = turns(agent, 2)
    assert seen == [100, 220, 235, 335, 455, 470]
    assert agent.usage == {"prompt_tokens": 450, "completion_tokens": 20, "cached_tokens": 180}


def test_a_resumed_agent_keeps_its_session_and_its_count(make):
    agent = make()
    agent._prior_usage = {"prompt_tokens": 1000, "completion_tokens": 50, "cached_tokens": 0}
    resumed, seen = turns(agent, 1, session="s1")
    assert resumed and seen[-1] == 1050 + 235
    assert [c["opened"] for c in make.calls() if "opened" in c] == ["session/load"]


def test_the_sandbox_is_locked_and_the_agent_cannot_write_its_settings(tmp_path):
    run = tmp_path / "run"
    can = {"write": ["project", "notes"], "network": False}
    roots = sandbox.write_roots(run, "me", can["write"], tmp_path / "project")
    home = sandbox.home(run, "me")
    copilot.write_settings(home, roots, [run / "shared"], [run, tmp_path / "secret"], can["network"])
    box = json.loads((home / ".copilot" / "settings.json").read_text(encoding="utf-8"))["sandbox"]
    assert box["enabled"] and box["allowBypass"] is False and box["sandboxMcpServers"] is False
    files = box["userPolicy"]["filesystem"]
    assert files["readwritePaths"] == [str(r) for r in roots]
    assert files["deniedPaths"] == [str(tmp_path / "secret")]     # the run itself holds folders it was given
    assert box["userPolicy"]["network"]["allowOutbound"] is False
    assert not any(home.is_relative_to(root) for root in roots)


def test_setup_and_fence_know_copilot(tmp_path, monkeypatch):
    monkeypatch.setattr(swarm.shutil, "which", lambda name: str(tmp_path / f"{name}.cmd"))
    command = swarm.setup(tmp_path / "run", "me", ["copilot", "--acp"], {"write": [], "network": True})
    assert Path(command[0]).name == "copilot.cmd" and command[1:] == ["--acp"]
    assert (sandbox.home(tmp_path / "run", "me") / ".copilot" / "settings.json").is_file()
    assert swarm.fence("copilot") == "copilot" and swarm.fence("neuralcode") is None


def test_a_call_that_was_cut_off_still_counts():
    meter = copilot.Meter()
    meter.model_call(100)
    meter.model_call(120)
    assert meter.turn_ended({"inputTokens": 100, "outputTokens": 5}) == {"prompt_tokens": 215, "completion_tokens": 5, "cached_tokens": 0}
    assert meter.turn_ended({"inputTokens": 300, "outputTokens": 9})["prompt_tokens"] == 415


def test_it_commits_as_whoever_the_folder_says(tmp_path, monkeypatch):
    for name in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        monkeypatch.delenv(name, raising=False)
    for words in (["init", "-q"], ["config", "user.name", "Ana"], ["config", "user.email", "ana@example.com"]):
        swarm.subprocess.run(["git", *words], cwd=tmp_path, check=True)
    assert copilot.author(tmp_path) == {"GIT_AUTHOR_NAME": "Ana", "GIT_COMMITTER_NAME": "Ana",
                                        "GIT_AUTHOR_EMAIL": "ana@example.com", "GIT_COMMITTER_EMAIL": "ana@example.com"}
