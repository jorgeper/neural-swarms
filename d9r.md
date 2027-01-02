# How this project works

neural-swarms is the engine that runs a team of coding agents: a Python program, the command `neural-swarm`.

**This repo is `jorgeper/neural-swarms`, and everything of ours goes here.** It began as a copy of
`avbiswas/neural-swarms`, which is another person's project. Never write there: no issue, no comment, no pull request,
no push. Name this repo in every `gh` call that writes (`--repo jorgeper/neural-swarms`). Reading it is fine. What is new
there is merged into `main` here only when the owner asks. A hook in `.claude/` refuses Claude a command that writes
there; the rule holds for every other agent too.

## Run it
`uv run --frozen neural-swarm <command>` runs the code of this folder. A fresh copy needs only `uv`; the first run
installs the rest.

**The engine that is installed on this machine runs the owner's teams, and you too.** It shares its home,
`~/.neural-swarms`, with every copy that does not say otherwise. So before you start anything here, give it a home and a
port of its own, and end what you started:

```sh
export NEURAL_SWARMS_HOME=<a new folder, outside the repo>
uv run --frozen neural-swarm up --port 8700        # another port when that one is taken; the page is at that address
uv run --frozen neural-swarm providers add claude  # a new home knows no agents yet
uv run --frozen neural-swarm down                  # only ever with NEURAL_SWARMS_HOME set
```

## Check it
Three levels. What each is, when it is run and the limit of the smoke test: the Deliverator's `protocol.md`, "The levels
of test". `d9r check <level>` runs one, and with `--write` it writes the time here. Each prints clearly whether it passed.

| Level | Command | It takes |
|---|---|---|
| **Unit tests**: the test files you name | `uv run --frozen --with pytest pytest -q @tests/fail-on-windows.txt <the test files>` | 2 seconds, measured 2027-01-01 |
| **Smoke test**: does it still start, and the whole suite | `uv run --frozen --with pytest --with pytest-xdist python tests/smoke.py` | 22 seconds, measured 2027-01-01 |
| **Full test**: everything | `uv run --frozen --with pytest --with pytest-xdist pytest -q -n 4 @tests/fail-on-windows.txt` | 20 seconds, measured 2027-01-01 |

`tests/fail-on-windows.txt` names the 30 tests that are left out on Windows. They failed there before any change of ours:
24 every time, and six in `test_resume.py` and `test_steer.py` unless `PYTHONUTF8=1` is set. On a Mac or Linux leave the
file out of the commands for the unit tests and the full test; the smoke test does that itself. Nothing is added to it to
make a change pass. A change that makes one of them pass takes it out.

Every change brings its own unit tests, and a fix brings a test that fails without it. No test asks a model or needs a
login: an agent program is played by a fake one, as in `tests/fake_acp_agent.py`. Nobody weakens or removes a test to
make a change pass.

## It works on Windows and on a Mac
The owner works on either, one at a time, and no machine tests the other one for you. So a change is made for both (and for
Linux), and before it is done its diff is read once more with the other system in mind:

- **Files**: `pathlib`, `Path.home()` and `tempfile`, never a `\`, a drive letter or `/tmp` written out. New code reads and
  writes text with `encoding="utf-8"`, which is not what Windows does by itself. Two paths are compared after `resolve()`:
  a Mac's temporary folder is a link.
- **Programs**: signals, process groups, file locks, and how a program is started and ended, differ. What only one system has
  stands behind a check of the system, with what the others do beside it, and so does the import of a module that only one
  has, such as `fcntl` or `msvcrt`. A process can end between being listed and being asked something.
- **The sandbox** is another one on each system, and Claude Code and Codex have none on Windows: `docs/sandbox.md`.
- **What works on the other system stays as it is.** A branch for the system you are not on is not changed, removed or tidied
  on a guess. A test is skipped on one system only when what it tests is not there, and it says so.
- **Say what was not tried.** The pull request names the system the tests ran on, and what of the change could differ on the
  other.

## Try a change
| To try a change | Here |
|---|---|
| **Start a test copy** | `uv run --frozen python tests/trial.py up`: a copy from this folder's code, with a home and a free port of its own and three sample runs (finished, going on, failed). No model, no login. It prints its address, its home and the command that ends it. Several can be up at once |
| **Clean up after it** | `uv run --frozen python tests/trial.py down <home>`: ends its supervisor and its runs and deletes its folder, also after a crash, and when run twice. It refuses the real home, and any folder that `up` did not make |
| **Kept apart from** | see below: the installed engine and other projects' runs are, as long as `NEURAL_SWARMS_HOME` is set. The logins are not |
| **Stand-ins** | `tests/`: `fake_acp_agent.py` plays an agent program. Those for Claude Code, Copilot, agy and GitHub are inside `test_claude_cli.py`, `test_copilot_acp.py`, `test_agy_acp.py` and `test_github_login.py`, and only those tests can use them |
| **Page driver** | `uv run --frozen --isolated --group page python tests/page.py <address> [<step> ...]`: opens the page of a test copy, opens a run from the list, does the steps (click, fill, press, see, go, picture), and saves pictures. It fails when the page does not load, shows no runs, or has an error in the browser's console. `--help` explains the steps. It needs Chrome or Edge on the machine; the first time it downloads Playwright, about 45 MB. `--isolated` keeps that out of this folder's `.venv`, and so its own tests out of the smoke test: they run with `uv run --frozen --isolated --group page --with pytest pytest -q tests/test_page.py` |

What each row holds: the Deliverator's `protocol.md`, "The test copy". What this project has not got yet is written
"none yet", and the first change that needs it brings it, into this repo.

**Can trying a change touch the installed engine, or the runs of other projects' teams on this computer?** Not while
`NEURAL_SWARMS_HOME` names a folder of the copy's own, in every terminal you use. `uv run` runs this folder's code, and
the installed engine is another copy. Runs, launch requests, the supervisor, saved API keys and the engine's own GitHub login
all go by that folder. **It can in these cases:**

- **`NEURAL_SWARMS_HOME` is not set.** Every command then works on the real home, where the teams of all projects are:
  `launch` adds a run there, `stop` and `down` end what is at work.
- **The port is 8642, the default, or one that is in use.** On Windows the copy then starts without an error, and the page you
  open may be the installed engine's.
- **`neural-swarm init`**, whatever home is set: it replaces the skill `neural-swarm-god` in `~/.claude/skills` and
  `~/.agents/skills`, which the owner's own sessions use. Do not run it to try a change.
- **A real agent without a sandbox.** Claude Code and Codex have none on Windows, and Copilot has none with
  `NEURAL_SWARMS_SANDBOX=off`. A shell command of such an agent can reach whatever the owner can, the real home too.

**The logins cannot be kept apart.** A real agent in a copy works with the owner's own login of Claude Code, Codex, Copilot or
agy, and spends from it. `providers add` starts a login when there is none.

In a home of its own, as above: launch a small swarm on a cheap model, with a low `--max-tokens`, and follow it on the
page. `environments/README.md` has examples. A change that has to do with an agent program (Claude Code, Codex, Copilot)
is tried once with the real one: a fake one proves only what we believe about it.

## Do not change
- `LICENSE`, and the name of the original's author where it stands.
- `docs/index.html`: the original's website.
- `d9r.md`, `team/` and `.claude/`: the owner's, unless an issue asks for it.

## Limits
- Never stop, install or update the engine on this machine, and never run `down`, `stop` or `providers` without a
  `NEURAL_SWARMS_HOME` of your own: a team may be at work on it.
- A real run costs the owner tokens or credits. Two agents and a few turns are enough to see a change work.
- Keep changes to `swarm.py` small: it is where what is new in the original has to be merged.

## Team
`software-factory`, in `team/software-factory/`.

## Release
With the `d9r:release` skill, from `main`. The version number is in `pyproject.toml` and in `uv.lock`, under
`neural-swarms`: both get the new one. A release is a tag and a GitHub release in `jorgeper/neural-swarms`: push to
`origin` only, and give every `gh release` call `--repo jorgeper/neural-swarms`.

Nothing is published to PyPI, where the package `neural-swarms` is the original's. The workflows `publish.yml` and
`pages.yml` were removed here: when a merge from the original brings one back or stops at it, it stays removed.

## Install
The owner's only, and never while a team is at work anywhere on this machine: every project here uses the one engine.

- install what is on `main`: `d9r engine install`, with this repo's clone on `main` and up to date
- say what is installed now: `d9r engine`
- show what would change, and go back to what was installed before: it cannot do these. To go back, check out the
  earlier commit in the clone and install again.
