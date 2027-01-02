"""The smoke test fails when the engine does not start, and when a test fails. It begins with the slow tests."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


def one_worker():
    """The environment for it. More are slow to start, and one runs the tests in an order that can be told."""
    return {**os.environ, "PYTEST_ADDOPTS": "--maxprocesses=1"}


def small_suite(folder, passes=True):
    """Two tests that note when they run, the slow one last in the file, with the conftest.py of the real suite."""
    tests = folder / "tests"
    tests.mkdir()
    for name in ("smoke.py", "conftest.py"):
        shutil.copy(Path(__file__).with_name(name), tests)
    (tests / "fail-on-windows.txt").write_text("")
    (tests / "test_two.py").write_text(f"""
import pytest
def ran(name):
    with open("order.txt", "a") as order: order.write(name + " ")
def test_quick(): ran("quick")
@pytest.mark.slow
def test_slow():
    ran("slow")
    assert {passes}
""")


@pytest.mark.slow
@pytest.mark.parametrize("broken, said", [("engine", "FAILED: the supervisor did not start"), ("test", "FAILED: the tests")])
def test_the_smoke_test_fails_when_one_half_does(tmp_path, broken, said):
    pytest.importorskip("xdist")
    small_suite(tmp_path, passes=broken != "test")
    if broken == "engine":  # found before the real one, which is installed
        (tmp_path / "neural_swarms").mkdir()
        (tmp_path / "neural_swarms" / "__init__.py").write_text("")
        (tmp_path / "neural_swarms" / "swarm.py").write_text("raise SystemExit('broken')\n")
    ran = subprocess.run([sys.executable, "tests/smoke.py"], cwd=tmp_path, capture_output=True, text=True, timeout=60,
                         env=one_worker())
    assert ran.returncode == 1 and said in ran.stderr
    assert ("PASSED: the supervisor starts" in ran.stdout) is (broken == "test")
    if broken == "test":
        assert (tmp_path / "order.txt").read_text().split() == ["slow", "quick"]


def test_a_run_that_gets_its_tests_in_chunks_keeps_their_order(tmp_path):
    """There, slow tests in front would all go to the first worker."""
    pytest.importorskip("xdist")
    small_suite(tmp_path)
    ran = subprocess.run([sys.executable, "-m", "pytest", "-q", "-n", "4"], cwd=tmp_path, capture_output=True, text=True, timeout=60,
                         env=one_worker())
    assert ran.returncode == 0, ran.stdout + ran.stderr
    assert (tmp_path / "order.txt").read_text().split() == ["quick", "slow"]
