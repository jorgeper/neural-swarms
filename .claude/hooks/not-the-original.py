"""Before a shell command of Claude's runs: refuse one that writes to the project this repo came from.

This repo is jorgeper/neural-swarms. avbiswas/neural-swarms is another person's: it is read, never written to.
Exit code 2 refuses the command, and what is printed is told to Claude.
"""

import json
import re
import sys

ORIGINAL = r"avbiswas/neural-swarms\b"
AIMED = re.compile(rf"(?:(?:-R|--repo)[ =]*|GH_REPO['\"]?\s*=\s*|repos/|github\.com[/:])['\"]?(?:https://github\.com/)?{ORIGINAL}"
                   rf"|-R\s*['\"]?https://github\.com/{ORIGINAL}", re.I)
WRITES = re.compile(
    r"\bgh\s+(?:issue|pr|release|label|discussion)\s+(?!list\b|view\b|status\b|diff\b|checks\b|checkout\b|download\b)[a-z]"
    r"|\bgh\s+repo\s+(?:set-default|fork|sync|edit)\b"
    r"|\bgh\s+api\b.*(?:\s-[fF]\b|--(?:raw-)?field\b|--input\b|(?:-X|--method)[ =]*['\"]?(?!GET\b)[A-Z])"
    r"|\bgit\b[^|;&]*\s(?:push|set-url)\b"
    r"|\b(?:curl|Invoke-RestMethod|Invoke-WebRequest|irm|iwr)\b.*(?:\s-d\b|--data|--json\b|(?:-X|--request|-Method)[ =]*['\"]?(?!GET\b)[A-Z])",
    re.I | re.S)
PUSH_UPSTREAM = re.compile(r"\bgit\b[^|;&]*\spush\b[^|;&]*\supstream\b", re.I)


def refused(command):
    return bool(PUSH_UPSTREAM.search(command) or (AIMED.search(command) and WRITES.search(command)))


if __name__ == "__main__":
    sys.stdin.reconfigure(encoding="utf-8")
    if refused(str((json.load(sys.stdin).get("tool_input") or {}).get("command") or "")):
        print("Refused: this writes to avbiswas/neural-swarms, which is another person's project. Everything of ours goes to "
              "jorgeper/neural-swarms (--repo jorgeper/neural-swarms). If you only quote the address in a text, put the text "
              "in a file and pass it with --body-file.", file=sys.stderr)
        sys.exit(2)
