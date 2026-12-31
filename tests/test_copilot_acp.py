"""GitHub Copilot CLI as a swarm agent, against a fake `copilot --acp`. No model, no login."""

import asyncio
import json
import sqlite3
import sys
from pathlib import Path

import pytest

from neural_swarms import copilot, permissions, sandbox, swarm, validate
from neural_swarms.swarm import Agent, agent_for

FAKE = r'''
import json, os, sys
calls = open(os.environ["FAKE_CALLS"], "a")
def send(m): print(json.dumps({"jsonrpc": "2.0", **m}), flush=True)
def record(**item): calls.write(json.dumps(item) + "\n"); calls.flush()
record(argv=sys.argv[1:], home=os.environ.get("COPILOT_HOME"), allow_all=os.environ.get("COPILOT_ALLOW_ALL"))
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
        if os.environ.get("FAKE_ASK"):
            send({"id": 900, "method": "session/request_permission", "params": {"sessionId": "s1",
                  "toolCall": {"kind": "execute", "rawInput": {"command": os.environ["FAKE_ASK"]}},
                  "options": [{"optionId": "yes", "kind": "allow_once"}, {"optionId": "no", "kind": "reject_once"}]}})
            record(answer=json.loads(sys.stdin.readline())["result"]["outcome"]["optionId"])
        if os.environ.get("FAKE_TOOL"):
            for update in ({"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "ls"},
                           {"sessionUpdate": "tool_call_update", "toolCallId": "t1", "status": "completed",
                            "rawOutput": {"content": os.environ["FAKE_TOOL"]}}):
                send({"method": "session/update", "params": {"sessionId": "s1", "update": update}})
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


def test_the_log_names_the_model_and_the_effort():
    assert "small · low" in swarm.describe("agent_start", {"model": "small", "effort": "low"})
    assert "small\033" in swarm.describe("agent_start", {"model": "small", "effort": None})


def test_without_a_network_the_sandbox_refuses_and_not_the_harness(make):
    """A refusal ends Copilot's whole turn, so a command that only looks like network use must not get one."""
    agent = make()
    agent.grants = {"network": False}
    copilot.write_settings(sandbox.home(make.run, "me"), [make.run / "agents" / "me"], network=False)
    turns(agent, 1)
    assert "--excluded-tools=web_fetch" in make.calls()[0]["argv"]
    call = {"toolCall": {"kind": "execute", "rawInput": {"command": "curl https://example.com"}}}
    assert permissions.decide(call, ".", [], False)[0] is False
    assert permissions.decide(call, ".", [], False, sealed=True)[0] is True
    fetch = {"toolCall": {"kind": "fetch", "rawInput": {"url": "https://example.com"}}}
    assert permissions.decide(fetch, ".", [], False, sealed=True)[0] is False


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


@pytest.mark.parametrize("break_it", [
    lambda file: file.unlink(),
    lambda file: file.write_text("{"),
    lambda file: file.write_text(file.read_text().replace('"enabled": true', '"enabled": false')),
    lambda file: file.write_text(file.read_text().replace('"allowBypass": false', '"allowBypass": true')),
    lambda file: file.write_text(file.read_text().replace('"allowOutbound": true', '"allowOutbound": false')),
    lambda file: file.write_text(file.read_text().replace('"readwritePaths": [', '"readwritePaths": ["C:/",')),
])
def test_it_does_not_start_without_its_lock(make, break_it):
    agent = make()
    break_it(sandbox.home(make.run, "me") / ".copilot" / "settings.json")
    with pytest.raises(RuntimeError, match="so it is not started"):
        turns(agent, 0)
    assert not Path(swarm.os.environ["FAKE_CALLS"]).exists()     # Copilot itself was never run


def test_a_private_agent_reaches_no_server_on_this_machine(tmp_path, monkeypatch):
    """The engine's page is one, and shows the files of every agent."""
    monkeypatch.setattr(swarm.shutil, "which", lambda name: name)
    for private in (True, False):
        run = tmp_path / str(private)
        swarm.setup(run, "me", ["copilot", "--acp"], {"write": [], "network": True}, private=private)
        saved = json.loads((sandbox.home(run, "me") / ".copilot" / "settings.json").read_text())
        assert saved["sandbox"]["userPolicy"]["network"] == {"allowOutbound": True, "allowLocalNetwork": not private}


@pytest.mark.parametrize("where", ["agents", "templates"])
def test_a_project_that_holds_the_engines_home_is_refused(tmp_path, monkeypatch, where):
    home = tmp_path / "me" / ".neural-swarms"
    home.parent.mkdir()
    monkeypatch.setattr(swarm, "HOME", home)
    monkeypatch.setattr(swarm, "RUNS", home / "runs")
    monkeypatch.setattr(validate.shutil, "which", lambda name: name)
    writer = "{id: writer, command: [copilot, --acp], model: small, budget_tokens: 400, prompt: hi, policies: [w]}"
    boss = "{id: boss, command: [claude], model: haiku, budget_tokens: 1000, prompt: hi, policies: [w, make]}"
    text = f"name: t\ngoal: g\nagents: [{boss}{', ' + writer if where == 'agents' else ''}]\n"
    text += (f"templates: [{writer}]\npolicies: {{w: {{write: [project]}}, make: {{spawn: {{templates: [writer]}}}}}}\n"
             if where == "templates" else "policies: {w: {write: [project]}, make: {}}\n")
    with pytest.raises(ValueError, match="writer could change its own sandbox"):
        swarm.launch("t", text=text, project=tmp_path / "me")
    assert not (home / "runs").exists()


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


def sandbox_events(agent):
    return [json.loads(d)["problem"] for (d,) in agent.db.execute("select data from events where type = 'sandbox_failed'")]


def test_a_sandbox_that_does_not_start_a_command_is_reported_once(make, monkeypatch):
    # The words of the real one, given a path it could not deny; it says so with status "completed".
    monkeypatch.setenv("FAKE_TOOL", "<error: GenericFailure, Failed to prepare denied sandbox path X>\n<shellId: 0 completed with exit code 1>")
    agent = make()
    turns(agent, 2)
    assert sandbox_events(agent) == ["GenericFailure, Failed to prepare denied sandbox path X"]
    assert "did not run a command" in swarm.describe("sandbox_failed", {"problem": "x"})


def test_a_command_that_only_fails_is_not_the_sandbox(make, monkeypatch):
    monkeypatch.setenv("FAKE_TOOL", "error: no such file\n<shellId: 0 completed with exit code 1>")
    agent = make()
    turns(agent, 1)
    assert sandbox_events(agent) == []


def test_a_windows_without_the_sandbox_is_named_before_and_in_the_run(make, monkeypatch, capsys, tmp_path):
    def lacks(name):
        raise OSError(name)
    monkeypatch.setattr(copilot.sys, "platform", "win32")
    monkeypatch.setattr(copilot.ctypes, "WinDLL", lacks, raising=False)
    monkeypatch.setattr(validate.shutil, "which", lambda name: name)
    file = tmp_path / "swarm.yaml"
    file.write_text("name: t\ngoal: g\nswarm: {budget_tokens: 1000}\nagents:\n"
                    + "".join(f"  - {{id: {name}, command: [copilot, --acp], model: small, effort: low, budget_tokens: 500, prompt: hi}}\n"
                              for name in ("me", "you")))
    validate.main([str(file)])
    said = capsys.readouterr().out
    assert "OK: 2 agents" in said and "Copilot's sandbox cannot run on this Windows" in said
    monkeypatch.setattr(copilot, "sandbox_problem", lambda: "too old")
    agent = make()
    turns(agent, 1)
    assert sandbox_events(agent) == ["too old"]


def test_it_is_not_signed_in_when_it_opens_no_session(tmp_path, monkeypatch):
    answers = tmp_path / "fake.py"
    answers.write_text("import json, sys\nfor raw in sys.stdin:\n    m = json.loads(raw)\n"
                       "    ok = m['method'] == 'initialize' or 'yes' in sys.argv\n"
                       "    print(json.dumps({'jsonrpc': '2.0', 'id': m['id'], **({'result': {}} if ok else {'error': {'code': -32000}})}), flush=True)\n")
    real = copilot.subprocess.Popen
    for word, signed_in in (("no", False), ("yes", True)):
        monkeypatch.setattr(copilot.shutil, "which", lambda name: "copilot")
        monkeypatch.setattr(copilot.subprocess, "Popen", lambda command, word=word, **more: real(
            [sys.executable, str(answers), word] if command[0] == "copilot" else command, **more))
        assert copilot.logged_in() is signed_in
    monkeypatch.setattr(copilot.shutil, "which", lambda name: None)
    assert copilot.logged_in() is False


def test_providers_say_how_to_install_it(monkeypatch):
    monkeypatch.setattr(swarm.providers.shutil, "which", lambda name: None)
    assert "npm install -g @github/copilot" in swarm.providers.unavailable("copilot")


def test_signing_in_starts_the_program_that_is_installed(monkeypatch):
    """npm installs it as copilot.cmd, which Windows does not start by its bare name."""
    ran, answers = [], iter([False, True])
    monkeypatch.setattr(swarm.providers.shutil, "which", lambda name: f"C:/npm/{name}.cmd")
    monkeypatch.setattr(swarm.providers, "logged_in", lambda name: next(answers))
    monkeypatch.setattr(swarm.providers.sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(swarm.providers.subprocess, "run", lambda command, **more: ran.append(command))
    assert swarm.providers.add("copilot", {}) is None
    assert ran == [["C:/npm/copilot.cmd", "login"]]


# ---------------------------------------------------------------- the sandbox switched off

def without_sandbox(make, **more):
    agent = make(sandbox=None)
    copilot.write_settings(sandbox.home(make.run, "me"), [make.run / "agents" / "me"], off=True, **more)
    return agent


def test_switched_off_it_runs_without_a_sandbox_and_the_run_says_so(make):
    agent = without_sandbox(make)
    turns(agent, 1)
    started = make.calls()[0]
    assert "--sandbox" not in started["argv"] and "--allow-tool=swarm" in started["argv"]
    assert ["allow_all", "off"] in [c["set"] for c in make.calls() if "set" in c]
    ((said,),) = agent.db.execute("select data from events where type = 'no_sandbox'").fetchall()
    assert json.loads(said)["reason"] == copilot.NO_SANDBOX
    assert copilot.NO_SANDBOX in swarm.describe("no_sandbox", json.loads(said))


def test_your_own_allow_all_never_reaches_it(make, monkeypatch):
    """Copilot then acts without a question, also when its session has allow-all off."""
    monkeypatch.setenv("COPILOT_ALLOW_ALL", "true")
    turns(make(), 0)
    assert make.calls()[0]["allow_all"] == "false"


@pytest.mark.parametrize("off, answer", [(False, "yes"), (True, "no")])
def test_without_a_network_a_command_is_judged_by_its_text_only_without_a_sandbox(make, monkeypatch, off, answer):
    monkeypatch.setenv("FAKE_ASK", "curl https://example.com")
    agent = without_sandbox(make, network=False) if off else make()
    if not off:
        copilot.write_settings(sandbox.home(make.run, "me"), [make.run / "agents" / "me"], network=False)
    agent.grants = {"network": False}
    turns(agent, 1)
    assert [c["answer"] for c in make.calls() if "answer" in c] == [answer]


@pytest.mark.parametrize("off", [False, True])
def test_the_reason_names_the_os_sandbox_only_where_there_is_one(make, monkeypatch, off):
    monkeypatch.setenv("FAKE_ASK", "ls")
    agent = without_sandbox(make, network=False) if off else make()
    if not off:
        copilot.write_settings(sandbox.home(make.run, "me"), [make.run / "agents" / "me"], network=False)
    agent.grants = {"network": False}
    turns(agent, 1)
    ((said,),) = agent.db.execute("select data from events where type = 'permission'").fetchall()
    said = json.loads(said)
    assert said["decision"] == "allow" and ("sandbox" in said["reason"]) is not off


def test_what_the_run_recorded_decides_and_not_the_agents_file(make):
    agent = make(sandbox=None)  # the file still says it is on
    with pytest.raises(RuntimeError, match="so it is not started"):
        turns(agent, 0)
    agent = make()
    del agent.spec["sandbox"]  # a run from before this was recorded
    copilot.write_settings(sandbox.home(make.run, "me"), [make.run / "agents" / "me"], off=True)
    with pytest.raises(RuntimeError, match="so it is not started"):
        turns(agent, 0)


@pytest.mark.parametrize("value, off", [("off", True), ("auto", False), ("required", False), (None, False)])
def test_only_your_setting_at_launch_switches_it_off_for_the_run(tmp_path, monkeypatch, capsys, value, off):
    monkeypatch.delenv("NEURAL_SWARMS_SANDBOX", raising=False)
    if value:
        monkeypatch.setenv("NEURAL_SWARMS_SANDBOX", value)
    for name, path in (("HOME", "home"), ("RUNS", "home/runs"), ("REQUESTS", "home/requests")):
        monkeypatch.setattr(swarm, name, tmp_path / path)
    monkeypatch.setattr(swarm, "ensure_supervisor", lambda *a, **k: True)
    monkeypatch.setattr(swarm.shutil, "which", lambda name: name)
    monkeypatch.setattr(copilot, "sandbox_problem", lambda: None)
    monkeypatch.setattr(validate, "sandbox_problem", lambda: None)
    one = "{command: [copilot, --acp], model: small, prompt: hi"
    text = (f"name: t\ngoal: g\nagents: [{one}, id: boss, budget_tokens: 900, policies: [make]}}]\ntemplates: [{one}, id: helper, budget_tokens: 400, policies: [quiet]}}]\n"
            "policies: {make: {spawn: {templates: [helper]}}, quiet: {}}\n")
    (tmp_path / "s.yaml").write_text(text)
    validate.main([str(tmp_path / "s.yaml")])
    assert (copilot.NO_SANDBOX in capsys.readouterr().out) is off

    run = swarm.RUNS / swarm.launch("t", text=text)
    swarm.unfenced(run.name)
    assert (copilot.NO_SANDBOX in capsys.readouterr().err) is off
    # Later the setting is another one, where the harness runs and at a resume: the run keeps what it was launched with.
    monkeypatch.setenv("NEURAL_SWARMS_SANDBOX", "auto" if off else "off")
    office = swarm.PostOffice(run, json.loads((run / "swarm.json").read_text()), swarm.open_db(run.name))
    office.spawn(office.agents["boss"], {"id": "m1", "spawn": "helper", "name": "kid", "task": "do it"})
    for who in ("boss", "kid"):
        box = json.loads((sandbox.home(run, who) / ".copilot" / "settings.json").read_text())["sandbox"]
        assert box["enabled"] is not off and office.agents[who].fenced() is not off
