# Changelog

What changed in this version of neural-swarms, newest first.

## Unreleased

- The installed `neural-swarm` runs the installed code in all its processes, whatever folder you call it from. Called in a clone of this repo, it started the supervisor and the runs with the code of the clone. `uv run neural-swarm` in a clone still runs the clone's code.
- An agent reads what came in during its turn in the order in which it came, also when you sent it a message with `neural-swarm send`. Notices, such as "ended its turn without replying", moved ahead of older messages then.
- `neural-swarm send --wait` and `resume --wait` no longer give the text of an interrupted turn as the reply. They wait for the answer in a later turn, until the time of `--timeout` is over, and end with exit code 1 when none can come any more.

## 0.3.0 - 2027-01-01

- A message you send with `neural-swarm send` reaches a GitHub Copilot agent while it works, as it does a Claude Code agent. Until now it waited for the end of the turn. A Copilot that can't do this, or whose turn is just over, reads it in its next turn.
- A resume that was cut off before it could be handed to the supervisor is closed ten seconds later by the supervisor that is running. The run showed as resuming, and could not be resumed again, until the supervisor was restarted.
- An agent that sends a message to a teammate without budget is told at once that the teammate cannot be woken. It was told that the message starts it.
- On Windows the page of a run shows the files its agents wrote, and counts them, and the feed shows arrows and dots where it showed garbled characters.
- The output tokens of a Claude agent are counted in full, those of its subagents too, while it works and after a resume. Almost none of them were: a run showed a few dozen where there were thousands.
- The list of runs no longer fails while a new run is starting: that run shows as waiting, and the others are listed as always.

## 0.2.0 - 2026-12-31

- An agent can run on GitHub Copilot (Windows): `command: [copilot, --acp]`, with a model and an effort, on the Copilot login you have. Its commands run in Copilot's own sandbox, locked; its tokens count towards its budget. `neural-swarm github login` gives such agents a GitHub login through a GitHub App of yours. See [docs/sandbox.md](docs/sandbox.md#github-copilot).
- `NEURAL_SWARMS_SANDBOX=off` at launch also switches off the sandbox of GitHub Copilot agents, which makes their commands faster. Without it their sandbox stays on. What you lose is in [docs/sandbox.md](docs/sandbox.md#without-the-sandbox).
- A run says why it ended, also when its process was ended from outside: in its `harness.log`, in `watch` and `wait`, and on its page. Such a run no longer shows as running, and can be resumed.
- `neural-swarm up` follows the runs that are still going, and closes those that were cut off.
- After a run was cut off in the middle of a turn, `resume` goes on from the tokens it had used by then. They no longer drop out of the count, and an agent or a swarm that was out of budget stays so until you give `--add-budget`.
- A run whose resume was cut off while it started no longer shows as resuming for ever: it says how it ended, and can be resumed again. While a run goes on after a resume, `show` and `wait` no longer give the reason why it ended before.
- The overview of a run says which agents have no sandbox, and the log no longer says that the OS sandbox limits a command where there is none.
- `neural-swarm stop` no longer ends another program that has the process number of a run that is long over.
- A Codex agent can write its folders on native Windows. It could only read there.
- The tokens of a Codex agent are counted once. Every turn added the whole session again, so the agent was stopped as out of budget long before it was. A run from before this counts right from its next turn, when you resume it.
