"""`runlab plan`, `runlab compare` and `runlab report`: the three calls that turn seeds into a
verdict, from the command line. Each prints RunLab's text, or with `--json` the whole reply.

    runlab plan new base --project P --metric acc --n-max 10 --hypothesis "new helps"
    runlab compare new base --project P --metric acc
    runlab report --project P

The exit code says whether the call worked, never which arm won: 0 done, 1 RunLab refused,
2 a value it cannot use. To fail a CI job on a verdict, use `runlab verdict`.
"""
from __future__ import annotations

import json
import sys
from typing import Any

NAMES = ("plan", "compare", "report")
_BETTER = ("auto", "higher", "lower")


def add_parser(sub: Any) -> None:
    pl = sub.add_parser("plan", help="pre-register a comparison before its seeds run",
                        description="Pre-register A against B on one metric: the hypothesis, the "
                        "most seeds per arm and how the test decides. An option left out takes "
                        "RunLab's default. Name the arms as --a A --b B or first: "
                        "%(prog)s A B ...")
    _arms(pl)
    pl.add_argument("--hypothesis", required=True, help="what you expect, in one sentence")
    pl.add_argument("--n-max", type=int, required=True, metavar="N",
                    help="the most seeds per arm")
    pl.add_argument("--n-min", type=int, metavar="N", help="the fewest seeds before a decision")
    _judged(pl)
    pl.add_argument("--stopping", choices=("msprt", "fixed"), help="msprt: may stop as soon as "
                    "the evidence decides; fixed: one test at --n-max")
    pl.add_argument("--scale", choices=("auto", "raw", "log", "logit", "rank"),
                    help="the scale the test works on (auto: log for time, cost and memory names)")
    pl.add_argument("--rope", type=float, metavar="D", help="the smallest difference that "
                    "matters, in the metric's units")
    pl.add_argument("--margin-pct", type=float, metavar="P", help="the same as a %% of the "
                    "baseline (give this or --rope)")
    pl.add_argument("--test", choices=("t", "auto", "calibrated"), help="t: the paired t-test; "
                    "calibrated: for skewed metrics; auto: calibrated when earlier pairs are "
                    "skewed")
    pl.add_argument("--history", metavar="A:B,C:D", help="the earlier pairs to learn the "
                    "metric's shape from (default: the project's own pairs)")
    pl.add_argument("--amend", metavar="REASON", help="replace an earlier plan, and say why")
    _common(pl)

    co = sub.add_parser("compare", help="did A beat B? the verdict over the seeds they share",
                        description="Test A against B on the seeds recorded so far and print the "
                        "verdict, with its interval and p-value. Name the arms as --a A --b B "
                        "or first: %(prog)s A B ...")
    _arms(co)
    _judged(co)
    co.add_argument("--margin", type=float, metavar="D", help="call A and B equivalent within "
                    "this difference, in the metric's units")
    co.add_argument("--margin-pct", type=float, metavar="P", help="the same as a %% of the "
                    "baseline")
    _common(co)

    re = sub.add_parser("report", help="which of a project's claims may be quoted",
                        description="Correct every comparison of the project for the number made "
                        "and list each claim as quotable, quotable with a caveat, or not.")
    re.add_argument("--project", help="the RunLab project (default: `runlab use`)")
    re.add_argument("--arm", default="", help="only comparisons of this arm")
    re.add_argument("--metric", default="", help="only this metric")
    re.add_argument("--q", type=float, default=0.05, help="the false discovery rate to hold "
                    "(default: 0.05)")
    _common(re)


def _arms(p: Any) -> None:
    p.add_argument("--project", help="the RunLab project (default: `runlab use`)")
    p.add_argument("--a", help="the arm with the change")
    p.add_argument("--b", help="the baseline arm")
    p.add_argument("--metric", required=True, help="the metric to judge on")


def _judged(p: Any) -> None:
    p.add_argument("--better", choices=_BETTER, help="which way is better (auto: from the "
                   "metric's name)")
    p.add_argument("--alpha", type=float, help="the false-positive rate to hold")


def _common(p: Any) -> None:
    p.add_argument("--json", action="store_true", help="print the whole reply as JSON")
    p.add_argument("--url", help="your RunLab URL (default: env RUNLAB_URL, else the one you "
                   "logged in to)")
    p.add_argument("--token", help="your API token (default: env RUNLAB_TOKEN, else the key "
                   "runlab login saved)")


def run(args: Any) -> int:
    from . import RunLab, RunLabError, _printable

    given = {k: v for k, v in vars(args).items()
             if k not in ("command", "prog", "json", "url", "token")}
    try:
        out: Any = getattr(RunLab(args.url, args.token), args.command)(**given)
    except RunLabError as exc:
        print(f"error: {_printable(exc)}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"error: {_printable(exc)}", file=sys.stderr)
        return 2
    print(json.dumps(out, sort_keys=True) if args.json else text(out))
    return 0


def text(out: Any) -> str:
    """The reply's text and, below it, any warning RunLab sent with it."""
    lines = [str(out.get("text") or out.get("verdict") or "")]
    lines += [f"warning: {w['message']}" for w in out.get("warnings") or [] if w.get("message")]
    return "\n".join(lines)
