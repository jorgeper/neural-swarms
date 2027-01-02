"""The GitHub login for sandboxed agents, against a fake GitHub on this machine. Real only: Windows Credential
Manager (an entry of the test's own, removed after it) and the gh.exe that is built."""

import json
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from neural_swarms import copilot, github

pytestmark = [pytest.mark.skipif(sys.platform != "win32", reason="Windows only"),
              pytest.mark.xdist_group("credentials")]  # one at a time: Credential Manager is one for the whole machine


class Fake:
    """GitHub's device login: one yes, and a renewal that ends the pair before it."""

    def __init__(self):
        self.asked, self.pending, self.number, self.expires, self.says, self.down = [], 1, 0, 28800, None, False
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self, body, code=200):
                raw = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                form = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode()))
                fake.asked.append(form)
                if fake.down:
                    return self.answer({}, 503)
                if self.path == "/login/device/code":
                    return self.answer({"device_code": "dev", "user_code": "ABCD-1234", "verification_uri": "https://github.com/login/device",
                                        "interval": 0.01, "expires_in": 900})
                if fake.says:
                    return self.answer({"error": fake.says})
                if form["grant_type"] == "refresh_token":
                    if form["refresh_token"] != f"ghr_{fake.number}":
                        return self.answer({"error": "bad_refresh_token"})
                elif fake.pending:
                    fake.pending -= 1
                    return self.answer({"error": "authorization_pending"})
                fake.number += 1
                pair = {"access_token": f"ghu_{fake.number}", "refresh_token": f"ghr_{fake.number}",
                        "expires_in": fake.expires, "refresh_token_expires_in": 15897600}
                self.answer(pair if fake.expires else {"access_token": "ghu_forever"})

            def do_GET(self):
                if self.headers.get("Authorization") != f"Bearer ghu_{fake.number}":
                    return self.answer({"message": "Bad credentials"}, 401)
                if self.path == "/user":
                    return self.answer({"login": "ana"})
                if self.path.startswith("/user/installations?"):
                    return self.answer({"installations": [{"id": 7, "account": {"login": "acme"}, "repository_selection": "selected",
                                                           "permissions": {"contents": "write"}}]})
                self.answer({"total_count": 1, "repositories": [{"full_name": "acme/shop"}]})

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"


@pytest.fixture
def fake(tmp_path, monkeypatch):
    server = Fake()
    home = tmp_path / "engine"
    for name, value in (("HOME", home), ("RUNS", home / "runs"), ("FILE", home / "github.json"), ("SITE", server.url), ("API", server.url)):
        monkeypatch.setattr(github, name, value)
    monkeypatch.setattr(github.webbrowser, "open", lambda url: None)
    yield server
    server.server.shutdown()
    github.Vault().delete()


def agent(name="me", run="run-1"):
    return github.RUNS / run / "homes" / name


def about_to_end():
    github.keep({**github.kept(), "until": time.time() + 60})


def test_login_keeps_the_tokens_in_the_vault_only_and_never_prints_them(fake, capsys):
    assert github.main(["login", "--client-id", "Iv-test"]) is None
    said = capsys.readouterr().out
    assert "ABCD-1234" in said and "Logged in as ana" in said and "acme/shop" in said and "contents write" in said
    assert "ghu_" not in said and "ghr_" not in said
    assert json.loads(github.FILE.read_text()) == {"client_id": "Iv-test", "login": "ana", "pair": github.Vault().get()["pair"]}
    assert github.Vault().get()["access"] == "ghu_1"
    assert not [f for f in github.HOME.rglob("*") if f.is_file() and f.name != "github.lock" and "gh" "u_" in f.read_text()]
    fake.pending = 0
    github.main(["login"])  # the id is kept
    assert fake.asked[-1]["client_id"] == "Iv-test"


@pytest.mark.parametrize("says, words", [("access_denied", "you said no"), ("expired_token", "ran out")])
def test_a_login_that_is_refused_changes_nothing(fake, says, words):
    fake.says = says
    with pytest.raises(SystemExit, match=words):
        github.main(["login", "--client-id", "x"])
    assert github.Vault().get() is None and not github.FILE.exists()


def test_login_needs_a_client_id_and_tokens_that_expire(fake):
    with pytest.raises(SystemExit, match="--client-id"):
        github.main(["login"])
    fake.expires = 0
    with pytest.raises(SystemExit, match="Expire user authorization tokens"):
        github.main(["login", "--client-id", "x"])
    assert github.Vault().get() is None


def test_nobody_logged_in_gives_nothing(fake):
    assert github.give(agent()) is None and github.current() is None and not agent().exists()


def test_a_renewal_reaches_every_agent_that_has_the_login(fake):
    github.login("x")
    one, two = github.give(agent()), github.give(agent("you", "run-2"))
    assert "ghu_1" in (one / "hosts.yml").read_text()
    github.current()
    assert fake.number == 1  # hours left: not renewed
    about_to_end()
    github.current()
    assert fake.number == 2 and github.Vault().get()["refresh"] == "ghr_2"
    assert all("ghu_2" in (folder / "hosts.yml").read_text() for folder in (one, two))
    assert (one / "git.config").read_text() == (two / "git.config").read_text()


def test_two_that_renew_at_once_ask_github_once(fake):
    github.login("x")
    about_to_end()
    found = []
    threads = [threading.Thread(target=lambda: found.append(github.current()["access"])) for _ in range(6)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert found == ["ghu_2"] * 6 and fake.number == 2


def test_an_old_answer_of_the_vault_is_not_used(fake, monkeypatch):
    github.login("x")
    newest = github.kept()
    answers = iter([None, {**newest, "pair": "older", "refresh": "ghr_0"}, newest])
    monkeypatch.setattr(github.Vault, "get", lambda self: next(answers))
    assert github.kept() == newest


def test_a_renewal_that_did_not_reach_github_is_tried_again(fake):
    github.login("x")
    about_to_end()
    fake.down = True
    with pytest.raises(github.LoginError) as problem:
        github.current()
    assert not problem.value.over and github.Vault().get()["refresh"] == "ghr_1"
    fake.down = False
    assert github.current()["access"] == "ghu_2"


def test_a_refused_renewal_says_to_log_in_again(fake):
    github.login("x")
    about_to_end()
    fake.says = "bad_refresh_token"
    with pytest.raises(github.LoginError, match="github login") as problem:
        github.current()
    assert problem.value.over


def test_a_run_that_is_over_keeps_no_login_and_gets_no_new_one(fake):
    github.login("x")
    done, on = github.give(agent()), github.give(agent("you", "run-2"))
    github.take_from_run(github.RUNS / "run-1")
    about_to_end()
    github.current()
    assert not (done / "hosts.yml").exists() and not (done / "git.config").exists()
    assert "ghu_2" in (on / "hosts.yml").read_text()


def test_logout_ends_what_the_agents_have(fake):
    github.login("x")
    folder = github.give(agent())
    github.logout()
    assert fake.number == 2, fake.asked  # GitHub ended the pair the agent had
    assert github.Vault().get() is None and not (folder / "hosts.yml").exists() and github.give(agent()) is None
    assert json.loads(github.FILE.read_text()) == {"client_id": "x"}


def test_gh_exe_passes_everything_on(fake, monkeypatch, tmp_path):
    github.login("x")
    monkeypatch.setattr(github.shutil, "which", lambda name: sys.executable)  # stands in for the real gh
    folder = github.give(agent())
    code = ("import json,os,sys; print(json.dumps([sys.argv[1:], os.environ['GH_CONFIG_DIR'], "
            "os.environ.get('GH_TOKEN'), sys.stdin.read()])); sys.exit(3)")
    words = ["two\nlines", 'a "quote"', "100%", "", "back\\slash\\", "é"]
    ran = subprocess.run([folder / "bin" / "gh.exe", "-X", "utf8", "-c", code, *words], input="piped", capture_output=True,
                         text=True, encoding="utf-8", env={**github.os.environ, "GH_TOKEN": "other"})
    args, where, token, piped = json.loads(ran.stdout)
    assert args == words and piped == "piped" and token is None and ran.returncode == 3
    assert github.Path(where) == folder.resolve()


def test_a_copilot_agent_reads_its_login_and_cannot_change_it(fake):
    github.login("x")
    home = agent()
    copilot.write_settings(home, [github.RUNS / "run-1" / "agents" / "me"])
    for _ in range(2):  # again when it is resumed
        env = copilot.add_github(home, github.give, "the-path")
    saved = json.loads((home / ".copilot" / "settings.json").read_text(encoding="utf-8"))
    files = saved["sandbox"]["userPolicy"]["filesystem"]
    assert files["readonlyPaths"] == [str(home / "github")] and str(home) not in files["readwritePaths"]
    assert saved["env"]["PATH"] == str(home / "github" / "bin") + github.os.pathsep + "the-path" and "PATH" not in env
    assert env["GIT_CONFIG_VALUE_1"].endswith("/github/git.config")
    copilot.write_settings(home, [], network=False)
    assert copilot.add_github(home, github.give, "the-path") == {}
