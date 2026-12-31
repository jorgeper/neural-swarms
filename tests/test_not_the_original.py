"""The guard in .claude/hooks that keeps Claude from writing to the project this repo came from."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).parent.parent / ".claude" / "hooks" / "not-the-original.py"
THEIRS = "avbiswas/neural-swarms"


def refused(command):
    ran = subprocess.run([sys.executable, HOOK], input=json.dumps({"tool_input": {"command": command}}), capture_output=True, text=True)
    assert ran.returncode in (0, 2), ran.stderr
    return ran.returncode == 2


@pytest.mark.parametrize("command", [
    f"gh issue create -R {THEIRS} --title x --body y", f"gh pr create --repo={THEIRS}", f"gh pr comment 3 -R '{THEIRS}' --body x",
    f"gh issue close https://github.com/{THEIRS}/issues/3", f"GH_REPO={THEIRS} gh issue create --title x",
    f"$env:GH_REPO = '{THEIRS}'; gh issue create --title x", f"gh api repos/{THEIRS}/issues -f title=x",
    f"gh api -X POST repos/{THEIRS}/issues/1/comments --input a.json", f"gh repo set-default {THEIRS} && gh repo set-default --repo {THEIRS}",
    f"git push https://github.com/{THEIRS}.git main", "git push upstream main", f"git remote set-url --push upstream https://github.com/{THEIRS}.git",
    f"curl -X POST https://api.github.com/repos/{THEIRS}/issues -d @a.json"])
def test_what_writes_to_the_original_is_refused(command):
    assert refused(command)


@pytest.mark.parametrize("command", [
    "gh issue create -R jorgeper/neural-swarms --title x --body y", "gh pr create --title x", "git push origin main", "git fetch upstream",
    "git merge upstream/main", f"gh issue view 3 -R {THEIRS}", f"gh pr list --repo {THEIRS}", f"gh api repos/{THEIRS}/commits",
    f"git clone https://github.com/{THEIRS}", f"git commit -m 'merge what is new in {THEIRS}'", ""])
def test_everything_else_runs(command):
    assert not refused(command)
