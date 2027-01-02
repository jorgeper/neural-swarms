"""The page driver opens the real page, and says why when something is wrong with it. The server is a stand-in."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

pytest.importorskip("playwright", reason="needs the page group: uv run --isolated --group page")
import page  # noqa: E402

WEB = Path(__file__).resolve().parent.parent / "neural_swarms" / "web"
RUNS = [{"id": name, "goal": "a goal", "agents": 1, "started": 1, "state": "finished"} for name in ("one", "two")]


@pytest.fixture
def serve():
    """Starts a server with the engine's page and these answers instead of its own; returns the address."""
    servers = []

    def start(**changed):
        answers = {"/": (WEB / "index.html").read_bytes(), "/app.js": (WEB / "app.js").read_bytes(),
                   "/style.css": (WEB / "style.css").read_bytes(), "/api/runs": json.dumps(RUNS).encode(),
                   "file": b'{"agents": [{"id": "writer"}]}', "files": b"[]", "events": b"", **changed}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                path = self.path.split("?")[0]
                body = answers.get(path, answers.get(path.split("/")[-1]))
                self.send_response(404 if body is None else 500 if body == "broken" else 200)
                self.send_header("Content-Type", "text/event-stream" if path.endswith("events") else
                                 "text/javascript" if path.endswith(".js") else "text/css" if path.endswith(".css") else "text/html")
                self.end_headers()
                self.wfile.write(body if isinstance(body, bytes) else b"broken")

            def log_message(self, *args):
                pass
        servers.append(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        threading.Thread(target=servers[-1].serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{servers[-1].server_port}"
    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.fixture(autouse=True)
def short(monkeypatch):
    monkeypatch.setattr(page, "WAIT", 3000)
    monkeypatch.setattr(page, "SETTLE", 300)


def test_it_opens_a_run_does_the_steps_and_saves_pictures(serve, tmp_path):
    unreachable = (WEB / "index.html").read_bytes() + b'<img src="http://127.0.0.1:1000/elsewhere.png">'  # as the fonts can be
    page.drive(serve(**{"/": unreachable}), ["click", "#rail-agents >> text=writer", "see", "h1 >> text=writer", "picture", "writer",
                         "press", "Escape", "see", "#overview-link.on"], run="two", folder=tmp_path)
    assert {path.name for path in tmp_path.iterdir()} == {"list.png", "run.png", "writer.png"}
    assert all(path.read_bytes().startswith(b"\x89PNG") for path in tmp_path.iterdir())


@pytest.mark.parametrize("changed, steps, why", [
    ({"/": "broken"}, [], "the page does not load: .* answers 500"),
    ({"/": b"<html>something else"}, [], "no list of runs"),
    ({"/api/runs": b"[]"}, [], "the page shows no runs"),
    ({"/api/runs": "broken"}, [], "console has an error:\n.*500"),
    ({"/app.js": (WEB / "app.js").read_bytes() + b"\nnope();"}, [], "nope is not defined"),
    ({"file": b'{"agents": []}'}, [], "the run does not open"),
    ({"files": "broken"}, [], "the run: the browser's console has an error"),
    ({}, ["click", ".nothing"], "click .nothing: .*Timeout"),
    ({}, ["jump"], "jump: no such step"),
    ({}, ["fill", "#a"], "fill: takes 2 more"),
])
def test_it_says_why_it_fails(changed, steps, why, serve, tmp_path):
    with pytest.raises(page.Failed, match=why):
        page.drive(serve(**changed), steps, folder=tmp_path)


@pytest.mark.parametrize("steps, name", [([], "run"), (["picture", "last"], "last")])
def test_an_error_during_the_last_picture_counts(steps, name, serve, tmp_path, monkeypatch):
    def screenshot(self, path, **more):
        if path.stem == name:
            self.evaluate("console.error('late')")
        return real(self, path=path, **more)
    real = page.Page.screenshot
    monkeypatch.setattr(page.Page, "screenshot", screenshot)
    with pytest.raises(page.Failed, match=f"picture {name}: the browser's console has an error:\n  late"):
        page.drive(serve(), steps, folder=tmp_path)


def test_a_picture_that_fails_does_not_hide_why(serve, tmp_path, monkeypatch):
    monkeypatch.setattr(page, "PICTURE", 1)
    with pytest.raises(page.Failed, match="the page shows no runs\nno picture failed: .*Timeout"):
        page.drive(serve(**{"/api/runs": b"[]"}), folder=tmp_path)


def test_nobody_answers(tmp_path):
    with pytest.raises(page.Failed, match="the page does not load: .*ERR_CONNECTION_REFUSED"):
        page.drive("http://127.0.0.1:1000", folder=tmp_path)
    assert (tmp_path / "failed.png").exists()
