"""`runlab-client mcp`: RunLab's verdict tools for your coding agent, over MCP.

Your agent's MCP client (Claude Code, Codex, Cursor, VS Code, ...) starts it as a subprocess
and talks to it over stdio. Every tool is one request to the public API (openapi.json), sent
with your own sign-in (`runlab-client login`, the `login` tool, or RUNLAB_TOKEN / RUNLAB_URL),
so the agent can read and write exactly what you can, nothing more. Nothing trains on your
machine: seeds run where you run `runlab-client worker`; `import_from` only reads the runs you
already logged (W&B, MLflow, a CSV file) with your own tracker sign-in.

    pip install -U 'runlab-client[mcp]'     # the official MCP Python SDK
    claude mcp add runlab -- runlab-client mcp

`--read-only` serves only the tools that read, and `login`. Answers are compact JSON, cut at
60,000 characters. The prompt `did_it_help` (in Claude Code: `/mcp__runlab__did_it_help`)
walks the agent through the whole test. RunLab counts the verdicts asked for here under the
surface `mcp-client`.
"""

import inspect
import json
import os
import re
import shlex
import threading
import time
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, Literal, cast

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import Field

from . import RunLab, RunLabError, __version__, config_dir, login, saved_login

SURFACE = "mcp-client"           # how RunLab counts the verdicts asked for here
MAX_GROUPS = 10                  # most past answers one evidence call hands to the agent
MAX_CHARS = 60_000               # longest answer handed to the agent
FIRST_MARK = "mcp-first-verdict"   # in config_dir(): this machine already had a first verdict
LINK_WAIT_S = 60                 # longest wait for RunLab to hand out a sign-in link

GUIDE_READ = (
    "RunLab says whether a change (arm a) beat its baseline (arm b) on a metric, from the "
    "seeds recorded for both. Read past verdicts with research_verdicts and get_verdict, "
    "running or finished seed studies with study_status, what is started and unfinished with "
    "open_work (go on with it instead of planning it again), and before you write results up, "
    "report: which verdicts may be quoted and which not, and why. A verdict's safe_claim is "
    "the sentence to write, do_not_claim what it does not support, next_step what to do now. "
    "evidence says what past studies found: look before you plan one. sanity checks one "
    "short run's log before you pay for its seeds. whoami checks the "
    "sign-in; when a tool says this machine is not signed in, call login and show the user "
    "the lines it returns (a link and a code to approve), then call login again. Answers "
    "are compact JSON.")
GUIDE_WRITE = (
    " Runs already logged (W&B, MLflow, a CSV file, a results table) go in with import_from "
    "or import_runs, and compare judges them at once. To test a change yourself: plan_study "
    "before any seed runs (it fixes n_max and the "
    "stopping rule), run the seeds, send their `RESULT: <arm> <metric>=<value> seed=<n>` "
    "lines with record_results, then compare. Write its safe_claim, never its do_not_claim, "
    "and do its next_step. To hand the seeds "
    "to this machine instead, start_worker_study returns the `runlab-client worker` command "
    "to run, which stops itself once the test decides or the dollar cap would be passed. "
    "For two eval runs scored item by item (benchmarks, LLM-judged answers), compare_evals "
    "pairs the items and tests them in one call. To have RunLab plan and price a whole study "
    "under a dollar cap, file_request; show the user the quote, and call start_request only "
    "once they approve the cap.")

Project = Annotated[str, Field(min_length=1, max_length=200, description="Research project")]
AnyProject = Annotated[str, Field(max_length=200,
                                  description="Only this project (empty: every project)")]
ArmName = Annotated[str, Field(min_length=1, max_length=200)]
Better = Literal["auto", "higher", "lower"]
Scale = Literal["auto", "raw", "log", "logit", "rank"]
Limit = Annotated[int, Field(ge=1, le=500)]
Metrics = Annotated[list[ArmName], Field(min_length=1, max_length=50,
                                         description="The metric names (columns) to store")]
Usd = Annotated[float, Field(gt=0, le=100_000)]
Placeholders = Annotated[dict[str, str | int | float] | None, Field(
    description='Values for the command\'s {placeholders}, both arms, e.g. {"lr": 0.001}')]
EvalRows = Annotated[list[dict[str, Any]], Field(min_length=1, max_length=20_000, description=(
    "One row per scored answer, {\"item\": \"q1\", \"value\": 1}; value is a number, "
    "true / false or C / I. Optional per row: task, metric, cluster (items sharing a passage), "
    "seed (a repeat), fmt (prompt format), judge (the model that scored it). With another "
    "source: that platform's experiment records as it returns them"))]
PerArm = Annotated[dict[str, dict[str, str | int | float]] | None, Field(
    description='Per-arm placeholder values, keyed by arm: {"mixup": {"alpha": 0.2}}')]


def _plain(reply: object) -> dict[str, Any]:
    """A typed reply as the plain object it is: a tool's output schema comes from its return
    annotation, and a tool may add fields to the reply."""
    return cast("dict[str, Any]", reply)


def compact(obj: Any, limit: int = MAX_CHARS) -> str:
    """`obj` as JSON without spaces; past `limit` characters, cut with a marker that says so."""
    text = json.dumps(obj, separators=(",", ":"), sort_keys=True, default=str)
    if len(text) <= limit:
        return text
    return text[:limit] + f'..."[cut at {limit} of {len(text)} characters]"'


def _origin(uri: str) -> tuple[str, str, int] | None:
    """An http(s) URI's (scheme, host, port), or None for any other URI or a bad port."""
    try:
        u = urllib.parse.urlsplit(uri)
        if u.scheme.lower() in ("http", "https") and u.hostname:
            return (u.scheme.lower(), u.hostname.lower(),
                    u.port or (443 if u.scheme.lower() == "https" else 80))
    except ValueError:
        pass
    return None


def _local_store(uri: str) -> bool:
    """`uri` names an MLflow store on this machine: a path (`./mlruns`, `/data/mlruns`,
    `C:\\runs`), or `file:` / `sqlite:` with no host. A bare word (`databricks`) is MLflow's
    name for a remote store, not a path."""
    if re.match(r"[A-Za-z]:[\\/]", uri):
        return True
    u = urllib.parse.urlsplit(uri)
    if not u.scheme:          # `//host/share` is a network share (UNC on Windows), not local
        return not u.netloc and uri.startswith(("/", ".", "~"))
    return u.scheme.lower() in ("file", "sqlite") and u.netloc in ("", "localhost")


def mlflow_uri(uri: str) -> str:
    """`uri` when import_from may read MLflow there: MLflow's own setting (""), a store on
    this machine, or the tracking URI MLFLOW_TRACKING_URI names (the same URI, or for
    http(s) the same scheme, host and port). MLflow's client sends MLFLOW_TRACKING_TOKEN, or
    its username and password, to whatever URI it is given, so the agent that names one never
    chooses where they go. Else ValueError, which names neither the variable's value nor the
    credentials."""
    env = os.environ.get("MLFLOW_TRACKING_URI", "").strip()
    if not uri or _local_store(uri) or (env and uri.rstrip("/") == env.rstrip("/")):
        return uri
    if env and _origin(uri) is not None and _origin(uri) == _origin(env):
        return uri
    raise ValueError(
        f"tracking_uri {uri[:200]!r} refused: import_from reads MLflow only at the URI "
        "MLFLOW_TRACKING_URI names or from a store on this machine (./mlruns, "
        "file:///path, sqlite:///mlflow.db), since MLflow sends your MLflow credentials to the "
        "URI it is given. To read MLflow elsewhere, set MLFLOW_TRACKING_URI in the environment "
        "of `runlab-client mcp` and restart it.")


def explain(exc: RunLabError) -> str:
    """The tool error an agent sees: RunLab's own message, plus the fix when it is sign-in."""
    if exc.status == 401:
        return (f"{exc}. Sign in: call the login tool and show the user what it returns (or "
                "run `runlab-client login` on this machine, or set RUNLAB_TOKEN, then restart "
                "`runlab-client mcp`).")
    if exc.status == 0:
        return f"{exc}. Check RUNLAB_URL and this machine's network."
    return str(exc)


class SignIn:
    """One `login` (the function `runlab-client login` runs) on a thread of its own, so the
    tool can answer with the link and the code while the sign-in waits for the approval."""

    def __init__(self, url: str) -> None:
        self.lines: list[str] = []         # what login says to the user, for the agent to show
        self.shown = threading.Event()     # the link and the code are in `lines`
        self.done = threading.Event()
        self.error: BaseException | None = None
        threading.Thread(target=self._run, args=(url,), name="runlab-login",
                         daemon=True).start()

    def _say(self, line: str) -> None:
        # login's last line before it waits ("Waiting for you to approve ... (Ctrl-C to
        # stop)") is for a terminal: here it only marks that the link and code are out
        if line.startswith("Waiting for you"):
            self.shown.set()
        else:
            self.lines.append(line)

    def _run(self, url: str) -> None:
        try:
            login(url, show=self._say)
        except BaseException as exc:  # noqa: BLE001 - handed to the next login call
            self.error = exc
        finally:
            self.done.set()
            self.shown.set()


class Tools:
    """The tools, each one public API call through `rl`. compare also reports this process's
    first verdict: seconds since `started` (the process's start) go with each compare until
    one returns a verdict that is not refused."""

    def __init__(self, rl: RunLab, started: float | None = None) -> None:
        self.rl = rl
        self.started = time.monotonic() if started is None else started
        self.timed = False
        self.signin: SignIn | None = None
        self.cmds: dict[str, str] = {}     # request id -> the command filed with it here
        self.lock = threading.Lock()       # one sign-in at a time

    # ---------------------------------------------------------------- read
    def whoami(self) -> dict[str, Any]:
        """Who these tools are signed in as (name, role) and the RunLab they talk to."""
        return {**self.rl.me(), "url": self.rl.url}

    def research_verdicts(self, project: AnyProject = "", limit: Limit = 20,
                          recheck: bool = False) -> dict[str, Any]:
        """Recorded verdicts, newest first: arms, metric, the test's p, CI and effect, and the
        verdict in words. recheck=true judges each pair again on today's results; `stale`
        marks the ones whose call changed."""
        return _plain(self.rl.verdicts(project, limit, recheck))

    def get_verdict(self, verdict_id: Annotated[int, Field(ge=1, le=10**12)]
                    ) -> dict[str, Any]:
        """One verdict in full: each seed's value per arm, the difference worked out again,
        and whether it still holds on today's results."""
        return _plain(self.rl.verdict(verdict_id))

    def report(self, project: Project, arm: Annotated[str, Field(
            max_length=200, description="Only claims about this arm")] = "",
               metric: Annotated[str, Field(max_length=200, description="Only this metric")
                                 ] = "",
               q: Annotated[float, Field(gt=0, lt=1, description="False discovery rate")
                            ] = 0.05) -> dict[str, Any]:
        """Before writing results up: which of the project's verdicts may be quoted once the
        number of comparisons is accounted for (Benjamini-Hochberg at q), each with the text
        to quote, or why it may not be."""
        return _plain(self.rl.report(project, arm=arm, metric=metric, q=q))

    def study_status(self, study_id: Annotated[str, Field(
            max_length=64, description="A study id, st_... (empty: list the newest)")] = "",
                     project: AnyProject = "", limit: Limit = 20) -> dict[str, Any]:
        """One seed study (state, pairs run, decision, winner, dollars spent), or the newest
        studies when no id is given."""
        if study_id:
            return _plain(self.rl.study(study_id))
        return {"studies": self.rl.studies(project, limit)}

    def open_work(self, project: AnyProject = "", limit: Limit = 20) -> dict[str, Any]:
        """What was started and not finished: plans without a verdict, running studies, open
        requests, each with its next step. Look here before planning a study."""
        return _plain(self.rl.open_work(project, limit))

    def sanity(self, log: Annotated[str, Field(min_length=1, max_length=1_000_000, description=(
            "One short run's printed output, a metric per line or step: 'step 10 loss 0.52 "
            "val_acc 0.81' or JSON lines"))],
               metric: Annotated[str, Field(max_length=200, description=(
                   "The training loss that must fall"))] = "loss",
               classes: Annotated[int, Field(ge=0, description=(
                   "Classes, to check the first loss against ln(classes) (0: skip)"))] = 0,
               val_metric: Annotated[str, Field(max_length=200, description=(
                   "The held-out metric, e.g. val_acc"))] = "",
               train_metric: Annotated[str, Field(max_length=200)] = "",
               shuffled_log: Annotated[str, Field(max_length=1_000_000, description=(
                   "The same run with its labels shuffled: learning them too means leakage"
               ))] = "",
               baseline: Annotated[float | None, Field(description=(
                   "The trivial predictor's val_metric (majority class, mean)"))] = None,
               code: Annotated[str, Field(max_length=200_000, description=(
                   "The training code, scanned for leakage and silent PyTorch bugs"))] = "",
               overfit: Annotated[bool, Field(description=(
                   "The run trained on one small batch: its loss must reach near zero"))] = False,
               ) -> dict[str, Any]:
        """Check one short training run before you pay for its seeds: ok, and one check each
        for a flat or diverging loss, a wrong first loss, leakage and silent bugs (pass, warn
        or fail, with why). ok false: fix the run first. Runs and stores no code."""
        return _plain(self.rl.sanity(
            log, metric=metric, classes=classes, val_metric=val_metric,
            train_metric=train_metric, shuffled_log=shuffled_log, baseline=baseline, code=code,
            overfit=overfit, surface=SURFACE))

    def evidence(self, method: Annotated[str, Field(max_length=200, description=(
            "The change asked about, e.g. label smoothing (prior and history need one)"))] = "",
                 on: Annotated[str, Field(max_length=200, description=(
                     "A task or dataset, e.g. cifar10"))] = "",
                 view: Annotated[Literal["answers", "prior", "next", "history"], Field(
                     description="answers: what past studies found; prior: the gain a new study "
                     "should expect and the seeds it needs; next: the open questions most worth "
                     "a study; history: how the answer changed")] = "answers",
                 baseline: Annotated[str, Field(max_length=200)] = "",
                 metric: Annotated[str, Field(max_length=200)] = "",
                 project: AnyProject = "",
                 questions: Annotated[list[str] | None, Field(max_length=100, description=(
                     "Many methods in one call (answers only, without method): lines like "
                     "'mixup vs plain on cifar10 / acc'; vs, on and / are optional"))] = None,
                 ) -> dict[str, Any]:
        """What the studies recorded so far say about a method, before you plan another: a
        replicated answer may make yours unnecessary, a reported_only one says why to run it.
        next and history rank and replay the same evidence."""
        if questions:
            if view != "answers" or any(x.strip() for x in (method, on, baseline, metric)):
                raise ValueError("questions goes with view=answers and project only")
            return _plain(self.rl.evidence_batch(questions, project=project))
        if view in ("prior", "history") and not method.strip():
            raise ValueError(f"view={view} needs a method")
        if view == "prior":
            return _plain(self.rl.evidence_prior(method=method, on=on, baseline=baseline,
                                                 metric=metric, project=project))
        if view == "next":
            return _plain(self.rl.evidence_next(method=method, on=on, baseline=baseline,
                                                metric=metric, project=project))
        if view == "history":
            return _plain(self.rl.evidence_history(method=method, on=on, baseline=baseline,
                                                   metric=metric, project=project))
        d = _plain(self.rl.evidence(method=method, on=on, baseline=baseline,
                                    metric=metric, project=project))
        groups = d.get("groups")
        if isinstance(groups, list) and len(groups) > MAX_GROUPS:
            d = {**d, "groups": groups[:MAX_GROUPS], "more_groups": len(groups) - MAX_GROUPS}
        return d

    def request_status(self, request_id: Annotated[str, Field(
            max_length=64, description="A request id (empty: list the newest)")] = "",
                       project: AnyProject = "", limit: Limit = 20) -> dict[str, Any]:
        """One research request (state, quote, plan, study, decision), or the newest when no
        id is given."""
        if request_id:
            return _plain(self.rl.research_request(request_id))
        return {"requests": self.rl.research_requests(project, limit)}

    # ------------------------------------------------------------- sign-in
    def login(self, wait: Annotated[int, Field(ge=0, le=60, description=(
            "Seconds to wait for the user's approval of a sign-in already started"))] = 20
              ) -> dict[str, Any]:
        """Sign this machine in to RunLab with GitHub, without a terminal. The first call
        returns `tell_user`: a link and a code; show them to the user, who opens the link on
        any device, checks the code, signs in and approves. Call login again to finish (it
        waits up to `wait` seconds): the key is saved on this machine as `runlab-client login`
        saves it, never shown, and every tool then uses it. Already signed in: who, as whoami
        says."""
        with self.lock:
            s = self.signin
            if s is None:
                if self.rl.token:
                    try:
                        return {"signed_in": True, **self.whoami()}
                    except RunLabError as exc:
                        if exc.status != 401:
                            raise
                s = self.signin = SignIn(self.rl.url)
                s.shown.wait(LINK_WAIT_S)
            else:
                s.done.wait(wait)
            if not s.done.is_set():
                return {"signed_in": False, "tell_user": list(s.lines), "next": (
                    "Show tell_user to the user; once they approved in the browser, call "
                    "login again.")}
            self.signin = None
            if isinstance(s.error, RunLabError):
                raise ToolError(f"The sign-in did not finish: {s.error}. Call login again "
                                "for a new link.")
            if s.error is not None:
                raise s.error
            self.rl.token = saved_login()[1]
            return {"signed_in": True, **self.whoami()}

    # --------------------------------------------------------------- write
    def plan_study(self, project: Project, a: ArmName, b: ArmName, metric: ArmName,
                   hypothesis: Annotated[str, Field(min_length=1, max_length=2000)],
                   n_max: Annotated[int, Field(ge=2, le=1000,
                                               description="Most seeds per arm")],
                   n_min: Annotated[int | None, Field(ge=2, le=1000)] = None,
                   better: Better = "auto",
                   stopping: Literal["msprt", "fixed"] = "msprt",
                   scale: Scale = "auto",
                   rope: Annotated[float | None, Field(
                       ge=0, description="Smallest difference that matters, in metric units"
                   )] = None,
                   margin_pct: Annotated[float | None, Field(
                       gt=0, description="Equivalence margin as % of baseline (log scale)"
                   )] = None,
                   alpha: Annotated[float, Field(gt=0, lt=0.5)] = 0.05,
                   amend: Annotated[str, Field(max_length=500, description=(
                       "Why an earlier plan for these arms changes (needed to replace it)"))
                                    ] = "") -> dict[str, Any]:
        """Pre-register the test of change a against baseline b on metric, before any seed
        runs: the hypothesis, at most n_max seeds per arm, stopping rule (msprt stops as soon
        as the evidence decides), and scale (auto uses log for latency/cost/perplexity/memory/
        throughput, else raw). Returns the plan and a power check; compare later holds the
        verdict to it. Sending the same plan again returns the stored one."""
        return _plain(self.rl.plan(
            project, a, b, metric, hypothesis, n_max, better=better, stopping=stopping,
            scale=scale, alpha=alpha, n_min=n_min, rope=rope, margin_pct=margin_pct,
            amend=amend or None))

    def record_results(self, project: Project, results: Annotated[str, Field(
            min_length=1, max_length=4_000_000,
            description="Text holding `RESULT: <arm> <metric>=<value> seed=<n>` lines, e.g. "
                        "a training log; other lines are skipped")]) -> dict[str, Any]:
        """Store seed results, one `RESULT: <arm> <metric>=<value> seed=<n>` line per seed
        and metric (`RESULT: new acc=0.912 seed=3`). Lines RunLab already holds are not
        stored twice (`already`)."""
        return _plain(self.rl.record(project, results))

    def import_runs(self, project: Project, rows: Annotated[list[dict[str, Any]], Field(
            min_length=1, max_length=10_000, description=(
                "One object per run: its arm, its seed, each metric; every other key is a "
                "param, e.g. {\"experiment\": \"lora\", \"seed\": 0, \"acc\": 0.91, "
                "\"lr\": 0.0003}"))],
                    metrics: Metrics,
                    experiment: Annotated[str, Field(min_length=1, max_length=200, description=(
                        "The key that names each run's arm"))] = "experiment",
                    seed: Annotated[str, Field(min_length=1, max_length=200, description=(
                        "The key that names each run's seed"))] = "seed",
                    source: Annotated[str, Field(max_length=200, description=(
                        "Where the runs came from: wandb, mlflow, ... (default api)"))] = ""
                    ) -> dict[str, Any]:
        """Store a run table already in hand (a DataFrame's records, a tracker export, a
        results table in the repo), one object per run: pipeline step 1, so compare can judge
        runs you already have before any new seed runs. At most 10,000 rows (2 MiB) a call;
        the same rows sent again store nothing twice. Returns runs, added, skipped (already
        stored), diverged (NaN / inf values) and experiments (the arms)."""
        return _plain(self.rl.import_runs(project, rows, metrics, arm=experiment,
                                          seed=seed, source=source or None))

    def import_from(self, source: Annotated[str, Field(
            min_length=1, max_length=2000, description=(
                "wandb://ENTITY/PROJECT, mlflow://EXPERIMENT, or the path of a .csv file on "
                "this machine (absolute is safest)"))],
                    project: Project, metrics: Metrics,
                    arm: Annotated[str, Field(max_length=200, description=(
                        "The run setting that names each run's arm (default: the tracker's "
                        "group or run name; CSV: its experiment, arm or method column)"))] = "",
                    tracking_uri: Annotated[str, Field(max_length=2000, description=(
                        "MLflow's tracking URI: a store on this machine, or the one "
                        "MLFLOW_TRACKING_URI names (default: MLflow's own setting)"))] = "",
                    include_unfinished: bool = False) -> dict[str, Any]:
        """Runs already logged in W&B, MLflow or a CSV file, read on this machine with your own
        tracker sign-in and stored as import_runs stores them (`runlab import`): pipeline step
        1. Reading W&B or MLflow needs its client (extras `wandb`, `mlflow`). Runs that did not
        finish are left out unless include_unfinished. Returns the summed counts, unfinished
        (runs not sent, per arm and state), left_out and next (how to record the next runs as
        they finish)."""
        file = Path(source)
        if "://" not in source and file.exists() and not file.is_file():
            # the agent picks the path: opening a named pipe waits until something writes to it
            raise ValueError(f"{source}: not a regular file")
        return self.rl.import_from(source, project, metrics, arm=arm or None,
                                   tracking_uri=mlflow_uri(tracking_uri),
                                   include_unfinished=include_unfinished)

    def compare(self, project: Project, a: ArmName, b: ArmName, metric: ArmName,
                better: Better = "auto",
                alpha: Annotated[float, Field(gt=0, lt=0.5)] = 0.05,
                margin: Annotated[float | None, Field(
                    ge=0, description="Equivalence / non-inferiority margin in metric units"
                )] = None,
                margin_pct: Annotated[float | None, Field(
                    gt=0, description="Equivalence margin as % of baseline (log scale)"
                )] = None) -> dict[str, Any]:
        """Did change a beat baseline b on metric? RunLab's verdict on the recorded seeds:
        a_better, b_better, no_detectable_difference, equivalent, non_inferior, insufficient
        (record more seeds) or refused (a gate or the plan says no, and why), with p, CI and
        minimum detectable effect. Write its safe_claim, never its do_not_claim, and do its
        next_step. Each call is recorded and counts as a look at the data."""
        body: dict[str, Any] = {"project": project, "a": a, "b": b, "metric": metric,
                                "better": better, "alpha": alpha, "surface": SURFACE}
        if margin is not None:
            body["margin"] = margin
        if margin_pct is not None:
            body["margin_pct"] = margin_pct
        if not self.timed:
            body["first_verdict_seconds"] = round(time.monotonic() - self.started, 3)
            body["first_on_install"] = not (config_dir() / FIRST_MARK).exists()
        out = _plain(self.rl.request("POST", "/research/compare", body, retry=True))
        if not self.timed and out.get("verdict") not in (None, "refused"):
            self.timed = True
            _mark(FIRST_MARK)
        return out

    def compare_evals(self, project: Project, a: EvalRows, b: EvalRows,
                      source: Literal["items", "braintrust", "langfuse", "langsmith"] = "items",
                      better: Literal["higher", "lower"] = "higher",
                      alpha: Annotated[float, Field(gt=0, lt=0.5)] = 0.05,
                      metrics: Annotated[list[str] | None, Field(
                          description="Only these metrics (default: every one both scored)")
                                         ] = None,
                      over: Literal["items", "formats"] = "items") -> dict[str, Any]:
        """Did eval run a beat eval run b, item by item? Pairs the items both runs scored and
        tests each (task, metric): McNemar's exact test on 0/1 scores, else a paired t-test,
        Holm-adjusted across rows. verdict: a_better, b_better, mixed, no_detectable_difference,
        insufficient (fewer than 2 shared items) or refused (an LLM judge's agreement with human
        labels is below the floor), with each row's numbers, and safe_claim, do_not_claim and
        next_step as compare gives. Each call is recorded. over=formats asks whether it holds
        over new prompt formats (fmt)."""
        body: dict[str, Any] = {"project": project, "a": a, "b": b, "source": source,
                                "better": better, "alpha": alpha, "over": over,
                                "surface": SURFACE}
        if metrics:
            body["metrics"] = metrics
        return _plain(self.rl.request("POST", "/research/evals/compare", body, retry=True))

    def start_worker_study(self, project: Project, a: ArmName, b: ArmName, metric: ArmName,
                           max_usd: Usd, usd_per_hour: Annotated[float, Field(
                               ge=0, le=10_000,
                               description="What an hour of this machine costs")],
                           cmd: Annotated[str, Field(max_length=2000, description=(
                               "The training command, with {arm} and {seed} (and params) as "
                               "placeholders; it prints <metric>=<value>"))] = "",
                           params: Placeholders = None, arm_params: PerArm = None
                           ) -> dict[str, Any]:
        """Start a seed study whose seed pairs run on this machine, for a comparison already
        planned with plan_study. It stops at the plan's sequential test, at n_max, or before
        a pair would pass max_usd (each pair's run time charged at usd_per_hour). This tool
        runs nothing: `run` is the shell command that does; follow it with study_status."""
        st = self.rl.start_worker_study(project, a, b, metric, max_usd, usd_per_hour,
                                        params=params, arm_params=arm_params)
        line = (f"runlab-client worker --study {shlex.quote(str(st.get('id')))} --cmd "
                + shlex.quote(cmd or "<your training command, with {arm} and {seed}>"))
        return {**st, "run": line}

    def file_request(self, project: Project, change: ArmName, baseline: ArmName,
                     metric: ArmName, max_usd: Usd, hours_per_run: Annotated[float, Field(
                         gt=0, le=10_000, description="Hours one seed of one arm takes")],
                     command: Annotated[str, Field(max_length=200, description=(
                         "On RunLab's machines: the name of a training command it has"))] = "",
                     cmd: Annotated[str, Field(max_length=2000, description=(
                         "On this machine: the training command, with {arm} and {seed}"))] = "",
                     usd_per_hour: Annotated[float | None, Field(ge=0, le=10_000, description=(
                         "With cmd: what an hour of this machine costs"))] = None,
                     effect: Annotated[float | None, Field(description=(
                         "The smallest gain worth finding, in the metric's unit"))] = None,
                     sd: Annotated[float | None, Field(ge=0, description=(
                         "The metric's seed-to-seed spread, if known"))] = None,
                     hypothesis: Annotated[str, Field(max_length=2000)] = "") -> dict[str, Any]:
        """Price a whole study before it runs: the seeds max_usd buys, the expected cost and
        the chance of an answer. Runs nothing and spends nothing. Show the user `quote` and
        max_usd, and call start_request only once they say yes."""
        r = self.rl.file_request(project, change, baseline, metric, max_usd, hours_per_run,
                                 command=command or None, cmd=cmd or None,
                                 usd_per_hour=usd_per_hour, effect=effect, sd=sd,
                                 hypothesis=hypothesis or None)
        self.cmds[str(r.get("id"))] = cmd
        return {**r, "ask_user": ask_user(_plain(r))}

    def start_request(self, request_id: Annotated[str, Field(min_length=1, max_length=64)],
                      approved_usd: Annotated[float, Field(gt=0, le=100_000, description=(
                          "The dollar cap the user approved for this request; ask them, never "
                          "fill it in yourself. It must equal the request's max_usd"))],
                      anyway: Annotated[bool, Field(description=(
                          "Run it though the quote says an answer is unlikely (the user's "
                          "choice)"))] = False) -> dict[str, Any]:
        """Register a quoted request's plan and start its study, after the user approved its
        cap. A request filed with `cmd` runs on this machine: run the `run` command it
        returns. Follow it with request_status."""
        r = self.rl.research_request(request_id)
        req = r.get("request") or {}
        cap = float(req.get("max_usd") or 0)
        if abs(cap - approved_usd) > 0.005:
            raise ValueError(f"the user approved ${approved_usd:,.2f}, but this request may "
                             f"spend up to ${cap:,.2f}: ask them about that cap, or file a new "
                             f"request with max_usd={approved_usd:g}")
        if r.get("state") == "quoted":
            if not anyway and (r.get("quote") or {}).get("status") == "unlikely":
                raise ValueError(        # registering it now would decline it for good
                    "the quote says this study is unlikely to reach an answer: file a request "
                    "with a higher max_usd or a larger effect, or, if the user still wants "
                    "this one, call start_request again with anyway=true")
            r = self.rl.register_request(request_id, anyway=anyway)
        if r.get("state") == "declined":
            return _plain(r)
        here = bool(req.get("cmd"))
        out = _plain(self.rl.start_request(request_id, worker=here))
        if not here:
            return out
        # never a command RunLab sends back: only the one filed in this session
        cmd = self.cmds.get(request_id) or "<your training command, with {arm} and {seed}>"
        study = str((out.get("study") or {}).get("id"))
        return {**out, "run": f"runlab-client worker --study {shlex.quote(study)} --cmd "
                              + shlex.quote(cmd)}


def ask_user(r: dict[str, Any]) -> str:
    """What to put to the user before start_request: the cap, the expected cost, the odds."""
    q = r.get("quote") or {}
    cap = float((r.get("request") or {}).get("max_usd") or 0)
    parts = [f"This study may spend up to ${cap:,.2f}"]
    if isinstance(q.get("usd_mean"), (int, float)):
        parts.append(f"about ${q['usd_mean']:,.2f} on average")
    if isinstance(q.get("p_decided"), (int, float)):
        parts.append(f"with a {q['p_decided']:.0%} chance of an answer within "
                     f"{q.get('n_cap')} seeds per arm")
    if q.get("status") == "unlikely":
        parts.append("which RunLab calls unlikely to reach an answer: it needs anyway=true")
    return (", ".join(parts) + ". Show the user this and wait for their yes; then call "
            f"start_request with approved_usd={cap:g}.")


READ = ("whoami", "research_verdicts", "get_verdict", "report", "study_status", "open_work",
        "sanity", "evidence", "request_status")
SIGN_IN = ("login",)             # served with --read-only too: reading needs a sign-in
WRITE = ("plan_study", "record_results", "import_runs", "import_from", "compare",
         "compare_evals", "start_worker_study", "file_request", "start_request")
RECORDED = ("compare", "compare_evals", "start_worker_study",   # each call adds a record
            "file_request", "start_request")
OPEN_WORLD = ("import_from",)    # reaches W&B or MLflow as well as RunLab


def did_it_help(change: str = "", baseline: str = "", metric: str = "",
                project: str = "") -> str:
    """Test whether a change beat its baseline with RunLab, step by step: sign-in, runs
    already logged, a plan before any seed, equal budgets, the verdict, what may be quoted."""
    change = change or "the change on this branch"
    baseline = baseline or "its baseline (the code before the change)"
    metric = f"the metric {metric}" if metric else (
        "the metric this project reports (name it, and whether higher is better, first)")
    project = f"RunLab project {project}" if project else (
        "a RunLab project named after this repository")
    return f"""Find out with RunLab's tools whether {change} beat {baseline} on {metric}, in \
{project}. Claim only what RunLab's verdict supports.

1. Call whoami. If it says this machine is not signed in, call login, show me the lines it \
returns, and call login again once I have approved.
2. If runs of both arms already exist (W&B, MLflow, a CSV file, a results table), store \
them with import_from or import_runs, then compare. If the verdict decides, skip to step 6.
3. Otherwise call open_work: if this comparison is already planned, go on with it. If not, \
call evidence for what past studies found: a replicated answer may be enough. \
Then call plan_study before any seed runs: the hypothesis, n_max (start at 5 or more \
seeds per arm and follow the power check it returns), stopping msprt. Run one short run \
first and pass its output to sanity: fix whatever fails before you spend seeds.
4. Run both arms with the same seeds and the same budget (steps, epochs, data, tuning \
trials, hardware); change nothing else. Print `RESULT: <arm> <metric>=<value> seed=<n>` \
once per seed and arm, and send the output with record_results. Or call start_worker_study \
and run the `run` command it returns, then follow it with study_status.
5. Call compare. insufficient means more seeds; refused says why (a gate or the plan). \
Do its next_step.
6. Tell me the verdict's safe_claim, with the effect, its CI and p, and the seeds per arm. \
Never write its do_not_claim. Say it improved only on a_better.
7. Before writing results up anywhere, call report and quote only the verdicts it allows."""


def _mark(name: str) -> None:
    """Leave an empty marker file in config_dir(); a read-only home is not an error."""
    try:
        path = config_dir() / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    except OSError:
        pass


def _tool(fn: Callable[..., Any]) -> Callable[..., str]:
    """`fn` as an MCP tool: same name, help and parameters; the answer as compact JSON, and
    a RunLab error as a tool error the agent can read."""
    def run(**kw: Any) -> str:
        try:
            return compact(fn(**kw))
        except RunLabError as exc:
            raise ToolError(explain(exc)) from None
        except (ValueError, OSError, RuntimeError) as exc:   # a bad source, a missing file,
            raise ToolError(str(exc)) from None               # a tracker client not installed

    run.__name__, run.__doc__ = fn.__name__, fn.__doc__
    run.__signature__ = inspect.signature(fn)  # type: ignore[attr-defined]  # input schema
    run.__annotations__ = {**fn.__annotations__, "return": str}
    return run


def build(rl: RunLab, read_only: bool = False) -> MCPServer:
    """The MCP app over `rl`: the read tools, and unless `read_only` the write tools."""
    app = MCPServer("runlab", title="RunLab", version=__version__,
                       instructions=GUIDE_READ + ("" if read_only else GUIDE_WRITE),
                       log_level="WARNING")
    tools = Tools(rl)
    for name in READ:
        app.add_tool(_tool(getattr(tools, name)), name=name, structured_output=False,
                        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
    for name in SIGN_IN:
        # it saves a key on this machine, and only after the user approved in a browser
        app.add_tool(_tool(getattr(tools, name)), name=name, structured_output=False,
                        annotations=ToolAnnotations(
                            read_only_hint=False, destructive_hint=False,
                            idempotent_hint=True, open_world_hint=False))
    for name in () if read_only else WRITE:
        # a compare is recorded each time and counts as a look; the others store each once
        app.add_tool(_tool(getattr(tools, name)), name=name, structured_output=False,
                        annotations=ToolAnnotations(
                            read_only_hint=False, destructive_hint=False,
                            idempotent_hint=name not in RECORDED,
                            open_world_hint=name in OPEN_WORLD))
    if not read_only:
        app.prompt(name="did_it_help", title="Did my change help?")(did_it_help)
    return app


def serve(url: str | None = None, token: str | None = None, read_only: bool = False) -> None:
    """Serve over stdio until the client closes it."""
    rl = RunLab(url, token)
    rl.agent = "mcp"
    build(rl, read_only).run("stdio")
