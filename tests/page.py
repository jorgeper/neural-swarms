"""Opens the engine's web page in a browser, clicks through it, and saves pictures.

  uv run --frozen --isolated --group page python tests/page.py <address>                    the list of runs, then the first run in it
  uv run --frozen --isolated --group page python tests/page.py <address> --run <id>         that run
  uv run --frozen --isolated --group page python tests/page.py <address> <step> <step> ...  and then these steps, in the open run

Steps, each with what it takes:
  click <what>          press <key>          see <what>: wait until it shows
  fill <what> <text>    picture <name>       go <#/path>: another view of the page

<what> is a Playwright selector: "text=critic", "#feed-link", ".rail-item >> nth=1". The first that matches is taken.
For example:  click "#rail-agents >> text=critic" see "text=I have read it" picture critic

It fails, and says why, when the page does not load, shows no runs, a step cannot be done, or the browser's console
has an error. It needs Chrome or Edge on the machine, or a browser from `playwright install chromium`.
Use it on a test copy (trial.py), not on the engine you work with: a click is a real click.
"""

import argparse
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote

from playwright.sync_api import Error, Page, sync_playwright

STEPS = {"click": 1, "press": 1, "see": 1, "fill": 2, "picture": 1, "go": 1}
WAIT = 10_000  # milliseconds, for anything that should show up
PICTURE = 30_000  # a busy machine can be slow at it
SETTLE = 700  # what follows a click gets this long to be drawn, or to fail


class Failed(Exception):
    pass


class Driver:
    def __init__(self, page: Page, address, folder):
        self.page, self.address, self.folder, self.errors = page, address.split("#")[0].rstrip("/"), folder, []
        page.set_default_timeout(WAIT)
        page.on("pageerror", lambda error: self.errors.append(str(error)))
        page.on("console", self.heard)

    def heard(self, message):
        where = message.location.get("url") or ""
        # Not the page's faults: the fonts come from the internet, and the browser asks for an icon by itself.
        not_ours = not where.startswith(self.address + "/") or where == self.address + "/favicon.ico"
        if message.type == "error" and not (message.text.startswith("Failed to load resource") and not_ours):
            self.errors.append(f"{message.text} ({where})")

    def check(self, doing):
        self.page.wait_for_timeout(SETTLE)
        if self.errors:
            raise Failed(f"{doing}: the browser's console has an error:\n  " + "\n  ".join(dict.fromkeys(self.errors)))

    def open_list(self):
        try:
            answer = self.page.goto(self.address + "/", wait_until="domcontentloaded")
        except Error as problem:
            raise Failed(f"the page does not load: {problem.message.splitlines()[0]}")
        if not answer.ok:
            raise Failed(f"the page does not load: {self.address} answers {answer.status}")
        try:
            self.page.locator("#run-list > *").first.wait_for()
        except Error:
            self.check("the list of runs")
            raise Failed(f"{self.address} shows no list of runs: is it the engine's page?")
        self.check("the list of runs")
        if not self.page.locator(".run-card").count():
            raise Failed("the page shows no runs")

    def open_run(self, run=None):
        card = self.page.locator(f'.run-card[href="#/run/{quote(run, safe="")}"]' if run else ".run-card").first
        if not card.count():
            raise Failed(f"the list has no run {run}, only: {', '.join(self.page.locator('.run-card .id').all_inner_texts())}")
        card.click()
        try:
            self.page.locator("#rail-agents .rail-item").first.wait_for()
            self.page.locator("#stage > *").first.wait_for()
        except Error:
            self.check("the run")
            raise Failed("the run does not open: it shows no agents")
        self.check("the run")

    def step(self, name, *given):
        try:
            if name == "picture":
                self.picture(*given)
            elif name == "press":
                self.page.keyboard.press(*given)
            elif name == "go":
                self.page.goto(f"{self.address}/{given[0]}")
            elif name == "see":
                self.page.locator(given[0]).first.wait_for()
            else:
                getattr(self.page.locator(given[0]).first, name)(*given[1:])
        except Error as problem:
            self.check(" ".join((name, *given)))
            raise Failed(f"{' '.join((name, *given))}: {problem.message.splitlines()[0]}")
        self.check(" ".join((name, *given)))

    def picture(self, name):
        path = self.folder / f"{name}.png"
        try:
            self.page.screenshot(path=path, timeout=PICTURE)
        except Error as problem:
            raise Failed(f"no picture {name}: {problem.message.splitlines()[0]}")
        print(f"picture: {path}", flush=True)


def browser(playwright):
    for channel in ("chrome", "msedge", None):  # None: Playwright's own
        try:
            return playwright.chromium.launch(channel=channel)
        except Error as problem:
            last = problem
    raise Failed("no browser: install Chrome or Edge, or run `uv run --frozen --isolated --group page playwright install chromium`\n"
                 f"  {last.message.splitlines()[0]}")


def in_steps(words):
    steps, words = [], list(words)
    while words:
        name = words.pop(0)
        if name not in STEPS or len(words) < STEPS[name]:
            raise Failed(f"{name}: " + (f"takes {STEPS[name]} more" if name in STEPS else f"no such step, only {', '.join(STEPS)}"))
        steps.append((name, *(words.pop(0) for _ in range(STEPS[name]))))
    return steps


def drive(address, words=(), run=None, folder=None):
    steps = in_steps(words)
    folder = Path(folder or tempfile.mkdtemp(prefix="neural-swarms-pictures-")).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        with browser(playwright) as opened:
            driver = Driver(opened.new_page(viewport={"width": 1400, "height": 900}), address, folder)
            try:
                driver.open_list()
                driver.picture("list")
                driver.open_run(run)
                driver.picture("run")
                driver.check("the picture run")
                for step in steps:
                    driver.step(*step)
            except Failed as why:
                try:
                    driver.picture("failed")
                except Failed as also:  # must not hide why it failed
                    raise Failed(f"{why}\n{also}")
                raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("address", help="as trial.py up prints it")
    parser.add_argument("steps", nargs="*", help="see above")
    parser.add_argument("--run", help="the run to open, when it is not the first in the list")
    parser.add_argument("--to", help="the folder for the pictures; a new temporary one when left out")
    args = parser.parse_intermixed_args()  # options may stand before the steps
    try:
        drive(args.address, args.steps, args.run, args.to)
    except Failed as why:
        sys.exit(f"FAILED: {why}")
    print("PASSED: no error in the browser's console")
