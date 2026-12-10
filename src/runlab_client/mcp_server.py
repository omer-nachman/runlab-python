"""`runlab-client mcp`: RunLab's verdict tools for your coding agent, over MCP.

Your agent's MCP client (Claude Code, Codex, Cursor, VS Code, ...) starts it as a subprocess
and talks to it over stdio. Every tool is one request to the public API (openapi.json), sent
with your own sign-in (`runlab-client login`, or RUNLAB_TOKEN / RUNLAB_URL), so the agent
can read and write exactly what you can, nothing more. Nothing runs on your machine: seeds
run where you run `runlab-client worker`.

    pip install -U 'runlab-client[mcp]'     # the official MCP Python SDK
    claude mcp add runlab -- runlab-client mcp

`--read-only` serves only the tools that read. Answers are compact JSON, cut at 60,000
characters. RunLab counts the verdicts asked for here under the surface `mcp-client`.
"""

import inspect
import json
import shlex
import time
from collections.abc import Callable
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import Field

from . import RunLab, RunLabError, __version__, config_dir

SURFACE = "mcp-client"           # how RunLab counts the verdicts asked for here
MAX_CHARS = 60_000               # longest answer handed to the agent
FIRST_MARK = "mcp-first-verdict"   # in config_dir(): this machine already had a first verdict

GUIDE_READ = (
    "RunLab says whether a change (arm a) beat its baseline (arm b) on a metric, from the "
    "seeds recorded for both. Read past verdicts with research_verdicts and get_verdict, "
    "running or finished seed studies with study_status, and before you write results up, "
    "report: which verdicts may be quoted and which not, and why. whoami checks the "
    "sign-in. Answers are compact JSON.")
GUIDE_WRITE = (
    " To test a change yourself: plan_study before any seed runs (it fixes n_max and the "
    "stopping rule), run the seeds, send their `RESULT: <arm> <metric>=<value> seed=<n>` "
    "lines with record_results, then compare. Claim an improvement only when the verdict is "
    "neither refused nor insufficient; insufficient asks for more seeds. To hand the seeds "
    "to this machine instead, start_worker_study returns the `runlab-client worker` command "
    "to run, which stops itself once the test decides or the dollar cap would be passed. "
    "For two eval runs scored item by item (benchmarks, LLM-judged answers), compare_evals "
    "pairs the items and tests them in one call.")

Project = Annotated[str, Field(min_length=1, max_length=200, description="Research project")]
AnyProject = Annotated[str, Field(max_length=200,
                                  description="Only this project (empty: every project)")]
ArmName = Annotated[str, Field(min_length=1, max_length=200)]
Better = Literal["auto", "higher", "lower"]
Scale = Literal["auto", "raw", "log", "logit", "rank"]
Limit = Annotated[int, Field(ge=1, le=500)]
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


def compact(obj: Any, limit: int = MAX_CHARS) -> str:
    """`obj` as JSON without spaces; past `limit` characters, cut with a marker that says so."""
    text = json.dumps(obj, separators=(",", ":"), sort_keys=True, default=str)
    if len(text) <= limit:
        return text
    return text[:limit] + f'..."[cut at {limit} of {len(text)} characters]"'


def explain(exc: RunLabError) -> str:
    """The tool error an agent sees: RunLab's own message, plus the fix when it is sign-in."""
    if exc.status == 401:
        return (f"{exc}. Sign in on this machine with `runlab-client login` (or set "
                "RUNLAB_TOKEN), then restart `runlab-client mcp`.")
    if exc.status == 0:
        return f"{exc}. Check RUNLAB_URL and this machine's network."
    return str(exc)


class Tools:
    """The tools, each one public API call through `rl`. compare also reports this process's
    first verdict: seconds since `started` (the process's start) go with each compare until
    one returns a verdict that is not refused."""

    def __init__(self, rl: RunLab, started: float | None = None) -> None:
        self.rl = rl
        self.started = time.monotonic() if started is None else started
        self.timed = False

    # ---------------------------------------------------------------- read
    def whoami(self) -> dict[str, Any]:
        """Who these tools are signed in as (name, role) and the RunLab they talk to."""
        return {**self.rl.me(), "url": self.rl.url}

    def research_verdicts(self, project: AnyProject = "", limit: Limit = 20,
                          recheck: bool = False) -> dict[str, Any]:
        """Recorded verdicts, newest first: arms, metric, the test's p, CI and effect, and the
        verdict in words. recheck=true judges each pair again on today's results; `stale`
        marks the ones whose call changed."""
        return self.rl.verdicts(project, limit, recheck)

    def get_verdict(self, verdict_id: Annotated[int, Field(ge=1, le=10**12)]
                    ) -> dict[str, Any]:
        """One verdict in full: each seed's value per arm, the difference worked out again,
        and whether it still holds on today's results."""
        return self.rl.verdict(verdict_id)

    def report(self, project: Project, arm: Annotated[str, Field(
            max_length=200, description="Only claims about this arm")] = "",
               metric: Annotated[str, Field(max_length=200, description="Only this metric")
                                 ] = "",
               q: Annotated[float, Field(gt=0, lt=1, description="False discovery rate")
                            ] = 0.05) -> dict[str, Any]:
        """Before writing results up: which of the project's verdicts may be quoted once the
        number of comparisons is accounted for (Benjamini-Hochberg at q), each with the text
        to quote, or why it may not be."""
        return self.rl.report(project, arm=arm, metric=metric, q=q)

    def study_status(self, study_id: Annotated[str, Field(
            max_length=64, description="A study id, st_... (empty: list the newest)")] = "",
                     project: AnyProject = "", limit: Limit = 20) -> dict[str, Any]:
        """One seed study (state, pairs run, decision, winner, dollars spent), or the newest
        studies when no id is given."""
        if study_id:
            return self.rl.study(study_id)
        return {"studies": self.rl.studies(project, limit)}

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
        opts: dict[str, Any] = {"better": better, "stopping": stopping, "scale": scale,
                                "alpha": alpha}
        if n_min is not None:
            opts["n_min"] = n_min
        if rope is not None:
            opts["rope"] = rope
        if margin_pct is not None:
            opts["margin_pct"] = margin_pct
        if amend:
            opts["amend"] = amend
        return self.rl.plan(project, a, b, metric, hypothesis, n_max, **opts)

    def record_results(self, project: Project, results: Annotated[str, Field(
            min_length=1, max_length=4_000_000,
            description="Text holding `RESULT: <arm> <metric>=<value> seed=<n>` lines, e.g. "
                        "a training log; other lines are skipped")]) -> dict[str, Any]:
        """Store seed results, one `RESULT: <arm> <metric>=<value> seed=<n>` line per seed
        and metric (`RESULT: new acc=0.912 seed=3`). Lines RunLab already holds are not
        stored twice (`already`)."""
        return self.rl.record(project, results)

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
        (record more seeds) or refused (a gate or the plan says no, and why), with p, CI,
        minimum detectable effect and the verdict in words. Each call is recorded and counts
        as a look at the data."""
        opts: dict[str, Any] = {"better": better, "alpha": alpha, "surface": SURFACE}
        if margin is not None:
            opts["margin"] = margin
        if margin_pct is not None:
            opts["margin_pct"] = margin_pct
        if not self.timed:
            opts["first_verdict_seconds"] = round(time.monotonic() - self.started, 3)
            opts["first_on_install"] = not (config_dir() / FIRST_MARK).exists()
        out = self.rl.compare(project, a, b, metric, **opts)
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
        labels is below the floor), with each row's numbers and the verdict in words. Each
        call is recorded. over=formats asks whether it holds over new prompt formats (fmt)."""
        opts: dict[str, Any] = {"source": source, "better": better, "alpha": alpha,
                                "over": over, "surface": SURFACE}
        if metrics:
            opts["metrics"] = metrics
        return self.rl.compare_evals(project, a, b, **opts)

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


READ = ("whoami", "research_verdicts", "get_verdict", "report", "study_status")
WRITE = ("plan_study", "record_results", "compare", "compare_evals", "start_worker_study")
RECORDED = ("compare", "compare_evals", "start_worker_study")   # each call adds a record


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
        except ValueError as exc:
            raise ToolError(str(exc)) from None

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
    for name in () if read_only else WRITE:
        # a compare is recorded each time and counts as a look; the others store each once
        app.add_tool(_tool(getattr(tools, name)), name=name, structured_output=False,
                        annotations=ToolAnnotations(
                            read_only_hint=False, destructive_hint=False,
                            idempotent_hint=name not in RECORDED,
                            open_world_hint=False))
    return app


def serve(url: str | None = None, token: str | None = None, read_only: bool = False) -> None:
    """Serve over stdio until the client closes it."""
    rl = RunLab(url, token)
    rl.agent = "mcp"
    build(rl, read_only).run("stdio")
