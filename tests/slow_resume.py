"""A resume whose client is slow, or dies, before its request is written. To try on a test copy (see trial.py).

  python tests/slow_resume.py <seconds> <run> <agent> <text> [--wait ...]    holds that long after .resuming is written
  python tests/slow_resume.py die <run> <agent> <text>                       dies right after .resuming is written

After the first word it takes what `neural-swarm resume` takes. NEURAL_SWARMS_HOME must name the copy's home. It never
starts a supervisor: the copy has one, and one of its own would take the default port.
"""

import os
import sys
import time
from pathlib import Path

if len(sys.argv) < 3 or sys.argv[1] in ("-h", "--help"):
    sys.exit(__doc__)
if not (Path(os.environ.get("NEURAL_SWARMS_HOME") or "nowhere") / "test-copy.json").is_file():
    sys.exit("refused: NEURAL_SWARMS_HOME does not name a test copy made by trial.py")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from neural_swarms import swarm  # noqa: E402 - only once the home is known to be a copy's

how, write, held = sys.argv[1], swarm.drop_operator, []


def hold(*args, **more):
    if how == "die":
        os._exit(9)
    if not held:
        held.append(True)
        time.sleep(float(how))
    return write(*args, **more)


swarm.drop_operator, swarm.ensure_supervisor = hold, lambda *_, **__: None
sys.argv = ["neural-swarm", "resume", *sys.argv[2:]]
swarm.main()
