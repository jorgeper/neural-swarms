"""The smoke test fails when the engine does not start, and when a test fails."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.slow
@pytest.mark.parametrize("broken, said", [("engine", "FAILED: the supervisor did not start"), ("test", "FAILED: the tests")])
def test_the_smoke_test_fails_when_one_half_does(tmp_path, broken, said):
    pytest.importorskip("xdist")
    tests = tmp_path / "tests"
    tests.mkdir()
    shutil.copy(Path(__file__).with_name("smoke.py"), tests)
    (tests / "fail-on-windows.txt").write_text("")
    (tests / "test_one.py").write_text(f"def test_one(): assert {broken != 'test'}\n")
    if broken == "engine":  # found before the real one, which is installed
        (tmp_path / "neural_swarms").mkdir()
        (tmp_path / "neural_swarms" / "__init__.py").write_text("")
        (tmp_path / "neural_swarms" / "swarm.py").write_text("raise SystemExit('broken')\n")
    ran = subprocess.run([sys.executable, "tests/smoke.py"], cwd=tmp_path, capture_output=True, text=True, timeout=60,
                         env={**os.environ, "PYTEST_ADDOPTS": "--maxprocesses=1"})  # eight are slow to start, for one test
    assert ran.returncode == 1 and said in ran.stderr
    assert ("PASSED: the supervisor starts" in ran.stdout) is (broken == "test")
