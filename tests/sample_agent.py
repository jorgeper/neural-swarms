"""An agent for the sample runs of a test copy (see trial.py): it plays a part over ACP. No model, no login.

  python sample_agent.py writer|critic|worker|broken

writer: writes a draft, asks the critic, and is done with its answer. critic: answers whoever asks. worker: one turn
that goes on until it is stopped. broken: its process ends in its first turn.
"""

import json
import queue
import re
import sys
import threading
import uuid
from pathlib import Path

part, inbox, used = sys.argv[1], queue.Queue(), 0


def read():
    for line in sys.stdin:
        inbox.put(json.loads(line))
    inbox.put(None)  # the harness is gone


def send(**message):
    print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)


def update(sort, **more):
    send(method="session/update", params={"sessionId": "sample", "update": {"sessionUpdate": sort, **more}})


def say(text):
    global used
    used += 120
    update("agent_message_chunk", content={"type": "text", "text": text + "\n"})
    update("usage_update", used=used, _meta={"neuralcode": {"session_usage": {
        "prompt_tokens": used - 20, "completion_tokens": 20, "cached_tokens": 0}}})


def write(name, text):
    Path(name).write_text(text, encoding="utf-8")
    call = uuid.uuid4().hex
    update("tool_call", toolCallId=call, title=f"Write {name}", kind="edit", rawInput={"path": name, "content": text})
    update("tool_call_update", toolCallId=call, status="completed", rawOutput=f"wrote {name}")


def mail(to, text, **more):
    """What the harness's send_message tool does (mailbox.py)."""
    name, outbox = uuid.uuid4().hex, Path(".outbox")
    outbox.mkdir(exist_ok=True)
    (outbox / f".{name}.tmp").write_text(json.dumps(
        {"id": name, "to": to, "text": text, "expect_reply": False, "in_reply_to": None, "wake": True, **more}))
    (outbox / f".{name}.tmp").rename(outbox / f"{name}.json")


def turn(prompt, first):
    """One turn. Returns why it ended, or None when the harness is gone."""
    asked = re.search(r"\[(\d+)\] from ([a-z0-9-]+)", prompt)
    if part == "broken":
        say("I am about to break.")
        sys.exit("the sample agent broke, as it should")
    if part == "writer" and first:
        say("I write a first draft, and ask the critic about it.")
        write("draft.md", "# The lighthouse\n\nThe lamp went out at four. Nobody had touched it.\n")
        mail("critic", "Please read draft.md. Does the first line make you want the second?", expect_reply=True)
    elif part == "writer":
        say("The critic has answered: I shorten the first line.")
        write("draft.md", "# The lighthouse\n\nAt four the lamp went out. Nobody had touched it.\n")
    elif part == "critic" and asked:
        say("I have read it.")
        mail(asked[2], "Yes. Begin with the hour, it is the odd part.", in_reply_to=int(asked[1]))
    elif part == "worker":
        step = 0
        while True:
            step += 1
            say(f"Step {step} of a long piece of work.")
            try:
                message = inbox.get(timeout=5)
            except queue.Empty:
                continue
            if message is None:
                return None
            if message.get("method") == "session/cancel":
                return "cancelled"
    else:
        say("There is nothing for me to do.")
    return "end_turn"


threading.Thread(target=read, daemon=True).start()
turns = 0
while (message := inbox.get()) is not None:
    method, number = message.get("method"), message.get("id")
    if method == "initialize":
        send(id=number, result={"protocolVersion": 1})
    elif method == "session/new":
        send(id=number, result={"sessionId": "sample"})
    elif method == "session/prompt":
        turns += 1
        why = turn(message["params"]["prompt"][0]["text"], turns == 1)
        if why is None:
            break
        send(id=number, result={"stopReason": why})
