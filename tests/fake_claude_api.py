"""Plays the service behind Claude Code: the real `claude` program runs against it, with no model and no login.

  python tests/fake_claude_api.py 8791 [calls.jsonl]

It listens on this machine only, until it is ended. Each call is answered with a line of text, and a turn's first call
also with a tool call: `echo hi`, or a subagent when the prompt has the word SPAWN in it. The output tokens it reports
are 201 for its first call, 202 for the second, and so on. It writes each call, with that number, to calls.jsonl.

Point Claude Code, or an engine in a home of its own, at it with these three, in that terminal only. Always all three:
the last two keep your own login and your own sessions out of it.

  ANTHROPIC_BASE_URL=http://127.0.0.1:8791   CLAUDE_CODE_OAUTH_TOKEN=dummy   CLAUDE_CONFIG_DIR=<a new folder>
"""

import itertools
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

USAGE = {"input_tokens": 3, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 1000, "output_tokens": 2}
numbers = itertools.count(1)


def tool_call(request):
    """(name, input) of the tool to call, or None when this turn has had its tool call."""
    messages = request.get("messages") or []
    for message in reversed(messages):
        if message["role"] == "assistant":
            break
        if isinstance(message["content"], list) and any(b.get("type") == "tool_result" for b in message["content"]):
            return None
    tools = [tool["name"] for tool in request.get("tools") or []]
    agent = next((name for name in ("Agent", "Task") if name in tools), None)
    if agent and "SPAWN" in json.dumps(messages):
        return agent, {"description": "a look", "prompt": "run echo hi", "subagent_type": "general-purpose",
                       "run_in_background": False}
    return ("Bash", {"command": "echo hi"}) if "Bash" in tools else None


class Api(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.answer({})

    do_HEAD = do_GET

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
        if "count_tokens" in self.path:
            return self.answer({"input_tokens": 10})
        if not self.path.startswith("/v1/messages"):
            return self.answer({})
        number, call = next(numbers), tool_call(request)
        output, reason = 200 + number, "tool_use" if call else "end_turn"
        if len(sys.argv) > 2:
            with open(sys.argv[2], "a") as calls:
                calls.write(json.dumps({"id": f"msg_{number:04}", "output_tokens": output, "tool": call and call[0]}) + "\n")
        message = {"id": f"msg_{number:04}", "type": "message", "role": "assistant", "model": request.get("model"),
                   "content": [], "stop_reason": None, "stop_sequence": None, "usage": USAGE}
        text = f"This is answer {number}."
        if not request.get("stream"):
            return self.answer({**message, "content": [{"type": "text", "text": text}], "stop_reason": "end_turn",
                                "usage": {**USAGE, "output_tokens": output}})
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        self.event("message_start", message=message)
        self.block(0, {"type": "text", "text": ""}, {"type": "text_delta", "text": text})
        if call:
            self.block(1, {"type": "tool_use", "id": f"toolu_{number:04}", "name": call[0], "input": {}},
                       {"type": "input_json_delta", "partial_json": json.dumps(call[1])})
        self.event("message_delta", delta={"stop_reason": reason, "stop_sequence": None},
                   usage={**USAGE, "output_tokens": output})
        self.event("message_stop")

    def block(self, index, start, delta):
        self.event("content_block_start", index=index, content_block=start)
        self.event("content_block_delta", index=index, delta=delta)
        self.event("content_block_stop", index=index)

    def event(self, kind, **data):
        self.wfile.write(f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n".encode())
        self.wfile.flush()

    def answer(self, body):
        body = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Api).serve_forever()
