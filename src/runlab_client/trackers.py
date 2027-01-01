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

A CSV file may hold each run's training history (a step column: `epoch`, `step`, `_step`,
`global_step`, ...): RunLab keeps each run's last logged values, and a run's rows go in one
call. A long table, one value a row (TensorBoard scalars' `tag` / `value`, a tidy `metric` /
`value`), is read one column per name.

Unfinished runs (crashed, killed, failed) are skipped and counted per arm: their last value is
not a finished seed, and comparing the survivors alone flatters the arm that crashed more.
`--include-unfinished` sends them with a `state` param; running runs are never sent. A NaN or
infinite metric is sent as such and counted as a diverged run, not dropped. Sending the same
runs again stores nothing twice.
"""

from __future__ import annotations

import difflib
import json
import math
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from .openformat import SECRET_PARAM, _whole, mask, redact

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
# the step column of a per-step training history (as RunLab reads it): Lightning's CSVLogger
# (`epoch`, `step`), a W&B history (`_step`), HF / Lightning's `global_step`, a loop's `iter`
HISTORY = ("step", "_step", "global_step", "trainer/global_step", "iteration", "iter", "epoch")
# a long table, one value a row: the column naming it (TensorBoard scalars `tag`, MLflow's
# metric history `key`, a tidy `metric`, pandas `melt`'s `variable`, R `pivot_longer`'s `name`)
LONG_NAMES = ("tag", "metric", "key", "variable", "name", "metric_name")
LONG_VALUES = ("value", "metric_value")
CLOCK = ("_runtime", "_timestamp", "wall_time", "timestamp")   # a row's time, not its run's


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


def seed_of(params: dict[str, Any]) -> int | None:
    """The run's seed: a SEED_KEYS key, at the top of the config first, then nested."""
    for name in SEED_KEYS:
        for k in sorted(params, key=lambda k: (k != name, k)):
            if (k == name or k.endswith("." + name)) and _whole(params[k]) is not None:
                return _whole(params[k])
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


def wide(rows: list[dict[str, Any]], metrics: list[str] | None = None,
         long: dict[str, Any] | None = None) -> list[tuple[int, dict[str, Any]]]:
    """A table's rows as (first row's index, row). A long table (a `LONG_NAMES` column naming
    each row's value, a `LONG_VALUES` column holding it) that has no column of `metrics` is
    read one column per name: rows that share every other column (their clock aside) are one
    row. `long` gets what was read so."""
    plain = list(enumerate(rows))
    cols = list(dict.fromkeys(k for r in rows for k in r if k))
    low = {c.strip().lower(): c for c in reversed(cols)}
    name = next((low[n] for n in LONG_NAMES if n in low), None)
    value = next((low[v] for v in LONG_VALUES if v in low), None)
    if not metrics or not name or not value or any(m in cols for m in metrics):
        return plain
    clock = [c for c in cols if c.strip().lower() in CLOCK]
    keys = [c for c in cols if c not in (name, value, *clock)]
    out: dict[tuple[str, ...], tuple[int, dict[str, Any]]] = {}
    for i, r in enumerate(rows):
        at = out.setdefault(tuple("" if r.get(c) is None else str(r[c]) for c in keys),
                            (i, {c: r.get(c) for c in keys}))[1]
        n, v = str(r.get(name) or "").strip(), r.get(value)
        if n and n not in keys and v not in (None, ""):
            at[n] = v
        at.update({c: r[c] for c in clock if r.get(c) not in (None, "")})   # its last time
    if long is not None:
        long.update(rows=len(rows), read_as=len(out), names=name, values=value)
    return list(out.values())


def read_csv(path: str, metrics: list[str] | None = None,
             long: dict[str, Any] | None = None, arm: str | None = None,
             named: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """One run per row of a CSV file (`read_rows`: also as Excel saves it; a long table read
    `wide`; MLflow's runs table as `mlflow://` reads its runs): its `experiment` column (else
    the one `_arm_column` finds, told in `named`) is the arm, `state` (or a tracker's `status`)
    the run's state, every column a param or (when named) a metric."""
    from .openformat import _named_arms, _state_col, _tracker_columns, read_rows

    name = Path(path).name
    rows = _tracker_columns(read_rows(path), metrics or [], arm)
    if not arm:
        rows, column = _named_arms(rows, metrics or [])
        if column and named is not None:
            named["arm_column"] = column
    state = _state_col(rows, list(dict.fromkeys(k for r in rows for k in r)))
    return [_run(f"csv:{name}:{i + 1}", r.get("experiment"),
                 {k: v for k, v in r.items()
                  if k and k not in ("state", state) and v not in (None, "")},
                 {k: v for k, v in r.items() if k}, r.get(state))
            for i, r in wide(rows, metrics, long)]


def read(kind: str, where: str, *, uri: str = "", client: Any = None,
         metrics: list[str] | None = None, long: dict[str, Any] | None = None,
         arm: str | None = None, named: dict[str, str] | None = None
         ) -> list[dict[str, Any]]:
    """The runs `parse` named, read on this machine (`read_csv`'s `metrics`, `long`, `arm`,
    `named`)."""
    if kind == "wandb":
        return read_wandb(where, client)
    if kind == "mlflow":
        return read_mlflow(where, uri, client)
    return read_csv(where, metrics, long, arm, named)


def steps(runs: list[dict[str, Any]]) -> bool:
    """Whether a CSV file's rows are a training history: a `HISTORY` (step) column."""
    return any(r["run_id"].startswith("csv:") and any(
        str(k).strip().lower() in HISTORY for k in r["params"]) for r in runs)


def select(runs: list[dict[str, Any]], include_unfinished: bool = False,
           arm: str | None = None) -> tuple[list[dict[str, Any]], dict[str, dict[str, int]]]:
    """The runs to send, and the unfinished ones left out, per arm and state. `arm`: the param
    naming each run's arm (`table`'s), so the counts name the arms the import sends."""
    keep: list[dict[str, Any]] = []
    skipped: dict[str, dict[str, int]] = {}
    for r in runs:
        if r["state"] in FINISHED or (include_unfinished and r["state"] not in RUNNING):
            keep.append(r)
        else:
            name = r["arm"] if arm is None else r["params"].get(arm)
            per = skipped.setdefault(str(name) if name not in (None, "") else "?", {})
            per[r["state"]] = per.get(r["state"], 0) + 1
    return keep, skipped


def has_arm(runs: list[dict[str, Any]], arm: str, metrics: list[str]) -> None:
    """Refuse an `arm` setting no run has, naming the closest ones (a typo must not read as
    "no run to send")."""
    if not runs or any(r["params"].get(arm) not in (None, "") for r in runs):
        return
    have = sorted({str(k) for r in runs for k in r["params"]} - set(RESERVED) - set(metrics))
    close = difflib.get_close_matches(arm, have, n=3)
    raise ValueError(f"no setting {arm!r} in the {len(runs)} runs"
                     + (f"; closest: {', '.join(close)}" if close else
                        f"; have: {', '.join(have[:12]) or 'none'}"))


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
          ) -> tuple[list[dict[str, Any]], dict[str, int], int]:
    """The rows to send, one per run that has at least one of `metrics`, the runs left out,
    by why, and the rows of a training history (`steps`) that hold none of `metrics` in runs
    whose other rows do (a train step beside its validation: not sent, no run left out).
    `arm`: the param naming each run's arm instead of the tracker's default. A metric no run
    has is an error naming the closest ones (a typo must not import nothing)."""
    rows: list[dict[str, Any]] = []
    left: dict[str, int] = {}
    history = steps(runs)
    blank: dict[tuple[str, Any], int] = {}       # a history's rows without a metric, per run
    held: set[tuple[str, Any]] = set()
    for r in runs:
        name = r["arm"] if arm is None else r["params"].get(arm)
        if name in (None, ""):
            why = f"no {arm or 'arm (CSV: experiment or arm column; or give --arm)'}"
            left[why] = left.get(why, 0) + 1
            continue
        values = {m: x for m in metrics if (x := _metric(r["metrics"].get(m))) is not None}
        if history:
            run = (str(name), r["seed"])
            if not values:
                blank[run] = blank.get(run, 0) + 1
                continue
            held.add(run)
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
    unsent = sum(n for run, n in blank.items() if run in held)
    for run in blank:
        if run not in held:                     # a run that never logged a metric: one run
            why = f"no {' / '.join(metrics)}"
            left[why] = left.get(why, 0) + 1
    # a metric no run holds first: a typo read "no run to send: 6 runs with no acc"
    missing = [m for m in metrics
               if not any(_metric(r["metrics"].get(m)) is not None for r in runs)]
    if not missing and not rows and left:
        raise ValueError("no run to send: " + ", ".join(f"{n} runs with {why}"
                                                        for why, n in sorted(left.items())))
    missing = missing or [m for m in metrics if not any(m in row for row in rows)]
    if missing:
        have = sorted({str(k) for r in runs for k in r["metrics"]} - set(RESERVED))
        close = difflib.get_close_matches(missing[0], have, n=3)
        raise ValueError(f"no metric {', '.join(map(repr, missing))} in the {len(runs)} runs"
                         + (f"; closest: {', '.join(close)}" if close else
                            f"; have: {', '.join(have[:12]) or 'none'}"))
    return rows, left, unsent


def batches(rows: list[dict[str, Any]], metrics: list[str], history: bool = False
            ) -> Iterator[tuple[list[str], list[dict[str, Any]]]]:
    """The calls that send `rows`, each at most MAX_ROWS rows and MAX_BYTES: grouped by which
    of `metrics` a row holds (every row of a call holds each metric it names); a training
    `history`'s by run instead, each run's rows in one call (RunLab folds them there: split,
    a run's first steps were stored as one more seed), a run more than a call takes refused."""
    if not history:
        groups: dict[tuple[str, ...], list[dict[str, Any]]] = {}
        for row in rows:
            groups.setdefault(tuple(m for m in metrics if m in row), []).append(row)
        for names, group in groups.items():
            yield from _calls(list(names), [[row] for row in group])
        return
    runs: dict[tuple[str, Any], list[dict[str, Any]]] = {}
    for row in rows:
        runs.setdefault((row["experiment"], row.get("seed")), []).append(row)
    for (name, seed), run in runs.items():
        if len(run) > MAX_ROWS or sum(len(json.dumps(r)) + 2 for r in run) > MAX_BYTES:
            what = (f"{name} seed {seed}: {len(run)} rows of one training history"
                    if seed is not None else f"{name}: {len(run)} rows of training history "
                    "with no seed to tell its runs apart (add a seed column)")
            raise ValueError(f"{what}, more than one call takes ({MAX_ROWS} rows, "
                             f"{MAX_BYTES // 1000} kB): keep fewer steps (each run's last row "
                             "is what RunLab stores)")
    yield from _calls(metrics, list(runs.values()))


def _calls(metrics: list[str], units: list[list[dict[str, Any]]]
           ) -> Iterator[tuple[list[str], list[dict[str, Any]]]]:
    """`units` (rows sent together) packed into calls of at most MAX_ROWS rows and MAX_BYTES,
    each naming the `metrics` its rows hold."""
    part: list[dict[str, Any]] = []
    size = 0
    for unit in units:
        n = sum(len(json.dumps(row)) + 2 for row in unit)
        if part and (len(part) + len(unit) > MAX_ROWS or size + n > MAX_BYTES):
            yield [m for m in metrics if any(m in row for row in part)], part
            part, size = [], 0
        part += unit
        size += n
    if part:
        yield [m for m in metrics if any(m in row for row in part)], part


def nudge(kind: str, project: str, metric: str) -> str:
    """The line every import ends with: how to record the next runs in RunLab as they finish."""
    return (f"imported from {LABEL[kind]} · next time, record each seed as it finishes (no "
            "export step, and a study can stop once the evidence decides): "
            f'RunLab().record({project!r}, f"RESULT: {{arm}} {metric}={{value}} seed={{seed}}")')


def _clean(key: str, value: Any) -> Any:
    """Use the offline export's masking rules, including nested caller-supplied params."""
    value = mask(key.strip(), value)
    if isinstance(value, dict):
        return {k: _clean(str(k), v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean("", v) for v in value]
    return value


def import_body(project: str, rows: list[dict[str, Any]], metrics: str | list[str],
                experiment: str, seed: str, source: str | None) -> dict[str, Any]:
    """Build the same request for the preview, Python tables, CLI and agent imports."""
    clean = [{k: _clean(str(k), v) for k, v in row.items()} for row in rows]
    return {"project": project, "rows": clean, "metrics": metrics,
            "experiment": experiment, "seed": seed, **({"source": source} if source else {})}


def _select_params(rows: list[dict[str, Any]], metrics: list[str],
                   include: list[str] | None, exclude: list[str] | None) -> None:
    """Filter only optional params. Never collapse a training history into independent runs."""
    if include is None and not exclude:
        return
    if include is not None and exclude:
        raise ValueError("choose either include_params or exclude_params")
    if isinstance(include, str) or isinstance(exclude, str):
        raise ValueError("pass parameter names as a list")
    chosen = set(include or exclude or [])
    required = set(RESERVED) | set(metrics)
    optional = {k for row in rows for k in row
                if k not in required and k.strip().lower() not in HISTORY}
    if chosen - optional:
        raise ValueError("unknown or required parameter(s): " + ", ".join(sorted(chosen - optional))
                         + ". Check --dry-run without filters for available parameters.")
    for row in rows:
        for key in list(row):
            if key not in optional:
                continue
            if (key in chosen) != (include is not None):
                del row[key]


def send(rl: RunLab, source: str, project: str, metrics: str | list[str], *,
         arm: str | None = None, uri: str = "", include_unfinished: bool = False,
         client: Any = None, dry_run: bool = False, include_params: list[str] | None = None,
         exclude_params: list[str] | None = None) -> dict[str, Any]:
    """Read `source` here and send its runs to `project` (`RunLab.import_from`)."""
    names = [m.strip() for given in ([metrics] if isinstance(metrics, str) else metrics)
             for m in given.split(",") if m.strip()]
    if not names:
        raise ValueError("name the metric(s) to import, e.g. acc")
    if arm and SECRET_PARAM.search(arm.strip()):
        raise ValueError("choose a non-credential column for --arm")
    kind, where = parse(source)
    long: dict[str, Any] = {}
    named: dict[str, str] = {}
    runs = read(kind, where, uri=uri, client=client, metrics=names, long=long, arm=arm,
                named=named)
    if arm is not None:
        has_arm(runs, arm, names)
    runs, unfinished = select(runs, include_unfinished, arm)
    rows, left, unsent = table(runs, names, arm)
    if arm is not None and arm in (exclude_params or []):
        raise ValueError("the selected arm column cannot be excluded")
    _select_params(rows, names, include_params, exclude_params)
    calls = list(batches(rows, names, steps(runs)))    # a refused one before any is sent
    if dry_run:
        return {**named, "dry_run": True, "calls": 0, "left_out": left,
                "unfinished": {redact(k): v for k, v in unfinished.items()},
                "batches": [import_body(project, part, group, "experiment", "seed", kind)
                            for group, part in calls]}
    total: dict[str, Any] = {"project": project, "source": kind, "metrics": names, "runs": 0,
                             "added": 0, "skipped": 0, "diverged": 0, "unreadable": 0,
                             "calls": 0}
    arms: set[str] = set()
    folded = 0
    for group, part in calls:
        out = cast("dict[str, Any]", rl.import_runs(project, part, group, source=kind))
        for k in ("runs", "added", "skipped", "diverged", "unreadable"):
            total[k] += int(out.get(k) or 0)
        folded += int(out.get("history_rows") or 0)
        arms.update(out.get("experiments") or [])
        total["calls"] += 1
    extra: dict[str, Any] = {"long_table": long} if long else {}
    if folded:
        extra.update(history_rows=folded, history_rows_without_metric=unsent)
    return {**total, **extra, **named, "experiments": sorted(arms), "unfinished": unfinished,
            "left_out": left, "next": nudge(kind, project, names[0])}


def summary(out: dict[str, Any], source: str) -> list[str]:
    """`send`'s answer in words, one line per fact, the native-logging line last."""
    lines = [f"{out['runs']} runs from {source} into {out['project']}: {out['added']} results "
             f"added, {out['skipped']} already stored"]
    if out.get("arm_column"):
        lines.append(f"arms named by the column {out['arm_column']!r} (--arm KEY picks another)")
    if out["experiments"]:
        lines.append(f"new results in arms: {', '.join(out['experiments'])}")
    if out.get("long_table"):
        lt = out["long_table"]
        lines.append(f"a long table (one value a row): {lt['rows']} rows of {lt['names']} / "
                     f"{lt['values']} read as {lt['read_as']}, one column per {lt['names']}")
    if out.get("history_rows"):
        lines.append(f"{out['history_rows']} rows were a training history (a step column): "
                     "each run is its last logged value by step" + (
                         f"; {out['history_rows_without_metric']} more rows of those runs "
                         f"hold no {' / '.join(out.get('metrics') or []) or 'metric'}"
                         if out.get("history_rows_without_metric") else ""))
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
    im.add_argument("--project", help="the RunLab project to import into (default: "
                    "`runlab use`)")
    im.add_argument("--metric", action="append", required=True, metavar="NAME",
                    help="a metric to import (repeatable, or comma-separated)")
    im.add_argument("--arm", metavar="KEY", help="the config key (CSV: column) naming each "
                    "run's arm (default: W&B group, MLflow runlab.experiment tag or run name, "
                    "CSV experiment column, else arm, else the only one of method, model, "
                    "variant, group and the like whose values differ)")
    im.add_argument("--tracking-uri", default="", metavar="URI",
                    help="MLflow tracking URI (default: MLFLOW_TRACKING_URI, else MLflow's own)")
    im.add_argument("--include-unfinished", action="store_true", help="also send crashed, "
                    "killed and failed runs, with a state param (running ones never)")
    im.add_argument("--dry-run", action="store_true", help="show what would be sent, per arm, "
                    "without contacting RunLab (trackers are still read); with --compare, "
                    "whether A and B can be compared; with --json, the masked request bodies")
    params = im.add_mutually_exclusive_group()
    params.add_argument("--include-param", action="append", metavar="KEY",
                        help="keep only these extra parameters (repeatable)")
    params.add_argument("--exclude-param", action="append", metavar="KEY",
                        help="omit these extra parameters (repeatable)")
    im.add_argument("--compare", nargs=2, metavar=("A", "B"), help="then judge arm A against "
                    "baseline B on each metric, over the seeds they share")
    im.add_argument("--better", choices=("auto", "higher", "lower"), help="with --compare: which "
                    "way is better (auto: from the metric's name)")
    im.add_argument("--json", action="store_true", help="print the counts (and, with --compare, "
                    "the verdicts) as JSON")
    im.add_argument("--url", help="your RunLab URL (default: env RUNLAB_URL, else the one you "
                    "logged in to)")
    im.add_argument("--token", help="your API token (default: env RUNLAB_TOKEN, else the key "
                    "runlab login saved)")


def run(args: Any) -> int:
    from . import RunLab, RunLabError, _printable, commands, preview

    code, judged = 0, []
    try:
        if args.better and not args.compare:
            raise ValueError("--better needs --compare A B")
        rl = RunLab(args.url, args.token)
        out = rl.import_from(
            args.source, args.project, args.metric, arm=args.arm,
            tracking_uri=args.tracking_uri, include_unfinished=args.include_unfinished,
            dry_run=args.dry_run, include_params=args.include_param,
            exclude_params=args.exclude_param)
    except RunLabError as exc:
        print(f"error: {_printable(exc)}", file=sys.stderr)
        return 1
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"error: {_printable(exc)}", file=sys.stderr)
        return 2
    if args.dry_run:
        answers = preview.comparable(out, *args.compare) if args.compare else []
        if args.json:
            print(json.dumps({**out, "comparable": answers} if answers else out, sort_keys=True))
        else:
            for line in preview.text(out, args.source, args.project, answers).splitlines():
                print(_printable(line))
        return 0 if all(x["possible"] for x in answers) else 1
    if not args.json:
        print("\n".join(summary(out, args.source)))
    a, b = args.compare or ("", "")
    for metric in out["metrics"] if args.compare else ():
        try:
            judged.append(rl.compare(args.project, a, b, metric, better=args.better))
        except RunLabError as exc:               # the import is stored: say what did not judge
            print(f"error: {metric}: {_printable(exc)}", file=sys.stderr)
            code = 1
            continue
        if not args.json:
            print("\n" + commands.text(judged[-1]))
    if args.json:
        print(json.dumps({**out, "comparisons": judged} if args.compare else out, sort_keys=True))
    return code
