"""`runlab import`: runs you already logged in Weights & Biases, MLflow or a CSV file, read on
this machine and sent to a RunLab project as one table (`RunLab.import_runs`).

Your tracker's key stays on this machine: the tracker's own Python client (the `wandb` or
`mlflow` extra) reads the runs here, with the sign-in you already use, and only the rows go to
RunLab: one per run, with its arm, its seed, the metrics you name and its scalar config as
params.

    pip install -U 'runlab-client[wandb]'        # or [mlflow]; a CSV file needs neither
    runlab import wandb://my-team/resnet --project resnet-aug --metric acc
    runlab import mlflow://resnet --project resnet-aug --metric acc --tracking-uri URI
    runlab import runs.csv --project resnet-aug --metric acc

Arms: a W&B run's group (else its sweep, else its name), an MLflow run's `runlab.experiment`
tag (else its run name), a CSV file's `experiment` column; `--arm KEY` names a config key (or
column) instead. Seeds: `seed`, `seed_everything` or `random_seed` in the config.

Unfinished runs (crashed, killed, failed) are skipped and counted per arm: their last value is
not a finished seed, and comparing the survivors alone flatters the arm that crashed more.
`--include-unfinished` sends them with a `state` param; running runs are never sent. A NaN or
infinite metric is sent as such and counted as a diverged run, not dropped. Sending the same
runs again stores nothing twice.
"""

from __future__ import annotations

import csv
import difflib
import json
import math
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from . import RunLab

FINISHED = ("finished", "complete", "completed")
# never sent, even with include_unfinished: the value would be frozen mid-run
RUNNING = ("running", "pending", "preempting", "scheduled", "waiting", "queued")
SEED_KEYS = ("seed", "seed_everything", "random_seed")
LABEL = {"wandb": "W&B", "mlflow": "MLflow", "csv": "a CSV file"}
RESERVED = ("run_id", "experiment", "seed", "state")    # row keys that are not params
MAX_ROWS = 10_000        # rows in one call
MAX_BYTES = 1_900_000    # one call's rows as JSON, under the 2 MiB body limit


def parse(source: str) -> tuple[str, str]:
    """`wandb://ENTITY/PROJECT`, `mlflow://EXPERIMENT` or a `.csv` path, as (kind, where)."""
    kind, sep, where = source.partition("://")
    if sep and kind in ("wandb", "mlflow") and where.strip("/"):
        return kind, where.strip("/")
    if not sep and source.lower().endswith(".csv"):
        return "csv", source
    raise ValueError(f"{source!r}: give wandb://ENTITY/PROJECT, mlflow://EXPERIMENT or a .csv "
                     "file")


def flatten(config: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """A nested config as `a.b` keys holding scalars. W&B's `{"value": v, "desc": d}` is
    unwrapped; lists, None and `_`-prefixed (the tracker's own) keys are left out."""
    out: dict[str, Any] = {}
    for key, v in config.items():
        k = str(key)
        if k.startswith("_"):
            continue
        if isinstance(v, dict) and "value" in v and set(v) <= {"value", "desc"}:
            v = v["value"]
        if isinstance(v, dict):
            out.update(flatten(v, f"{prefix}{k}."))
        elif isinstance(v, str | int | float | bool):
            out[prefix + k] = v if not isinstance(v, float) or math.isfinite(v) else str(v)
    return out


def _int(v: Any) -> int | None:
    if isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return int(x) if math.isfinite(x) and x.is_integer() else None


def seed_of(params: dict[str, Any]) -> int | None:
    """The run's seed: a SEED_KEYS key, at the top of the config first, then nested."""
    for name in SEED_KEYS:
        for k in sorted(params, key=lambda k: (k != name, k)):
            if (k == name or k.endswith("." + name)) and _int(params[k]) is not None:
                return _int(params[k])
    return None


def _run(run_id: str, arm: Any, params: dict[str, Any], metrics: dict[str, Any],
         state: Any) -> dict[str, Any]:
    return {"run_id": run_id, "arm": str(arm or ""), "params": params, "seed": seed_of(params),
            "metrics": metrics, "state": str(state or "finished").lower()}


def read_wandb(path: str, api: Any = None) -> list[dict[str, Any]]:
    """Every run of the W&B project `path` (ENTITY/PROJECT), read with the `wandb` client."""
    if api is None:
        try:
            import wandb
        except ImportError as exc:
            raise RuntimeError("reading W&B needs its client: pip install -U "
                               "'runlab-client[wandb]', then `wandb login` once") from exc
        api = wandb.Api()
    runs = []
    for run in api.runs(path):
        summary = run.summary
        summary = getattr(summary, "_json_dict", None) or dict(summary)
        sweep = getattr(run, "sweep", None)
        swept = (getattr(sweep, "name", "") or getattr(sweep, "id", "")) if sweep else ""
        runs.append(_run(f"wandb:{run.id}", run.group or swept or run.name,
                         flatten(dict(run.config)),
                         {k: v for k, v in summary.items() if not str(k).startswith("_")},
                         getattr(run, "state", None)))
    return runs


def read_mlflow(experiment: str, uri: str = "", client: Any = None) -> list[dict[str, Any]]:
    """Every run of the MLflow experiment `experiment`, read with the `mlflow` client at
    tracking URI `uri` (default: MLFLOW_TRACKING_URI, else MLflow's own)."""
    if client is None:
        try:
            import mlflow
        except ImportError as exc:
            raise RuntimeError("reading MLflow needs its client: pip install -U "
                               "'runlab-client[mlflow]'") from exc
        if uri:
            mlflow.set_tracking_uri(uri)
        client = mlflow
    runs = []
    for run in client.search_runs(experiment_names=[experiment], output_format="list"):
        tags = dict(run.data.tags)
        params = flatten(dict(run.data.params))
        if "runlab.seed" in tags and seed_of(params) is None:
            params["seed"] = tags["runlab.seed"]
        runs.append(_run(f"mlflow:{run.info.run_id}", tags.get("runlab.experiment")
                         or tags.get("mlflow.runName") or run.info.run_id, params,
                         dict(run.data.metrics), getattr(run.info, "status", None)))
    return runs


def read_csv(path: str) -> list[dict[str, Any]]:
    """One run per row of a CSV file: its `experiment` column is the arm, every column a
    param or (when named) a metric."""
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    name = Path(path).name
    return [_run(f"csv:{name}:{i + 1}", r.get("experiment"),
                 {k: v for k, v in r.items() if k and k != "state" and v not in (None, "")},
                 {k: v for k, v in r.items() if k}, r.get("state"))
            for i, r in enumerate(rows)]


def read(kind: str, where: str, *, uri: str = "", client: Any = None
         ) -> list[dict[str, Any]]:
    """The runs `parse` named, read on this machine."""
    if kind == "wandb":
        return read_wandb(where, client)
    if kind == "mlflow":
        return read_mlflow(where, uri, client)
    return read_csv(where)


def select(runs: list[dict[str, Any]], include_unfinished: bool = False
           ) -> tuple[list[dict[str, Any]], dict[str, dict[str, int]]]:
    """The runs to send, and the unfinished ones left out, per arm and state."""
    keep: list[dict[str, Any]] = []
    skipped: dict[str, dict[str, int]] = {}
    for r in runs:
        if r["state"] in FINISHED or (include_unfinished and r["state"] not in RUNNING):
            keep.append(r)
        else:
            per = skipped.setdefault(r["arm"] or "?", {})
            per[r["state"]] = per.get(r["state"], 0) + 1
    return keep, skipped


def _metric(v: Any) -> Any:
    """A metric as sent: numbers as they are, NaN / inf as text (RunLab counts the run as
    diverged), text as it is (RunLab parses it or reports it unreadable); None when absent."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    if isinstance(v, float) and not math.isfinite(v):
        return str(v)
    if isinstance(v, int | float) and not isinstance(v, bool):
        return v
    return str(v).strip()


def table(runs: list[dict[str, Any]], metrics: list[str], arm: str | None = None
          ) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """The rows to send, one per run that has at least one of `metrics`, and the runs left
    out, by why. `arm`: the param naming each run's arm instead of the tracker's default. A
    metric no run has is an error naming the closest ones (a typo must not import nothing)."""
    rows: list[dict[str, Any]] = []
    left: dict[str, int] = {}
    for r in runs:
        name = r["arm"] if arm is None else r["params"].get(arm)
        if name in (None, ""):
            why = f"no {arm or 'arm (CSV: experiment column; or give --arm)'}"
            left[why] = left.get(why, 0) + 1
            continue
        values = {m: x for m in metrics if (x := _metric(r["metrics"].get(m))) is not None}
        if not values:
            why = f"no {' / '.join(metrics)}"
            left[why] = left.get(why, 0) + 1
            continue
        row = {k: v for k, v in r["params"].items() if k not in metrics and k not in RESERVED}
        if r["state"] not in FINISHED:
            row["state"] = r["state"]
        row.update(run_id=r["run_id"], experiment=str(name), **values)
        if r["seed"] is not None:
            row["seed"] = r["seed"]
        rows.append(row)
    if not rows and left:
        raise ValueError("no run to send: " + ", ".join(f"{n} runs with {why}"
                                                        for why, n in sorted(left.items())))
    missing = [m for m in metrics if not any(m in row for row in rows)]
    if missing:
        have = sorted({str(k) for r in runs for k in r["metrics"]} - set(RESERVED))
        close = difflib.get_close_matches(missing[0], have, n=3)
        raise ValueError(f"no metric {', '.join(map(repr, missing))} in the {len(runs)} runs"
                         + (f"; closest: {', '.join(close)}" if close else
                            f"; have: {', '.join(have[:12]) or 'none'}"))
    return rows, left


def batches(rows: list[dict[str, Any]], metrics: list[str]
            ) -> Iterator[tuple[list[str], list[dict[str, Any]]]]:
    """The calls that send `rows`: grouped by which of `metrics` a row holds (every row of a
    call holds each metric it names), each call at most MAX_ROWS rows and MAX_BYTES."""
    groups: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault(tuple(m for m in metrics if m in row), []).append(row)
    for names, group in groups.items():
        part: list[dict[str, Any]] = []
        size = 0
        for row in group:
            n = len(json.dumps(row)) + 2
            if part and (len(part) >= MAX_ROWS or size + n > MAX_BYTES):
                yield list(names), part
                part, size = [], 0
            part.append(row)
            size += n
        if part:
            yield list(names), part


def nudge(kind: str, project: str, metric: str) -> str:
    """The line every import ends with: how to record the next runs in RunLab as they finish."""
    return (f"imported from {LABEL[kind]} · next time, record each seed as it finishes (no "
            "export step, and a study can stop once the evidence decides): "
            f'RunLab().record({project!r}, f"RESULT: {{arm}} {metric}={{value}} seed={{seed}}")')


def send(rl: RunLab, source: str, project: str, metrics: str | list[str], *,
         arm: str | None = None, uri: str = "", include_unfinished: bool = False,
         client: Any = None) -> dict[str, Any]:
    """Read `source` here and send its runs to `project` (`RunLab.import_from`)."""
    names = [m.strip() for given in ([metrics] if isinstance(metrics, str) else metrics)
             for m in given.split(",") if m.strip()]
    if not names:
        raise ValueError("name the metric(s) to import, e.g. acc")
    kind, where = parse(source)
    runs, unfinished = select(read(kind, where, uri=uri, client=client), include_unfinished)
    rows, left = table(runs, names, arm)
    total: dict[str, Any] = {"project": project, "source": kind, "runs": 0, "added": 0,
                             "skipped": 0, "diverged": 0, "unreadable": 0, "calls": 0}
    arms: set[str] = set()
    for group, part in batches(rows, names):
        out = rl.import_runs(project, part, group, source=kind)
        for k in ("runs", "added", "skipped", "diverged", "unreadable"):
            total[k] += int(out.get(k) or 0)
        arms.update(out.get("experiments") or [])
        total["calls"] += 1
    return {**total, "experiments": sorted(arms), "unfinished": unfinished, "left_out": left,
            "next": nudge(kind, project, names[0])}


def summary(out: dict[str, Any], source: str) -> list[str]:
    """`send`'s answer in words, one line per fact, the native-logging line last."""
    lines = [f"{out['runs']} runs from {source} into {out['project']}: {out['added']} results "
             f"added, {out['skipped']} already stored"]
    if out["experiments"]:
        lines.append(f"new results in arms: {', '.join(out['experiments'])}")
    if out["unfinished"]:
        per = "; ".join(f"{arm} " + ", ".join(f"{n} {st}" for st, n in sorted(states.items()))
                        for arm, states in sorted(out["unfinished"].items()))
        lines.append(f"unfinished runs not sent: {per} (--include-unfinished sends them)")
    if out["left_out"]:
        lines.append("left out: " + ", ".join(f"{n} runs with {why}"
                                              for why, n in sorted(out["left_out"].items())))
    if out["diverged"]:
        lines.append(f"diverged (NaN / inf): {out['diverged']}, counted by compare, not dropped")
    if out["unreadable"]:
        lines.append(f"unreadable values: {out['unreadable']} (not numbers)")
    return [*lines, out["next"]]


def add_parser(sub: Any) -> None:
    """`runlab import SOURCE --project P --metric M`."""
    im = sub.add_parser("import", help="send runs you logged in W&B, MLflow or a CSV file to a "
                        "project", description="Read runs on this machine, with your own "
                        "W&B or MLflow sign-in, and send one row per run (arm, seed, metrics, "
                        "scalar config) to a RunLab project. Unfinished runs are skipped and "
                        "counted. Sending the same runs again stores nothing twice.")
    im.add_argument("source", help="wandb://ENTITY/PROJECT, mlflow://EXPERIMENT or a .csv file")
    im.add_argument("--project", required=True, help="the RunLab project to import into")
    im.add_argument("--metric", action="append", required=True, metavar="NAME",
                    help="a metric to import (repeatable, or comma-separated)")
    im.add_argument("--arm", metavar="KEY", help="the config key (CSV: column) naming each "
                    "run's arm (default: W&B group, MLflow runlab.experiment tag or run name, "
                    "CSV experiment column)")
    im.add_argument("--tracking-uri", default="", metavar="URI",
                    help="MLflow tracking URI (default: MLFLOW_TRACKING_URI, else MLflow's own)")
    im.add_argument("--include-unfinished", action="store_true", help="also send crashed, "
                    "killed and failed runs, with a state param (running ones never)")
    im.add_argument("--json", action="store_true", help="print the counts as JSON")
    im.add_argument("--url", help="your RunLab URL (default: env RUNLAB_URL, else the one you "
                    "logged in to)")
    im.add_argument("--token", help="your API token (default: env RUNLAB_TOKEN, else the key "
                    "runlab login saved)")


def run(args: Any) -> int:
    from . import RunLab, RunLabError

    try:
        out = RunLab(args.url, args.token).import_from(
            args.source, args.project, args.metric, arm=args.arm,
            tracking_uri=args.tracking_uri, include_unfinished=args.include_unfinished)
    except RunLabError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(out, sort_keys=True) if args.json else "\n".join(summary(out, args.source)))
    return 0
