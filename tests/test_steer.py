"""Steering messages: operator / god agent -> running agents (inbox, inline, interrupt, web API)."""

import asyncio
import json
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from neural_swarms import copilot, sandbox, swarm, web

# Fake ACP agent:
# - On prompt 1: writes a marker file, optionally sleeps until cancelled (if "WAIT_CANCEL" in prompt)
#   or for a short delay, then finishes turn 1.
# - On any prompt containing "operator steering message": replies echoing the steered line.
FAKE_ACP = r'''#!/usr/bin/env python3
import json, select, sys, time
from pathlib import Path

def send(msg):
    print(json.dumps({"jsonrpc": "2.0", **msg}), flush=True)

def say(sid, text):
    send({"method": "session/update", "params": {"sessionId": sid, "update": {
        "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text + "\n"}}}})

turn = 0
for line in sys.stdin:
    msg = json.loads(line)
    method = msg.get("method")
    if method == "initialize":
        send({"id": msg["id"], "result": {"protocolVersion": 1}})
    elif method == "session/new":
        send({"id": msg["id"], "result": {"sessionId": "s1"}})
    elif method == "session/prompt":
        turn += 1
        text = msg["params"]["prompt"][0]["text"]
        if "WAIT_CANCEL" in text and turn == 1:
            say("s1", "working slowly")
            deadline = time.time() + 10
            cancelled = False
            while time.time() < deadline:
                ready, _, _ = select.select([sys.stdin], [], [], 0.05)
                if ready:
                    raw = sys.stdin.readline()
                    if not raw:
                        break
                    extra = json.loads(raw)
                    if extra.get("method") == "session/cancel":
                        cancelled = True
                        break
            send({"id": msg["id"], "result": {"stopReason": "cancelled" if cancelled else "end_turn"}})
        elif "SLOW_TURN" in text and turn == 1:
            say("s1", "turn 1 start")
            time.sleep(0.8)
            say("s1", "turn 1 done")
            send({"id": msg["id"], "result": {"stopReason": "end_turn"}})
        elif "operator steering message" in text:
            steered = [l.lstrip("│ ").strip() for l in text.splitlines() if l.startswith("│ ")]
            say("s1", "GOT STEER: " + " / ".join(steered))
            send({"id": msg["id"], "result": {"stopReason": "end_turn"}})
        else:
            say("s1", f"turn {turn} ok")
            send({"id": msg["id"], "result": {"stopReason": "end_turn"}})
'''

# Fake `claude` CLI speaking stream-json:
# - If FAKE_CLAUDE_MODE == "inline": after first message, emits a tool call, waits for a second
#   user message on stdin (the mid-turn steer!), answers it, then emits `result`.
# - If FAKE_CLAUDE_MODE == "interrupt": on turn 1 (--session-id) sleeps until SIGTERM; on turn 2
#   (--resume) answers the steering prompt and emits `result`.
FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json, os, select, sys, time

def out(event):
    print(json.dumps(event), flush=True)

mode = os.environ.get("FAKE_CLAUDE_MODE", "inline")
first = json.loads(sys.stdin.readline())
prompt = first["message"]["content"]
out({"type": "system", "subtype": "init"})

if mode == "interrupt" and "--resume" not in sys.argv:
    out({"type": "assistant", "message": {"id": "m1", "content": [{"type": "text", "text": "starting long work"}]}})
    time.sleep(30)
    sys.exit(0)

if mode == "inline":
    out({"type": "assistant", "message": {"id": "m1", "content": [
        {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "sleep 1"}}]}})
    # Wait up to 8s for a mid-turn user message on stdin
    steered = None
    deadline = time.time() + 8
    while time.time() < deadline:
        ready, _, _ = select.select([sys.stdin], [], [], 0.05)
        if ready:
            raw = sys.stdin.readline()
            if raw:
                steered = json.loads(raw)["message"]["content"]
                break
    out({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok", "is_error": False}]}})
    reply = "INLINE ANSWER: " + (" | ".join(l[2:] for l in steered.splitlines() if l.startswith("│ ")) if steered else "none")
    out({"type": "assistant", "message": {"id": "m2", "content": [{"type": "text", "text": reply}]}})
    out({"type": "result", "subtype": "success", "is_error": False, "result": reply, "total_cost_usd": 0.01})
    sys.stdin.read()
else:
    lines = [l[2:] for l in prompt.splitlines() if l.startswith("│ ")]
    reply = "RESUMED ANSWER: " + (" | ".join(lines) if lines else prompt)
    out({"type": "assistant", "message": {"id": "m2", "content": [{"type": "text", "text": reply}]}})
    out({"type": "result", "subtype": "success", "is_error": False, "result": reply, "total_cost_usd": 0.01})
    sys.stdin.read()
'''


def setup_run(tmp_path, monkeypatch, run_id, agents, start=None):
    runs = tmp_path / "runs"
    run = runs / run_id
    (run / "agents").mkdir(parents=True)
    monkeypatch.setattr(swarm, "RUNS", runs)
    monkeypatch.setattr(web, "RUNS", runs)
    spec = {
        "name": run_id,
        "goal": "test steering",
        "agents": agents,
        "start": start if start is not None else [a["id"] for a in agents],
        "budget_tokens": 100000,
    }
    (run / "swarm.json").write_text(json.dumps(spec))
    return run, spec


def make_script(tmp_path, name, source):
    p = tmp_path / "bin" / name
    p.parent.mkdir(exist_ok=True)
    p.write_text(source)
    p.chmod(0o755)
    return str(p)


def events(run, kind=None):
    db = sqlite3.connect(run / "events.db")
    try:
        q = "select agent, type, data from events" + (" where type = ?" if kind else "") + " order by id"
        rows = db.execute(q, (kind,) if kind else ()).fetchall()
        return [(a, t, json.loads(d)) for a, t, d in rows]
    finally:
        db.close()


def test_inbox_steer_busy_acp_agent_and_wait_reply(tmp_path, monkeypatch):
    acp = make_script(tmp_path, "fake-acp", FAKE_ACP)
    run, _ = setup_run(tmp_path, monkeypatch, "steer-inbox", [
        {"id": "worker", "command": [sys.executable, acp], "model": "m", "budget_tokens": 50000, "prompt": "SLOW_TURN"},
    ])
    monkeypatch.setattr(swarm, "prices", lambda models: {})

    async def go():
        runner = asyncio.create_task(swarm.run_swarm("steer-inbox"))
        # Wait until worker is busy in turn 1
        deadline = time.time() + 10
        while time.time() < deadline:
            if (run / "status.json").exists():
                st = json.loads((run / "status.json").read_text())
                if st.get("worker", {}).get("state") == "busy":
                    break
            await asyncio.sleep(0.05)
        cid = swarm.send("steer-inbox", "worker", "use schema v2", sender="god")
        code, info = await asyncio.to_thread(swarm.wait_steer, "steer-inbox", cid, True, 15)
        await asyncio.wait_for(runner, 15)
        return code, info

    code, info = asyncio.run(go())
    assert code == 0
    assert info["state"] == "replied"
    assert info["mode"] == "inbox"
    assert info["agent"] == "worker"
    assert "GOT STEER: use schema v2" in info["reply"]
    steers = events(run, "steer")
    assert len(steers) == 1 and steers[0][0] == "worker" and steers[0][2]["sender"] == "god"


def test_steer_wakes_dormant_agent(tmp_path, monkeypatch):
    acp = make_script(tmp_path, "fake-acp", FAKE_ACP)
    run, _ = setup_run(tmp_path, monkeypatch, "steer-dormant", [
        {"id": "lead", "command": [sys.executable, acp], "model": "m", "budget_tokens": 50000, "prompt": "SLOW_TURN"},
        {"id": "sleeper", "command": [sys.executable, acp], "model": "m", "budget_tokens": 50000, "prompt": "ready"},
    ], start=["lead"])
    monkeypatch.setattr(swarm, "prices", lambda models: {})

    async def go():
        runner = asyncio.create_task(swarm.run_swarm("steer-dormant"))
        deadline = time.time() + 10
        while time.time() < deadline:
            if (run / "status.json").exists():
                st = json.loads((run / "status.json").read_text())
                if st.get("sleeper", {}).get("state") == "dormant":
                    break
            await asyncio.sleep(0.05)
        cid = swarm.send("steer-dormant", "sleeper", "wake up and check tests")
        code, info = await asyncio.to_thread(swarm.wait_steer, "steer-dormant", cid, True, 15)
        await asyncio.wait_for(runner, 15)
        return code, info

    code, info = asyncio.run(go())
    assert code == 0
    assert info["mode"] == "inbox"
    assert "GOT STEER: wake up and check tests" in info["reply"]


def test_inline_mid_turn_steer_claude_agent(tmp_path, monkeypatch):
    claude_bin = make_script(tmp_path, "claude", FAKE_CLAUDE)
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "inline")
    run, _ = setup_run(tmp_path, monkeypatch, "steer-inline", [
        {"id": "coder", "command": [claude_bin], "adapter": "claude", "model": "sonnet",
         "budget_tokens": 50000, "prompt": "do work"},
    ])
    monkeypatch.setattr(swarm, "prices", lambda models: {})

    async def go():
        runner = asyncio.create_task(swarm.run_swarm("steer-inline"))
        # Wait until tool_call appears so ClaudeAgent is definitely mid-turn and accepting stdin
        deadline = time.time() + 10
        while time.time() < deadline:
            if (run / "events.db").exists() and events(run, "tool_call"):
                break
            await asyncio.sleep(0.05)
        cid = swarm.send("steer-inline", "coder", "check edge case 42")
        code, info = await asyncio.to_thread(swarm.wait_steer, "steer-inline", cid, True, 15)
        await asyncio.wait_for(runner, 15)
        return code, info

    code, info = asyncio.run(go())
    assert code == 0
    assert info["state"] == "replied"
    assert info["mode"] == "inline"
    assert "INLINE ANSWER: check edge case 42" in info["reply"]
    # Handled in the same turn (only 1 turn_start)
    assert len(events(run, "turn_start")) == 1


def test_interrupt_steer_acp_cancels_and_resumes_without_failing(tmp_path, monkeypatch):
    acp = make_script(tmp_path, "fake-acp", FAKE_ACP)
    run, _ = setup_run(tmp_path, monkeypatch, "steer-int-acp", [
        {"id": "worker", "command": [sys.executable, acp], "model": "m", "budget_tokens": 50000, "prompt": "WAIT_CANCEL"},
    ])
    monkeypatch.setattr(swarm, "prices", lambda models: {})

    async def go():
        runner = asyncio.create_task(swarm.run_swarm("steer-int-acp"))
        deadline = time.time() + 10
        while time.time() < deadline:
            if (run / "events.db").exists() and events(run, "text"):
                break
            await asyncio.sleep(0.05)
        cid = swarm.send("steer-int-acp", "worker", "stop and answer now", interrupt=True)
        code, info = await asyncio.to_thread(swarm.wait_steer, "steer-int-acp", cid, True, 15)
        await asyncio.wait_for(runner, 15)
        return code, info

    code, info = asyncio.run(go())
    assert code == 0
    assert info["state"] == "replied"
    assert info["mode"] == "interrupt"
    assert "GOT STEER: stop and answer now" in info["reply"]
    assert not events(run, "agent_error")
    turn_ends = [d["stop"] for _, _, d in events(run, "turn_end")]
    assert turn_ends == ["interrupted", "end_turn"]


def test_interrupt_steer_claude_terminates_and_resumes_session(tmp_path, monkeypatch):
    claude_bin = make_script(tmp_path, "claude", FAKE_CLAUDE)
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "interrupt")
    run, _ = setup_run(tmp_path, monkeypatch, "steer-int-claude", [
        {"id": "coder", "command": [claude_bin], "adapter": "claude", "model": "sonnet",
         "budget_tokens": 50000, "prompt": "start"},
    ])
    monkeypatch.setattr(swarm, "prices", lambda models: {})

    async def go():
        runner = asyncio.create_task(swarm.run_swarm("steer-int-claude"))
        deadline = time.time() + 10
        while time.time() < deadline:
            if (run / "events.db").exists() and events(run, "text"):
                break
            await asyncio.sleep(0.05)
        cid = swarm.send("steer-int-claude", "coder", "pivot to plan B", interrupt=True)
        code, info = await asyncio.to_thread(swarm.wait_steer, "steer-int-claude", cid, True, 15)
        await asyncio.wait_for(runner, 15)
        return code, info

    code, info = asyncio.run(go())
    assert code == 0
    assert info["state"] == "replied"
    assert info["mode"] == "interrupt"
    assert "RESUMED ANSWER: pivot to plan B" in info["reply"]
    assert not events(run, "agent_error")
    assert [d["stop"] for _, _, d in events(run, "turn_end")] == ["interrupted", "end_turn"]


def test_send_validation_and_web_endpoint(tmp_path, monkeypatch):
    run, _ = setup_run(tmp_path, monkeypatch, "steer-web", [
        {"id": "alice", "command": ["neuralcode", "--acp"], "model": "m", "budget_tokens": 50000, "prompt": "hi"},
    ])
    with pytest.raises(ValueError, match="no run"):
        swarm.send("missing-run", "alice", "hi")
    with pytest.raises(ValueError, match="empty"):
        swarm.send("steer-web", "alice", "   ")
    with pytest.raises(ValueError, match="no agent"):
        swarm.send("steer-web", "bob", "hi")

    server = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/runs/steer-web/send",
            data=json.dumps({"to": "alice", "text": "hello from UI", "interrupt": True}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            body = json.loads(resp.read())
        assert body["ok"] is True and body["id"]
        queued = list((run / ".operator").glob("*.json"))
        assert len(queued) == 1
        env = json.loads(queued[0].read_text())
        assert env == {"id": body["id"], "from": "user", "to": "alice", "text": "hello from UI", "interrupt": True}

        # .operator must stay hidden from /api/runs/<id>/files
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/runs/steer-web/files", timeout=5) as resp:
            paths = [f["path"] for f in json.loads(resp.read())]
        assert not any(p.startswith(".operator") for p in paths)

        # Invalid agent -> 400
        bad_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/runs/steer-web/send",
            data=json.dumps({"to": "ghost", "text": "hi"}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(bad_req, timeout=5)
        assert exc.value.code == 400
    finally:
        server.shutdown()
        server.server_close()

    # Finished run refuses new steers
    db = swarm.open_db("steer-web")
    swarm.log(db, None, "run_done", stopped=False, outcome="quiescent", tokens=0, cost=0.0)
    db.close()
    with pytest.raises(ValueError, match="already finished"):
        swarm.send("steer-web", "alice", "too late")


# ---------------------------------------------------------------- GitHub Copilot: its program answers whether it took it

# Its first turn lasts until a steering message comes, and FAKE_COPILOT says what becomes of that message.
# The answers and the record are those of the real Copilot 1.0.129. What it is told goes in FAKE_TOLD, a JSON line each.
FAKE_COPILOT = r'''
import json, os, queue, sys, threading, time

mode, told, lines = os.environ["FAKE_COPILOT"], open(os.environ["FAKE_TOLD"], "a"), queue.Queue()
threading.Thread(target=lambda: [lines.put(json.loads(raw)) for raw in sys.stdin] and None or lines.put(None), daemon=True).start()

def send(**m):
    print(json.dumps({"jsonrpc": "2.0", **m}), flush=True)

def say(text):
    send(method="session/update", params={"sessionId": "s1", "update": {
        "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text + "\n"}}})

def record(kind, **data):
    folder = os.path.join(os.environ["COPILOT_HOME"], "session-state", "s1")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "events.jsonl"), "a") as f:
        f.write(json.dumps({"type": kind, "data": data}) + "\n")

def tell(how, m):
    told.write(json.dumps([how, m["params"]["prompt"][0]["text"]]) + "\n"); told.flush()

turn, unanswered = 0, None
while (m := lines.get()) is not None:
    method, rid = m.get("method"), m.get("id")
    if method == "initialize":
        meta = {} if mode == "unannounced" else {"_meta": {"steering": {"supported": True}}}
        send(id=rid, result={"protocolVersion": 1, **meta})
    elif method == "session/new":
        send(id=rid, result={"sessionId": "s1", "configOptions": [
            {"id": "model", "category": "model", "options": [{"value": "small"}]},
            {"id": "allow_all", "category": "permissions", "options": [{"value": "off"}]}]})
    elif method == "session/set_config_option":
        send(id=rid, result={})
    elif method == "session/prompt":
        turn += 1
        tell("prompt", m)
        record("user.message", content=m["params"]["prompt"][0]["text"], delivery="idle")
        end = lambda why="end_turn": send(id=rid, result={"stopReason": why})
        if mode.startswith("until cancelled"):  # every turn, but the one that is asked to ANSWER
            text = m["params"]["prompt"][0]["text"]
            if "ANSWER" in text:
                say("THE ANSWER")
                end()
                continue
            if "HANG" not in text:
                say("before the interruption")
            steer, m = None, lines.get()
            if m["method"] == "_session/steering":
                tell("steer", m)
                if "own turn" in mode:
                    send(id=m["id"], result={"outcome": "promptRequired", "reason": "noRunningTurn"})
                    end()
                    continue
                steer = m
                if "late" not in mode:
                    send(id=steer["id"], result={"outcome": "injected"})
                    say("still before it")
                m = lines.get()
            assert m["method"] == "session/cancel", m
            if steer:
                if "late" in mode:
                    send(id=steer["id"], result={"outcome": "injected"})
                record("user.message", content=steer["params"]["prompt"][0]["text"], delivery="steering")
            say("Info: Operation cancelled by user")
            end("cancelled")
            continue
        if turn > 1:
            if unanswered:
                send(id=unanswered, result={"outcome": "injected"})
            say("SECOND TURN")
            end()
            continue
        say("working")
        if mode == "unannounced":
            time.sleep(1.5)
            end()
            continue
        steer = lines.get()
        assert steer["method"] == "_session/steering" and steer["params"]["sessionId"] == "s1", steer
        tell("steer", steer)
        if mode == "injected":
            sys.stdout.write("".join(json.dumps({"jsonrpc": "2.0", **x}) + "\n" for x in (  # all at once
                {"id": steer["id"], "result": {"outcome": "injected"}},
                {"method": "session/update", "params": {"sessionId": "s1", "update": {
                    "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "SAME TURN\n"}}}},
                {"id": rid, "result": {"stopReason": "end_turn"}})))
            sys.stdout.flush()
        elif mode == "turn over":
            end()
            time.sleep(0.8)
            send(id=steer["id"], result={"outcome": "promptRequired", "reason": "noRunningTurn"})
        elif mode == "error":
            send(id=steer["id"], error={"code": -32602, "message": "Session s1 not found"})
            end()
        elif mode == "another answer":
            send(id=steer["id"], result={"outcome": "queued"})
            end()
        elif mode == "no answer":
            unanswered = steer["id"]
            end()
        elif mode in ("dropped", "dropped, answered late", "read", "read, answered late", "read after its last text"):
            late = mode.endswith("late")
            if not late:
                send(id=steer["id"], result={"outcome": "injected"})
            assert lines.get()["method"] == "session/cancel"
            if late:
                send(id=steer["id"], result={"outcome": "injected"})
            end("cancelled")
            time.sleep(0.3)  # its record comes a little later
            if mode.startswith("read"):
                record("user.message", content=steer["params"]["prompt"][0]["text"],
                       delivery="queued" if "last text" in mode else "steering")
            record("abort", reason="user_abort")
        elif mode == "crash":
            sys.exit(3)
'''


@pytest.fixture
def copilot_run(tmp_path, monkeypatch):
    """Runs a swarm of one fake Copilot, sends it messages while it is in its first turn, and waits for the end."""
    (tmp_path / "fake.py").write_text(FAKE_COPILOT, encoding="utf-8")
    monkeypatch.setenv("FAKE_TOLD", str(tmp_path / "told"))
    monkeypatch.setattr(swarm.github, "FILE", tmp_path / "github.json")
    monkeypatch.setattr(swarm, "prices", lambda models: {})
    run, _ = setup_run(tmp_path, monkeypatch, "steer-copilot", [
        {"id": "me", "command": [sys.executable, str(tmp_path / "fake.py")], "adapter": "copilot", "sandbox": "copilot",
         "model": "small", "budget_tokens": 50000, "prompt": "do work"}])
    copilot.write_settings(sandbox.home(run, "me"), [run / "agents" / "me"])

    def go(mode, *messages, then=None):
        monkeypatch.setenv("FAKE_COPILOT", mode)
        # waited out only where no answer comes; elsewhere a deadline that a loaded machine must hold
        monkeypatch.setattr(swarm, "STEER_ANSWER", 2 if mode == "no answer" else 10)

        async def both():
            runner = asyncio.create_task(swarm.run_swarm("steer-copilot"))
            deadline = time.time() + 15
            while not ((run / "events.db").exists() and events(run, "text")):
                assert time.time() < deadline and not runner.done()
                await asyncio.sleep(0.05)
            for text, interrupt in messages:
                sent = swarm.send("steer-copilot", "me", text, interrupt=interrupt)
            code, info = await (then(sent) if then else asyncio.to_thread(swarm.wait_steer, "steer-copilot", sent, True, 15))
            await asyncio.wait_for(runner, 15)
            return code, info
        code, info = asyncio.run(both())
        told = [json.loads(line) for line in (tmp_path / "told").read_text().splitlines()]
        return code, info, told, run
    return go


def test_a_copilot_agent_reads_a_message_in_the_turn_it_is_in(copilot_run):
    code, info, told, run = copilot_run("injected", ("use schema v2", False))
    assert (code, info["mode"], info["reply"]) == (0, "inline", "SAME TURN")
    assert [how for how, _ in told] == ["prompt", "steer"] and "use schema v2" in told[1][1]
    assert [d["mode"] for _, _, d in events(run, "steer")] == ["inline"]


@pytest.mark.slow
@pytest.mark.parametrize("mode", ["turn over", "error", "another answer", "no answer"])
def test_what_copilot_did_not_take_is_read_once_in_its_next_turn(copilot_run, mode):
    code, info, told, run = copilot_run(mode, ("use schema v2", False))
    assert (code, info["mode"], info["reply"]) == (0, "inbox", "SECOND TURN")
    assert [how for how, _ in told] == ["prompt", "steer", "prompt"] and told[2][1].count("use schema v2") == 1
    assert [d["mode"] for _, _, d in events(run, "steer")] == ["inbox"]
    assert not events(run, "agent_error") and not events(run, "unread")


def test_a_copilot_that_does_not_announce_it_is_not_asked(copilot_run):
    code, info, told, _ = copilot_run("unannounced", ("use schema v2", False))
    assert (code, info["mode"], info["reply"]) == (0, "inbox", "SECOND TURN")
    assert [how for how, _ in told] == ["prompt", "prompt"] and told[1][1].count("use schema v2") == 1


@pytest.mark.parametrize("mode", ["dropped", "dropped, answered late", "read", "read, answered late", "read after its last text"])
def test_a_message_that_an_interrupt_overtook_is_read_once(copilot_run, mode):
    """The real one says "injected" as soon as it has the message, and drops it if the turn is cancelled before the
    model gets it. Only its record tells which of the two it was."""
    code, info, told, run = copilot_run(mode, ("use schema v2", False), ("no, v3", True))
    assert (code, info["mode"], info["reply"]) == (0, "interrupt", "SECOND TURN")
    assert [how for how, _ in told] == ["prompt", "steer", "prompt"] and told[2][1].count("no, v3") == 1
    steers = [(d["text"], d["mode"]) for _, _, d in events(run, "steer")]
    if mode.startswith("read"):
        assert "use schema v2" not in told[2][1] and ("use schema v2", "inbox") not in steers
    else:
        assert told[2][1].count("use schema v2") == 1 and steers[-1] == ("use schema v2", "inbox")
        assert told[2][1].index("use schema v2") < told[2][1].index("no, v3")
        first = next(d["client_id"] for _, _, d in events(run, "steer") if d["text"] == "use schema v2")
        assert swarm.wait_steer("steer-copilot", first, True, 5)[1]["reply"] == "SECOND TURN"
    assert [d["stop"] for _, _, d in events(run, "turn_end")] == ["interrupted", "end_turn"]


def test_a_copilot_that_dies_before_it_answers_ends_the_run(copilot_run):
    code, info, told, run = copilot_run("crash", ("use schema v2", False))
    assert (code, info["state"]) == (1, "agent_error")
    assert [d["mode"] for _, _, d in events(run, "steer")] == ["inbox"]


@pytest.mark.parametrize("how", ["own turn", "same turn", "same turn, answered late"])
def test_an_interrupted_turn_is_not_the_reply(copilot_run, tmp_path, how):
    async def then(sent):
        async def until(seen):
            deadline = time.time() + 15
            while not seen():
                assert time.time() < deadline
                await asyncio.sleep(0.05)
        prompts = 2 if how == "own turn" else 1
        await until(lambda: len((tmp_path / "told").read_text().splitlines()) == prompts + 1)
        swarm.send("steer-copilot", "me", "HANG", interrupt=True)
        await until(lambda: len(events(swarm.RUNS / "steer-copilot", "turn_start")) == prompts + 1)
        code, info = swarm.wait_steer("steer-copilot", sent, True, 0)
        assert (code, info["state"], info["reply"]) == (124, "waiting", "")
        swarm.send("steer-copilot", "me", "ANSWER", interrupt=True)
        return await asyncio.to_thread(swarm.wait_steer, "steer-copilot", sent, True, 15)
    code, info, _, run = copilot_run(f"until cancelled, {how}", ("use schema v2", False), then=then)
    assert (code, info["state"], info["reply"]) == (0, "replied", "THE ANSWER")
    assert [d["stop"] for _, _, d in events(run, "turn_end")][-3:] == (
        ["interrupted", "interrupted", "end_turn"])


@pytest.fixture
def asked(tmp_path, monkeypatch):
    """The log of a run whose agent is in the turn that the message "first" began."""
    setup_run(tmp_path, monkeypatch, "steer-cut", [{"id": "me", "command": ["none"], "model": "m", "prompt": "hi"}])
    db = swarm.open_db("steer-cut")
    swarm.log(db, "me", "steer", msg=1, client_id="first", sender="user", text="a question", mode="inbox")
    swarm.log(db, "me", "turn_start", turn=2, messages=[1], notices=[])
    swarm.log(db, "me", "text", text="before the interruption")
    yield db
    db.close()


def interruption(db):
    swarm.log(db, "me", "steer", msg=2, client_id="second", sender="user", text="stop", mode="interrupt")
    swarm.log(db, "me", "text", text="Info: Operation cancelled by user")


def turn(db, number, *texts, ended=True):
    swarm.log(db, "me", "turn_start", turn=number, messages=[], notices=[])
    for text in texts:
        swarm.log(db, "me", "text", text=text)
    if ended:
        swarm.log(db, "me", "turn_end", turn=number, stop="end_turn", tokens=1, cost=0)


@pytest.mark.parametrize("during", ["the interruption", "the wait", "the next turn"])
@pytest.mark.parametrize("last", ["agent_done", "agent_error", "run_done"])
def test_no_answer_after_an_interruption_is_no_reply(asked, last, during):
    interruption(asked)
    if during != "the interruption":
        swarm.log(asked, "me", "turn_end", turn=2, stop="interrupted", tokens=1, cost=0)
    if during == "the next turn":
        turn(asked, 3, "half an ans", ended=False)
    swarm.log(asked, None if last == "run_done" else "me", last)
    code, info = swarm.wait_steer("steer-cut", "first", True, 5)
    assert (code, info["state"], info["reply"]) == (1, last, "")


@pytest.mark.parametrize("resume", ["asked for", "begun"])
def test_a_run_that_ended_after_an_interruption_does_not_answer_when_it_is_resumed(asked, resume):
    interruption(asked)
    swarm.log(asked, None, "run_done")
    if resume == "asked for":
        (swarm.RUNS / "steer-cut" / ".resuming").write_text("{}")
    else:
        swarm.log(asked, None, "run_resumed")
        turn(asked, 3, "about something else")
    code, info = swarm.wait_steer("steer-cut", "first", True, 5)
    assert (code, info["state"], info["reply"]) == (1, "run_done", "")


@pytest.mark.parametrize("over", [False, True])
def test_a_message_taken_after_the_interruption_was_asked_for(asked, over):
    """Copilot may answer only then that it took it. An interruption of an earlier turn has nothing to do with it."""
    def late():
        swarm.log(asked, "me", "steer", msg=3, client_id="late", sender="user", text="a question", mode="inline")
    swarm.log(asked, "me", "steer", msg=2, client_id="second", sender="user", text="stop", mode="interrupt")
    if not over:
        late()
    swarm.log(asked, "me", "text", text="Info: Operation cancelled by user")
    code, info = swarm.wait_steer("steer-cut", "late", True, 0)
    assert (code, info.get("reply", "")) == (124, "")
    swarm.log(asked, "me", "turn_end", turn=2, stop="interrupted", tokens=1, cost=0)
    turn(asked, 3, *([] if over else ["THE ANSWER"]), ended=not over)
    if over:
        late()
        swarm.log(asked, "me", "text", text="THE ANSWER")
        swarm.log(asked, "me", "turn_end", turn=3, stop="end_turn", tokens=1, cost=0)
    code, info = swarm.wait_steer("steer-cut", "late", True, 5)
    assert (code, info["state"], info["reply"]) == (0, "replied", "THE ANSWER")


def test_an_interruption_does_not_begin_the_time_again(asked, monkeypatch):
    class Clock:
        now, interrupted = 0, False

        def time(self):
            return self.now

        def sleep(self, seconds):
            self.now += seconds
            if self.now > 8 and not self.interrupted:
                self.interrupted = True
                interruption(asked)
    clock = Clock()
    monkeypatch.setattr(swarm, "time", clock)
    code, info = swarm.wait_steer("steer-cut", "first", True, 10)
    assert (code, info["state"], info["reply"]) == (124, "waiting", "") and clock.interrupted and clock.now < 11


# ---------------------------------------------------------------- the order of the inbox

def post_office(tmp_path, monkeypatch, **spec):
    run, config = setup_run(tmp_path, monkeypatch, "steer-order", [
        {"id": name, "command": ["none"], "model": "m", "budget_tokens": 50000, "prompt": "hi", **spec}
        for name in ("me", "mate")])
    office = swarm.PostOffice(run, config, swarm.open_db("steer-order"))
    office.agents["me"].state = "busy"
    return office, office.agents["me"]


def mail(office, text):
    office.accept(office.agents["mate"], {"id": text, "to": "me", "text": text})


def notice(office, how):
    office.requests[how] = ("me", "mate")  # "me" asked, and is told that no reply comes
    office.complete(how, how, how)


def steer(office, text):
    office.accept_steer({"id": text, "from": "user", "to": "me", "text": text})


def test_a_steering_message_goes_behind_what_is_in_the_inbox(tmp_path, monkeypatch):
    async def go():
        office, me = post_office(tmp_path, monkeypatch)
        mail(office, "message")
        notice(office, "receipt")
        steer(office, "steer")
        notice(office, "failure")
        steer(office, "steer 2")
        assert [m["text"] for m in me.inbox] == ["message", "receipt", "steer", "failure", "steer 2"]
    asyncio.run(go())


@pytest.mark.parametrize("answers", [(0, 1), (1, 0)])
def test_what_copilot_answers_late_goes_where_it_arrived(tmp_path, monkeypatch, answers):
    async def go():
        office, me = post_office(tmp_path, monkeypatch, adapter="copilot", sandbox="copilot")
        me.session, me._accepting_steer, asked = "s1", True, []

        def ask(method, params):
            asked.append(asyncio.get_running_loop().create_future())
            return asked[-1]
        monkeypatch.setattr(me, "ask", ask)
        notice(office, "receipt")
        steer(office, "steer")
        notice(office, "failure")
        mail(office, "message")
        steer(office, "steer 2")
        notice(office, "receipt 2")
        assert [m["text"] for m in me.inbox] == ["receipt", "failure", "message", "receipt 2"]
        for which in answers:
            asked[which].set_result({"outcome": "promptRequired"})
            await asyncio.sleep(0)
        assert [m["text"] for m in me.inbox] == [
            "receipt", "steer", "failure", "message", "steer 2", "receipt 2"]
    asyncio.run(go())
