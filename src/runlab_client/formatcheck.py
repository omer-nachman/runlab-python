"""`runlab format check FILE`: is this file a valid open-format file? Answered on this machine,
with the Python standard library alone: no RunLab install, account or network.

    runlab format check resnet.jsonl            # exit 0: conforms, 1: it does not
    runlab format check --json resnet.jsonl     # the answer as JSON, for a script or CI step
    some-exporter | runlab format check -       # read standard input

It holds a file (`runlab.format/v1`, JSON Lines) to every conformance rule of spec 1.x, by the
minor its header names, and reports each problem with its line, record id and rule id:

- json, schema: each line is one JSON object (no NaN or Infinity tokens) and matches its
  record's schema in the spec, which ships with this package (spec/format_1.N.json);
- digest: a sealed record's SHA-256 over its RFC 8785 canonical JSON is the one it carries;
- header, counts, project: one header, first, whose record counts and project match the file;
- duplicate, nonfinite, plan_hash, extra: no id (or lineage edge) twice; a RESULT's value is
  null exactly when it says why (`nonfinite`); a preregistration's plan still has the hash it
  was registered with; a verdict's `extra` does not repeat its typed fields;
- spec, major, newer: no record or key newer than the header's minor; a major other than 1 is
  refused; a newer minor's unknown records and keys are skipped with a warning;
- warnings, which fail only `--strict`: deprecated keys, a verdict whose arm has no RESULT in
  the file (arm), a lineage edge to a result or verdict not in the file (lineage_end).

The answers are the format's: the conformance vectors hold this checker, RunLab's own and the
other clients' to the same `ok` and rule ids.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from importlib import resources
from typing import Any

from . import _printable
from ._cli import Parser
from .openformat import HEADER, RESULT, digest, jcs

RULES = ("json", "schema", "digest", "header", "counts", "project", "duplicate", "nonfinite",
         "plan_hash", "extra", "spec", "major", "newer", "deprecated", "arm", "lineage_end")
WARNING_RULES = ("newer", "deprecated", "arm", "lineage_end")

PREREG = "runlab.prereg/v1"
VERDICT = "runlab.verdict/v1"
LINEAGE = "runlab.lineage/v1"
TYPED = ("project", "a", "b", "metric", "verdict", "test", "p", "diff", "n", "alpha",
         "lower_better", "ci")                    # a verdict's own fields, never in `extra`
ENDS = ("result", "verdict")                      # lineage ends that must be in the file
SCHEMA_NAME = re.compile(r"runlab\.([a-z_]+)/v([0-9]+)")
MINOR_OF = re.compile(r"1\.([0-9]+)")
ANY_SPEC = re.compile(r"[0-9]+\.[0-9]+")
PIN = re.compile(r"format_1\.([0-9]+)\.json")


# --- the spec's pinned minors ----------------------------------------------------------

def _pins() -> dict[int, dict[str, dict[str, Any]]]:
    """Minor -> {record name -> JSON Schema}, read from the spec files this package carries."""
    out: dict[int, dict[str, dict[str, Any]]] = {}
    for item in (resources.files(__package__) / "spec").iterdir():
        hit = PIN.fullmatch(item.name)
        if hit:
            doc = json.loads(item.read_text(encoding="utf-8"))
            out[int(hit[1])] = {_name(s["$id"]): s for s in doc.values()}
    if not out:
        raise RuntimeError("runlab-client is missing its spec files (spec/format_1.N.json)")
    return out


def _name(schema_id: str) -> str:
    hit = SCHEMA_NAME.fullmatch(schema_id)
    return hit[1] if hit else schema_id


PINS = _pins()
TOP = max(PINS)
SPEC = f"1.{TOP}"                                 # the newest minor this checker reads
SCHEMAS = PINS[TOP]


def since(item: str) -> int:
    """The minor that brought a record type (`run`) or one of its keys (`result.seed`)."""
    name, _, key = item.partition(".")
    for n in sorted(PINS):
        schema = PINS[n].get(name)
        if schema is not None and (not key or key in schema.get("properties", {})):
            return n
    return 0


# --- JSON Schema, the subset the spec is written in -------------------------------------

def _is_integer(v: Any) -> bool:
    return (isinstance(v, int) and not isinstance(v, bool)) or (
        isinstance(v, float) and v.is_integer())


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


KINDS: dict[str, Callable[[Any], bool]] = {
    "null": lambda v: v is None,
    "boolean": lambda v: isinstance(v, bool),
    "integer": _is_integer,
    "number": _is_number,
    "string": lambda v: isinstance(v, str),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
}
# Every keyword the pinned schemas use is read below or is an annotation; a pin that uses
# another one fails the package's tests instead of being read loosely.
KEYWORDS = frozenset("$id $schema title description deprecated type const enum pattern minimum "
                     "properties required additionalProperties items maxItems".split())


def _kind(v: Any) -> str:
    return next(k for k in ("null", "boolean", "integer", "number", "string", "array", "object")
                if KINDS[k](v))


def _same(a: Any, b: Any) -> bool:
    """JSON equality: 1 == 1.0, but true is not 1."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if _is_number(a) and _is_number(b):
        return bool(a == b)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(_same, a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


def problems(value: Any, schema: dict[str, Any], at: str = "") -> list[str]:
    """Where `value` breaks `schema`, one message per problem ([]: it matches)."""
    where = at or "(root)"
    kinds = schema.get("type")
    if kinds is not None:
        allowed = [kinds] if isinstance(kinds, str) else list(kinds)
        if not any(KINDS[k](value) for k in allowed):
            return [f"{where}: a {_kind(value)} where the spec wants {' or '.join(allowed)}"]
    found = []
    if "const" in schema and not _same(value, schema["const"]):
        found.append(f"{where}: must be {json.dumps(schema['const'])}")
    if "enum" in schema and not any(_same(value, x) for x in schema["enum"]):
        found.append(f"{where}: must be one of {json.dumps(schema['enum'])}")
    if isinstance(value, str) and "pattern" in schema and not re.search(schema["pattern"],
                                                                         value):
        found.append(f"{where}: {json.dumps(value)} does not match {schema['pattern']}")
    if _is_number(value) and "minimum" in schema and value < schema["minimum"]:
        found.append(f"{where}: below the minimum {schema['minimum']}")
    if isinstance(value, list):
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            found.append(f"{where}: more than {schema['maxItems']} items")
        each = schema.get("items")
        if isinstance(each, dict):
            for i, x in enumerate(value):
                found += problems(x, each, f"{at}/{i}")
    if isinstance(value, dict):
        found += [f"{where}: {json.dumps(k)} is required" for k in schema.get("required", ())
                  if k not in value]
        props = schema.get("properties", {})
        rest = schema.get("additionalProperties", True)
        for k, x in value.items():
            if k in props:
                found += problems(x, props[k], f"{at}/{k}")
            elif rest is False:
                found.append(f"{where}: {json.dumps(k)} is not a key of this record")
            elif isinstance(rest, dict):
                found += problems(x, rest, f"{at}/{k}")
    return found


def validate(record: Any) -> list[str]:
    """Schema errors of one record against the newest pinned minor ([]: valid)."""
    sid = record.get("schema") if isinstance(record, dict) else None
    schema = SCHEMAS.get(_name(sid)) if isinstance(sid, str) else None
    if schema is None or schema.get("$id") != sid:
        return [f"schema: unknown {json.dumps(sid)}"]
    return problems(record, schema)


# --- plan hashes --------------------------------------------------------------------------

def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def plan_hashes(plan: dict[str, Any]) -> set[str]:
    """The hashes a prereg's `sha256` may hold for `plan`: the SHA-256 of its canonical JSON (any
    emitter) or of its sorted-key compact JSON (what RunLab writes)."""
    body = {k: v for k, v in plan.items() if k != "sha256"}
    out = {_sha(json.dumps(body, sort_keys=True, separators=(",", ":")))}
    try:
        out.add(_sha(jcs(body)))
    except (TypeError, ValueError):
        pass
    return out


# --- check --------------------------------------------------------------------------------

def _no_constant(token: str) -> Any:
    raise ValueError(f"{token} is not JSON")


def _sealed(record: dict[str, Any]) -> bool:
    try:
        return digest(record) == record["digest"]
    except (TypeError, ValueError, RecursionError):
        return False


def check(text: str) -> dict[str, Any]:
    """Every rule of spec 1.x against one file's text, by the minor its header names. `ok` is
    False on any error; warnings fail only a strict check."""
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    def note(into: list[dict[str, Any]], line: int, rec: Any, rule: str, message: str) -> None:
        rid = (rec["id"] if "id" in rec else rec.get("src", "")) if isinstance(rec, dict) else ""
        into.append({"line": line, "id": rid, "rule": rule, "message": message})

    rows: list[tuple[int, dict[str, Any]]] = []
    for no, raw in enumerate(text.split("\n"), 1):   # \n ends a line; \r before it is space
        if not raw.strip():
            continue
        try:
            rec = json.loads(raw, parse_constant=_no_constant)
        except (ValueError, RecursionError) as exc:
            note(errors, no, None, "json", f"not JSON: {exc}")
            continue
        if isinstance(rec, dict):
            rows.append((no, rec))
        else:
            note(errors, no, None, "json", f"a JSON {_kind(rec)}, not an object")

    first = rows[0][1] if rows else {}
    head = first if first.get("schema") == HEADER else None
    spec = head.get("spec") if head is not None else None
    named = SCHEMA_NAME.fullmatch(str(first.get("schema")))
    refused = bool(named and named[1] == "format" and named[2] != "1") or bool(
        isinstance(spec, str) and ANY_SPEC.fullmatch(spec) and spec.split(".")[0] != "1")
    if refused:
        note(errors, rows[0][0], first, "major", f"{first.get('schema')} spec {spec or '?'}: "
             "this checker reads major 1 only, so nothing else was checked")
        rows = []
    hit = MINOR_OF.fullmatch(spec) if isinstance(spec, str) else None
    minor = int(hit[1]) if hit else None
    newer = minor is not None and minor > TOP
    skipped: set[int] = set()

    for no, rec in rows:
        sid = rec.get("schema")
        named = SCHEMA_NAME.fullmatch(sid) if isinstance(sid, str) else None
        name = named[1] if named else ""
        props = SCHEMAS[name].get("properties", {}) if name in SCHEMAS else {}
        if named and named[2] != "1":
            note(errors, no, rec, "major", f"{sid}: this checker reads v1 records only")
            skipped.add(no)
        elif named and newer and not props:
            note(warnings, no, rec, "newer", f"{sid} is not a record of spec {SPEC} (the file "
                 f"says {spec}), so it was skipped")
            skipped.add(no)
        else:
            later = [k for k in rec if k not in props] if newer and props else []
            if later:
                note(warnings, no, rec, "newer", f"{', '.join(map(json.dumps, later))}: not in "
                     f"spec {SPEC} (the file says {spec}), so ignored")
            for msg in validate({k: v for k, v in rec.items() if k not in later}):
                note(errors, no, rec, "schema", msg)
            if minor is not None and not newer and props:
                for item in [name] + [f"{name}.{k}" for k in rec if k in props]:
                    if since(item) > minor:
                        note(errors, no, rec, "spec", f"{json.dumps(item)} came in spec "
                             f"1.{since(item)}, but the header says {spec}")
            for k in rec:
                if isinstance(props.get(k), dict) and props[k].get("deprecated") is True:
                    note(warnings, no, rec, "deprecated", f"{json.dumps(k)} is deprecated: "
                         f"{props[k].get('description') or 'read until spec 2.0'}")
        if isinstance(rec.get("digest"), str) and not _sealed(rec):
            note(errors, no, rec, "digest", "the digest is not the SHA-256 of this record's "
                 "canonical JSON: the record changed after it was sealed")

    if head is None and not refused:
        errors.append({"line": rows[0][0] if rows else 1, "id": "", "rule": "header",
                       "message": f"the first record is not a {HEADER} header"})
    body = [(no, rec) for no, rec in rows if rec is not head]
    counts = dict(sorted(Counter(str(rec.get("schema")) for _, rec in body).items()))
    project = head.get("project") if head is not None else None
    if head is not None and not refused and head.get("counts") != counts:
        errors.append({"line": rows[0][0], "id": "", "rule": "counts", "message": "the header "
                       f"counts {json.dumps(head.get('counts'))}, the file holds "
                       f"{json.dumps(counts)}"})

    body = [(no, rec) for no, rec in body if no not in skipped]
    ids = {rec["id"] for _, rec in body if isinstance(rec.get("id"), str)}
    measured = {(rec["experiment"], rec["metric"]) for _, rec in body
                if rec.get("schema") == RESULT and isinstance(rec.get("experiment"), str)
                and isinstance(rec.get("metric"), str)}
    seen: set[str] = set()
    for no, rec in body:
        sid = rec.get("schema")
        if sid == HEADER:
            note(errors, no, rec, "header", "a second header")
            continue
        if project is not None and rec.get("project") != project:
            note(errors, no, rec, "project", f"project {json.dumps(rec.get('project'))}, but the "
                 f"header's is {json.dumps(project)}")
        edge = sid == LINEAGE
        key = json.dumps([rec.get("src"), rec.get("dst"), rec.get("relation")] if edge
                         else rec.get("id"), sort_keys=True)
        if key in seen:
            note(errors, no, rec, "duplicate", "this edge is in the file twice" if edge
                 else "this id is in the file twice")
        seen.add(key)
        if sid == RESULT:
            if (rec.get("value") is None) != ("nonfinite" in rec):
                note(errors, no, rec, "nonfinite", "value must be null when, and only when, "
                     "nonfinite says why")
        elif sid == PREREG and isinstance(rec.get("plan"), dict):
            sha = rec.get("sha256")
            if not isinstance(sha, str) or sha not in plan_hashes(rec["plan"]):
                note(errors, no, rec, "plan_hash", "sha256 is not this plan's hash: the plan "
                     "was edited after it was registered")
        elif sid == VERDICT:
            extra = rec.get("extra")
            again = [k for k in TYPED if k in extra] if isinstance(extra, dict) else []
            if again:
                note(errors, no, rec, "extra", f"extra repeats the verdict's own {again}")
            for arm in (rec.get("a"), rec.get("b")):
                metric = rec.get("metric")
                if isinstance(arm, str) and isinstance(metric, str) and (
                        (arm, metric) not in measured):
                    note(warnings, no, rec, "arm", f"the file has no RESULT of arm "
                         f"{json.dumps(arm)} on {json.dumps(metric)}")
        elif edge:
            for end in (rec.get("src"), rec.get("dst")):
                if isinstance(end, str) and end.split(":")[0] in ENDS and end not in ids:
                    note(warnings, no, rec, "lineage_end", f"{end} is not in the file")

    return {"ok": not errors, "project": project,
            "emitter": head.get("emitter") if head is not None else None, "spec": spec,
            "records": sum(counts.values()), "counts": counts, "errors": errors,
            "warnings": warnings}


# --- command line --------------------------------------------------------------------------

def _read(path: str) -> str:
    if path == "-":
        return sys.stdin.buffer.read().decode("utf-8")
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def main(argv: Sequence[str], prog: str = "runlab") -> int:
    """`runlab format check FILE [--json] [--strict]`: 0 conforms, 1 does not, 2 unreadable."""
    ap = Parser(
        given=argv, prog=f"{prog} format check", description="Check an open-format file (runlab.format/v1) "
        "by every conformance rule of spec 1.x, on this machine with no sign-in. Exit 0: it "
        "conforms; 1: it does not (any error, or with --strict any warning); 2: unreadable.")
    ap.add_argument("file", help="the file to check, or - for standard input")
    ap.add_argument("--json", action="store_true", help="print the answer as JSON")
    ap.add_argument("--strict", action="store_true", help="fail on warnings too")
    args = ap.parse_args(argv)
    try:
        out = check(_read(args.file))
    except (OSError, UnicodeDecodeError) as exc:
        print(f"error: {_printable(str(exc))}", file=sys.stderr)
        return 2
    passed = out["ok"] and not (args.strict and out["warnings"])
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        # the ids and messages quote the file, which someone else may have written
        for line in report(out, "stdin" if args.file == "-" else args.file, passed):
            print(_printable(line))
    return 0 if passed else 1


def report(out: dict[str, Any], where: str, passed: bool) -> list[str]:
    """The answer for a person: the verdict line, then one line per problem."""
    held = ", ".join(f"{n} {k}" for k, n in out["counts"].items()) or "no records"
    lines = [f"{where}: {'conforms' if passed else 'does not conform'} to runlab.format spec "
             f"{out['spec'] or '?'} ({held}; {len(out['errors'])} errors, "
             f"{len(out['warnings'])} warnings)"]
    for kind, issues in (("error", out["errors"]), ("warning", out["warnings"])):
        for i in issues:
            rid = f" {i['id']}" if i["id"] not in ("", None) else ""
            lines.append(f"  line {i['line']}{rid}: {kind} [{i['rule']}] {i['message']}")
    return lines
