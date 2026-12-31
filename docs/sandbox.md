# Sandboxes

neural-swarms runs Claude Code and Codex agents inside an OS sandbox, so they can only write the folders their policies allow (plus their own home or login folder). neural-code agents bring their own sandbox and don't need anything from this page. GitHub Copilot agents bring their own too, also on Windows: see [GitHub Copilot](#github-copilot). What comes first here is about Claude Code and Codex.

| OS | sandbox | what to install |
|---|---|---|
| macOS | `sandbox-exec` | nothing: it's built in |
| Linux | bubblewrap (`bwrap`) | the `bubblewrap` package, see below |
| Windows (WSL2) | bubblewrap | WSL2 is Linux: install it as on Linux |
| Windows (native) | none | there is no sandbox for Claude Code and Codex on native Windows; use WSL2 if you want one. Copilot agents have theirs |

Without a sandbox Claude Code and Codex agents still run, and `validate`, `launch` and the supervisor print a note starting with `no OS sandbox`. Then only the harness's permission check limits what Claude Code agents write, and Codex's own sandbox limits Codex agents. A shell command could still get past them.

## Check

```bash
bwrap --ro-bind / / --dev-bind /dev /dev --ro-bind /proc /proc --die-with-parent true && echo works
```

This is the same check the harness runs. If it prints `works`, Claude Code and Codex agents are sandboxed. `neural-swarm validate` prints no `no OS sandbox` note then.

## Install on Linux

With root or sudo:

```bash
sudo apt install bubblewrap      # Debian, Ubuntu
sudo dnf install bubblewrap      # Fedora, RHEL
sudo pacman -S bubblewrap        # Arch
apk add bubblewrap               # Alpine
```

### In a Docker image

Add it in the Dockerfile, so every container you start from the image has it:

```dockerfile
RUN apt-get update && apt-get install -y --no-install-recommends bubblewrap && rm -rf /var/lib/apt/lists/*
```

Then run the harness as a **non-root user** (`USER` in the Dockerfile). Under Docker's default settings bubblewrap works for a normal user but not for root. As root the check above fails, and agents run without a sandbox.

### Without root (Debian, Ubuntu)

When you can't use sudo, for example an agent running as a normal user in a container, download the package and unpack only the `bwrap` program:

```bash
A="-o Dir::State::Lists=/tmp/apt/lists -o Dir::Cache=/tmp/apt/cache -o Debug::NoLocking=1 -o APT::Sandbox::User=$(id -un)"
mkdir -p /tmp/apt/lists/partial /tmp/apt/cache/archives/partial && cd /tmp
apt-get $A update && apt-get $A download bubblewrap
dpkg -x bubblewrap_*.deb /tmp/bw && mkdir -p ~/.local/bin && cp /tmp/bw/usr/bin/bwrap ~/.local/bin/
```

`~/.local/bin` must be on your `PATH`. Then run the check above.

In a container, `~/.local/bin` is usually lost when the container is recreated. Either copy `bwrap` to a folder on a mounted volume that is on `PATH`, or run these commands again whenever the check fails. The Dockerfile line above is the durable fix.

## Choosing what happens without one

`NEURAL_SWARMS_SANDBOX`, in the environment where the harness runs:

| value | |
|---|---|
| `auto` (default) | use the OS sandbox if there is one; otherwise run the agents without one, with a note |
| `required` | refuse Claude Code and Codex agents when there is no sandbox: `validate` and `launch` fail and say what's missing |
| `off` | never sandbox them, nor GitHub Copilot agents. `0`, `false`, `no` and `none` mean the same |

`off` is the only value that changes Copilot agents: see [Without the sandbox](#without-the-sandbox).

**It holds for the whole run.** What counts is the value at launch:

- A Copilot agent keeps it at a resume, and so does one that is created later.
- A Claude Code or Codex agent of the swarm file is started in the same way for the whole run, also at a resume: inside the OS sandbox, or without one.
- A Claude Code or Codex agent that is created later, from a template, is the exception. For it the value counts that the harness has at that moment. The harness has the environment of its supervisor, which may have been started before your launch, in another terminal. From then on that agent keeps what it got, also at a resume.

So to be sure of `off` or `required` for agents created later, set it before the supervisor starts: `neural-swarm down`, set it, `neural-swarm up`.

The overview on the run's page says which agents have no sandbox.

Set `required` on a machine where things should never run unsandboxed. A missing `bwrap` then stops the launch instead of running the swarm without a sandbox.

## GitHub Copilot

A Copilot agent (`command: [copilot, --acp]`) is kept in by Copilot's own sandbox, also on native Windows. The harness switches it on for every such agent and locks it, unless you [switch it off](#without-the-sandbox). This is tried on Windows only. Nothing has to be installed, but Windows must be up to date.

**What it may do.** The harness writes the agent's `settings.json` from its policies, in `homes/<agent>/.copilot/` in the run:

- A shell command can write the folders of the agent's policies: its own folder in the run, the shared folders it was given, and with `write: [project]` your project. It can also write a temp folder of its own, and the shared caches of build tools (Cargo, Gradle, pnpm and the like), so that builds work.
- It can't read the rest of `~/.neural-swarms`, and in a private swarm not the folders of the other agents either.
- Copilot's file tools don't run in the sandbox. They ask the harness first, which lets them write only in the same folders.
- With `network: false` its commands reach no address on the internet.
- In a private swarm its commands reach no server on this computer either, as the page of the harness is one and shows the files of every agent. Other Copilot agents can use a local server.
- The project can't be a folder that holds `~/.neural-swarms`: the agent could then write its own sandbox's settings. `launch` refuses it.
- In a git repo, `.git/config` and `.git/hooks` stay read-only. Committing works, and so does pushing a branch by its name. Adding a remote and changing git's settings don't.

**It can't ask its way out.** By default Copilot may ask to run one command again outside the sandbox. That is off (`allowBypass: false`), and the agent can't write the settings that say so.

**What runs outside it.** The tools of the swarm (`send_message` and those of an environment), because they write in the run. And Copilot itself, which has to reach its model.

**When the sandbox can't run,** the agent's commands fail; none of them runs without it. An agent whose settings are missing or changed is not started. You are told:

- `validate` and `launch` print a note when this Windows doesn't have what Copilot's sandbox needs. Install the newest Windows update.
- When Windows has it but the sandbox doesn't start a command, `watch`, the run's page and its log say `its sandbox did not run a command`, with Copilot's reason.

**What it costs.** A command takes about 2.5 seconds longer than outside the sandbox. Starting the sandbox is a small part of that. About 2 seconds go by after the command has ended, while Copilot collects what the sandbox refused. Only a few of these collections can run at the same time on one computer, so commands wait for each other when several Copilot agents work at once: with six of them a command took up to 11 seconds. Copilot CLI 1.0.129 has no setting to switch this off. Fewer Copilot agents at the same time is what helps. Or run them without the sandbox:

### Without the sandbox

`NEURAL_SWARMS_SANDBOX=off` where you launch the swarm starts its Copilot agents without their sandbox. A small command then takes 0.3 to 0.5 seconds instead of 2.5 or more.

```powershell
$env:NEURAL_SWARMS_SANDBOX = "off"
neural-swarm launch swarm.yaml
Remove-Item Env:NEURAL_SWARMS_SANDBOX   # the next launch has the sandbox again
```

The run keeps what you chose at its launch, also for agents created later and when you resume it. Nothing in the swarm file or in an agent's own settings can switch the sandbox off. `validate`, `launch`, `resume`, `watch` and the run's page say `no sandbox for GitHub Copilot agents`.

A Copilot agent is then held back as a Claude Code agent is on native Windows. It still asks before each command and each change of a file, and the harness answers from its policies:

- Its file tools can still change files only in the folders of its policies.
- A shell command is not limited to those folders. It can read and change whatever you can: other agents' files, `~/.neural-swarms` and its settings there too.
- With `network: false` a command that looks like network use is refused by its text. Another one can still get through. At a refusal Copilot ends its turn.
- In a private swarm a command can read the other agents' files and the harness's page.
- `gh` and `git` find your own login when the harness has none for the agent (`neural-swarm github login`). When it has one, they use that, but yours is within a command's reach in Credential Manager.

So use it only for agents and projects that you would also give to Claude Code without a sandbox.
