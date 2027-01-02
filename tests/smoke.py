"""Does the engine still start, and does the whole suite pass? It fails when either does.

The engine gets a home of its own, so one that is at work is not touched. No model is asked.

  uv run --frozen --with pytest --with pytest-xdist python tests/smoke.py
"""

import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home, socket.socket() as probe:
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    env, engine = {**os.environ, "NEURAL_SWARMS_HOME": home}, [sys.executable, "-m", "neural_swarms.swarm"]
    with open(Path(home) / "out.txt", "w") as out:
        up = subprocess.Popen([*engine, "up", "--port", str(port)], env=env, stdout=out, stderr=out)
    alive, until = Path(home) / "supervisor.alive", time.time() + 15
    try:
        while not alive.exists() and up.poll() is None and time.time() < until:
            time.sleep(0.1)
        if not alive.exists():
            sys.exit("FAILED: the supervisor did not start\n" + (Path(home) / "out.txt").read_text(errors="replace"))
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as page:
            assert page.status == 200 and b"<html" in page.read().lower()
        subprocess.run([*engine, "ls"], env=env, check=True, timeout=10)
    finally:
        if alive.exists():  # not up.kill() alone: on Windows a venv's python starts another, which is the supervisor
            os.kill(json.loads(alive.read_text())["pid"], signal.SIGTERM)
        else:
            up.kill()
        up.wait(10)
print("PASSED: the supervisor starts, its page answers, and ls works", flush=True)

left_out = ["@tests/fail-on-windows.txt"] if sys.platform == "win32" else []
suite = subprocess.run([sys.executable, "-m", "pytest", "-q", "-n", "8", "--dist", "loadgroup", *left_out],
                       cwd=Path(__file__).resolve().parent.parent)
sys.exit("FAILED: the tests" if suite.returncode else None)
