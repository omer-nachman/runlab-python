"""`runlab open-work`: what you started and did not finish, each with its next step.

    runlab open-work --project P        # plans without a verdict, running studies, open requests
    runlab-client open-work --hook      # the same for a coding agent, as a session starts

`--hook` is a SessionStart hook for Claude Code and Codex (the plugin `runlab` installs it): it
tells a new session what is already under way, so that the agent goes on with a comparison instead
of planning it again. It is one read with this machine's sign-in and it stays out of the way: no
request when nobody is signed in, one try of a few seconds, and no output when nothing is open or
RunLab does not answer.
"""

from __future__ import annotations

import json
import sys
from typing import Any

HOOK_ITEMS = 5              # most rows a new session is told about
HOOK_DAYS = 30.0            # work idle for longer is left out of a new session
HOOK_TIMEOUT_S = 4.0
MAX_TEXT = 600              # longest row handed to the agent


def add_parser(sub: Any) -> None:
    p = sub.add_parser("open-work", help="what you started and did not finish, with the next step",
                       description="List your plans without a verdict, running studies and open "
                       "research requests, each with its next step. Those that need only a "
                       "verdict come first, then the latest active.")
    p.add_argument("--project", default="", help="only this project (default: all of yours)")
    p.add_argument("--limit", type=int, default=20, metavar="N", help="at most this many, 1-100 "
                   "(default: 20)")
    p.add_argument("--hook", action="store_true", help="answer as a Claude Code or Codex "
                   "SessionStart hook: silent when signed out, offline or nothing is open")
    p.add_argument("--json", action="store_true", help="print the whole reply as JSON")
    p.add_argument("--url", help="your RunLab URL (default: env RUNLAB_URL, else the one you "
                   "logged in to)")
    p.add_argument("--token", help="your API token (default: env RUNLAB_TOKEN, else the key "
                   "runlab login saved)")


def text(out: Any) -> str:
    """The rows, one per line, and how many more there are."""
    from . import _printable

    lines = [f"- {_printable(i['text'])}" for i in out["items"]]
    if more := out["total"] - len(lines):
        lines.append(f"{more} more: raise --limit, or name a --project")
    return "\n".join(lines) or "nothing is open"


def _line(s: str) -> str:
    """`s` on one line, printable and cut: the names in it are whatever somebody typed."""
    return " ".join("".join(c if c.isprintable() else " " for c in s).split())[:MAX_TEXT]


def context(out: Any) -> str:
    """What a new session is told about `out` (an `open_work` reply); "" for nothing recent."""
    rows = [i for i in out["items"] if i["idle_days"] <= HOOK_DAYS][:HOOK_ITEMS]
    if not rows:
        return ""
    lines = ["Unfinished RunLab comparisons of this user, for information. If the task is about "
             "one of them, go on with it instead of planning it again; otherwise ignore this."]
    lines += ["- " + _line(i["text"]) for i in rows]
    if more := out["total"] - len(rows):
        lines.append(f"{more} more: the tool open_work, or `runlab-client open-work`.")
    return "\n".join(lines)


def hook(url: str | None = None, token: str | None = None) -> int:
    """Print the SessionStart hook's answer, or nothing; always 0: a session must start."""
    from . import RunLab, _printable

    try:
        rl = RunLab(url, token, timeout=HOOK_TIMEOUT_S, retries=0)
        if not rl.token:
            return 0
        rl.agent = "session-start"
        said = context(rl.open_work())
    except Exception as exc:  # noqa: BLE001 - offline, an old key, no such reply yet: say nothing
        print(f"open-work: {type(exc).__name__}: {_printable(exc)}", file=sys.stderr)
        return 0
    if said:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                                 "additionalContext": said}}))
    return 0


def run(args: Any) -> int:
    from . import RunLab, RunLabError, _printable

    if args.hook:
        return hook(args.url, args.token)
    try:
        out = RunLab(args.url, args.token).open_work(args.project, args.limit)
    except RunLabError as exc:
        print(f"error: {_printable(exc)}", file=sys.stderr)
        return 1
    print(json.dumps(out, sort_keys=True) if args.json else text(out))
    return 0
