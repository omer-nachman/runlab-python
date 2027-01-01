"""What `runlab import --dry-run` would send, for people: runs per arm, seeds, metrics, settings."""

from __future__ import annotations

import difflib
from collections.abc import Iterator
from typing import Any

from .openformat import MASK, _finite, _whole, arm_name, redact
from .trackers import HISTORY, RESERVED

SHOWN = 20                               # arms, or parameters, listed before "and N more"


def _runs(out: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    """The runs in the request bodies, and how many rows were a training history: such a file's
    rows of one arm and seed are one run, its last logged value of each metric by step."""
    rows = [(row, body["metrics"], body.get("source") == "csv")
            for body in out["batches"] for row in body["rows"]]
    runs: list[dict[str, Any]] = []
    history: dict[tuple[str, Any], dict[str, tuple[float, Any]]] = {}
    folded = 0
    for at, (row, metrics, csv) in enumerate(rows):
        arm, seed = str(row["experiment"]), _whole(row.get("seed"))
        values = {m: row[m] for m in metrics if m in row}
        step = next((k for k in row if csv and k.strip().lower() in HISTORY), None)
        if step is None:
            runs.append({"arm": arm, "seed": seed, "values": values})
            continue
        folded += 1
        last = history.setdefault((arm, seed), {})
        when = _finite(row[step])
        for metric, value in values.items():
            order = float(at) if when is None else when
            if metric not in last or order >= last[metric][0]:
                last[metric] = (order, value)
    runs += [{"arm": arm, "seed": seed, "values": {m: v for m, (_, v) in last.items()}}
             for (arm, seed), last in history.items()]
    return runs, folded


def _metrics(out: dict[str, Any]) -> list[str]:
    return list(dict.fromkeys(m for body in out["batches"] for m in body["metrics"]))


def _listed(names: list[str]) -> str:
    more = f" and {len(names) - SHOWN} more" if len(names) > SHOWN else ""
    return (", ".join(redact(n) for n in names[:SHOWN]) + more) or "none"


def comparable(out: dict[str, Any], a: str, b: str) -> list[dict[str, Any]]:
    """Per metric: whether the runs of a dry run are enough to compare arm `a` with `b`.
    RunLab compares seed by seed where the arms share two seeds or more, else arm by arm, which
    takes two runs of each."""
    runs, _ = _runs(out)
    have = list(dict.fromkeys(r["arm"] for r in runs))
    answers = []
    for metric in _metrics(out):
        held: list[list[dict[str, Any]]] = [
            [r for r in runs if arm_name(r["arm"]) == arm_name(name)
             and _finite(r["values"].get(metric)) is not None] for name in (a, b)]
        seeds = [{r["seed"] for r in arm if r["seed"] is not None} for arm in held]
        shared = len(seeds[0] & seeds[1])
        unknown = [name for name in dict.fromkeys((a, b))
                   if arm_name(name) not in map(arm_name, have)]
        answer = {"metric": metric, "a": a, "b": b, "runs": [len(arm) for arm in held],
                  "shared_seeds": shared, "paired": shared >= 2, "possible": True, "why": ""}
        if arm_name(a) == arm_name(b):
            answer.update(possible=False, paired=False, why="A and B are the same arm")
        elif unknown:
            near = difflib.get_close_matches(unknown[0], have, n=3)
            answer.update(possible=False, why=f"no arm {unknown[0]!r} in this import"
                          + (f"; closest: {', '.join(near)}" if near else
                             f" (arms: {_listed(have)})"))
        elif shared < 2 and min(answer["runs"]) < 2:
            few = [f"{name} has {n}" for name, n in zip((a, b), answer["runs"], strict=True)
                   if n < 2]
            answer.update(possible=False, why="each arm needs 2 runs with a value or more: "
                          + ", ".join(few))
        answers.append(answer)
    return answers


def _spread(runs: list[dict[str, Any]], metric: str) -> str:
    """`acc 0.851 (0.84 to 0.862)`: the mean and range of the values that are numbers."""
    given = [r["values"][metric] for r in runs if metric in r["values"]]
    values = [v for v in map(_finite, given) if v is not None]
    odd = f", {len(given) - len(values)} not a finite number" if len(values) < len(given) else ""
    if not values:
        return f"{metric} no value{odd}"
    mean = sum(v / len(values) for v in values)
    return f"{metric} {mean:.5g} ({min(values):.5g} to {max(values):.5g}){odd}"


def _facts(out: dict[str, Any]) -> Iterator[tuple[str, str]]:
    runs, folded = _runs(out)
    arms: dict[str, list[dict[str, Any]]] = {}
    for run in runs:
        arms.setdefault(run["arm"], []).append(run)
    yield "Runs", str(len(runs)) + (f" (the last logged values of {folded} training history rows)"
                                    if folded else "")
    column = out.get("arm_column")
    yield "Arms", str(len(arms)) + (f", named by the column {column!r}" if column else "")
    metrics = _metrics(out)
    for name, held in list(arms.items())[:SHOWN]:
        seeds = len({r["seed"] for r in held if r["seed"] is not None})
        told = "; ".join(_spread(held, m) for m in metrics)
        yield "", (f"{redact(name)}: {len(held)} run{'s' * (len(held) != 1)}, "
                   f"{seeds or 'no'} seed{'s' * (seeds != 1)}; {told}")
    if len(arms) > SHOWN:
        yield "", f"and {len(arms) - SHOWN} more arms"
    if len(arms) > 1:
        per_arm = [{r["seed"] for r in held if r["seed"] is not None} for held in arms.values()]
        yield "Shared seeds", f"{len(set.intersection(*per_arm))} (in every arm)"
    yield "Metrics", _listed(metrics)
    rows = [row for body in out["batches"] for row in body["rows"]]
    yield "Parameters", _listed(list(dict.fromkeys(
        k for row in rows for k in row if k not in metrics and k not in RESERVED)))
    masked = sum(MASK in str(value) for row in rows for value in row.values())
    if masked:
        yield "Masked", f"{masked} value{'s' * (masked != 1)} that looked like credentials"
    for arm, states in sorted(out["unfinished"].items()):
        yield "Not sent", f"{arm}: " + ", ".join(
            f"{n} {state}" for state, n in sorted(states.items())) \
            + " (--include-unfinished sends stopped runs)"
    for why, n in sorted(out["left_out"].items()):
        yield "Left out", f"{n} run{'s' * (n != 1)} with {why}"
    yield "Requests", str(len(out["batches"]))


def text(out: dict[str, Any], source: str, project: str,
         answers: list[dict[str, Any]] | None = None) -> str:
    """The preview: what the request bodies in `out` hold, then `comparable`'s answers."""
    lines = [f"Import preview: {redact(source)} -> project {project}"]
    lines += [f"  {label:<13} {fact}" for label, fact in _facts(out)]
    for x in answers or []:
        what = f"  {x['a']} vs {x['b']} on {x['metric']}: "
        if not x["possible"]:
            lines.append(what + f"not from this import alone: {x['why']}")
        elif x["paired"]:
            lines.append(what + f"possible, seed by seed over {x['shared_seeds']} shared seeds")
        else:
            lines.append(what + "possible, but not seed by seed: the arms share "
                         f"{x['shared_seeds']} seed{'s' * (x['shared_seeds'] != 1)}")
    lines.append("Nothing uploaded. Drop --dry-run to upload; add --json for the exact request "
                 "bodies.")
    return "\n".join(lines)
