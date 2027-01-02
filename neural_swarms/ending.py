"""How a run ended, also when it could not say so itself.

A run that finishes logs `run_done`. One whose process is ended from outside does not: `neural-swarm stop` on
Windows, taskkill, a crash. The supervisor sees the process go, and here says it in the run's place: a
`run_done` event with `outcome: "stopped"` or `"died"`, and always a line in the run's harness.log.

A supervisor that starts looks at every run that has a harness.pid: one that is still going it follows from
then on, as if it had started it; for one that is gone it says that.

A resume that was ended before it got going is closed in the same way (see cut_short), so that the run can be
resumed again.
"""

import json
import os
import signal
import sys
import time
from datetime import datetime

from .home import RUNS

WINDOWS = sys.platform == "win32"


class Harness:
    """The process in a run's harness.pid. poll() and wait() as subprocess.Popen has them, for one we did not start."""

    def __init__(self, pid, handle=None):
        self.pid, self.handle, self.code = pid, handle, None

    def poll(self):
        """None while it runs, then its exit code (-1 where that cannot be known: not on Windows)."""
        if self.code is not None:
            return self.code
        if WINDOWS:
            import _winapi
            if _winapi.WaitForSingleObject(self.handle, 0) == _winapi.WAIT_TIMEOUT:
                return None
            self.code = _winapi.GetExitCodeProcess(self.handle)
            self.close()  # the code is all that is still asked for
            return self.code
        try:
            os.kill(self.pid, 0)
        except OSError:
            self.code = -1
        return self.code

    def close(self):
        """Give the Windows handle back: a supervisor may be up for weeks."""
        handle, self.handle = self.handle, None
        if handle:
            import _winapi
            _winapi.CloseHandle(handle)

    def wait(self, timeout=10):
        until = time.monotonic() + timeout
        while self.poll() is None and time.monotonic() < until:
            time.sleep(0.05)
        return self.poll()


def find(run_id):
    """The run's harness while it is running, else None. A number in a harness.pid that was left behind may
    belong to another program by now: one that started after the file was written is not this run's."""
    file = RUNS / run_id / "harness.pid"
    try:
        pid, written = int(file.read_text()), file.stat().st_mtime
    except (OSError, ValueError):
        return None
    if not WINDOWS:
        harness = Harness(pid)
        return harness if harness.poll() is None else None
    import _winapi
    try:
        handle = _winapi.OpenProcess(0x101000, False, pid)  # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
    except OSError:
        return None
    harness = Harness(pid, handle)
    if harness.poll() is None and started(handle) <= written + 1:
        return harness
    harness.close()
    return None


def started(handle):
    """When a Windows process started, in seconds as time.time() counts."""
    import ctypes
    from ctypes import wintypes

    times = [wintypes.FILETIME() for _ in range(4)]
    if not ctypes.windll.kernel32.GetProcessTimes(wintypes.HANDLE(handle), *map(ctypes.byref, times)):
        return float("inf")
    return ((times[0].dwHighDateTime << 32) + times[0].dwLowDateTime) / 1e7 - 11644473600


def stop(run_id):
    """End a run's harness. False: it wasn't running. On Unix it ends itself and says so; on Windows the signal
    ends it at once, so a file says that it was `stop`."""
    harness = find(run_id)
    if not harness:
        return False
    if WINDOWS:
        (RUNS / run_id / ".stopping").touch()
    os.kill(harness.pid, signal.SIGTERM)
    return harness


def cut_short(run_id):
    """Is the run's .resuming left over from a resume whose process is gone? False: there is none, or it belongs to a
    resume that still waits for its start. That one has its request, or is newer than the last harness.pid."""
    from .swarm import REQUESTS

    run = RUNS / run_id
    try:
        asked = (run / ".resuming").stat().st_mtime
    except OSError:
        return False
    try:
        began = (run / "harness.pid").stat().st_mtime
    except OSError:
        began = None
    if (REQUESTS / f"{run_id}.json").exists() or (began is None and (REQUESTS / f"{run_id}.claimed").exists()):
        return False
    if began is not None and asked <= began:
        return True
    return time.time() - asked > 10  # resume() writes the request right after it: this one will not come


def record(run_id, code):
    """The run's process is gone: say how it ended, where the run did not. code: its exit code, or None."""
    from .swarm import log, open_db

    run = RUNS / run_id
    if not run.is_dir():
        return "its folder is gone"
    resume_died = cut_short(run_id)
    asked = run / ".stopping"
    shown = "exit code unknown" if code in (None, -1) else f"exit code {code}" + (f" = {code:#x}" if code > 255 else "")
    db = open_db(run_id)
    try:
        last = db.execute("select type, data from events where type in ('run_start', 'run_resumed', 'run_done') "
                          "order by id desc limit 1").fetchone()
        if last and last[0] == "run_done" and not resume_died:
            why = f"it ended by itself: {json.loads(last[1]).get('outcome')} ({shown})"
        elif asked.exists():
            why = f"{'its resume' if resume_died else 'it'} was stopped with `neural-swarm stop` ({shown})"
            log(db, None, "run_done", stopped=True, outcome="stopped", why=why, exit_code=code)
        else:
            why = f"its process was ended from outside, or crashed{', while it was resuming' if resume_died else ''} ({shown})"
            log(db, None, "run_done", stopped=False, outcome="died", why=why, exit_code=code)
    finally:
        db.close()
    with open(run / "harness.log", "a", encoding="utf-8") as out:
        out.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} the run is over: {why}\n")
    asked.unlink(missing_ok=True)
    if resume_died:
        (run / ".resuming").replace(run / ".resuming.closed")  # kept: should its request still come, it counts
    (run / "harness.pid").unlink(missing_ok=True)
    return why


def at_start():
    """For a supervisor that starts: {run id: harness} of the runs that go on. The end of the others is recorded."""
    going = {}
    for run_id in sorted({file.parent.name for name in ("harness.pid", ".resuming") for file in RUNS.glob(f"*/{name}")}):
        harness = find(run_id)
        if harness:
            going[run_id] = harness
        elif (RUNS / run_id / "harness.pid").exists() or cut_short(run_id):
            record(run_id, None)
    return going


def left_behind(going):
    """The runs, besides those in `going`, whose .resuming was left behind: whoever asked for the resume was gone before
    the request was written. A supervisor looks again and again: at its start the .resuming may be too new to tell."""
    for run_id in sorted(file.parent.name for file in RUNS.glob("*/.resuming")):
        if run_id in going or not cut_short(run_id):
            continue
        harness = find(run_id)
        if harness:
            harness.close()
        else:
            yield run_id
