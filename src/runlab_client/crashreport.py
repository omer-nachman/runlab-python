"""Crash reports from the `runlab` command: off unless you set RUNLAB_CRASH_REPORTS=1.

A report is the dict `describe` returns, sent as JSON to the RunLab URL your commands use:
which command failed, the class of the error, the places in runlab-client it passed through
(`module:function:line`), and the runlab-client, Python and OS versions. The error's message, your
code, paths, arguments, data and key are never in it: anything that is neither Python's nor this
package's reads `other` or `(outside)`. The command prints where the report went.
"""

from __future__ import annotations

import itertools
import json
import os
import platform
import sys
import traceback
import urllib.request

SWITCH = "RUNLAB_CRASH_REPORTS"
CONTENTS = ("the error's type, line numbers in runlab-client, the command's name and versions; "
            "no message, code, path, argument or data")


def _ours(module: str) -> bool:
    return module.partition(".")[0] == "runlab_client"


def describe(exc: BaseException, command: str) -> dict[str, object]:
    """Everything a report holds."""
    from . import __version__

    places = [f"{module}:{frame.f_code.co_name}:{line}" if _ours(module) else "(outside)"
              for frame, line in traceback.walk_tb(exc.__traceback__)
              for module in [str(frame.f_globals.get("__name__"))]]
    cls = type(exc)
    label = cls.__qualname__ if cls.__module__ == "builtins" else f"{cls.__module__}.{cls.__name__}"
    public = _ours(cls.__module__) or cls.__module__.partition(".")[0] in sys.stdlib_module_names
    return {
        "surface": "client",
        "command": command,
        "error": label if public else "other",
        "frames": [place for place, _ in itertools.groupby(reversed(places))][:12],
        "version": __version__,
        "python": ".".join(platform.python_version_tuple()[:2]),
        "os": {"Linux": "linux", "Darwin": "macos", "Windows": "windows"}.get(
            platform.system(), "other"),
    }


def offer(exc: Exception, command: str, url: str | None = None) -> None:
    """Send `exc` when the switch is on, else say on a terminal that there is one. Prints one line
    to stderr and never raises, so the error itself is still what you see."""
    if os.environ.get(SWITCH, "").strip().lower() not in {"1", "true", "yes", "on"}:
        if sys.stderr.isatty():
            print(f"runlab: this looks like a bug. Set {SWITCH}=1 to send a crash report next "
                  f"time ({CONTENTS}).", file=sys.stderr)
        return
    from . import DEFAULT_URL, _checked, saved_login

    try:
        base = _checked(url or os.environ.get("RUNLAB_URL") or saved_login()[0] or DEFAULT_URL)
        body = json.dumps(describe(exc, command)).encode()
        post = urllib.request.Request(f"{base}/crash", data=body, method="POST", headers={
            "Content-Type": "application/json", "User-Agent": "runlab-crash-report"})
        with urllib.request.urlopen(post, timeout=3):
            outcome = f"sent to {base} ({CONTENTS})"
    except Exception as failed:  # noqa: BLE001 - see the docstring
        outcome = f"not sent ({type(failed).__name__})"
    print(f"runlab: crash report {outcome}.", file=sys.stderr)
