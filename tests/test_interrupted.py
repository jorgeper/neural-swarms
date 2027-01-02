"""A run that was cut off, or whose resume was: what it had used, how it ended and its sandbox stay right."""

import argparse
import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

from neural_swarms import ending, github, mailbox, sandbox, swarm, web

WINDOWS = sys.platform == "win32"

# A `copilot --acp` that does what the message says. A turn costs 235 tokens; 100 of them are reported while it goes on.
FAKE = r'''
import json, os, sys, time, uuid
from pathlib import Path
calls = open(Path(os.environ["FAKE_CALLS"], str(os.getpid())), "a")  # one each: on Windows, two that append to one file lose lines
def send(m): print(json.dumps({"jsonrpc": "2.0", **m}), flush=True)
def record(**item): calls.write(json.dumps({"at": time.time_ns(), "me": Path.cwd().name, **item}) + "\n"); calls.flush()
def drop(**mail):
    Path(".outbox").mkdir(exist_ok=True)
    name = uuid.uuid4().hex
    Path(f".outbox/{name}.tmp").write_text(json.dumps({"id": name, **mail}))
    os.rename(f".outbox/{name}.tmp", f".outbox/{name}.json")
record(argv=sys.argv[1:])
total = [0, 0, 0]
for raw in sys.stdin:
    m = json.loads(raw); method, rid = m.get("method"), m.get("id")
    if method == "initialize": send({"id": rid, "result": {"protocolVersion": 1, "agentCapabilities": {"loadSession": True}}})
    elif method in ("session/new", "session/load"):
        send({"id": rid, "result": {"sessionId": "s1", "configOptions": [
            {"id": "model", "category": "model", "options": [{"value": "small"}]},
            {"id": "allow_all", "category": "permissions", "options": [{"value": "off"}]}]}})
    elif method == "session/set_config_option": send({"id": rid, "result": {}})
    elif method == "session/prompt":
        text = m["params"]["prompt"][0]["text"]
        record(prompt=text)
        send({"method": "session/update", "params": {"sessionId": "s1", "update": {"sessionUpdate": "usage_update", "used": 100, "size": 9}}})
        if "HANG" in text: sys.stdin.read(); break
        if "CREATE" in text: drop(spawn=text.split("CREATE ")[1].split()[0], name="late", task="say hello")
        if "TELL" in text: drop(to=text.split("TELL ")[1].split()[0], text="are you there?", expect_reply=True, in_reply_to=None, wake=True)
        total = [total[0] + 225, total[1] + 10, total[2] + 90]
        send({"id": rid, "result": {"stopReason": "end_turn", "usage": {"inputTokens": total[0], "outputTokens": total[1],
              "cachedReadTokens": total[2], "totalTokens": total[0] + total[1]}}})
'''

SWARM = """
name: cut
goal: be cut off
policies:
  all: {{send: ["*"], spawn: {{templates: [helper, other], max: 2}}}}
templates:
  - {{id: helper, command: [copilot, --acp], model: small, budget_tokens: 500, policies: [], prompt: You help.}}
  - {{id: other, command: [claude], model: small, budget_tokens: 500, policies: [], prompt: You help.}}
agents:
  - {{id: ann, command: [{program}], model: small, budget_tokens: {budget}, policies: [all], prompt: "You are Ann. {first}"}}
  - {{id: bob, command: [copilot, --acp], model: small, budget_tokens: 20000, policies: [all], prompt: You are Bob.}}
"""


class Enough(Exception):
    pass


class Beats:
    """In the heartbeat's place: lets a supervisor go round this many times."""

    def __init__(self, rounds):
        self.rounds = rounds

    def write_text(self, _):
        self.rounds -= 1
        if self.rounds < 0:
            raise Enough


@pytest.fixture
def engine(tmp_path, monkeypatch):
    """An engine home of its own, whose `copilot` is the fake and whose `claude` only ends. Its harnesses run in this process, or as
    a program of their own that can be killed."""
    home, programs = tmp_path / "engine", tmp_path / "bin"
    programs.mkdir()
    fake, calls = tmp_path / "fake.py", tmp_path / "calls"
    calls.mkdir()
    fake.write_text(FAKE, encoding="utf-8")
    for name in ("copilot", "claude"):
        program = programs / (f"{name}.cmd" if WINDOWS else name)
        program.write_text(f'@"{sys.executable}" "{fake}" %*\n' if WINDOWS else f'#!/bin/sh\nexec "{sys.executable}" "{fake}" "$@"\n')
        if name == "claude":  # only its start matters here
            program.write_text("@exit 1\n" if WINDOWS else "#!/bin/sh\nexit 1\n")
        program.chmod(0o755)
    for name, value in {"PATH": str(programs) + os.pathsep + os.environ["PATH"], "FAKE_CALLS": str(calls),
                        "NEURAL_SWARMS_HOME": str(home)}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("NEURAL_SWARMS_SANDBOX", raising=False)
    for module in (ending, swarm, github, web):
        monkeypatch.setattr(module, "RUNS", home / "runs")
    for module in (swarm, github):
        monkeypatch.setattr(module, "HOME", home)
    monkeypatch.setattr(github, "FILE", home / "github.json")
    monkeypatch.setattr(swarm, "REQUESTS", home / "requests")
    monkeypatch.setattr(swarm, "ensure_supervisor", lambda *a, **k: True)
    monkeypatch.setattr(swarm, "supervisor", lambda: None)
    monkeypatch.setattr(swarm.providers, "problems", lambda config: [])
    started = []

    class Engine:
        runs, requests = home / "runs", home / "requests"

        def launch(self, first="", budget=10000, program="copilot, --acp"):
            file = tmp_path / "swarm.yaml"
            file.write_text(SWARM.format(first=first, budget=budget, program=program), encoding="utf-8")
            run_id = swarm.launch(file)
            (self.requests / f"{run_id}.json").unlink()  # no supervisor here: these tests start it
            return run_id

        def run(self, run_id):
            asyncio.run(asyncio.wait_for(swarm.run_swarm(run_id), 60))

        def resume(self, run_id, *messages, start=True, **more):
            swarm.resume(run_id, list(messages), start_supervisor=False, **more)
            if start:
                (self.requests / f"{run_id}.json").unlink()
                self.run(run_id)

        def program(self, *command):
            process = subprocess.Popen([sys.executable, *command], stdout=subprocess.PIPE, text=True,
                                       cwd=Path(__file__).parent.parent)
            started.append(process)
            return process

        def waiting(self):
            """In a harness's place: a program that only waits. Its real number is in .number (a venv's python starts another)."""
            process = self.program("-c", "import os, time; print(os.getpid(), flush=True); time.sleep(60)")
            process.number = int(process.stdout.readline())
            return process

        def supervise(self, running, rounds=1):
            monkeypatch.setattr(swarm, "HEARTBEAT", Beats(rounds))
            with pytest.raises(Enough):
                swarm.supervise(None, running)

        def events(self, run_id, kind=None):
            db = sqlite3.connect(self.runs / run_id / "events.db")
            try:
                return [(who, type_, json.loads(data)) for who, type_, data in
                        db.execute("select agent, type, data from events order by id") if kind in (None, type_)]
            finally:
                db.close()

        def add(self, run_id, agent, kind, **data):
            db = swarm.open_db(run_id)
            swarm.log(db, agent, kind, **data)
            db.close()

        def calls(self, what):
            said = [json.loads(line) for file in calls.iterdir() for line in file.read_text().splitlines()]
            return [(c["me"], c[what]) for c in sorted(said, key=lambda c: c["at"]) if what in c]
    yield Engine()
    for process in started:
        process.kill()
        process.wait()


def until(true, seconds=30):
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end, "it did not happen"
        time.sleep(0.05)


def test_tokens_of_a_turn_that_was_cut_off_still_count(engine):
    run_id = engine.launch()
    swarm.drop_operator(engine.runs / run_id, "ann", "HANG")
    harness = engine.program("-m", "neural_swarms.swarm", "run", run_id)

    def second_turn():
        try:
            return [d["session"] for who, _, d in engine.events(run_id, "usage") if who == "ann"][2]
        except (IndexError, sqlite3.OperationalError):
            return None
    until(second_turn)
    os.kill(int((engine.runs / run_id / "harness.pid").read_text()), 9)
    ending.record(run_id, harness.wait(10))
    used = swarm.total(second_turn())
    assert used == 235 + 100

    engine.resume(run_id, ("ann", "go on"))
    assert f"Budget: {used} of your 10,000 tokens" in engine.calls("prompt")[-1][1]
    mine = [swarm.total(d["session"]) for who, _, d in engine.events(run_id, "usage") if who == "ann"]
    assert mine[3:] == [used + 100, used + 235]


@pytest.mark.parametrize("whose", ["agent", "swarm"])
def test_a_spent_budget_stays_spent_at_a_resume(engine, whose):
    run_id = engine.launch(budget=1000 if whose == "agent" else 10000)
    engine.run(run_id)
    if whose == "swarm":
        state = engine.runs / run_id / "state.json"
        state.write_text(json.dumps({**json.loads(state.read_text()), "budget": 1235}))  # bob's 235, and 1000
    # Then it was ended before it could act on this usage, or save it:
    engine.add(run_id, "ann", "usage", used=None, session={"prompt_tokens": 990, "completion_tokens": 10, "cached_tokens": 0}, cost=0)
    before = len(engine.events(run_id, "turn_start"))
    engine.resume(run_id, ("ann", "go on"))
    assert len(engine.events(run_id, "turn_start")) == before
    assert "out of budget" in engine.events(run_id, "steer_rejected")[-1][2]["reason"]
    assert swarm.wait(run_id, 0)[0] == 1 and "finished (out of budget)" in swarm.show(swarm.summary(run_id))

    if whose == "agent":  # nor does a teammate wake it
        engine.resume(run_id, ("bob", "TELL ann"))
        assert "ann" not in [who for who, _, _ in engine.events(run_id, "turn_start")[before:]]
        assert "ann is out of budget" in engine.calls("prompt")[-1][1]

    engine.resume(run_id, ("ann", "and now?"), add_budget=500)
    assert "Budget: 1,000 of your" in engine.calls("prompt")[-1][1]
    assert [d["tokens"] for who, _, d in engine.events(run_id, "agent_done") if who == "ann"][-1] == 1235


def test_a_little_more_budget_than_nothing_is_not_enough(engine):
    run_id = engine.launch(budget=1000)
    engine.run(run_id)
    engine.add(run_id, "ann", "usage", used=None, session={"prompt_tokens": 1500, "completion_tokens": 0, "cached_tokens": 0}, cost=0)
    before = len(engine.events(run_id, "turn_start"))
    engine.resume(run_id, ("ann", "go on"), add_budget=100)
    assert len(engine.events(run_id, "turn_start")) == before


def test_a_refused_request_does_not_wake_an_agent_that_is_out_of_budget(engine):
    run_id = engine.launch(budget=1000)
    engine.run(run_id)
    engine.add(run_id, "ann", "usage", used=None, session={"prompt_tokens": 1000, "completion_tokens": 0, "cached_tokens": 0}, cost=0)
    outbox = engine.runs / run_id / "agents" / "ann" / ".outbox"
    outbox.mkdir(exist_ok=True)
    (outbox / "left.json").write_text(json.dumps({"id": "left", "spawn": "helper", "name": "late", "task": "say hello"}))
    before = len(engine.events(run_id, "turn_start"))
    engine.resume(run_id, ("bob", "go on"))
    assert engine.events(run_id, "spawn_refused")
    assert [who for who, _, _ in engine.events(run_id, "turn_start")[before:]] == ["bob"]
    assert swarm.summary(run_id)["outcome"] == "quiescent"


def test_an_agent_that_does_not_start_is_not_blamed_on_anothers_budget(engine, monkeypatch):
    run_id = engine.launch(budget=1000)
    engine.run(run_id)
    engine.add(run_id, "ann", "usage", used=None, session={"prompt_tokens": 1000, "completion_tokens": 0, "cached_tokens": 0}, cost=0)

    async def broken(self, **_):
        raise RuntimeError("no such program")
    monkeypatch.setattr(swarm.Agent, "open", broken)
    engine.resume(run_id, ("bob", "go on"))
    assert swarm.summary(run_id)["outcome"] == "finished with errors"


@pytest.mark.parametrize("supervisor", ["the same", "a new one"])
@pytest.mark.parametrize("logged", [False, True])
def test_a_resume_that_dies_while_it_starts_can_be_repeated(engine, monkeypatch, logged, supervisor):
    run_id = engine.launch()
    engine.run(run_id)
    engine.resume(run_id, ("ann", "first try"), start=False)
    harness, running = engine.waiting(), {}
    with monkeypatch.context() as patch:
        patch.setattr(swarm.subprocess, "Popen", lambda *a, **k: harness)
        engine.supervise(running)
    assert running == {run_id: harness} and not list(engine.requests.iterdir())
    assert swarm.status(run_id) == "resuming"
    if logged:
        engine.add(run_id, None, "run_resumed", add_budget=0)
    os.kill(harness.number, 9)
    harness.wait(10)

    if supervisor == "the same":
        engine.supervise(running)
    else:
        assert ending.at_start() == {}
    assert swarm.status(run_id) == "finished" and web.run_info(run_id)["state"] == "finished"
    info = swarm.summary(run_id)
    assert info["state"] == "finished" and info["outcome"] == "died" and "while it was resuming" in swarm.show(info)

    engine.resume(run_id, ("ann", "second try"))
    assert swarm.summary(run_id)["outcome"] == "quiescent"
    assert "second try" in [d["text"] for _, _, d in engine.events(run_id, "steer")]


def test_a_resume_left_behind_without_a_process_is_closed_too(engine):
    run_id = engine.launch()
    engine.run(run_id)
    engine.resume(run_id, ("ann", "hello"), start=False)
    marker = engine.runs / run_id / ".resuming"
    old = time.time() - 60
    os.utime(marker, (old, old))
    assert ending.at_start() == {} and marker.exists()  # its request still waits
    (engine.requests / f"{run_id}.json").unlink()
    assert ending.at_start() == {} and not marker.exists()
    assert swarm.summary(run_id)["outcome"] == "died"


def age(marker, seconds):
    then = time.time() - seconds
    os.utime(marker, (then, then))


def test_a_resume_left_behind_is_closed_by_the_supervisor_that_runs(engine):
    run_id = engine.launch()
    engine.run(run_id)
    engine.resume(run_id, ("ann", "first try"), start=False)
    (engine.requests / f"{run_id}.json").unlink()  # whoever asked was gone before this was written
    marker = engine.runs / run_id / ".resuming"
    running = ending.at_start()
    assert running == {}
    age(marker, 5)
    engine.supervise(running, rounds=2)
    assert marker.exists() and swarm.status(run_id) == "resuming"

    age(marker, 11)
    engine.supervise(running)
    assert not marker.exists()
    assert swarm.status(run_id) == "finished" and web.run_info(run_id)["state"] == "finished"
    info = swarm.summary(run_id)
    assert info["outcome"] == "died" and "while it was resuming" in swarm.show(info)
    ends = len(engine.events(run_id, "run_done"))
    engine.supervise(running)
    assert len(engine.events(run_id, "run_done")) == ends

    engine.resume(run_id, ("ann", "second try"))
    assert swarm.summary(run_id)["outcome"] == "quiescent"
    assert "second try" in [d["text"] for _, _, d in engine.events(run_id, "steer")]


def test_a_resume_that_waits_or_starts_slowly_is_not_taken_for_left_behind(engine, monkeypatch):
    run_id = engine.launch()
    engine.run(run_id)
    leaving = engine.waiting()
    (engine.runs / run_id / "harness.pid").write_text(str(leaving.number))
    engine.resume(run_id, ("ann", "one more thing"), start=False)
    marker, request = engine.runs / run_id / ".resuming", engine.requests / f"{run_id}.json"
    age(marker, 60)
    running = {run_id: leaving}
    engine.supervise(running, rounds=2)
    assert marker.exists() and request.exists()
    request.rename(engine.requests / "away")
    assert list(ending.left_behind({})) == []  # its process is there, also for a supervisor that does not follow it
    (engine.requests / "away").rename(request)

    os.kill(leaving.number, 9)
    leaving.wait(10)
    starting = engine.waiting()
    with monkeypatch.context() as patch:
        patch.setattr(swarm.subprocess, "Popen", lambda *a, **k: starting)
        engine.supervise(running)
    assert running == {run_id: starting} and not request.exists()
    engine.supervise(running, rounds=2)
    assert running == {run_id: starting} and marker.exists() and swarm.status(run_id) == "resuming"
    engine.run(run_id)
    assert "one more thing" in [d["text"] for _, _, d in engine.events(run_id, "steer")]


def test_a_request_that_comes_after_its_resume_was_closed_still_counts(engine, monkeypatch):
    run_id = engine.launch()
    engine.run(run_id)
    (client,), before = swarm.resume(run_id, [("ann", "sorry, I am late")], add_budget=500)
    request, running = engine.requests / f"{run_id}.json", {}
    request.rename(engine.requests / "away")
    age(engine.runs / run_id / ".resuming", 60)
    engine.supervise(running)
    assert swarm.status(run_id) == "finished"

    (engine.requests / "away").rename(request)

    def waits():
        assert swarm.wait(run_id, 0)[0] == 124 and swarm.wait_steer(run_id, client, True, 0, before)[0] == 124
        assert swarm.status(run_id) == "resuming" and web.run_info(run_id)["state"] == "resuming"
    waits()
    with pytest.raises(ValueError, match="already resuming"):
        swarm.resume(run_id, [("ann", "again")])
    fresh = engine.waiting()
    with monkeypatch.context() as patch:
        patch.setattr(swarm.subprocess, "Popen", lambda *a, **k: fresh)
        engine.supervise(running)
    waits()
    engine.run(run_id)
    assert swarm.wait(run_id, 0)[0] == 0 and swarm.wait_steer(run_id, client, True, 0, before)[0] == 0
    assert [d["add_budget"] for _, _, d in engine.events(run_id, "run_resumed")] == [500]
    assert [d["text"] for _, _, d in engine.events(run_id, "steer")] == ["sorry, I am late"]


@pytest.mark.parametrize("spent", [True, False])
def test_a_sender_is_told_whether_its_message_starts_a_teammate(engine, spent):
    run_id = engine.launch(budget=1000)
    engine.run(run_id)
    if spent:
        engine.add(run_id, "ann", "usage", used=None, session={"prompt_tokens": 1000, "completion_tokens": 0, "cached_tokens": 0}, cost=0)
    run = engine.runs / run_id
    db = swarm.open_db(run_id)
    office = swarm.PostOffice(run, json.loads((run / "swarm.json").read_text()), db, resuming=True)
    office.publish()
    bob, ann = office.agents["bob"], office.agents["ann"]
    args = argparse.Namespace(me="bob", outbox=bob.outbox, team=["ann", "bob"], status=bob.status)
    try:
        for how in ({"wake": False}, {"expect_reply": False}, {"expect_reply": True}):
            said, refused = mailbox.send(args, {"to": "ann", "text": "are you there?", **how})
            assert not refused
            assert ("ann is out of budget: it cannot be woken" in said) is spent
            assert ("this message starts it" in said) is (not spent and "wake" not in how)
            assert ("a note doesn't start it" in said) is (not spent and "wake" in how)
            assert ("You'll hear back" in said) is (not spent and how.get("expect_reply", False))
            office.collect(bob)
            assert any(m["wake"] for m in ann.inbox) is (not spent and "wake" not in how)
        assert [(m["kind"], m["text"]) for m in bob.inbox] == ([("failure", "ann is out of budget")] if spent else [])
    finally:
        db.close()


def test_a_resume_is_not_lost_when_the_last_end_is_recorded_after_it(engine, monkeypatch):
    run_id = engine.launch()
    engine.run(run_id)
    leaving = engine.waiting()  # it said run_done, and is not gone yet
    (engine.runs / run_id / "harness.pid").write_text(str(leaving.number))
    engine.resume(run_id, ("ann", "one more thing"), start=False)
    marker, request = engine.runs / run_id / ".resuming", engine.requests / f"{run_id}.json"
    running = {run_id: leaving}
    engine.supervise(running)
    assert running == {run_id: leaving} and marker.exists() and request.exists()

    os.kill(leaving.number, 9)
    assert "it ended by itself" in ending.record(run_id, leaving.wait(10))
    assert marker.exists() and request.exists() and swarm.status(run_id) == "resuming"

    fresh = engine.waiting()
    with monkeypatch.context() as patch:
        patch.setattr(swarm.subprocess, "Popen", lambda *a, **k: fresh)
        engine.supervise(running)
    assert running == {run_id: fresh} and not request.exists()
    engine.run(run_id)
    assert "one more thing" in [d["text"] for _, _, d in engine.events(run_id, "steer")]


def test_why_it_ended_before_is_gone_once_it_goes_on(engine):
    run_id = engine.launch()
    engine.add(run_id, None, "run_start", name="cut", goal="", agents=["ann", "bob"])
    engine.add(run_id, "ann", "agent_start", model="small", command=[])
    ending.record(run_id, 9)
    assert "from outside" in swarm.show(swarm.summary(run_id))
    engine.add(run_id, None, "run_resumed", add_budget=0)
    said = swarm.show(swarm.summary(run_id))
    assert "running" in said and "from outside" not in said and "died" not in said and "stopped" not in said
    engine.add(run_id, None, "run_done", stopped=False, outcome="quiescent", tokens=1, cost=0)
    said = swarm.show(swarm.summary(run_id))
    assert "finished (quiescent)" in said and "from outside" not in said


@pytest.mark.skipif(not WINDOWS, reason="only Windows has handles")
def test_the_handle_of_a_run_that_was_followed_is_given_back(engine):
    import _winapi

    run_id = engine.launch()
    engine.add(run_id, None, "run_start", name="cut", goal="", agents=[])
    process = engine.waiting()
    (engine.runs / run_id / "harness.pid").write_text(str(process.number))
    running = ending.at_start()
    harness = running[run_id]
    handle = harness.handle
    assert _winapi.GetExitCodeProcess(handle) == 259  # it is open, and the program runs
    os.kill(process.number, 7)
    process.wait(10)
    engine.supervise(running)
    assert running == {} and harness.handle is None
    with pytest.raises(OSError):
        _winapi.GetExitCodeProcess(handle)
    assert engine.events(run_id)[-1][2]["exit_code"] == 7


@pytest.mark.parametrize("at_launch, later", [("off", None), (None, "off")])
def test_what_you_chose_for_the_sandbox_at_launch_holds_at_a_resume(engine, monkeypatch, at_launch, later):
    def choose(value):
        monkeypatch.delenv("NEURAL_SWARMS_SANDBOX", raising=False)
        if value:
            monkeypatch.setenv("NEURAL_SWARMS_SANDBOX", value)
    choose(at_launch)
    run_id = engine.launch("CREATE helper")
    engine.run(run_id)
    choose(later)
    before = len(engine.calls("argv"))
    engine.resume(run_id, ("ann", "still there?"), ("late", "you too?"))
    again = engine.calls("argv")[before:]
    assert sorted(who for who, _ in again) == ["ann", "late"]
    assert {"--sandbox" in argv for _, argv in engine.calls("argv")} == {at_launch != "off"}


def test_the_log_says_that_an_agent_created_later_has_no_sandbox(engine, monkeypatch):
    monkeypatch.setenv("NEURAL_SWARMS_SANDBOX", "off")
    run_id = engine.launch("CREATE other")  # Claude Code: it fails here, and that is all right
    engine.run(run_id)
    said = {tuple(d["agents"]): d["reason"] for _, _, d in engine.events(run_id, "no_sandbox")}
    assert "Claude Code" in said[("late",)] and "Copilot" in said[("ann",)]


def test_the_log_gives_the_reason_of_the_launch_when_its_supervisor_has_a_sandbox(engine, monkeypatch):
    monkeypatch.setenv("NEURAL_SWARMS_SANDBOX", "off")
    run_id = engine.launch(program="claude")
    monkeypatch.delenv("NEURAL_SWARMS_SANDBOX")
    monkeypatch.setattr(sandbox, "backend", lambda: "bubblewrap")
    assert sandbox.warning() is None
    engine.run(run_id)
    said = {tuple(d["agents"]): d["reason"] for _, _, d in engine.events(run_id, "no_sandbox")}
    assert "NEURAL_SWARMS_SANDBOX=off" in said[("ann",)]


@pytest.mark.parametrize("fenced", [True, False])
def test_claude_code_is_told_of_an_os_sandbox_only_where_there_is_one(engine, tmp_path, fenced):
    run = engine.runs / "claude-1"
    run.mkdir(parents=True)
    spec = {"id": "me", "model": "small", "cwd": None, "adapter": "claude", "command": ["claude"],
            "sandbox": "bubblewrap" if fenced else None}
    agent = swarm.agent_for(spec)(spec, run, None, ["me", "you"])
    agent.grants = {"network": False}
    asyncio.run(agent.open())
    mailbox = json.loads(agent.mcp)["mcpServers"]["swarm"]

    def ask(command):
        question = {"id": 1, "method": "tools/call", "params": {"name": "approve", "arguments": {
            "tool_name": "Bash", "input": {"command": command}}}}
        subprocess.run([mailbox["command"], *mailbox["args"]], input=json.dumps(question) + "\n", text=True, check=True,
                       capture_output=True)
        return json.loads(agent.decisions.read_text().splitlines()[-1])
    said = ask("ls")
    assert said["decision"] == "allow" and ("OS sandbox" in said["reason"]) is fenced
    assert ask("curl example.com")["decision"] == "deny"
    asyncio.run(agent.close())


def test_the_values_for_off_in_the_page_are_those_of_the_code(monkeypatch):
    page = (Path(__file__).parent.parent / "docs" / "sandbox.md").read_text(encoding="utf-8")
    line = next(row for row in page.splitlines() if row.startswith("| `off`"))
    for value in ("0", "false", "no", "none"):
        monkeypatch.setenv("NEURAL_SWARMS_SANDBOX", value)
        assert sandbox.mode() == "off" and f"`{value}`" in line
