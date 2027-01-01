"""`runlab format`: runs you logged in Weights & Biases, MLflow or a CSV file, or evals scored by
lm-evaluation-harness or Inspect AI, written on this machine as one open-format file
(`runlab.format/v1`, JSON Lines). No RunLab install, account or sign-in is needed, and the file
is yours to keep, diff, archive or hand on.

    runlab format wandb://my-team/resnet --project resnet-aug --metric acc -o resnet.jsonl
    runlab format mlflow://resnet --project resnet-aug --metric acc,loss -o resnet.jsonl
    runlab format runs.csv --project resnet-aug --metric acc > resnet.jsonl
    runlab format lmeval:./lm-eval-out --project sft --metric arc_easy/acc -o sft.jsonl
    runlab format inspect:./logs --project agent --metric gsm8k/match/accuracy -o agent.jsonl

`runlab format check FILE` (formatcheck.py) holds a file to the format's conformance rules on
this machine. A RunLab install reads it: `runlab research format import FILE` adds it to a
project, storing the same rows, diverged runs and verdicts as `runlab import` of the same runs.

What is written, per run and metric, one RESULT record:
- the arm: a W&B run's group (else its sweep, else its name), an MLflow run's
  `runlab.experiment` tag (else its run name), a CSV file's `experiment` column, lm-eval's
  model, an Inspect log's `experiment` metadata (else its model plus the settings that vary
  across that model's logs); `arm=KEY` names a config key (or column) instead;
- the seed (`seed`, `seed_everything` or `random_seed`, else one nested `*.seed`), the scalar
  config as params (nested keys joined with `.`), the run id, the git commit, and in `env` the
  source, a W&B sweep id and the command line W&B kept;
- a NaN or infinite metric as `value: null, nonfinite: "nan"`: a diverged run, which a
  comparison counts against its arm instead of dropping;
- credential-named params masked and token-shaped text redacted, as RunLab's SDK does;
- the run's own time as `created_at` (W&B `_timestamp` or creation time, MLflow end time, a CSV
  file's modification time, lm-eval's `date`, an Inspect log's completion time), so the same
  runs give the same bytes and importing a file twice adds nothing;
- for evals, the items scored as `eval_n` and a data hash over the task, its version and the
  items, so arms scored on other settings do not compare silently.

Unfinished runs (crashed, killed, failed) are left out and counted per arm;
`include_unfinished` writes them with `env.state`. Running runs are never written.

Records are sealed with SHA-256 over their RFC 8785 canonical JSON, the format's digest.
"""

from __future__ import annotations

import csv
import difflib
import hashlib
import importlib
import io
import json
import math
import os
import re
import struct
import sys
import unicodedata
import zipfile
import zlib
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SPEC = "1.0"
HEADER = "runlab.format/v1"
RESULT = "runlab.result/v1"
MASK = "***REDACTED***"

# --- rules RunLab applies to the same runs (tests hold both sides equal) -------------------

FINISHED = ("finished", "complete", "completed")
RUNNING = tuple("running pending preempting scheduled waiting queued unindexed".split())
SEED_KEYS = tuple("seed seed_everything random_seed".split())
# a table's `state` / `status` column is the run's state only when each value is a run state
STATE_COLS = ("state", "status")
STOPPED = tuple("crashed failed fail killed error errored canceled cancelled preempted pruned "
                "aborted interrupted terminated timeout".split())
RUN_STATES = frozenset(FINISHED + RUNNING + STOPPED)
# the arm of a row of MLflow's runs table, as `mlflow://` names it
ARM_TAGS = ("tags.runlab.experiment", "tags.mlflow.runName")
# what a table without an `experiment` column calls its arms (`_named_arms`); RunLab's own list
ARM_COLUMNS = tuple("method model arm variant condition treatment group algo algorithm approach"
                    .split())
BUDGET_KEYS = tuple(
    "epochs num_train_epochs max_epochs steps max_steps train_steps total_steps iterations "
    "iters tokens train_tokens budget trials n_trials gpu_hours flops samples train_samples"
    .split())
EVAL_N_KEYS = tuple("eval_n n_eval n_test test_size eval_size".split())

SECRET_PARAM = re.compile(
    r"(?i)(?:^|[._-])(?:api_?key|secret(?:_?key)?|password|passwd|credentials?|access_?key|"
    r"private_?key|(?:auth|access|api|hf|bearer|refresh)_?token)$|(?:^|\.)token$")
_TOKEN_SHAPES = [
    r"sk-ant-[A-Za-z0-9\-_]{16,}",
    r"\bsk-(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]{20,}",
    r"\bgh[pousr]_[A-Za-z0-9]{20,}\b",
    r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b",
    r"\bxox[abprs]-[A-Za-z0-9\-]{10,}\b",
    r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b",
    r"\bhf_[A-Za-z0-9]{30,}\b",
    r"\bgithub_pat_[A-Za-z0-9_]{22,}\b",
    r"\bglpat-[A-Za-z0-9\-_]{20,}\b",
    r"\bAIza[0-9A-Za-z\-_]{35}\b",
    r"\b(?:l[rks]|lscim)_(?=[A-Za-z0-9_-]{0,42}[A-Z])[A-Za-z0-9_-]{43}(?![A-Za-z0-9_-])",
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----(?:(?:\s|\\n)*(?:Proc-Type|DEK-Info):[^\n\\]*)*"
    r"[A-Za-z0-9+/=\s\\]*(?:-----END [A-Z0-9 ]*PRIVATE KEY-----)?",
    r"(?<=\b[Bb][Ee][Aa][Rr][Ee][Rr]\s)(?=[\w.~+/-]*\d|[\w.~+/-]*[a-z][\w.~+/-]*[A-Z])"
    r"[\w.~+/-]{16,}=*",
]
REDACT = [re.compile(shape) for shape in _TOKEN_SHAPES]
# `scheme://user:password@host`: only the password goes
URL_PASSWORD = re.compile(r"(\b[A-Za-z][A-Za-z0-9+.\-]*://[^\s/:@'\"<>]*:)(?![$%{<*])"
                          r"[^\s/@'\"<>]+(@[\w\[])")
_UNSAFE = re.compile(r"[^A-Za-z0-9_.-]+")


def redact(text: str) -> str:
    """`text` with every token-shaped credential and URL password replaced by the mask."""
    if not text:
        return text
    for shape in REDACT:
        text = shape.sub(MASK, text)
    return URL_PASSWORD.sub(r"\1" + MASK + r"\2", text)


def mask(key: Any, value: Any) -> Any:
    """A param as written: the whole value masked under a credential-like key, credentials
    inside text redacted, numbers and flags unchanged."""
    if SECRET_PARAM.search(str(key)):
        return MASK
    return redact(value) if isinstance(value, str) else value


def _spell(char: str) -> str:
    """One non-ASCII letter for a key: accents dropped (`é`), Greek by name (`β` -> `beta`), any
    other script by code point (`模` -> `u6a21`)."""
    simple = unicodedata.normalize("NFKC", char)
    if simple.isascii():
        return simple
    words = unicodedata.name(simple, "").split(" WITH ")[0].split() if len(simple) == 1 else []
    if words[3:4] == ["FINAL"] and words[0] == "GREEK":
        del words[3]
    if len(words) != 4 or words[1] not in ("SMALL", "CAPITAL") or words[2] != "LETTER":
        return f"u{ord(char):04x}"
    script, case, _, sound = words
    if script not in ("LATIN", "GREEK") or (script == "LATIN" and len(sound) > 1):
        return f"u{ord(char):04x}"
    sound = "LAMBDA" if sound == "LAMDA" else sound
    return sound.lower() if case == "SMALL" else sound.capitalize()


def arm_name(text: Any) -> str:
    """An arm, metric or experiment name as RunLab keys it: letters, digits, `_`, `.` and `-`,
    starting with a letter (`8bit` -> `r_8bit`)."""
    spelt = [_spell(c) if ord(c) > 127 and (c.isalnum() or unicodedata.category(c).startswith("M")) else c
             for c in unicodedata.normalize("NFC", str(text))]
    clean = _UNSAFE.sub("_", "".join(spelt)).strip("_.-")
    if not clean:
        return "run"
    return clean if clean[0].isalpha() else f"r_{clean}"


def _finite(v: Any) -> float | None:
    """`v` as a finite float, else None (flags are not numbers)."""
    if isinstance(v, bool):
        return None
    try:
        out = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) else None


def _diverged(v: Any) -> bool:
    """NaN or infinite: the run diverged."""
    if isinstance(v, bool):
        return False
    try:
        return math.isnan(float(v)) or math.isinf(float(v))
    except (TypeError, ValueError, OverflowError):
        return False


def _score(v: Any, named: bool) -> float | None:
    """A metric value as RunLab's import reads it: a finite number, `81.5%` as 81.5, and for a
    metric the caller named a flag (`True` in a CSV, JSON true) as 1 / 0; else None."""
    if isinstance(v, bool):
        return float(v) if named else None
    if isinstance(v, str):
        text = v.strip()
        if named and text.lower() in ("true", "false"):
            return 1.0 if text.lower() == "true" else 0.0
        if text.endswith("%"):
            return _finite(text[:-1])
    return _finite(v)


_DIGITS = re.compile(r"\s*[+-]?\d+\s*")


def _whole(v: Any) -> int | None:
    """A seed: an integer, or text holding one, kept exact (through a float the seeds 2**53
    and 2**53 + 1 were one, and their runs paired as one seed); else an integral number."""
    if isinstance(v, bool):
        return None
    if isinstance(v, str) and _DIGITS.fullmatch(v):
        return int(v)
    if isinstance(v, int) or hasattr(v, "__index__"):      # NumPy integers too
        return int(v)
    got = _finite(v)
    if got is None or not got.is_integer():
        return None
    return int(got)


def config(raw: dict[str, Any]) -> tuple[dict[str, Any], int | None]:
    """(params, seed) of a run's config. W&B's `{"value": v, "desc": d}` wrappers are
    unwrapped, the tracker's own keys (`_...`, `runlab/...`) dropped, nesting joined with
    `.`, non-scalars dropped. A budget or test-size key found once under a nested name is also
    kept under its plain name (`trainer.max_steps` -> `max_steps`)."""

    def plain(node: Any) -> Any:
        if not isinstance(node, dict):
            return node
        if node and "value" in node and set(node) <= {"value", "desc"}:
            return plain(node["value"])
        return {k: plain(child) for k, child in node.items()}

    flat: dict[str, Any] = {}

    def walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            for k, child in node.items():
                walk(child, f"{path}.{k}" if path else str(k))
        elif path:
            flat[path] = node

    walk(plain({k: v for k, v in raw.items()
                if not str(k).startswith("_") and not str(k).startswith("runlab/")}), "")
    params = {k: v for k, v in flat.items() if isinstance(v, (str, int, float, bool))}
    by_leaf: dict[str, list[Any]] = {}
    for k, v in params.items():
        if "." in k:
            by_leaf.setdefault(k.rpartition(".")[2], []).append(v)
    for leaf in BUDGET_KEYS + EVAL_N_KEYS:
        found = by_leaf.get(leaf, [])
        if leaf not in params and len(found) == 1:
            params[leaf] = found[0]
    seed: int | None = None
    for k in SEED_KEYS:
        seed = _whole(params.get(k))
        if seed is not None:
            # `seed` itself stays until the record is written (it is not a param there)
            return {k: v for k, v in params.items() if k == "seed" or k not in SEED_KEYS}, seed
    nested = {s for s in map(_whole, by_leaf.get("seed", [])) if s is not None}
    if len(nested) != 1:
        return params, None
    return {k: v for k, v in params.items() if not k.endswith(".seed")}, nested.pop()


# --- canonical JSON (RFC 8785) and digests ----------------------------------------------

def _ecma(num: int | float) -> str:
    """`num` as JSON.stringify writes it: integers up to 2**53 exact, other numbers as the
    shortest round-tripping digits, in fixed notation from 1e-6 up to 1e21."""
    if isinstance(num, int):
        if -(2 ** 53) <= num <= 2 ** 53:
            return str(num)
        num = float(num)
    if math.isnan(num) or math.isinf(num):
        raise ValueError("canonical JSON has no NaN or Infinity")
    if num == 0:
        return "0"
    mantissa, _, power = repr(abs(num)).partition("e")
    head, _, tail = mantissa.partition(".")
    digits = head + tail
    point = len(head) + int(power or 0)          # |num| = 0.<digits> x 10**point
    trimmed = digits.lstrip("0")
    point -= len(digits) - len(trimmed)
    digits = trimmed.rstrip("0")
    size = len(digits)
    if size <= point <= 21:
        body = digits + "0" * (point - size)
    elif 0 < point <= 21:
        body = f"{digits[:point]}.{digits[point:]}"
    elif -6 < point <= 0:
        body = "0." + "0" * -point + digits
    else:
        exp = point - 1
        frac = f".{digits[1:]}" if size > 1 else ""
        body = f"{digits[0]}{frac}e{'+' if exp >= 0 else '-'}{abs(exp)}"
    return f"-{body}" if num < 0 else body


def jcs(value: Any) -> str:
    """RFC 8785 canonical JSON: object keys in UTF-16 order, ECMAScript numbers, no spaces."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return _ecma(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(map(jcs, value)) + "]"
    if isinstance(value, dict):
        order = sorted(value, key=lambda key: str(key).encode("utf-16-be"))
        pairs = [f"{json.dumps(str(key), ensure_ascii=False)}:{jcs(value[key])}"
                 for key in order]
        return "{" + ",".join(pairs) + "}"
    raise TypeError(f"{type(value).__name__} is not JSON")


def digest(record: dict[str, Any]) -> str:
    """The record's SHA-256, hex, over its canonical JSON without the `digest` field."""
    rest = {k: v for k, v in record.items() if k != "digest"}
    return hashlib.sha256(jcs(rest).encode("utf-8")).hexdigest()


def seal(record: dict[str, Any]) -> dict[str, Any]:
    """A copy of `record` with its `digest`."""
    return {**record, "digest": digest(record)}


def _line(record: dict[str, Any]) -> str:
    return json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


# --- reading the runs -------------------------------------------------------------------

def _client_of(module: str, extra: str, label: str) -> Any:
    try:
        return importlib.import_module(module)
    except ImportError as exc:
        raise RuntimeError(f"reading {label} needs its client: pip install -U "
                           f"'runlab-client[{extra}]'") from exc


def _when(text: Any) -> float | None:
    """An ISO 8601 time (UTC when it names no zone) as epoch seconds."""
    try:
        at = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).timestamp()


def _wandb(where: str, api: Any) -> list[dict[str, Any]]:
    if api is None:
        api = _client_of("wandb", "wandb", "W&B").Api()
    out = []
    for run in api.runs(where):
        params, seed = config(dict(run.config))
        summary = run.summary
        summary = getattr(summary, "_json_dict", None) or dict(summary)
        meta = getattr(run, "metadata", None) or {}
        env: dict[str, Any] = {}
        sweep = getattr(run, "sweep", None)
        sweep_name = ""
        if sweep is not None:
            named = getattr(sweep, "name", "") or (getattr(sweep, "config", None) or {}).get(
                "name")
            sweep_name = str(named or sweep.id)
            env["sweep"] = str(sweep.id)
        program, argv = meta.get("codePath") or meta.get("program"), meta.get("args")
        if isinstance(program, str) and program and program[0] != "<" \
                and isinstance(argv, list):
            env["argv"] = ["python", program] + [str(a) for a in argv]
        stamp = summary.get("_timestamp")
        at = _finite(stamp) if not isinstance(stamp, str) else None
        if at is None or at < 0:
            at = _when(getattr(run, "created_at", "")) or 0.0
        out.append({
            "run_id": f"wandb:{run.id}", "arm": run.group or sweep_name or run.name,
            "params": params, "seed": seed, "env": env,
            "state": getattr(run, "state", None), "at": max(at, 0.0),
            "commit": str((meta.get("git") or {}).get("commit") or "")[:40],
            "metrics": {k: v for k, v in summary.items()
                        if not str(k).startswith("_") and not str(k).startswith("runlab/")}})
    return out


def _mlflow(where: str, uri: str, client: Any) -> list[dict[str, Any]]:
    if client is None:
        client = _client_of("mlflow", "mlflow", "MLflow")
        if uri:
            client.set_tracking_uri(uri)
    out = []
    for run in client.search_runs(experiment_names=[where], output_format="list"):
        info, tags = run.info, dict(run.data.tags)
        params, seed = config(dict(run.data.params))
        if seed is None:
            seed = _whole(tags.get("runlab.seed"))
        ms = getattr(info, "end_time", None) or getattr(info, "start_time", None) or 0
        out.append({
            "run_id": f"mlflow:{info.run_id}",
            "arm": tags.get("runlab.experiment") or tags.get("mlflow.runName") or info.run_id,
            "params": params, "seed": seed, "env": {},
            "state": getattr(info, "status", None), "at": max(float(ms) / 1000, 0.0),
            "commit": str(tags.get("mlflow.source.git.commit") or "")[:40],
            "metrics": dict(run.data.metrics)})
    return out


DELIMITERS = (",", ";", "\t")
DECIMAL_COMMA = re.compile(r"\s*[+-]?\d+,\d+(?:[eE][+-]?\d+)?\s*")
CSV_NAMES = ("experiment", "seed", "run_id", "state")
AMBIGUOUS = "ambiguous CSV columns {} and {}. Give every column a distinct name before import."
LONG_ROW = ("line {} has {} cells for the header's {} columns, so its values could be read under "
            "the wrong ones. Write decimals with a point (0.85, not 0,85), or put quotes around a "
            "cell that holds the separator.")
CSV_CAP = 256 << 20


def _spreadsheet_text(path: str) -> str:
    """A CSV file's text in the encodings Excel saves: "Unicode Text" (UTF-16, with its BOM),
    "CSV UTF-8" and, on Windows, "CSV (Comma delimited)" in the ANSI code page (cp1252). At
    most CSV_CAP bytes: the whole file is held in memory."""
    with open(path, "rb") as fh:
        data = fh.read(CSV_CAP + 1)
    if len(data) > CSV_CAP:
        raise ValueError(f"{path}: over the {CSV_CAP:,}-byte limit; import it in parts")
    tried = []
    for enc in ("utf-16", "utf-8-sig", "cp1252") if data[:2] in (b"\xff\xfe", b"\xfe\xff") \
            else ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError as exc:
            tried.append(exc)
    first = tried[0]
    raise ValueError(f"{path}: not UTF-8 or cp1252 text (byte {data[first.start]:#04x} at "
                     f"{first.start}); save it as CSV UTF-8 and run the import again")


def _distinct(header: list[str], text: str, sep: str) -> None:
    """Refuse two columns read as one (a row keeps only the last value at a repeated name):
    names compared as a spreadsheet user reads them (NFKC, spaces, case: `Seed`, `SEED`), and
    blank header cells, which Excel writes after the last column used, when one of them holds
    a value. `runlab research import` applies the same rule."""
    seen: dict[str, int] = {}
    blank: list[int] = []
    for column, name in enumerate(header, start=1):
        key = unicodedata.normalize("NFKC", name).strip().casefold()
        if not key:
            blank.append(column)
        elif key in seen:
            raise ValueError(AMBIGUOUS.format(seen[key], column))
        else:
            seen[key] = column
    if len(blank) > 1:
        for row in csv.reader(io.StringIO(text, newline=""), delimiter=sep):
            full = [c for c in blank if c <= len(row) and row[c - 1].strip()]
            if full:
                other = next(c for c in blank if c != full[0])
                raise ValueError(AMBIGUOUS.format(*sorted((full[0], other))))


def _rows(table: csv.DictReader) -> list[dict[Any, Any]]:
    """The table's rows, refusing one that holds a value past the header's last column: its
    cells may stand under the wrong names (`base,0,0,85` read as acc 0). Blank cells there,
    which Excel writes, hold nothing to misread. `runlab research import` does the same."""
    rows = []
    for row in table:
        extra = row.get(None) or []
        if any(cell.strip() for cell in extra):
            n = len(table.fieldnames or [])
            raise ValueError(LONG_ROW.format(table.line_num, n + len(extra), n))
        rows.append(row)
    return rows


def read_rows(path: str, names: tuple[str, ...] = CSV_NAMES) -> list[dict[str, Any]]:
    """The rows of a CSV file, also as a spreadsheet saves it: a UTF-8 BOM, `;` or a tab
    between cells (the separator that splits the header into the most cells, the same number
    on each line), decimal commas (`0,85` as `0.85`) in a `;` file, where a locale with
    decimal commas puts them, and a header `Experiment` for `experiment`: each of `names`
    absent as written is matched once, ignoring case and spaces. Two columns of one name
    (`Seed`, `SEED`) are refused (`_distinct`), and so is a row with more values than the
    header has columns (`_rows`)."""
    text = _spreadsheet_text(path)
    head = text.splitlines()[:20]

    def fit(sep: str) -> tuple[bool, bool, int]:
        rows = [r for r in csv.reader(head, delimiter=sep) if r]
        n = len(rows[0]) if rows else 0
        return n > 1, all(len(r) == n for r in rows), n

    sep = max(DELIMITERS, key=fit)              # a tie keeps ","
    table = csv.DictReader(io.StringIO(text, newline=""), delimiter=sep)
    _distinct([c.strip() for c in table.fieldnames or []], text, sep)
    rows = _rows(table)
    if not rows:
        return []
    cols: dict[Any, Any] = {c: c.strip() for c in rows[0] if c is not None}
    for name in names:
        if name not in cols.values():
            alike = [c for c, s in cols.items() if s.lower() == name.lower()]
            if len(alike) == 1:
                cols[alike[0]] = name
    # DictReader puts surplus cells, blank ones here, under None.
    return [{cols.get(k, k):
             v.strip().replace(",", ".") if sep == ";" and isinstance(v, str)
             and DECIMAL_COMMA.fullmatch(v) else v
             for k, v in r.items() if k is not None} for r in rows]


def _given(value: Any) -> bool:
    """A cell holding something: not None, NaN or blank."""
    return value is not None and value == value and str(value).strip() != ""


def _tracker_columns(rows: list[dict[str, Any]], wanted: list[str], arm: str | None
                     ) -> list[dict[str, Any]]:
    """MLflow's runs table (`mlflow experiments csv`) read as `mlflow://` reads the same runs:
    `params.lr` is the param `lr` (`params.seed` the seed) unless an `lr` column exists, a
    metric `acc` absent as named is its `metrics.acc` column, and with no `experiment` column
    and no `arm` each row's arm is its `ARM_TAGS` value, else its `run_id`."""
    target = arm or "experiment"
    present: dict[Any, None] = {}
    for record in rows:
        present.update(dict.fromkeys(record))
    new_name: dict[str, str] = {}
    for key in present:
        bare = key.split(".", 1)[1] if isinstance(key, str) and key.startswith("params.") else ""
        if bare and key != target and bare not in present:
            new_name[key] = bare
    for metric in wanted:
        if metric not in present and "metrics." + metric in present:
            new_name["metrics." + metric] = metric
    arm_tags = [t for t in ARM_TAGS if t in present] \
        if target == "experiment" and target not in present else []
    if not new_name and not arm_tags:
        return rows
    result = []
    for record in rows:
        moved = {new_name.get(key, key): value for key, value in record.items()
                 if key not in arm_tags}
        if arm_tags:
            names = [record.get(t) for t in arm_tags] + [record.get("run_id")]
            moved["experiment"] = next(filter(_given, names), "")
        result.append(moved)
    return result


def _arm_column(rows: list[dict[str, Any]], metrics: list[str]) -> str:
    """The column that names the arms of a table without an `experiment` one: a column called
    `arm`, else the only `ARM_COLUMNS` column that holds two values or more. "" when there is
    none; several are refused, never guessed. Blank cells are no value."""
    seen: dict[str, set[str]] = {}
    for record in rows:
        for title, cell in record.items():
            if isinstance(title, str) and title not in metrics and _given(cell) \
                    and title.strip().lower() in ARM_COLUMNS:
                seen.setdefault(title, set()).add(str(cell).strip())
    found = [title for title in seen if title.strip().lower() == "arm"]
    if len(found) != 1:
        found = [title for title, texts in seen.items() if len(texts) > 1]
    if len(found) > 1:
        raise ValueError(f"no column 'experiment', and {' and '.join(found)} could each name "
                         f"the arms: choose one, e.g. --arm {found[0]}")
    return "".join(found)


def _named_arms(rows: list[dict[str, Any]], metrics: list[str]
                ) -> tuple[list[dict[str, Any]], str]:
    """`rows` with the `_arm_column` of a table without an `experiment` column renamed to
    `experiment`, and that column's name ("" when nothing was renamed)."""
    if any("experiment" in record for record in rows):
        return rows, ""
    column = _arm_column(rows, metrics)
    if not column:
        return rows, ""
    return [{"experiment" if k == column else k: v for k, v in record.items()}
            for record in rows], column


def _state_col(rows: list[dict[str, Any]], cols: list[Any]) -> str:
    """`state`, else a tracker's `State` / `status` column whose every value is a run state (a
    `status` of `baseline` is a param)."""
    if "state" in cols:
        return "state"
    for col in cols:
        if not (isinstance(col, str) and col.lower() in STATE_COLS):
            continue
        texts = [record[col] for record in rows if record.get(col) not in (None, "")]
        odd = [t for t in texts if not isinstance(t, str) or t.strip().lower() not in RUN_STATES]
        if texts and not odd:
            return col
    return "state"


def _csv(path: str, wanted: list[str], arm: str | None) -> list[dict[str, Any]]:
    """One run per row: `experiment` (else `_arm_column`'s) names the arm, `seed` the seed (else `seed_everything`
    or `random_seed`, as in a config), `run_id` the run (else `csv:FILE:ROW`), `state` (or a
    tracker's `status`) the run's state, the metric columns the metrics; every other column is
    a param. MLflow's runs table reads as `mlflow://` reads its runs (`_tracker_columns`)."""
    name = Path(path).name
    rows = read_rows(path, (*CSV_NAMES, arm) if arm else CSV_NAMES)
    at = os.stat(path).st_mtime
    if not rows:
        return []
    rows, named = _tracker_columns(rows, wanted, arm), ""
    if not arm:
        rows, named = _named_arms(rows, wanted)
    columns = [c for c in rows[0] if c is not None]
    if not wanted:
        raise ValueError("name the metric column(s), e.g. --metric acc; the other columns "
                         "are params")
    absent = [c for c in wanted if c not in columns]
    if not arm and "experiment" not in columns:
        absent.insert(0, "experiment")
    if absent:
        what = "metric" if absent[0] in wanted else "column"
        near = difflib.get_close_matches(absent[0], columns, n=3)
        raise ValueError(f"no {what} {', '.join(map(repr, absent))} in {name}"
                         + (f"; closest: {', '.join(near)}" if near else "")
                         + f" (columns: {', '.join(columns)}; --arm KEY names another "
                         "arm column)")
    state = _state_col(rows, columns)
    skip = set(wanted) | {"experiment", "seed", "run_id", "state", state}
    seed_cols = [c for c in SEED_KEYS if c in columns] or ["seed"]
    out = []
    for i, row in enumerate(rows, 1):
        # the first seed column holding a whole number; then no seed column is a setting
        seed = next((s for s in map(_whole, (row.get(c) for c in seed_cols)) if s is not None),
                    None)
        skip_row = skip.union(seed_cols) if seed is not None else skip
        out.append({
            "run_id": row.get("run_id") or f"csv:{name}:{i}", "arm": row.get("experiment"),
            "params": {k: v for k, v in row.items() if k is not None and k not in skip_row},
            "seed": seed, "env": {}, "state": row.get(state) or None,
            "at": at,
            "commit": "", "metrics": {k: row[k] for k in wanted if k in row},
            "row": row, "arm_column": named})
    return out



# lm-eval keys that are no score: the task's alias and name, its sample list and item count
LMEVAL_SKIP = tuple("alias samples name".split())
LMEVAL_COUNTS = ("sample_len",)


def _lmeval_name(key: str) -> str:
    """lm-eval's `METRIC,FILTER` key as a metric: `acc,none` -> `acc`,
    `exact_match,strict-match` -> `exact_match_strict-match`."""
    metric, _, kind = key.partition(",")
    return metric if kind in ("", "none") else f"{metric}_{kind}"


def _per_task(doc: dict[str, Any], field: str, task: str) -> Any:
    table = doc.get(field)
    return table.get(task) if isinstance(table, dict) else None


def _lmeval_scores(task: str, table: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """(metrics keyed `TASK/METRIC`, standard errors keyed `METRIC`) of one task's table."""
    scores: dict[str, Any] = {}
    errors: dict[str, Any] = {}
    for key, value in table.items():
        name = _lmeval_name(key)
        if name in LMEVAL_COUNTS or name.split("_", 1)[0] in LMEVAL_SKIP:
            continue
        if "_stderr" not in name:
            scores[task + "/" + name] = value
        elif _finite(value) is not None:
            errors[name.replace("_stderr", "", 1)] = value
    return scores, errors


def _lmeval(where: str) -> list[dict[str, Any]]:
    """One run per (results file, task) of lm-evaluation-harness or lmms-eval output: each
    `results*.json` / `*_results.json` under `where`, or that one file. The arm is the model;
    params hold the model args, task, shots, limit, task version and `eval_n` (the items
    scored); a data hash over (task, version, shots, items) keeps arms scored on other
    settings from comparing silently; standard errors go to env."""
    top = Path(where).expanduser()
    if not top.exists():
        raise ValueError(f"no lm-eval output at {top}")
    base = top if top.is_dir() else top.parent
    found = [top] if not top.is_dir() else sorted(
        set(top.rglob("results*.json")) | set(top.rglob("*_results.json")))
    out: list[dict[str, Any]] = []
    lighteval = 0
    for path in found:
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not (isinstance(doc, dict) and isinstance(doc.get("results"), dict)):
            continue
        if isinstance(doc.get("config_general"), dict):   # lighteval's, whose `all` is no task
            lighteval += 1
            continue
        conf = doc.get("config") or {}
        model = (doc.get("model_name") or conf.get("model_args") or conf.get("model")
                 or path.parent.name)
        stamp = _finite(doc.get("date"))                  # lm-eval's start time, epoch seconds
        at = path.stat().st_mtime if stamp is None or stamp <= 0 else stamp
        name = path.relative_to(base).as_posix()
        for task in sorted(doc["results"]):
            table = doc["results"][task]
            if not isinstance(table, dict):
                continue
            shots = _per_task(doc, "n-shot", task)
            if shots is None:
                shots = (_per_task(doc, "configs", task) or {}).get("num_fewshot")
            version = _per_task(doc, "versions", task)
            sizes = _per_task(doc, "n-samples", task) or {}
            items = sizes["effective"] if "effective" in sizes else sizes.get("original")
            scores, errors = _lmeval_scores(task, table)
            params: dict[str, Any] = {"model_args": str(conf.get("model_args") or ""),
                                      "task": task}
            settings = {"num_fewshot": shots, "limit": conf.get("limit"), "version": version,
                        "eval_n": items}
            params.update((k, v) for k, v in settings.items() if v is not None)
            key = json.dumps([task, version, shots, items], default=str).encode()
            out.append({
                "run_id": f"lmeval:{name}#{task}", "arm": model, "params": params,
                "seed": _whole(conf.get("random_seed")), "state": None, "at": at,
                "env": {"stderr": errors} if errors else {},
                "commit": str(doc.get("git_hash") or "")[:40],
                "data_hash": hashlib.sha256(key).hexdigest()[:16], "metrics": scores})
    if not out:
        what = f"lighteval output ({lighteval} results files), not lm-eval's" if lighteval \
            else "no lm-eval results*.json with a 'results' table"
        raise ValueError(f"{top}: {what}")
    return out


# Inspect AI logs: header fields as RunLab reads them (tests hold both sides equal)
INSPECT_SPREAD = tuple("stderr std var".split())       # spread metrics: env, not RESULTs
INSPECT_STATES = dict(zip("success started error cancelled".split(),
                          "finished running failed cancelled".split(), strict=True))
INSPECT_GENERATE = tuple("temperature top_p top_k max_tokens reasoning_effort reasoning_tokens "
                         "frequency_penalty presence_penalty num_choices best_of "
                         "max_connections system_message".split())
ZIP_ZSTD = 93                                           # zip method of zstd members
MEMBER_CAP = 256 << 20
LOG_CAP = 1 << 30


def _unzstd(z: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    """A zstd member, which the standard library reads only from Python 3.14: decoded with
    `zstandard` (installed with inspect-ai), across frames, never past the declared size."""
    try:
        zstd = importlib.import_module("zstandard")
    except ImportError as exc:
        raise RuntimeError("Inspect compressed this log with zstd: pip install zstandard (it "
                           "comes with inspect-ai), or convert the log with `inspect log "
                           "convert --to json`") from exc
    fh = z.fp
    if fh is None:
        raise ValueError("the zip is closed")
    fh.seek(info.header_offset)
    local = fh.read(30)
    if local[:4] != b"PK\x03\x04":
        raise ValueError(f"{info.filename}: no local file header")
    skip = sum(struct.unpack("<HH", local[26:30]))     # the name and the extra field
    fh.seek(info.header_offset + 30 + skip)
    stream = zstd.ZstdDecompressor().stream_reader(io.BytesIO(fh.read(info.compress_size)),
                                                   read_across_frames=True)
    data = bytearray()
    while len(data) <= info.file_size:
        chunk = stream.read(info.file_size + 1 - len(data))
        if not chunk:
            break
        data += chunk
    if zlib.crc32(data) != info.CRC:
        raise ValueError(f"{info.filename} fails its CRC check")
    return bytes(data)


def _member(z: zipfile.ZipFile, name: str) -> bytes:
    """One member of an `.eval` zip, read in steps that never pass its declared size."""
    info = z.getinfo(name)
    if info.file_size > MEMBER_CAP:
        raise ValueError(f"{name} unpacks to {info.file_size:,} bytes, over {MEMBER_CAP:,}")
    if info.compress_type == ZIP_ZSTD:
        data = _unzstd(z, info)
    elif info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        got = bytearray()
        with z.open(info) as fh:
            while len(got) <= info.file_size and (chunk := fh.read(1 << 16)):
                got += chunk
        data = bytes(got)
    else:
        raise ValueError(f"{name}: zip method {info.compress_type} is not read")
    if len(data) != info.file_size:
        raise ValueError(f"{name} is not the {info.file_size:,} bytes its entry declares")
    return data


def _inspect_head(path: Path) -> dict[str, Any] | None:
    """The header of one Inspect log (its samples are not read), None when `path` is not one.
    An `.eval` whose `header.json` is not written yet is still running."""
    try:
        if path.suffix != ".eval":
            if path.stat().st_size > LOG_CAP:
                raise ValueError(f"over the {LOG_CAP:,}-byte limit")
            head = json.loads(path.read_text(encoding="utf-8"))
        else:
            with zipfile.ZipFile(path) as z:
                names = set(z.namelist())
                if "header.json" in names:
                    head = json.loads(_member(z, "header.json"))
                elif "_journal/start.json" not in names:
                    head = {}
                else:
                    head = json.loads(_member(z, "_journal/start.json"))
                    if isinstance(head, dict):
                        head["status"] = "started"
    except (OSError, ValueError, zipfile.BadZipFile, zlib.error) as exc:
        raise ValueError(f"{path}: not an inspect_ai log ({exc})") from exc
    return head if isinstance(head, dict) and isinstance(head.get("eval"), dict) else None


def _flatten(tree: Any, prefix: str = "") -> dict[str, Any]:
    if not isinstance(tree, dict):
        return {prefix: tree} if prefix else {}
    flat: dict[str, Any] = {}
    for key, value in tree.items():
        flat.update(_flatten(value, f"{prefix}.{key}" if prefix else str(key)))
    return flat


def _inspect_scores(task: str, res: dict[str, Any]
                    ) -> tuple[dict[str, Any], dict[str, float], int | None, bool]:
    """(metrics keyed `TASK/SCORER/METRIC`, spread keyed `TASK/SCORER`, samples scored, any
    sample unscored) of a log's results; a scorer listed again (a second epoch reducer) gets
    the reducer appended."""
    scores: dict[str, Any] = {}
    spread: dict[str, float] = {}
    counts: list[int] = []
    unscored = False
    for scorer in res.get("scores") or []:
        if not isinstance(scorer, dict) or not scorer.get("name"):
            continue
        stem = f"{task}/{scorer['name']}"
        if scorer.get("reducer") and any(k.startswith(stem + "/") for k in scores):
            stem += "_" + str(scorer["reducer"])
        if (count := _finite(scorer.get("scored_samples"))) is not None:
            counts.append(int(count))
        if _finite(scorer.get("unscored_samples")):
            unscored = True
        for key, cell in (scorer.get("metrics") or {}).items():
            value = cell.get("value") if isinstance(cell, dict) else cell
            short = str(key).rsplit("/", 1)[-1]          # `inspect_ai/accuracy` -> accuracy
            number = _finite(value)
            if short in INSPECT_SPREAD:
                if number is not None:
                    spread[stem] = number
            elif number is not None or _diverged(value):
                scores[f"{stem}/{short}"] = value
    return scores, spread, max(counts) if counts else None, unscored


def _inspect_run(path: Path, rel: str, head: dict[str, Any]) -> dict[str, Any]:
    """One log as a run: each scorer's metrics, the task args and generate settings as params
    with epochs, limit, task version and `eval_n` (samples scored), stderr / std / var and
    token use in env; `partial` when samples errored or went unscored."""
    spec = head["eval"]
    task = str(spec.get("task") or path.stem)
    meta = spec.get("metadata") if isinstance(spec.get("metadata"), dict) else {}
    plan = head.get("plan") or {}
    gen = {**(plan.get("config") or {}), **(spec.get("model_generate_config") or {})}
    conf = spec.get("config") or {}
    args = {k: v for k, v in _flatten(spec.get("task_args") or {}).items()
            if isinstance(v, (str, int, float, bool))}
    res = head.get("results")
    res = res if isinstance(res, dict) else {}
    scores, spread, scored, unscored = _inspect_scores(task, res)
    params = {k: v for k, v in args.items() if k != "seed"}
    for k in INSPECT_GENERATE:
        if isinstance(gen.get(k), (str, int, float, bool)):
            params[k] = gen[k]
    data = spec.get("dataset") or {}
    n = _finite(data.get("samples")) if scored is None else scored
    extra = {"epochs": conf.get("epochs"), "limit": conf.get("limit"),
             "task_version": spec.get("task_version"), "eval_n": None if n is None else int(n)}
    params.update((k, v) for k, v in extra.items()
                  if isinstance(v, (str, int, float)) and not isinstance(v, bool))
    seeds = [_whole(gen.get("seed")), _whole(args.get("seed")), _whole(meta.get("seed"))]
    ids = data.get("sample_ids")
    key = [task, spec.get("task_version"), data.get("name") or data.get("location"),
           data.get("samples"), sorted(str(i) for i in ids) if isinstance(ids, list) else None,
           conf.get("limit")]
    status = str(head.get("status") or "")
    state = INSPECT_STATES.get(status, status or "unknown")
    if head.get("invalidated") and state == "finished":
        state = "invalidated"
    total, done = _finite(res.get("total_samples")), _finite(res.get("completed_samples"))
    model = str(spec.get("model") or "")
    env: dict[str, Any] = {"inspect_log": rel, "task": task, "model": model}
    if spread:
        env["stderr"] = spread
    short = False
    if total is not None and done is not None:
        env.update(samples_total=int(total), samples_completed=int(done))
        short = done < total                             # samples errored: a partial mean
    stats = head.get("stats") or {}
    used = stats.get("model_usage") or {}
    tokens = {who: u["total_tokens"] for who, u in used.items()
              if isinstance(u, dict) and _finite(u.get("total_tokens")) is not None}
    if tokens:
        env["total_tokens"] = tokens                     # an outcome, not a budget: not a param
    times = [_when(t) for t in (stats.get("completed_at"), stats.get("started_at"),
                                spec.get("created")) if t]
    return {"run_id": "inspect:" + str(spec.get("eval_id") or rel),
            "arm": meta.get("experiment"), "model": model or "inspect",
            "params": params, "seed": next((s for s in seeds if s is not None), None),
            "env": env, "state": state, "metrics": scores,
            "at": next((t for t in times if t and t > 0), path.stat().st_mtime),
            "partial": state == "finished" and (unscored or short),
            "commit": str((spec.get("revision") or {}).get("commit") or "")[:40],
            "data_hash": hashlib.sha256(json.dumps(key, default=str).encode()).hexdigest()[:16]}


def _inspect_arms(runs: list[dict[str, Any]]) -> None:
    """A log's arm: its `experiment` metadata, else the model plus the task args and generate
    settings that vary across that model's other unnamed logs (eval size, epochs and version
    are compared, not split into arms)."""
    compared = {"epochs", "limit", "task_version", "eval_n"}
    seen: dict[tuple[str, str], set[str]] = {}
    unnamed = [r for r in runs if "model" in r and not r["arm"]]
    for run in unnamed:
        for k, v in run["params"].items():
            if k not in compared:
                seen.setdefault((run["model"], k), set()).add(repr(v))
    for run in unnamed:
        differ = sorted(k for (m, k), vs in seen.items()
                        if m == run["model"] and len(vs) > 1 and k in run["params"])
        run["arm"] = "_".join([run["model"], *(f"{k}={run['params'][k]}" for k in differ)])
    for run in runs:
        run.pop("model", None)


def _inspect(where: str) -> list[dict[str, Any]]:
    """One run per Inspect log (`.json` / `.eval`) at `where`, a log file or a log directory
    searched recursively (index files and other JSON are skipped; an `.eval` still being
    written is an `unreadable` run)."""
    top = Path(where).expanduser()
    if not top.exists():
        raise ValueError(f"no Inspect log or log directory at {top}")
    base = top if top.is_dir() else top.parent
    files = [top] if not top.is_dir() else sorted(
        p for p in top.rglob("*") if p.suffix in (".json", ".eval") and p.is_file())
    out: list[dict[str, Any]] = []
    for path in files:
        rel = path.relative_to(base).as_posix()
        try:
            head = _inspect_head(path)
        except ValueError:
            if not top.is_dir():
                raise
            if path.suffix == ".eval":                   # no central directory yet
                out.append({"run_id": f"inspect:{rel}", "arm": path.stem, "params": {},
                            "seed": None, "env": {"inspect_log": rel}, "state": "unreadable",
                            "at": path.stat().st_mtime, "commit": "", "metrics": {}})
            continue
        if head is not None:
            out.append(_inspect_run(path, rel, head))
    if not out:
        raise ValueError(f"no Inspect log (.json / .eval with an `eval` header) at {top}")
    _inspect_arms(out)
    return out


FILE_SOURCES = ("lmeval", "inspect")


def _source(source: str) -> tuple[str, str]:
    kind, sep, where = source.partition("://")
    if sep and kind in ("wandb", "mlflow") and where.strip("/"):
        return kind, where.strip("/")
    kind, sep, where = source.partition(":")
    if sep and kind in FILE_SOURCES and where:
        return kind, where[2:] if where.startswith("//") else where
    if source.lower().endswith(".csv"):
        return "csv", source
    if source.endswith(".eval"):
        return "inspect", source
    raise ValueError(f"{source!r}: give wandb://ENTITY/PROJECT, mlflow://EXPERIMENT, "
                     "lmeval:DIR, inspect:LOGS or a .csv file")


def _names(metrics: str | list[str] | None) -> list[str]:
    items = [metrics] if isinstance(metrics, str) else list(metrics or [])
    return [m.strip() for item in items for m in item.split(",") if m.strip()]


# --- writing the file -------------------------------------------------------------------

def emit(source: str, project: str, metrics: str | list[str] | None = None, *,
         arm: str | None = None, uri: str = "", include_unfinished: bool = False,
         client: Any = None) -> dict[str, Any]:
    """The runs of `source` (`wandb://ENTITY/PROJECT`, `mlflow://EXPERIMENT`, `lmeval:DIR`,
    `inspect:LOGS` or a `.csv` path) as the lines of a `runlab.format/v1` file for `project`,
    with the counts: `results`, `diverged`, `unreadable` (text where a number was expected),
    `unfinished` ({arm: {state: runs}}, left out), `left_out` (runs without the `arm` key)
    and `partial` (Inspect logs scored on part of their samples). `metrics`
    (a list, or comma-separated) names the metrics to write; with none, a tracker's every
    metric. `client` stands in for `wandb.Api()` or the `mlflow` module."""
    from . import __version__

    if not str(project or "").strip():
        raise ValueError("give the project the records belong to (--project NAME)")
    kind, where = _source(source)
    wanted = _names(metrics)
    if kind == "wandb":
        runs = _wandb(where, client)
    elif kind == "mlflow":
        runs = _mlflow(where, uri, client)
    elif kind == "lmeval":
        runs = _lmeval(where)
    elif kind == "inspect":
        runs = _inspect(where)
    else:
        runs = _csv(where, wanted, arm)
    column = next((r["arm_column"] for r in runs if r.get("arm_column")), "")
    left_out = 0
    if arm:
        chosen = []
        for run in runs:
            value = run["row"].get(arm) if "row" in run else run["params"].get(arm)
            if value is None or value == "":
                left_out += 1
                continue
            chosen.append({**run, "arm": value})
        runs = chosen
    kept: list[dict[str, Any]] = []
    unfinished: dict[str, Counter[str]] = {}
    for run in runs:
        run["arm"] = arm_name(run["arm"])
        state = str(run.get("state") or "finished").lower()
        if state in FINISHED or (include_unfinished and state not in RUNNING):
            kept.append({**run, "state": state})
        else:
            unfinished.setdefault(run["arm"], Counter())[state] += 1
    body: list[dict[str, Any]] = []
    seen_metrics: set[str] = set()
    matched: set[str] = set()
    taken: set[tuple[str, str, str]] = set()
    tally = Counter[str]()
    for run in kept:
        env = dict(run["env"])
        if run["state"] not in FINISHED:
            env["state"] = run["state"]
        env["source"] = kind
        params = {k: mask(k, v) for k, v in run["params"].items() if k != "seed"}
        params = {k: None if isinstance(v, float) and not math.isfinite(v) else v
                  for k, v in params.items()}
        for raw, value in run["metrics"].items():
            metric = arm_name(raw)
            seen_metrics.add(str(raw))
            if wanted and raw not in wanted and metric not in wanted:
                continue
            matched.update((str(raw), metric))
            number = _score(value, bool(wanted))
            if number is None and not _diverged(value):
                if str("" if value is None else value).strip():
                    tally["unreadable"] += 1
                continue
            outcome = "diverged" if number is None else "results"
            key = (outcome, f"{run['run_id']}\x00{run['arm']}", metric)
            if key in taken:
                continue
            taken.add(key)
            tally[outcome] += 1
            rec: dict[str, Any] = {
                "schema": RESULT, "id": f"result:{run['run_id']}/{metric}",
                "project": project, "experiment": run["arm"], "metric": metric,
                "value": number}
            if number is None:
                rec["nonfinite"] = "nan"
            rec.update(seed=run["seed"], params=params, run_id=run["run_id"], env=env,
                       created_at=run["at"])
            if run["commit"]:
                rec["commit"] = run["commit"]
            if run.get("data_hash"):
                rec["data_hash"] = run["data_hash"]
            body.append(rec)
    missing = [m for m in wanted if m not in matched]
    if kept and missing:
        near = difflib.get_close_matches(missing[0], sorted(seen_metrics), n=3)
        raise ValueError(f"no metric {', '.join(map(repr, missing))} in the {len(kept)} runs"
                         + (f"; closest: {', '.join(near)}" if near else "")
                         + f" (metrics: {', '.join(sorted(seen_metrics)[:10]) or '-'})")
    body.sort(key=lambda r: (r["created_at"], r["id"]))
    ids: Counter[str] = Counter()
    for rec in body:
        ids[rec["id"]] += 1
        if ids[rec["id"]] > 1:
            rec["id"] = f"{rec['id']}#{ids[rec['id']]}"
    head = {"schema": HEADER, "spec": SPEC, "emitter": f"runlab-client/{kind}",
            "emitter_version": __version__, "project": project,
            "counts": {RESULT: len(body)} if body else {}}
    lines = [_line(seal(head))] + [_line(seal(rec)) for rec in body]
    return {"lines": lines, "emitter": head["emitter"], "records": len(body),
            "runs": len(kept), "results": tally["results"], "diverged": tally["diverged"],
            "unreadable": tally["unreadable"], "left_out": left_out,
            "partial": sum(bool(r.get("partial")) for r in kept),
            "unfinished": {a: dict(c) for a, c in sorted(unfinished.items())},
            "experiments": sorted({r["experiment"] for r in body}),
            **({"arm_column": column} if column else {})}


def summary(out: dict[str, Any], dest: str) -> list[str]:
    """What was written, for people."""
    lines = [f"{out['records']} RESULT records from {out['runs']} runs ({out['results']} "
             f"values, {out['diverged']} diverged) -> {dest}"]
    if out.get("arm_column"):
        lines.append(f"arms named by the column {out['arm_column']!r}")
    if out["unreadable"]:
        lines.append(f"{out['unreadable']} values were text, not numbers: left out")
    for arm, states in out["unfinished"].items():
        told = ", ".join(f"{n} {state}" for state, n in sorted(states.items()))
        lines.append(f"left out of {arm}: {told} (unfinished)")
    if out["left_out"]:
        lines.append(f"{out['left_out']} runs have no value for the arm key: left out")
    if out["partial"]:
        lines.append(f"{out['partial']} Inspect logs partial (samples errored or unscored: "
                     "each mean is over the samples that survived)")
    lines.append("Export complete. The separate runlab research format import command "
                 "requires the full RunLab installation.")
    return lines


def add_parser(sub: Any) -> None:
    """`runlab format SOURCE --project P --metric M [-o FILE]`."""
    fm = sub.add_parser("format", help="write runs from W&B, MLflow, lm-eval, Inspect or a CSV "
                        "file as an open-format file (no sign-in needed)", description="Read "
                        "runs on this machine, with your own W&B or MLflow sign-in, or eval "
                        "results from lm-eval or Inspect, and write them as "
                        "a runlab.format/v1 file: one sealed RESULT record per run and metric. "
                        "Unfinished runs are left out and counted; a NaN or infinite metric is "
                        "a diverged run. Writing the same runs again gives the same bytes. "
                        "`format check FILE` checks a file by the format's conformance rules.")
    fm.add_argument("source", help="wandb://ENTITY/PROJECT, mlflow://EXPERIMENT, lmeval:DIR "
                    "(lm-eval output), inspect:LOGS (Inspect log file or dir) or a .csv file")
    fm.add_argument("--project", help="the project the records belong to (default: "
                    "`runlab use`)")
    fm.add_argument("--metric", action="append", metavar="NAME",
                    help="a metric to write (repeatable, or comma-separated; a CSV file needs "
                    "one; default otherwise: every metric)")
    fm.add_argument("--arm", metavar="KEY", help="the config key (CSV: column) naming each "
                    "run's arm (default: W&B group, MLflow runlab.experiment tag or run name, "
                    "CSV experiment, else arm column, lm-eval model, Inspect experiment metadata or "
                    "model + varying settings)")
    fm.add_argument("--tracking-uri", default="", metavar="URI",
                    help="MLflow tracking URI (default: MLFLOW_TRACKING_URI, else MLflow's own)")
    fm.add_argument("--include-unfinished", action="store_true", help="also write crashed, "
                    "killed and failed runs, with env.state (running ones never)")
    fm.add_argument("-o", "--output", metavar="FILE", help="write here (default: stdout)")


def run(args: Any) -> int:
    from . import _printable

    try:
        out = emit(args.source, args.project, args.metric, arm=args.arm,
                   uri=args.tracking_uri, include_unfinished=args.include_unfinished)
        text = "\n".join(out["lines"]) + "\n"
        if args.output:
            dest = Path(args.output)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(text, encoding="utf-8")
        else:
            sys.stdout.write(text)
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"error: {_printable(exc)}", file=sys.stderr)
        return 2
    print("\n".join(summary(out, args.output or "stdout")), file=sys.stderr)
    return 0
