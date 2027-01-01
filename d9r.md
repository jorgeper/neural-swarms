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

| Level | Command | It takes | Who runs it, and when |
|---|---|---|---|
| **Unit tests** | the full test, or the one test file you work on | seconds | the developer, all the time while building |
| **Smoke test**: does it still start | `uv run --frozen python tests/smoke.py` | 2 seconds | the developer, before asking for a review and after every fix |
| **Full test**: everything | `uv run --frozen --with pytest --with pytest-xdist pytest -q -n 4 @tests/fail-on-windows.txt` | 10 seconds | the tester, and the developer again right before the merge |

`tests/fail-on-windows.txt` names the 31 tests that are left out on Windows. They failed there before any change of ours:
25 every time, and six in `test_resume.py` and `test_steer.py` now and then. On a Mac or Linux leave the file out of the
command. Nothing is added to it to make a change pass. A change that makes one of them pass takes it out.

Every change brings its own unit tests, and a fix brings a test that fails without it. No test asks a model or needs a
login: an agent program is played by a fake one, as in `tests/fake_acp_agent.py`. Nobody weakens or removes a test to
make a change pass.

## Try a change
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
