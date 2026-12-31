"""Your GitHub login for the agents that cannot use the one `gh` has: Copilot's, in their sandbox.

  neural-swarm github login --client-id <id>   log in with your GitHub App (its id is kept for the next time)
  neural-swarm github status                   who is logged in, until when, and which repos it reaches
  neural-swarm github logout                   end the login, and take it from every agent

The app is yours: made at github.com/settings/apps with "Enable Device Flow" and "Expire user
authorization tokens" on, and installed on the repos your swarms work in. What the app may do there is
the limit of what an agent can do: an agent can read the token it is given.

GitHub gives two tokens: one to work with, for some hours, and one to renew it. Both are kept in Windows
Credential Manager. An agent gets the first one only, as files in homes/<agent>/github/ in its run, which
`gh` and git read at every call: a renewal ends the token before it at once, so one in an environment
would go stale. Whoever renews writes the new token to every agent that has one, in all runs, under a lock.

Windows only.
"""

import argparse
import base64
import contextlib
import ctypes
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

from .home import HOME, RUNS

SITE, API = "https://github.com", "https://api.github.com"
FILE = HOME / "github.json"  # the app's client id, who is logged in, and which pair is the newest: no secret
RENEW_BEFORE = 60 * 60  # seconds a token must have left
MANAGE = "https://github.com/settings/apps/authorizations"


class LoginError(Exception):
    """In words for the person. `over`: it does not get better by trying again."""

    def __init__(self, message, over=False):
        super().__init__(message)
        self.over = over


# ---------------------------------------------------------------- where the tokens are

class Vault:
    """One entry of Windows Credential Manager. It takes 2560 bytes; two tokens are about 200."""

    def __init__(self):
        from ctypes import wintypes

        class Credential(ctypes.Structure):
            _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                        ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                        ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_char)),
                        ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                        ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]

        self.Credential, self.name = Credential, f"neural-swarms github {str(HOME.resolve()).lower()}"
        self.api = ctypes.WinDLL("advapi32", use_last_error=True)
        self.api.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(Credential))]
        self.api.CredWriteW.argtypes = [ctypes.POINTER(Credential), wintypes.DWORD]
        self.api.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        self.api.CredFree.argtypes = [ctypes.c_void_p]

    def _refused(self):
        return LoginError(f"Windows Credential Manager refused: {ctypes.FormatError(ctypes.get_last_error())}")

    def get(self):
        found = ctypes.POINTER(self.Credential)()
        if not self.api.CredReadW(self.name, 1, 0, ctypes.byref(found)):
            if ctypes.get_last_error() == 1168:  # not found
                return None
            raise self._refused()
        try:
            return json.loads(ctypes.string_at(found.contents.CredentialBlob, found.contents.CredentialBlobSize))
        finally:
            self.api.CredFree(found)

    def set(self, tokens):
        blob = json.dumps(tokens).encode()
        entry = self.Credential(Type=1, TargetName=self.name, CredentialBlobSize=len(blob), Persist=2, UserName="neural-swarms",
                                CredentialBlob=ctypes.cast(ctypes.create_string_buffer(blob, len(blob)), ctypes.POINTER(ctypes.c_char)))
        if not self.api.CredWriteW(ctypes.byref(entry), 0):
            raise self._refused()

    def delete(self):
        if not self.api.CredDeleteW(self.name, 1, 0) and ctypes.get_last_error() != 1168:
            raise self._refused()


def about():
    """{"client_id", "login", "pair"}: what is known without a secret."""
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def swap(path, text):
    """A reader sees the old file or the new one. Windows refuses the swap while one is reading: try again."""
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp.write_text(text, encoding="utf-8")
    for _ in range(100):
        try:
            return temp.replace(path)
        except PermissionError:
            time.sleep(0.02)
    temp.unlink(missing_ok=True)
    raise LoginError(f"could not write {path}")


def keep(tokens, **known):
    """Save a pair, and in FILE which one it is. Another program that writes to Credential Manager at the same
    moment can undo it, without an error: so it is looked at for a moment, and saved again when it is gone."""
    vault, pair = Vault(), secrets.token_hex(8)
    for _ in range(10):
        vault.set({**tokens, "pair": pair})
        looks = []
        for _ in range(6):
            time.sleep(0.04)
            looks.append((vault.get() or {}).get("pair") == pair)
        if all(looks[-3:]):
            break
    else:
        raise LoginError("Windows Credential Manager does not keep the GitHub login")
    swap(FILE, json.dumps({**about(), **known, "pair": pair}, indent=2))


def kept(wait=5):
    """The newest pair, or None. Just after a write, while other programs write there too, Credential Manager now
    and then answers with nothing or with the entry before (seen once in some 1,700 reads): a pair that is spent
    would lose the login. So it is read again until it is the one FILE names."""
    newest, until = about().get("pair"), time.monotonic() + wait
    while True:
        tokens = Vault().get()
        if not newest or (tokens and tokens.get("pair") == newest) or time.monotonic() > until:
            return tokens  # after the wait, what is there is what there is: FILE was not written, or the entry was removed
        time.sleep(0.02)


@contextlib.contextmanager
def lock(wait=60):
    """One process at a time reads, renews or hands out the login."""
    import msvcrt

    HOME.mkdir(parents=True, exist_ok=True)
    with open(HOME / "github.lock", "a") as file:
        until = time.monotonic() + wait
        while True:
            try:
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() > until:
                    raise LoginError("another process is busy with the GitHub login") from None
                time.sleep(0.1)
        try:
            yield
        finally:
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)


# ---------------------------------------------------------------- GitHub

def ask(url, form=None, token=None):
    """GitHub's answer as a dict. A refusal is an answer too, with `error` in it."""
    headers = {"Accept": "application/json", "User-Agent": "neural-swarms"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = urllib.parse.urlencode(form).encode() if form is not None else None
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data, headers), timeout=20) as answer:
            return json.load(answer)
    except urllib.error.HTTPError as refused:
        if refused.code >= 500 or refused.code == 429:
            raise LoginError(f"GitHub answered {refused.code}") from None
        try:
            said = json.load(refused)
        except ValueError:
            said = {}
        return {"error": said.get("error") or said.get("message") or f"HTTP {refused.code}"}
    except (OSError, ValueError) as broken:
        raise LoginError(f"GitHub could not be reached ({broken})") from None


def tokens_in(answer):
    if not answer.get("expires_in") or not answer.get("refresh_token"):
        raise LoginError('the app gives tokens that do not expire: switch on "Expire user authorization tokens" in it, '
                         f"and remove this login at {MANAGE}", over=True)
    now = time.time()
    return {"access": answer["access_token"], "until": now + int(answer["expires_in"]), "refresh": answer["refresh_token"],
            "renewable_until": now + int(answer.get("refresh_token_expires_in") or 0)}


def renew(tokens):
    """The next pair, kept before it is returned. Call it under the lock."""
    keep(tokens)  # refused now, nothing is lost; refused after GitHub answered, the login would be
    answer = ask(f"{SITE}/login/oauth/access_token", {
        "client_id": about().get("client_id", ""), "grant_type": "refresh_token", "refresh_token": tokens["refresh"]})
    if not answer.get("access_token"):
        raise LoginError(f"GitHub did not renew the login ({answer.get('error')}): run `neural-swarm github login`", over=True)
    fresh = tokens_in(answer)
    keep(fresh)
    return fresh


def current():
    """The tokens, renewed when they are about to end; every agent that had the old one has the new. None: not logged in."""
    if sys.platform != "win32" or not about().get("login"):
        return None
    with lock():
        return _current()


def _current():
    tokens = kept()
    if tokens and tokens["until"] - time.time() < RENEW_BEFORE:
        tokens = renew(tokens)
        for folder in holders():
            write(folder, tokens["access"])
    return tokens


# ---------------------------------------------------------------- an agent's copy

# gh.exe for an agent. Copilot points `gh` at an empty folder in its sandbox; this one points it back and starts
# the real one. A program, and not a script: a script loses text of several lines, and what starts `gh` itself
# (Python, git) does not find it.
SHIM = r"""
using System; using System.Diagnostics; using System.IO;
class Gh { static int Main() {
    string here = AppDomain.CurrentDomain.BaseDirectory, line = Environment.CommandLine;
    int end = line.StartsWith("\"") ? line.IndexOf('"', 1) + 1 : line.IndexOf(' ');
    var start = new ProcessStartInfo(File.ReadAllText(Path.Combine(here, "gh.path")), end < 1 ? "" : line.Substring(end).TrimStart());
    start.UseShellExecute = false;
    start.EnvironmentVariables["GH_CONFIG_DIR"] = Path.GetFullPath(Path.Combine(here, ".."));
    foreach (string name in new[] { "GH_TOKEN", "GITHUB_TOKEN" }) start.EnvironmentVariables.Remove(name);
    using (var gh = Process.Start(start)) { gh.WaitForExit(); return gh.ExitCode; }
} }
"""


def shim():
    """The built gh.exe, made once with the compiler that is part of Windows."""
    built = HOME / "gh-shim" / "gh.exe"
    source = built.with_suffix(".cs")
    if built.is_file() and source.is_file() and source.read_text(encoding="utf-8") == SHIM:
        return built
    built.parent.mkdir(parents=True, exist_ok=True)
    source.write_text(SHIM, encoding="utf-8", newline="")
    compiler = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    try:
        made = subprocess.run([compiler, "/nologo", f"/out:{built}", source], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as broken:
        raise LoginError(f"could not build gh.exe for the agents ({broken})") from None
    if made.returncode:
        raise LoginError(f"could not build gh.exe for the agents: {made.stdout.strip()}")
    return built


WITH_TOKEN = ("hosts.yml", "git.config", ".*.tmp")  # the last: a write that was cut off


def holders():
    """The folder of every agent that has the login now, in all runs."""
    return [hosts.parent for hosts in RUNS.glob("*/homes/*/github/hosts.yml")]


def write(folder, token):
    login = about()["login"]
    swap(folder / "hosts.yml", f"github.com:\n    git_protocol: https\n    users:\n        {login}:\n            oauth_token: {token}\n"
                               f"    user: {login}\n    oauth_token: {token}\n")
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()  # the only form git's address takes
    swap(folder / "git.config", f'[http "https://github.com/"]\n\textraheader = AUTHORIZATION: basic {basic}\n')


def give(home):
    """Give the agent with this home the login. Its folder, or None when nobody is logged in."""
    if sys.platform != "win32" or not about().get("login"):
        return None
    folder = Path(home) / "github"
    real = shutil.which("gh")
    with lock():
        tokens = _current()
        if not tokens:
            return None
        (folder / "bin").mkdir(parents=True, exist_ok=True)
        if real:
            shutil.copyfile(shim(), folder / "bin" / "gh.exe")
            (folder / "bin" / "gh.path").write_text(real, encoding="utf-8", newline="")
        swap(folder / "config.yml", 'version: "1"\ngit_protocol: https\n')  # without it gh tries to write one
        write(folder, tokens["access"])
    return folder


def git_environment(folder):
    """For git: no other login for GitHub, and the file with this one."""
    pairs = [("credential.https://github.com.helper", ""), ("include.path", (Path(folder) / "git.config").as_posix())]
    env = {"GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_COUNT": str(len(pairs))}
    for i, (key, value) in enumerate(pairs):
        env |= {f"GIT_CONFIG_KEY_{i}": key, f"GIT_CONFIG_VALUE_{i}": value}
    return env


def take(folders):
    """Take the login from these agents."""
    for folder in folders:
        for file in [f for pattern in WITH_TOKEN for f in folder.glob(pattern)]:
            file.unlink(missing_ok=True)


def take_from_run(run):
    """When a run is over, however it ended. The lock: a renewal must not write the files again."""
    def left():
        return {file.parent for pattern in WITH_TOKEN for file in Path(run).glob(f"homes/*/github/{pattern}")}

    if sys.platform == "win32" and left():
        with lock():
            take(left())


# ---------------------------------------------------------------- the commands

def login(client_id=None):
    client_id = client_id or about().get("client_id")
    if not client_id:
        raise LoginError("give the client id of your GitHub App: neural-swarm github login --client-id <id>")
    code = ask(f"{SITE}/login/device/code", {"client_id": client_id})
    if not code.get("device_code"):
        why = {"device_flow_disabled": '"Enable Device Flow" is off in the app', "Not Found": "GitHub knows no app with this client id"}
        raise LoginError(f"no login: {why.get(code.get('error'), code.get('error'))}")
    print(f"Type this code at {code['verification_uri']}\n\n    {code['user_code']}\n\nWaiting for your yes there...", flush=True)
    webbrowser.open(code["verification_uri"])
    every, until = int(code.get("interval") or 5), time.time() + int(code.get("expires_in") or 900)
    while True:
        if time.time() > until:
            raise LoginError("no login: the code ran out")
        time.sleep(every)
        try:
            answer = ask(f"{SITE}/login/oauth/access_token", {
                "client_id": client_id, "device_code": code["device_code"],
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code"})
        except LoginError:
            continue  # the network, for a moment: the code still holds
        if answer.get("access_token"):
            break
        if answer.get("error") == "slow_down":
            every = int(answer.get("interval") or every + 5)
        elif answer.get("error") != "authorization_pending":
            why = {"access_denied": "you said no at GitHub", "expired_token": "the code ran out"}
            raise LoginError(f"no login: {why.get(answer.get('error'), answer.get('error'))}")
    tokens = tokens_in(answer)
    who = ask(f"{API}/user", token=tokens["access"]).get("login")
    if not who:
        raise LoginError("GitHub refused the token it had just given")
    with lock():
        keep(tokens, client_id=client_id, login=who)
        for folder in holders():
            write(folder, tokens["access"])
    print(f"Logged in as {who}.")
    show_reach(tokens["access"])


def show_reach(token):
    """Where the app is installed. A login reaches nothing else, but for reading what is public."""
    found = ask(f"{API}/user/installations?per_page=100", token=token)
    if "error" in found:
        return print(f"Which repos it reaches could not be read ({found['error']}).")
    if not found.get("installations"):
        return print("It reaches no repo yet: install the app on the repos your swarms work in (its page at GitHub, Install App).")
    for place in found["installations"]:
        repos = ask(f"{API}/user/installations/{place['id']}/repositories?per_page=100", token=token)
        names = [r["full_name"] for r in repos.get("repositories", [])]
        more = repos.get("total_count", len(names)) - len(names)
        what = "all repos" if place.get("repository_selection") == "all" else ", ".join(names) + (f" and {more} more" if more > 0 else "")
        may = ", ".join(f"{k} {v}" for k, v in sorted((place.get("permissions") or {}).items()))
        print(f"Reaches {what or 'no repo'} of {place['account']['login']} ({may}).")


def status():
    known = about()
    tokens = current()
    if not tokens:
        print("Not logged in." + (" The app's client id is kept." if known.get("client_id") else ""))
        return 1
    day = time.strftime("%Y-%m-%d", time.localtime(tokens["renewable_until"]))
    print(f"Logged in as {known['login']}. The agents' token is renewed by itself; the login lasts until {day} if it is not used.")
    print(f"Agents that have it now: {len(holders())}.")
    show_reach(tokens["access"])
    return 0


def logout():
    with lock():
        tokens = kept()
        ended = tokens is None
        if tokens:
            with contextlib.suppress(LoginError):  # a renewal ends what the agents have; the new pair is thrown away
                answer = ask(f"{SITE}/login/oauth/access_token", {
                    "client_id": about().get("client_id", ""), "grant_type": "refresh_token", "refresh_token": tokens["refresh"]})
                ended = bool(answer.get("access_token"))
        Vault().delete()
        take(holders())
        if FILE.exists():
            swap(FILE, json.dumps({"client_id": about().get("client_id")}, indent=2))
    print("Logged out." if ended else "Logged out here, but GitHub did not end it: a token an agent has still works for some hours.")
    print(f"To take back the app's access altogether: {MANAGE}")


def main(argv):
    parser = argparse.ArgumentParser(prog="neural-swarm github", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("login").add_argument("--client-id", help="your GitHub App's client id; kept, so needed once")
    commands.add_parser("status")
    commands.add_parser("logout")
    args = parser.parse_args(argv)
    if sys.platform != "win32":
        sys.exit("neural-swarm github works on Windows only")
    try:
        return login(args.client_id) if args.command == "login" else status() if args.command == "status" else logout()
    except LoginError as problem:
        sys.exit(str(problem))
