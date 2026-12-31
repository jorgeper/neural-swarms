# Changelog

What changed in this version of neural-swarms, newest first.

## Unreleased

- An agent can run on GitHub Copilot (Windows): `command: [copilot, --acp]`, with a model and an effort, on the Copilot login you have. Its commands run in Copilot's own sandbox, locked; its tokens count towards its budget. `neural-swarm github login` gives such agents a GitHub login through a GitHub App of yours. See [docs/sandbox.md](docs/sandbox.md#github-copilot).
- A run says why it ended, also when its process was ended from outside: in its `harness.log`, in `watch` and `wait`, and on its page. Such a run no longer shows as running, and can be resumed.
- `neural-swarm up` follows the runs that are still going, and closes those that were cut off.
- `neural-swarm stop` no longer ends another program that has the process number of a run that is long over.
- A Codex agent can write its folders on native Windows. It could only read there.
