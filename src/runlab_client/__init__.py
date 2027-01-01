"""runlab-client: Python client for the RunLab research API.

    $ pip install -U runlab-client    # installs, or upgrades an older copy (in a venv)
    $ uv tool install -U --force runlab-client  # or: the command alone, where pip refuses
    $ runlab demo                     # a first verdict on simulated numbers, no sign-in
    $ runlab login                    # sign in with GitHub; the key stays on this machine

    from runlab_client import RunLab

    rl = RunLab()                     # the key `runlab login` saved, or RUNLAB_TOKEN
    rl.plan(project="demo", a="treatment", b="baseline", metric="acc",
            hypothesis="the change helps", n_max=10, stopping="fixed")
    rl.result(project="demo", arm="treatment", acc=0.91, seed=0)
    rl.result(project="demo", arm="baseline", acc=0.89, seed=0)
    ...                               # more seeds
    v = rl.compare(project="demo", a="treatment", b="baseline", metric="acc")
    print(v["verdict"], v["text"])

The same from a shell: `runlab plan`, `runlab compare` and `runlab report` (commands.py), each
with `--json`; `runlab open-work` (openwork.py) lists what you started and did not finish. Every
reply is a plain dict, annotated with its keys (replies.py), so an editor
completes them and a type checker finds a misspelled one; a misspelled option raises TypeError.

Seeds on your own machine: `runlab worker` (or `RunLab.run_worker`) runs both arms of each
seed pair RunLab hands out and posts the numbers back, until the plan's sequential test decides:

    runlab worker --project demo --a treatment --b baseline --metric acc --max-usd 5 \
        --usd-per-hour 0.8 --cmd "python train.py --arm {arm} --seed {seed}"

`runlab login` prints a link and a code (and opens a browser when this machine has a display);
sign in with GitHub there, on any device, and approve. The key is saved to
~/.config/runlab/token ($XDG_CONFIG_HOME respected), readable by you alone; `runlab whoami`
shows who it signs in as and `runlab logout` revokes it.

In a GitHub Actions job with no key and `permissions: id-token: write`, the client signs in
with the job's GitHub OIDC token instead (keyless: no secret to store), as the RunLab user who
owns the repository, for `runlab verdict`'s calls only.

Runs already in W&B, MLflow or a CSV file: `runlab import wandb://ENTITY/PROJECT --project P
--metric acc --compare A B` (trackers.py) reads them here, with your own tracker sign-in, sends
the rows and judges arm A against B; without `--compare` it only sends them.
`runlab format` (openformat.py) writes the same runs to a sealed open-format file instead,
with no RunLab account or sign-in: `runlab format wandb://ENTITY/PROJECT --project P --metric
acc -o P.jsonl`. `runlab format check P.jsonl` (formatcheck.py) holds any such file, whoever
wrote it, to the format's conformance rules, here and offline.

Coding agents: with `pip install -U 'runlab-client[mcp]'`, `runlab-client mcp` serves these calls
as MCP tools over stdio (mcp_server.py); nothing else here imports the MCP SDK. `runlab-client
guide` prints the agent guide of the installed version, and `runlab-client check-claims`
(claims.py) is a Stop hook that asks for a test, or for the word "untested", before an agent
finishes with a claimed gain; `runlab-client open-work --hook` is a SessionStart hook that tells a
new session what is still open.

Standard library only, Python 3.10+. Each method is one operation of openapi.json
(`import_from`: one `import_runs` call per 10,000 rows). Errors raise RunLabError with the
HTTP status, RunLab's message and the request id. Reads, and the writes RunLab stores only
once (plan, record / result, import, compare, compare_evals, work, link, verify_deliverable),
are retried on connection errors and on 429, 502, 503 and 504: after RunLab's Retry-After
when it sends one (at most 60 s), else with exponential backoff. Research requests (`ask`,
`file_request`, `register_request`, `start_request`, `deliverable`, `verify_deliverable`)
price a study before running; `unlink`, starting a study, and filing/registering/starting a
request are never retried.
"""

from __future__ import annotations

import base64
import email.utils
import functools
import http.client
import itertools
import json
import math
import os
import random
import re
import shlex
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import warnings
import webbrowser
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, TypeVar, cast

if TYPE_CHECKING:
    from .replies import (
        Comparison,
        Deliverable,
        DeliverableCheck,
        EvalComparison,
        EvidenceBatch,
        EvidenceHistory,
        EvidenceNext,
        EvidencePage,
        EvidencePrior,
        EvidenceRecord,
        Imported,
        Me,
        OpenWork,
        PlanReply,
        Recorded,
        Report,
        RepositoryLink,
        RepositoryLinksLinksItem,
        RequestListRequestsItem,
        RequestStarted,
        RequestTemplatesTemplatesValue,
        ResearchRequest,
        SanityReport,
        Study,
        StudyWork,
        Unlinked,
        Verdict,
        VerdictList,
        VerdictListVerdictsItem,
    )

__all__ = ["AuthError", "NotFoundError", "Project", "RateLimitError", "RunLab", "RunLabError",
           "ServerError", "UnreachableError", "config_dir", "default_project", "login",
           "result_line", "saved_login"]
__version__ = "0.6.2"

DEFAULT_URL = "https://runlab.tools"

RETRY_STATUS = (429, 502, 503, 504)
MAX_RETRY_AFTER_S = 60.0


def _retry_after(value: str | None) -> float | None:
    """Seconds a 429 / 503 asks to wait: `Retry-After` as seconds or an HTTP date (RFC 9110
    10.2.3), capped at MAX_RETRY_AFTER_S; None when absent or unreadable."""
    if not value:
        return None
    try:
        s = float(value)
    except ValueError:
        try:
            s = email.utils.parsedate_to_datetime(value).timestamp() - time.time()
        except (TypeError, ValueError, IndexError, OverflowError):
            return None
    else:
        if not math.isfinite(s) or s < 0:
            return None
    return min(max(s, 0.0), MAX_RETRY_AFTER_S)


def _origin(url: str) -> tuple[str, str, int | None]:
    p = urllib.parse.urlsplit(url)
    return p.scheme, (p.hostname or "").lower(), p.port or {"http": 80, "https": 443}.get(p.scheme)


class _KeepTokenOnOrigin(urllib.request.HTTPRedirectHandler):
    """urllib copies every header to wherever a redirect points, so one 302 from your URL
    (or anything in front of it) could hand the bearer token to another host. Keep Authorization only on the
    same scheme, host and port, or the http -> https upgrade of the same host (requests'
    `should_strip_auth`); drop it on any other redirect."""

    def redirect_request(self, req: urllib.request.Request, fp: Any, code: int, msg: str,
                         headers: Any, newurl: str) -> urllib.request.Request | None:
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        old, to = _origin(req.full_url), _origin(newurl)
        upgrade = old[:2] == ("http", to[1]) and to[0] == "https" and (old[2], to[2]) == (80, 443)
        if new is not None and old != to and not upgrade:
            new.remove_header("Authorization")
        return new


_OPENER = urllib.request.build_opener(_KeepTokenOnOrigin)


def _jwt_exp(token: str) -> float | None:
    """The `exp` claim of a JWT, unverified (only to know when to fetch a new one)."""
    try:
        part = token.split(".")[1]
        exp = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))["exp"]
        return float(exp)
    except (IndexError, KeyError, TypeError, ValueError):
        return None


_F = TypeVar("_F", bound=Callable[..., Any])


def _arm_was_experiment(fn: _F) -> _F:
    """Also accept `experiment=` for `arm=`, its name in earlier releases, with a
    DeprecationWarning (kept until at least 1.0)."""
    @functools.wraps(fn)
    def call(*args: Any, **kw: Any) -> Any:
        if "experiment" in kw:
            if "arm" in kw:
                raise TypeError(f"{fn.__name__}() got arm= and experiment=: give arm= only")
            warnings.warn(f"{fn.__name__}(experiment=...) is now {fn.__name__}(arm=...)",
                          DeprecationWarning, stacklevel=2)
            kw["arm"] = kw.pop("experiment")
        return fn(*args, **kw)
    return cast(_F, call)


class RunLabError(RuntimeError):
    """An HTTP error or malformed response (HTTP status), or unreachable (status 0)."""

    def __init__(self, status: int, message: str, request_id: str = "") -> None:
        super().__init__(f"HTTP {status}: {message}"
                         + (f" (request {request_id})" if request_id else ""))
        self.status = status
        self.message = message
        self.request_id = request_id


class AuthError(RunLabError):
    """No token, one RunLab does not accept (401), or one whose role may not do this (403)."""


class NotFoundError(RunLabError):
    """No verdict, study or request has that id (404)."""


class RateLimitError(RunLabError):
    """Too many calls (429), also after the retries."""


class ServerError(RunLabError):
    """RunLab failed (5xx), also after the retries."""


class UnreachableError(RunLabError):
    """No answer from the URL: no network, a wrong address or a timeout (status 0)."""


def _error(status: int) -> type[RunLabError]:
    """The class of an HTTP error; RunLabError itself for the others (400, 413, ...)."""
    if status >= 500:
        return ServerError
    return {401: AuthError, 403: AuthError, 404: NotFoundError, 429: RateLimitError
            }.get(status, RunLabError)


class RunLab:
    """A connection to RunLab.

    url: your RunLab URL (default: env RUNLAB_URL, else the one `runlab login` signed in to,
        else https://runlab.tools).
    token: your API token (default: env RUNLAB_TOKEN, else the key `runlab login` saved, which
        is only ever sent to the URL it was issued by, else in a GitHub Actions job with
        `permissions: id-token: write` the job's OIDC token for this URL).
    """

    def __init__(self, url: str | None = None, token: str | None = None, *,
                 timeout: float = 30.0, retries: int = 3, backoff_s: float = 0.5) -> None:
        saved_url, saved = saved_login()
        self.url = _checked(url or os.environ.get("RUNLAB_URL") or saved_url or DEFAULT_URL)
        if token is None:
            token = os.environ.get("RUNLAB_TOKEN") or (
                saved if saved and _same(self.url, saved_url) else "")
        self.token = token
        self.agent = ""                    # appended to the User-Agent, e.g. "my-tool/1.0"
        self.timeout = timeout
        self.retries = retries
        self.backoff_s = backoff_s
        self._oidc: tuple[str, float] = ("", 0.0)     # GitHub Actions token, refetch after

    def project(self, name: str | None = None) -> Project:
        """Bind a project name for plan, record, import, compare, report, history and studies
        (default: env RUNLAB_PROJECT, else the one `runlab use NAME` saved)."""
        if name is None:
            name, _ = default_project()
        if not name.strip():
            raise ValueError("give a project name, or set RUNLAB_PROJECT or `runlab use NAME`")
        return Project(self, name)

    # ------------------------------------------------------------------ HTTP

    def _actions_token(self) -> str:
        """With no key, in a GitHub Actions job granted `id-token: write`: the job's OIDC JWT
        with this URL as its audience (so no other service accepts it), cached until a minute
        before it expires. "" elsewhere."""
        req_url = os.environ.get("ACTIONS_ID_TOKEN_REQUEST_URL", "")
        req_token = os.environ.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "")
        if not (req_url and req_token):
            return ""
        token, until = self._oidc
        if token and time.time() < until:
            return token
        url = (req_url + ("&" if "?" in req_url else "?")
               + urllib.parse.urlencode({"audience": self.url}))
        req = urllib.request.Request(url, headers={"Authorization": f"bearer {req_token}",
                                                   "Accept": "application/json"})
        try:
            with _OPENER.open(req, timeout=self.timeout) as r:  # noqa: S310 - the runner's URL
                token = str(json.loads(r.read() or b"{}").get("value") or "")
        except (urllib.error.URLError, OSError, ValueError, AttributeError) as exc:
            raise RunLabError(0, f"GitHub Actions OIDC token: {getattr(exc, 'reason', exc)}"
                              ) from None
        if not token:
            raise RunLabError(0, "GitHub Actions OIDC token: GitHub sent none")
        exp = _jwt_exp(token)
        self._oidc = (token, (exp if exp is not None else time.time() + 300) - 60)
        return token

    def request(self, method: str, path: str, body: dict[str, Any] | None = None,
                params: dict[str, Any] | None = None, *, retry: bool | None = None
                ) -> dict[str, Any]:
        """One call to `/api/v1{path}`; returns the decoded JSON body. `retry`: whether a
        repeat is safe (default: GET only), so a lost answer is asked for again."""
        q = {k: v for k, v in (params or {}).items() if v is not None}
        url = f"{self.url}/api/v1{path}" + (f"?{urllib.parse.urlencode(q)}" if q else "")
        rid = uuid.uuid4().hex[:16]
        headers = {"Accept": "application/json", "X-Request-Id": rid,
                   "User-Agent": f"runlab-client/{__version__}"
                   + (f" {self.agent}" if self.agent else "")}
        token = self.token or self._actions_token()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data = None
        if method == "POST":
            headers["Content-Type"] = "application/json"
            data = json.dumps(body or {}).encode("utf-8")
        if retry is None:
            retry = method == "GET"
        attempts = 1 + (self.retries if retry else 0)
        for i in range(attempts):
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            try:
                with _OPENER.open(req, timeout=self.timeout) as r:  # noqa: S310
                    try:
                        response = json.loads(r.read())
                    except (ValueError, http.client.IncompleteRead):
                        response = None
                    if not isinstance(response, dict):
                        raise RunLabError(r.status, "expected a JSON object from RunLab",
                                          r.headers.get("X-Request-Id", rid)) from None
                    return response
            except urllib.error.HTTPError as exc:
                if exc.code in RETRY_STATUS and i + 1 < attempts:
                    wait = _retry_after(exc.headers.get("Retry-After"))
                    time.sleep(self.backoff_s * 2 ** i if wait is None else wait)
                    continue
                try:
                    error = json.loads(exc.read())
                except (ValueError, OSError, http.client.IncompleteRead):
                    error = None
                msg = (error.get("error") if isinstance(error, dict) else None) or exc.reason
                if exc.code == 401 and not token and os.environ.get("GITHUB_ACTIONS") == "true":
                    msg = (f"{msg}; in GitHub Actions give the job `permissions: id-token: "
                           "write` (keyless) or set RUNLAB_TOKEN")
                raise _error(exc.code)(exc.code, str(msg),
                                       exc.headers.get("X-Request-Id", rid)) from None
            except (urllib.error.URLError, OSError) as exc:
                if i + 1 < attempts:
                    time.sleep(self.backoff_s * 2 ** i)
                    continue
                raise UnreachableError(0, f"cannot reach {self.url}: "
                                          f"{getattr(exc, 'reason', exc)}", rid) from None
        raise AssertionError("unreachable")  # pragma: no cover

    # --------------------------------------------------------------- account

    def me(self) -> Me:
        """Who the token belongs to: `name` and `role`. A quick check that access works."""
        return cast("Me", self.request("GET", "/me"))

    # -------------------------------------------------------------- research

    def plan(self, project: str, a: str, b: str, metric: str, hypothesis: str, n_max: int,
             *, better: Literal["auto", "higher", "lower"] | None = None,
             alpha: float | None = None, n_min: int | None = None,
             stopping: Literal["msprt", "fixed"] | None = None,
             scale: Literal["auto", "raw", "log", "logit", "rank"] | None = None,
             rope: float | None = None, margin_pct: float | None = None,
             amend: str | None = None,
             test: Literal["t", "auto", "calibrated"] | None = None,
             history: str | None = None) -> PlanReply:
        """Pre-register the comparison before any seed runs. Returns `plan`, `power_check`
        and `text`. An option left out takes RunLab's default: better ("auto" | "higher" |
        "lower"), alpha, n_min, stopping ("msprt" | "fixed"), scale ("auto" | "raw" | "log" |
        "logit" | "rank": what `compare` and studies test on; "auto", the default, is "log" for
        time, latency, cost, perplexity, memory and throughput metric names, else "raw"), rope
        (the smallest difference that matters, in the metric's units), margin_pct (the same as
        a % of the baseline: equivalence of the ratio a/b within ±P %, tested on log ratios;
        implies scale "log"; give rope or margin_pct), amend (a reason, to replace an earlier plan),
        test ("t": the paired t-test; "calibrated": a t-test calibrated on the shape of
        earlier pairs, for skewed metrics; "auto": calibrated when those pairs are skewed),
        history (the earlier pairs to learn the shape from, "A:B,C:D"; left out, the project's
        own pairs on this metric). A misspelled option raises TypeError; one this version does
        not know yet goes through `request`."""
        return cast("PlanReply", self.request("POST", "/research/plans", {
            "project": project, "a": a, "b": b, "metric": metric,
            "hypothesis": hypothesis, "n_max": n_max,
            **_given(better=better, alpha=alpha, n_min=n_min, stopping=stopping, scale=scale,
                     rope=rope, margin_pct=margin_pct, amend=amend, test=test,
                     history=history)}, retry=True))

    def record(self, project: str, results: str | list[str]) -> Recorded:
        """Store RESULT lines (one string, or a list of lines from `result_line`).
        Returns `stored` and `already` (lines RunLab had already)."""
        text = results if isinstance(results, str) else "\n".join(results)
        return cast("Recorded", self.request("POST", "/research/results",
                            {"project": project, "results": text}, retry=True))

    @_arm_was_experiment
    def result(self, project: str, arm: str, *, seed: int | None = None,
               params: dict[str, Any] | None = None, **metrics: float) -> Recorded:
        """Send one seed's metrics for one arm in a single call, one RESULT line per metric.

        `rl.result(project="demo", arm="treatment", seed=3, acc=0.91)`
        """
        if not metrics:
            raise ValueError("give at least one metric, e.g. acc=0.91")
        return self.record(project, [result_line(arm, m, v, seed=seed, **(params or {}))
                                     for m, v in metrics.items()])

    def compare(self, project: str, a: str, b: str, metric: str, *,
                better: Literal["auto", "higher", "lower"] | None = None,
                alpha: float | None = None, margin: float | None = None,
                margin_pct: float | None = None) -> Comparison:
        """Judge arm `a` against arm `b` on `metric`. Returns `verdict`, the test's numbers
        and `text`. Options: better ("auto" | "higher" | "lower"), alpha, margin (in the
        metric's units), margin_pct (a % of `b`: equivalence of the ratio a/b, for skewed
        metrics); with neither, the plan's margin is used."""
        return cast("Comparison", self.request("POST", "/research/compare", {
            "project": project, "a": a, "b": b, "metric": metric,
            **_given(better=better, alpha=alpha, margin=margin, margin_pct=margin_pct)},
            retry=True))

    def compare_evals(self, project: str, a: list[dict[str, Any]], b: list[dict[str, Any]],
                      *, source: Literal["items", "braintrust", "langfuse", "langsmith"]
                      | None = None, alpha: float | None = None,
                      better: Literal["higher", "lower"] | None = None,
                      metrics: list[str] | None = None,
                      over: Literal["items", "formats"] | None = None) -> EvalComparison:
        """Judge eval run `a` against eval run `b` item by item: one row per scored answer,
        `{"item": "q1", "value": 1}` (optional per row: task, metric, cluster, seed, fmt,
        judge). Returns `verdict` (a_better, b_better, mixed, no_detectable_difference,
        insufficient or refused), one tested row per (task, metric) and `text`. Options:
        source ("items", or "braintrust" / "langfuse" / "langsmith": each run one experiment's
        records as that platform returns them), alpha, better ("higher" | "lower"), metrics,
        over ("items" | "formats")."""
        return cast("EvalComparison", self.request("POST", "/research/evals/compare", {
            "project": project, "a": a, "b": b,
            **_given(source=source, alpha=alpha, better=better, metrics=metrics, over=over)},
            retry=True))

    @_arm_was_experiment
    def import_runs(self, project: str, rows: list[dict[str, Any]], metrics: str | list[str],
                    *, arm: str = "experiment", seed: str = "seed",
                    source: str | None = None) -> Imported:
        """Store a run table you already hold (a DataFrame's records, a tracker export), one
        row per run: the column `arm` names holds the arm, `seed` the seed, `metrics` the metric
        columns; every other column is a param. At most 10,000 rows (2 MiB) a call; the same
        rows sent again store nothing twice. Returns `runs`, `added`, `skipped` (already
        stored), `diverged` (NaN / inf values) and `experiments`."""
        from .trackers import import_body

        body = import_body(project, rows, metrics, arm, seed, source)
        return cast("Imported", self.request("POST", "/research/import", body, retry=True))

    def import_from(self, source: str, project: str, metrics: str | list[str], *,
                    arm: str | None = None, tracking_uri: str = "",
                    include_unfinished: bool = False, dry_run: bool = False,
                    include_params: list[str] | None = None,
                    exclude_params: list[str] | None = None) -> dict[str, Any]:
        """Runs you logged in W&B (`wandb://ENTITY/PROJECT`), MLflow (`mlflow://EXPERIMENT`)
        or a CSV file, read on this machine with your own tracker sign-in and sent with
        `import_runs` (`runlab import`; extras `wandb`, `mlflow`). Returns the summed counts,
        `unfinished` (runs not sent, per arm and state), `left_out` and `next`: how to record
        the next runs as they finish; `arm_column` when a CSV without an `experiment` column
        took its arms from another one. dry_run returns the masked request bodies in batches
        without contacting RunLab. Pick extra params with include_params or exclude_params."""
        from . import trackers

        return trackers.send(self, source, project, metrics, arm=arm, uri=tracking_uri,
                             include_unfinished=include_unfinished, dry_run=dry_run,
                             include_params=include_params, exclude_params=exclude_params)

    def verdicts(self, project: str = "", limit: int = 50,
                 recheck: bool = False, *, before: int | None = None) -> VerdictList:
        """Recorded verdicts, newest first, at most 500 a call (`iter_verdicts` reads all).
        recheck=True judges each pair again on today's results (`stale` says whether one
        changed). `before`: only those older than this verdict id."""
        return cast("VerdictList", self.request("GET", "/research/verdicts", params={
            "project": project or None, "limit": limit, "recheck": "1" if recheck else None,
            "before": before}))

    def iter_verdicts(self, project: str = "", *, page: int = 100
                      ) -> Iterator[VerdictListVerdictsItem]:
        """Every recorded verdict, newest first, asking for the next `page` as you go on."""
        return _pages(lambda before: self.verdicts(project, page, before=before)["verdicts"],
                      page)

    def verdict(self, verdict_id: int) -> Verdict:
        """One recorded verdict in full: each seed's values, the re-derived difference and
        whether it still holds on today's results."""
        return cast("Verdict", self.request("GET", f"/verdicts/{int(verdict_id)}"))

    def report(self, project: str, *, arm: str = "", metric: str = "",
               q: float = 0.05) -> Report:
        """Which verdicts of a project you can quote, after correcting for the number of
        comparisons (false discovery rate `q`, Benjamini-Hochberg)."""
        return cast("Report", self.request("GET", "/research/report", params={
            "project": project, "arm": arm or None, "metric": metric or None, "q": q}))

    def sanity(self, log: str, *, metric: str | None = None, classes: int | None = None,
               val_metric: str | None = None, train_metric: str | None = None,
               shuffled_log: str | None = None, baseline: float | None = None,
               code: str | None = None, overfit: bool | None = None,
               surface: str | None = None) -> SanityReport:
        """Check one short run before you pay for its seeds: `ok`, and in `checks` one `pass`,
        `warn` or `fail` each (a flat or diverging loss, a wrong first loss, leakage, a silent
        bug in `code`). `log`: the run's printed output, e.g. "step 10 loss 0.52 val_acc 0.81".
        `shuffled_log`: the same run with its labels shuffled. `baseline`: the trivial
        predictor's `val_metric`. `overfit`: the run trained on one small batch."""
        body: dict[str, Any] = {"log": log}
        for k, v in (("metric", metric), ("classes", classes), ("val_metric", val_metric),
                     ("train_metric", train_metric), ("shuffled_log", shuffled_log),
                     ("baseline", baseline), ("code", code), ("overfit", overfit),
                     ("surface", surface)):
            if v is not None:
                body[k] = v
        return cast("SanityReport",
                    self.request("POST", "/research/sanity", body, retry=True))

    # -------------------------------------------------------------- evidence

    def evidence(self, method: str = "", on: str = "", *, baseline: str = "", metric: str = "",
                 project: str = "", alpha: float | None = None) -> EvidencePage:
        """What RunLab already knows about `method`, before you spend seeds on it: `label`
        (supported, refuted, mixed, inconclusive, reported_only or unknown), one entry per
        question in `groups` with the pooled gain and how far to trust it, and the `records`
        behind them. `on`: words of the task or dataset. No method: the counts of the graph."""
        return cast("EvidencePage",
                    self._evidence("", method, on, baseline, metric, project, alpha=alpha))

    def evidence_prior(self, method: str, on: str = "", *, baseline: str = "", metric: str = "",
                       project: str = "", delta: float | None = None, sd: float | None = None,
                       alpha: float | None = None) -> EvidencePrior:
        """What a new study of `method` should expect: the likely gain `mu` with its prediction
        interval `pi`, and `seeds`, a seed count to plan with (`plan(..., n_max=...)`). It
        predicts; it is not a verdict. `delta`: the smallest gain worth having. `sd`: the
        seed-to-seed standard deviation of the paired difference, when you know it."""
        return cast("EvidencePrior",
                    self._evidence("/prior", method, on, baseline, metric, project, delta=delta,
                                   sd=sd, alpha=alpha))

    def evidence_history(self, method: str, on: str = "", *, baseline: str = "",
                         metric: str = "", project: str = "") -> EvidenceHistory:
        """Every logged answer to one evidence question (`answers`, oldest first) and each time
        its label changed (`flips`)."""
        return cast("EvidenceHistory",
                    self._evidence("/history", method, on, baseline, metric, project))

    def evidence_next(self, method: str = "", on: str = "", *, baseline: str = "",
                      metric: str = "", project: str = "", seeds: int = 5,
                      gpu_h: float | None = None, limit: int = 10,
                      alpha: float | None = None) -> EvidenceNext:
        """Which questions `seeds` more paired seeds would most likely settle or contradict, per
        GPU-hour (`rows`, best first; `unpriced` where no record states a cost: pass `gpu_h` per
        paired seed). Runs nothing."""
        return cast("EvidenceNext",
                    self._evidence("/next", method, on, baseline, metric, project, seeds=seeds,
                                   gpu_h=gpu_h, limit=limit, alpha=alpha))

    def evidence_record(self, record: str, *, project: str = "") -> EvidenceRecord:
        """One record of the evidence graph (`runlab.evidence/v1`) by its id."""
        return cast("EvidenceRecord",
                    self.request("GET", "/research/evidence/records/"
                                 + urllib.parse.quote(record, safe=""),
                                 params={"project": project or None}))

    def evidence_batch(self, questions: Iterable[str | dict[str, str]], *, project: str = "",
                       alpha: float | None = None) -> EvidenceBatch:
        """Up to 100 `evidence` questions in one call. Each is a line, `"METHOD [vs BASELINE]
        [on TASK] [/ METRIC]"`, or a dict with `method` and optional `on`, `baseline`, `metric`.
        `answers` keeps your order: each has its `label`, `n_records` and `groups`, or its own
        `error`."""
        if isinstance(questions, (str, dict)):
            questions = [questions]
        body: dict[str, Any] = {"questions": list(questions)}
        if project:
            body["project"] = project
        if alpha is not None:
            body["alpha"] = alpha
        return cast("EvidenceBatch",
                    self.request("POST", "/research/evidence/batch", body, retry=True))

    def evidence_export(self, *, project: str = "", anonymize: bool = False,
                        include_held: bool = False) -> Iterator[EvidenceRecord]:
        """Every record of your own evidence graph, one `runlab.evidence/v1` dict at a time,
        asked for in pages as you read. `anonymize`: codes in place of your project names
        (method and metric names stay). `include_held`: also the records kept out of answers
        until checked."""
        after = ""
        while True:
            page = self._evidence("/export", "", "", "", "", project, after=after or None,
                                  anonymize=1 if anonymize else None,
                                  include_held=1 if include_held else None)
            yield from page["records"]
            after = page["next"]
            if not after:
                return

    def _evidence(self, path: str, method: str, on: str, baseline: str, metric: str,
                  project: str, **options: Any) -> dict[str, Any]:
        return self.request("GET", f"/research/evidence{path}", params={
            "method": method or None, "on": on or None, "baseline": baseline or None,
            "metric": metric or None, "project": project or None, **options})

    # ---------------------------------------------------- repository links

    def link(self, repo: str, projects: str | list[str] | None = None, *,
             replace: bool = False) -> RepositoryLink:
        """Link the GitHub repository `repo` (`owner/name`) to your projects, so the RunLab
        GitHub App checks its pull requests from your results. `projects`: names or globs of
        your projects its checks may read (default every one). Needs full control of the
        repository on GitHub (its top role); `replace=True` takes over another user's link.
        Returns `id`, `repo`, `projects`, `replaced`."""
        body: dict[str, Any] = {"repo": repo}
        if projects is not None:
            body["projects"] = projects
        if replace:
            body["replace"] = True
        return cast("RepositoryLink",
                    self.request("POST", "/integrations/github/links", body, retry=True))

    def links(self) -> list[RepositoryLinksLinksItem]:
        """Your repository links, newest first (a repository you own needs none)."""
        return cast("list[RepositoryLinksLinksItem]",
                    self.request("GET", "/integrations/github/links")["links"])

    def unlink(self, link_id: int) -> Unlinked:
        """Remove one of your links by its id. Returns `unlinked`."""
        return cast("Unlinked",
                    self.request("POST", f"/integrations/github/links/{int(link_id)}/unlink", {}))

    # ----------------------------------------------------------- seed studies

    def start_study(self, project: str, command: str, a: str, b: str, metric: str,
                    max_usd: float, *, params: dict[str, Any] | None = None,
                    arm_params: dict[str, dict[str, Any]] | None = None) -> Study:
        """Let RunLab run the seeds of a planned comparison under a hard dollar cap.
        `command` names the training command to run; `params` fill its placeholders
        for both arms, `arm_params` per arm, keyed by arm name: {"mixup": {"alpha": "0.2"}}.
        A refusal raises RunLabError (400) before anything runs."""
        body: dict[str, Any] = {"project": project, "command": command, "a": a, "b": b,
                                "metric": metric, "max_usd": max_usd}
        if params:
            body["params"] = params
        if arm_params:
            body["arm_params"] = arm_params
        return cast("Study", self.request("POST", "/research/studies", body))

    def study(self, study_id: str) -> Study:
        """One study by id (`st_...`)."""
        sid = urllib.parse.quote(study_id, safe="")
        return cast("Study", self.request("GET", f"/research/studies/{sid}"))

    def studies(self, project: str = "", limit: int = 50, *,
                before: str | None = None) -> list[Study]:
        """Studies, newest first, at most 500 a call (`iter_studies` reads all). `before`:
        only those older than this study id."""
        return cast("list[Study]", self.request("GET", "/research/studies", params={
            "project": project or None, "limit": limit, "before": before})["studies"])

    def iter_studies(self, project: str = "", *, page: int = 100) -> Iterator[Study]:
        """Every study, newest first, asking for the next `page` as you go on."""
        return _pages(lambda before: self.studies(project, page, before=before), page)

    def open_work(self, project: str = "", limit: int = 20) -> OpenWork:
        """What was started and not finished: plans without a verdict, running studies and open
        research requests, each with its `next` step; those that need only a verdict first."""
        return cast("OpenWork", self.request("GET", "/research/open", params={
            "project": project or None, "limit": limit}))

    def start_worker_study(self, project: str, a: str, b: str, metric: str, max_usd: float,
                           usd_per_hour: float, *, params: dict[str, Any] | None = None,
                           arm_params: dict[str, dict[str, Any]] | None = None
                           ) -> Study:
        """A study whose seeds run on your machine (`run_worker`, `runlab worker`), stopped by
        the plan's sequential test, at `n_max` or before a pair would pass `max_usd`, with
        each pair's run time charged at `usd_per_hour` (what an hour of your machine costs).
        `params` / `arm_params` are handed back with each pair to fill your command."""
        body: dict[str, Any] = {"project": project, "a": a, "b": b, "metric": metric,
                                "max_usd": max_usd, "usd_per_hour": usd_per_hour,
                                "worker": True}
        if params:
            body["params"] = params
        if arm_params:
            body["arm_params"] = arm_params
        return cast("Study", self.request("POST", "/research/studies", body))

    def work(self, study_id: str, *, seed: int | None = None,
             results: str | list[str] | None = None, failed: list[str] | None = None,
             wall_s: float | None = None, worker: str | None = None,
             lease_s: float | None = None) -> StudyWork:
        """Post a finished pair (its `seed`, RESULT lines, the arms that `failed`, its run
        time `wall_s`) and get `{"study", "pair"}`: the next pair to run (`seed`, `arms` in
        run order, `params` per arm), or None with `retry_after_s` while other workers hold
        the open pairs, or None once the study ended. Without `seed`, only asks."""
        body: dict[str, Any] = {"worker": worker or _worker_name()}
        if lease_s is not None:
            body["lease_s"] = lease_s
        if seed is not None:
            body.update(seed=int(seed), failed=list(failed or []),
                        results=results if isinstance(results, str)
                        else "\n".join(results or []), wall_s=wall_s)
        sid = urllib.parse.quote(study_id, safe="")
        return cast("StudyWork",
                    self.request("POST", f"/research/studies/{sid}/work", body, retry=True))

    def run_worker(self, study_id: str, cmd: str, *, worker: str | None = None,
                   cwd: str | None = None, timeout: float | None = None,
                   lease_s: float | None = None, log: Any = None) -> Study:
        """Run the study's seed pairs here until it ends; returns the ended study.

        `cmd` is your training command with `{arm}`, `{seed}` and your params' names as
        placeholders; it runs without a shell, and the last `<metric>=<value>` (or `:`) on
        its stdout is the arm's result (stderr passes through to your terminal). A run that
        exits non-zero, prints no value or passes `timeout` seconds counts as failed. Each
        run's time is posted too, as `wall_s` and `usd` results of its arm and seed, so a
        comparison can check that both arms got the same compute. `worker` names this worker:
        the same name gets its open pair back after a restart. `log` (a callable) receives one
        line per pair."""
        template = shlex.split(cmd)
        if not template:
            raise ValueError("cmd is empty")
        name = worker or _worker_name()
        out = self.work(study_id, worker=name, lease_s=lease_s)
        while True:
            study, pair = out["study"], out.get("pair")
            if pair is None:
                if study.get("state") != "running":
                    return study
                time.sleep(min(max(float(out.get("retry_after_s") or 10.0), 1.0), 60.0))
                out = self.work(study_id, worker=name, lease_s=lease_s)
                continue
            seed, metric = int(pair["seed"]), str(study["metric"])
            rate = float(study.get("usd_per_hour") or 0.0)
            lines: list[str] = []
            failed: list[str] = []
            got: list[str] = []
            t0 = time.monotonic()
            for arm in pair["arms"]:
                params = (pair.get("params") or {}).get(arm) or {}
                t_arm = time.monotonic()
                v = _run_arm(template, arm, seed, params, metric, cwd, timeout)
                dt = time.monotonic() - t_arm
                if v is None:
                    failed.append(arm)
                    got.append(f"{arm} failed")
                    continue
                safe = {k: x for k, x in params.items()
                        if k not in _RESERVED and "=" not in str(x)}
                lines.append(result_line(arm, metric, v, seed=seed, **safe))
                if metric not in ("wall_s", "usd"):         # the run's cost, as run-seeds does
                    lines.append(result_line(arm, "wall_s", round(dt, 3), seed=seed, **safe))
                    if rate > 0:
                        lines.append(result_line(arm, "usd", round(dt / 3600 * rate, 9),
                                                 seed=seed, **safe))
                got.append(f"{arm} {metric}={v:g}")
            wall = time.monotonic() - t0
            if log:
                log(f"seed {seed}: {', '.join(got)} ({wall:.1f} s)")
            out = self.work(study_id, worker=name, seed=seed, results=lines, failed=failed,
                            wall_s=wall, lease_s=lease_s)

    def wait_study(self, study_id: str, timeout: float = 24 * 3600,
                   poll_s: float = 30.0) -> Study:
        """Poll until the study stops running and return it. Raises TimeoutError after
        `timeout` seconds (the study keeps running in RunLab)."""
        deadline = time.monotonic() + timeout
        while True:
            s = self.study(study_id)
            if s.get("state") != "running":
                return s
            if time.monotonic() + poll_s > deadline:
                raise TimeoutError(f"study {study_id} still running after {timeout:.0f}s")
            time.sleep(poll_s)


    # ------------------------------------------------------- research requests

    def file_request(self, project: str, change: str, baseline: str, metric: str,
                     max_usd: float, hours_per_run: float, *, command: str | None = None,
                     cmd: str | None = None, usd_per_hour: float | None = None,
                     effect: float | None = None, sd: float | None = None,
                     alpha: float | None = None, hypothesis: str | None = None,
                     template: str | None = None) -> ResearchRequest:
        """Ask "does `change` beat `baseline` on `metric` within `max_usd`?" and get the
        request, state `quoted`, priced before anything runs: `quote["p_decided"]` is the
        chance the run's own sequential test decides within the cap. Hosted: name one of your
        training `command`s. On your machine: give `cmd` (with {arm} and {seed}) and
        `usd_per_hour`, what an hour of it costs. Nothing runs until `start_request`."""
        body: dict[str, Any] = {"project": project, "change": change, "baseline": baseline,
                                "metric": metric, "max_usd": max_usd,
                                "hours_per_run": hours_per_run}
        if cmd is not None:
            body.update(worker=True, cmd=cmd, usd_per_hour=usd_per_hour)
        for k, v in (("command", command), ("effect", effect), ("sd", sd), ("alpha", alpha),
                     ("hypothesis", hypothesis), ("template", template)):
            if v is not None:
                body[k] = v
        return cast("ResearchRequest", self.request("POST", "/research/requests", body))

    def request_templates(self) -> dict[str, RequestTemplatesTemplatesValue]:
        """The templates `file_request(template=...)` may name, e.g. `ablation`."""
        return cast("dict[str, RequestTemplatesTemplatesValue]",
                    self.request("GET", "/research/request-templates")["templates"])

    def register_request(self, request_id: str, *, anyway: bool = False) -> ResearchRequest:
        """Fix a quoted request's plan before any seed runs. A quote of `unlikely` declines
        it (state `declined`, with the cap that would do) unless `anyway`."""
        return cast("ResearchRequest", self.request("POST", f"{_req(request_id)}/register",
                            {"anyway": True} if anyway else {}))

    def start_request(self, request_id: str, *, worker: bool = False,
                      params: dict[str, Any] | None = None,
                      arm_params: dict[str, dict[str, Any]] | None = None) -> RequestStarted:
        """Run a registered request; returns `{"request", "study"}`. `worker=True`: your
        machine runs it with `run_worker(study_id=study["id"], cmd=cmd)`. A refusal raises
        RunLabError (400) before anything runs. Never retried."""
        body: dict[str, Any] = {"worker": True} if worker else {}
        if params:
            body["params"] = params
        if arm_params:
            body["arm_params"] = arm_params
        return cast("RequestStarted", self.request("POST", f"{_req(request_id)}/start", body))

    def research_request(self, request_id: str) -> ResearchRequest:
        """One request (`req_...`): its quote, plan, study and, once decided, `decision`."""
        return cast("ResearchRequest", self.request("GET", _req(request_id)))

    def research_requests(self, project: str = "",
                          limit: int = 50) -> list[RequestListRequestsItem]:
        """Requests, newest first, one row each."""
        return cast("list[RequestListRequestsItem]",
                    self.request("GET", "/research/requests", params={
                        "project": project or None, "limit": limit})["requests"])

    def wait_request(self, request_id: str, timeout: float = 24 * 3600,
                     poll_s: float = 30.0) -> ResearchRequest:
        """Poll until the request is no longer `registered` or `running` and return it.
        Raises TimeoutError after `timeout` seconds (the request keeps running)."""
        deadline = time.monotonic() + timeout
        while True:
            r = self.research_request(request_id)
            if r.get("state") not in ("registered", "running"):
                return r
            if time.monotonic() + poll_s > deadline:
                raise TimeoutError(f"request {request_id} still {r.get('state')} after "
                                   f"{timeout:.0f}s")
            time.sleep(poll_s)

    def deliverable(self, request_id: str) -> Deliverable:
        """A decided request's deliverable: `format`, `body` (request, quote, plan and its
        text, decision, per-seed paired differences) and `sha256` over `body`."""
        return cast("Deliverable", self.request("GET", f"{_req(request_id)}/deliverable"))

    def verify_deliverable(self, deliverable: dict[str, Any]) -> DeliverableCheck:
        """Recompute what a deliverable claims (hash, spend <= cap, the test from its
        per-seed values, the plan's hash): `status` pass or fail, `failed`, `checks`."""
        return cast("DeliverableCheck",
                    self.request("POST", "/research/requests/verify", {"deliverable": deliverable},
                                 retry=True))

    def ask(self, project: str, change: str, baseline: str, metric: str, max_usd: float,
            hours_per_run: float, *, cmd: str | None = None, anyway: bool = False,
            timeout: float = 24 * 3600, poll_s: float = 30.0, log: Any = None,
            **options: Any) -> ResearchRequest:
        """One call from question to decided request: `file_request`, `register_request`,
        `start_request`, then wait. With `cmd` the seeds run here (`run_worker`; give
        `usd_per_hour`); else name a hosted `command`. Returns the request as it ended:
        `declined` when the quote is unlikely (unless `anyway`), else `decision["outcome"]`.
        `options`: file_request's keyword arguments."""
        r = self.file_request(project, change, baseline, metric, max_usd, hours_per_run,
                              cmd=cmd, **options)
        r = self.register_request(r["id"], anyway=anyway)
        if r.get("state") != "registered":
            return r
        out = self.start_request(r["id"], worker=cmd is not None)
        if cmd is not None:
            self.run_worker(out["study"]["id"], cmd, timeout=None, log=log)
        return self.wait_request(r["id"], timeout=timeout, poll_s=poll_s)


def _pages(read: Callable[[Any], list[Any]], page: int) -> Iterator[Any]:
    """The rows of `read(before)`, page after page. A RunLab from before paging ignores
    `before` and repeats its first page: that raises instead of looping or stopping short."""
    before, seen = None, set()
    while rows := read(before):
        if rows[0]["id"] in seen:
            raise RunLabError(200, f"this RunLab lists only its newest {len(seen)}: it does not "
                              "support paging yet")
        yield from rows
        if len(rows) < page:
            return
        seen.update(r["id"] for r in rows)
        before = rows[-1]["id"]


def _given(**options: Any) -> dict[str, Any]:
    """The options that were given: RunLab picks the default of the others."""
    return {k: v for k, v in options.items() if v is not None}


class Project:
    """Reuse a project name and the same RunLab connection across calls."""

    def __init__(self, client: RunLab, name: str) -> None:
        self.client = client
        self.name = name

    def plan(self, a: str, b: str, metric: str, hypothesis: str, n_max: int, *,
             better: Literal["auto", "higher", "lower"] | None = None,
             alpha: float | None = None, n_min: int | None = None,
             stopping: Literal["msprt", "fixed"] | None = None,
             scale: Literal["auto", "raw", "log", "logit", "rank"] | None = None,
             rope: float | None = None, margin_pct: float | None = None,
             amend: str | None = None,
             test: Literal["t", "auto", "calibrated"] | None = None,
             history: str | None = None) -> PlanReply:
        """`RunLab.plan` for this project, with the same options."""
        return self.client.plan(self.name, a, b, metric, hypothesis, n_max, better=better,
                                alpha=alpha, n_min=n_min, stopping=stopping, scale=scale,
                                rope=rope, margin_pct=margin_pct, amend=amend, test=test,
                                history=history)

    def record(self, arm: str, *, seed: int | None = None,
               params: dict[str, Any] | None = None, **metrics: float) -> Recorded:
        """Send one seed's metrics. Use record_lines for a batch."""
        return self.client.result(self.name, arm, seed=seed, params=params, **metrics)

    def record_lines(self, lines: str | list[str]) -> Recorded:
        return self.client.record(self.name, lines)

    def compare(self, a: str, b: str, metric: str, *,
                better: Literal["auto", "higher", "lower"] | None = None,
                alpha: float | None = None, margin: float | None = None,
                margin_pct: float | None = None) -> Comparison:
        """`RunLab.compare` for this project, with the same options."""
        return self.client.compare(self.name, a, b, metric, better=better, alpha=alpha,
                                   margin=margin, margin_pct=margin_pct)

    def report(self, *, arm: str = "", metric: str = "", q: float = 0.05) -> Report:
        return self.client.report(self.name, arm=arm, metric=metric, q=q)

    def history(self, limit: int = 50, recheck: bool = False, *,
                before: int | None = None) -> VerdictList:
        """`RunLab.verdicts` for this project."""
        return self.client.verdicts(self.name, limit, recheck, before=before)

    def iter_verdicts(self, *, page: int = 100) -> Iterator[VerdictListVerdictsItem]:
        """`RunLab.iter_verdicts` for this project."""
        return self.client.iter_verdicts(self.name, page=page)

    def import_runs(self, rows: list[dict[str, Any]], metrics: str | list[str], *,
                    arm: str = "experiment", seed: str = "seed",
                    source: str | None = None) -> Imported:
        """`RunLab.import_runs` into this project."""
        return self.client.import_runs(self.name, rows, metrics, arm=arm, seed=seed,
                                       source=source)

    def import_from(self, source: str, metrics: str | list[str], *,
                    arm: str | None = None, tracking_uri: str = "",
                    include_unfinished: bool = False, dry_run: bool = False,
                    include_params: list[str] | None = None,
                    exclude_params: list[str] | None = None) -> dict[str, Any]:
        """`RunLab.import_from` into this project, with the same options."""
        return self.client.import_from(source, self.name, metrics, arm=arm,
                                       tracking_uri=tracking_uri,
                                       include_unfinished=include_unfinished, dry_run=dry_run,
                                       include_params=include_params,
                                       exclude_params=exclude_params)

    def compare_evals(self, a: list[dict[str, Any]], b: list[dict[str, Any]], *,
                      source: Literal["items", "braintrust", "langfuse", "langsmith"]
                      | None = None, alpha: float | None = None,
                      better: Literal["higher", "lower"] | None = None,
                      metrics: list[str] | None = None,
                      over: Literal["items", "formats"] | None = None) -> EvalComparison:
        """`RunLab.compare_evals` for this project, with the same options."""
        return self.client.compare_evals(self.name, a, b, source=source, alpha=alpha,
                                         better=better, metrics=metrics, over=over)

    def start_study(self, command: str, a: str, b: str, metric: str, max_usd: float, *,
                    params: dict[str, Any] | None = None,
                    arm_params: dict[str, dict[str, Any]] | None = None) -> Study:
        """`RunLab.start_study` for this project, with the same options."""
        return self.client.start_study(self.name, command, a, b, metric, max_usd,
                                       params=params, arm_params=arm_params)

    def start_worker_study(self, a: str, b: str, metric: str, max_usd: float,
                           usd_per_hour: float, *, params: dict[str, Any] | None = None,
                           arm_params: dict[str, dict[str, Any]] | None = None) -> Study:
        """`RunLab.start_worker_study` for this project: run its seeds with
        `client.run_worker(study["id"], cmd)`."""
        return self.client.start_worker_study(self.name, a, b, metric, max_usd, usd_per_hour,
                                              params=params, arm_params=arm_params)

    def studies(self, limit: int = 50, *, before: str | None = None) -> list[Study]:
        """`RunLab.studies` for this project."""
        return self.client.studies(self.name, limit, before=before)

    def iter_studies(self, *, page: int = 100) -> Iterator[Study]:
        """`RunLab.iter_studies` for this project."""
        return self.client.iter_studies(self.name, page=page)


def _req(request_id: str) -> str:
    return f"/research/requests/{urllib.parse.quote(request_id, safe='')}"


_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}\Z")
_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}\Z")
_VALUE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:+=-]{0,99}\Z")
_HOLE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_RESERVED = ("experiment", "metric", "value", "reported")   # not params of a RESULT line
_NUM = r"[-+]?(?:(?i:nan|inf(?:inity)?)(?!\w)|(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)"


def _worker_name() -> str:
    host = re.sub(r"[^A-Za-z0-9_.:-]", "-", socket.gethostname())[:40].lstrip("-_.:")
    return f"{host or 'worker'}-{os.getpid()}"


def fill(template: list[str], arm: str, seed: int, params: dict[str, Any]) -> list[str]:
    """`template` (a command split into words) with `{arm}`, `{seed}` and each param's
    `{name}` replaced inside every word; no shell ever parses the result. Names and values
    are checked first (letters, digits and `_.:+=-`, starting with a letter or digit), so
    none can start a flag or hold a space."""
    values = {"arm": arm, "seed": str(int(seed))}
    if not _NAME.match(arm):
        raise ValueError(f"bad arm name {arm[:40]!r}")
    for k, v in params.items():
        if not _KEY.match(str(k)) or not _VALUE.match(str(v)) or k in values:
            raise ValueError(f"bad param {str(k)[:40]}={str(v)[:40]!r}")
        values[str(k)] = str(v)
    missing = sorted({m for w in template for m in _HOLE.findall(w)} - set(values))
    if missing:
        raise ValueError(f"cmd needs {', '.join(missing)}: give them as params "
                         "(--param NAME=VALUE)")
    return [_HOLE.sub(lambda m: values[m.group(1)], w) for w in template]


def last_value(text: str, metric: str) -> float | None:
    """The last `<metric>=<value>` (or `<metric>: <value>`, a dict's `'<metric>': <value>`,
    a `tensor(<value>)`) in `text`; None if none. Another metric whose name ends in it is not
    it: `train/acc=`, `val.acc=`, `val-acc=` and `--acc=` are never read as `acc`."""
    hits = re.findall(rf"(?<![\w./-]){re.escape(metric)}['\"]?\s*[=:]\s*"
                      rf"(?:np\.float\d*\(|tensor\()?({_NUM})", text)
    return float(hits[-1]) if hits else None


def _run_arm(template: list[str], arm: str, seed: int, params: dict[str, Any], metric: str,
             cwd: str | None, timeout: float | None) -> float | None:
    argv = fill(template, arm, seed, params)
    try:
        p = subprocess.run(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode != 0:
        return None
    return last_value(p.stdout or "", metric)


@_arm_was_experiment
def result_line(arm: str, metric: str, value: float, *, seed: int | None = None,
                **params: Any) -> str:
    """`RESULT: <arm> <metric>=<value> seed=<n> [<param>=<value> ...]`.

    Names use letters, digits, `_`, `.` and `-`; parameter values cannot hold spaces or `=`.
    """
    for k, v in params.items():
        if k == "reported":                    # RunLab reads it as a paper's number
            raise ValueError("param 'reported' is reserved")
        if " " in str(v) or "=" in str(v):
            raise ValueError(f"param {k}={v!r}: values cannot hold spaces or '='")
    extra = "".join(f" {k}={v}" for k, v in params.items())
    return (f"RESULT: {arm} {metric}={float(value)!r}"
            + ("" if seed is None else f" seed={int(seed)}") + extra)


# ------------------------------------------------------------- runlab login

def config_dir() -> Path:
    """Where `runlab login` keeps its key: $XDG_CONFIG_HOME/runlab, else ~/.config/runlab
    (a relative XDG_CONFIG_HOME is ignored, as the XDG spec says)."""
    xdg = os.environ.get("XDG_CONFIG_HOME") or ""
    return (Path(xdg) if os.path.isabs(xdg) else Path.home() / ".config") / "runlab"


def saved_login() -> tuple[str, str]:
    """(url, key) that `runlab login` saved here, or ("", "")."""
    d = config_dir()
    try:
        token = (d / "token").read_text(encoding="utf-8").strip()
    except OSError:
        return "", ""
    try:
        url = (d / "url").read_text(encoding="utf-8").strip()
    except OSError:
        url = ""
    return _base(url or DEFAULT_URL), token


def _write_private(path: Path, text: str) -> None:
    """`text` into `path`, readable by you alone: the file is created 0600 (never briefly
    wider, whatever the umask) in a 0700 directory, then swapped in whole."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.unlink()
    except FileNotFoundError:
        pass
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def save_login(url: str, token: str) -> Path:
    """Save `token` for `url`; returns the token file's path. The old key goes first, so a
    key is never paired with another URL, even after a crash halfway."""
    d = config_dir()
    (d / "token").unlink(missing_ok=True)
    _write_private(d / "url", _base(url))
    _write_private(d / "token", token)
    return d / "token"


def forget_login() -> bool:
    """Delete the saved key and URL; whether there was a key."""
    d = config_dir()
    had = (d / "token").exists()
    for name in ("token", "url"):
        (d / name).unlink(missing_ok=True)
    return had


def default_project() -> tuple[str, str]:
    """(project, where it is set): env RUNLAB_PROJECT, else the one `runlab use NAME` saved
    on this machine, else ("", "")."""
    if name := os.environ.get("RUNLAB_PROJECT", "").strip():
        return name, "RUNLAB_PROJECT"
    try:
        name = (config_dir() / "project").read_text(encoding="utf-8").strip()
    except OSError:
        name = ""
    return (name, "runlab use") if name else ("", "")


def _cmd_use(args: Any) -> int:
    """`runlab use [NAME | --clear]`: save, show or forget the default project."""
    path = config_dir() / "project"
    if args.clear:
        path.unlink(missing_ok=True)
    elif args.name is not None:
        name = args.name.strip()
        if not name or not name.isprintable():
            print("error: give a project name", file=sys.stderr)
            return 2
        _write_private(path, name)
    name, where = default_project()
    print(f"default project: {_printable(name)} (from {where})" if name
          else f"no default project: set one with {args.prog} use NAME")
    return 0


def _base(url: str) -> str:
    return url.strip().rstrip("/")


class _BadURL(ValueError):
    """The URL given to RunLab cannot be used: `main` prints it as `error: ...`."""


def _checked(url: str) -> str:
    """`url` without its trailing slash, if it is http(s)://<host> with no credentials in it."""
    base = _base(url)
    parts = urllib.parse.urlsplit(base)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise _BadURL("url must be http:// or https://<host>")
    if parts.username or parts.password:
        raise _BadURL("pass the token as token=, not inside the url")
    return base


def _same(a: str, b: str) -> bool:
    return _base(a).lower() == _base(b).lower()


def _post_json(url: str, body: dict[str, Any], timeout: float) -> tuple[int, dict[str, Any]]:
    """POST JSON; (status, decoded body). Status 0 when RunLab cannot be reached."""
    req = urllib.request.Request(url, json.dumps(body).encode("utf-8"), {
        "Content-Type": "application/json", "Accept": "application/json",
        "User-Agent": f"runlab-client/{__version__}"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    except (urllib.error.URLError, OSError) as exc:
        return 0, {"error": f"cannot reach {url}: {getattr(exc, 'reason', exc)}"}
    try:
        out = json.loads(raw or b"{}")
    except ValueError:
        out = {}
    return status, out if isinstance(out, dict) else {}


def _printable(text: Any) -> str:
    """`text` with terminal control characters dropped: RunLab's words are printed to your
    terminal, where an escape sequence could rewrite what it shows."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f]", "", str(text))


def _own_page(link: str, base: str) -> bool:
    """`link` is an http(s) page on RunLab's own host, and not plain http when `base` is
    https: the only kind of link `login` opens in a browser."""
    to, at = urllib.parse.urlsplit(link), urllib.parse.urlsplit(base)
    return (to.scheme in ("http", "https") and bool(to.hostname)
            and to.hostname == at.hostname and not (at.scheme == "https" and to.scheme == "http"))


def _has_display() -> bool:
    """A browser here would open a window rather than take over this terminal (SSH, a
    headless GPU box)."""
    return sys.platform in ("darwin", "win32") or bool(
        os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def login(url: str | None = None, *, browser: bool = True, host: str | None = None,
          show: Any = None, timeout: float = 30.0) -> dict[str, Any]:
    """Sign this machine in (what `runlab login` runs): print a link and a code, open the
    link when there is a display, wait while you sign in with GitHub and approve, then save
    the new key (`save_login`). Returns `user`, `role` and `url`. A denial, an expired code
    or an unreachable RunLab raises RunLabError and saves nothing. `show` (a callable)
    receives each line meant for you (default: printed to stderr)."""
    say = show or (lambda line: print(line, file=sys.stderr))
    base = _checked(url or os.environ.get("RUNLAB_URL") or saved_login()[0] or DEFAULT_URL)
    parts = urllib.parse.urlsplit(base)
    if parts.scheme == "http" and parts.hostname not in ("localhost", "127.0.0.1", "::1"):
        say(f"warning: {base} is plain http, so the key would travel unencrypted")
    name = host or socket.gethostname()
    status, start = _post_json(f"{base}/auth/device/start", {"host": name}, timeout)
    if status != 200 or not start.get("device_code"):
        raise RunLabError(status, str(start.get("error") or "cannot start a sign-in"))
    link = _printable(start.get("verification_uri_complete") or start.get("verification_uri"))
    say(f"Sign in to RunLab: open {link}")
    say(f"and check that the page shows the code {_printable(start.get('user_code'))} (it "
        f"works for {int(start.get('expires_in') or 600) // 60} minutes; open it on any device).")
    own = _own_page(link, base)
    if not own:
        say(f"warning: that link is not RunLab's sign-in page on {parts.hostname}: "
            "not opened; open it only if you trust it")
    if browser and own and _has_display():
        try:
            webbrowser.open(link)
        except Exception as exc:  # noqa: BLE001 - the printed link still works
            say(f"(no browser opened: {exc}; open the link above)")
    say("Waiting for you to approve in the browser (Ctrl-C to stop)...")
    interval = float(start.get("interval") or 5)
    deadline = time.monotonic() + float(start.get("expires_in") or 600)
    while time.monotonic() < deadline:
        time.sleep(interval)
        status, out = _post_json(f"{base}/auth/device/poll",
                                 {"device_code": start["device_code"]}, timeout)
        err = out.get("error")
        if status == 200 and out.get("token"):
            save_login(base, str(out["token"]))
            return {"user": out.get("user"), "role": out.get("role"), "url": base}
        if err == "slow_down":
            interval = float(out.get("interval") or interval + 5)
        elif err == "expired_token":
            raise RunLabError(status, "the code expired: run `runlab login` again")
        elif err == "access_denied":
            raise RunLabError(status, "denied in the browser: nothing was saved")
        elif err != "authorization_pending" and status not in (0, *RETRY_STATUS):
            raise RunLabError(status, str(err or "the sign-in failed"))
    raise RunLabError(0, "the code expired: run `runlab login` again")


def _when(t: Any) -> str:
    """An epoch time as its UTC date, or "never"."""
    return time.strftime("%Y-%m-%d", time.gmtime(float(t))) if t else "never"


def _keys_text(keys: list[dict[str, Any]], prog: str) -> str:
    """`whoami --keys`: one line per live API key, `*` on the one this machine uses."""
    if not keys:
        return f"no API keys: `{prog} login` makes one"
    rows = [("", "ID", "NAME", "CREATED", "LAST USED")] + [
        ("*" if k.get("current") else "", _printable(k.get("id")), _printable(k.get("name") or ""),
         _when(k.get("created_at")), _when(k.get("last_used"))) for k in keys]
    width = [max(len(r[i]) for r in rows) for i in range(5)]
    lines = ["  ".join(c.ljust(width[i]) for i, c in enumerate(r)).rstrip() for r in rows]
    return "\n".join(lines + [f"* this machine. Revoke one: `{prog} logout --key ID`; every "
                              f"key and web sign-in: `{prog} logout --all`"])


def _revoke_keys(key: int | None, prog: str) -> int:
    """`logout --key ID`, or `logout --all` (key None): revoke at RunLab with the token
    this machine uses, by yourself. The saved key is forgotten here when it was revoked."""
    rl = RunLab(retries=0)
    if not rl.token:
        print(f"not logged in to {rl.url}: run `{prog} login`", file=sys.stderr)
        return 1
    try:
        out = rl.request("DELETE", "/me/keys" if key is None else f"/me/keys/{key}")
    except RunLabError as exc:
        print(f"error: {_printable(exc.message)}", file=sys.stderr)
        return 1
    if out.get("current") and saved_login()[1] == rl.token:
        forget_login()
    if key is None:
        n, m = int(out.get("keys") or 0), int(out.get("sessions") or 0)
        print(f"Signed out everywhere at {rl.url}: {n} API key{'s' * (n != 1)} revoked, "
              f"{m} web sign-in{'s' * (m != 1)} ended")
    else:
        print(f"Revoked key {key} at {rl.url}")
    if out.get("current"):
        print(f"this machine's key was one of them: `{prog} login` signs it in again",
              file=sys.stderr)
    elif rl.token.startswith("lr_"):
        print(f"note: your own token (lr_) still works: `{prog} login --rotate` replaces it",
              file=sys.stderr)
    return 0


def _rotate_token(url: str | None, prog: str) -> int:
    """`login --rotate`: a new token in place of the one this machine uses, the old one dead
    in the same step, by yourself. A saved key is replaced in its file; a token from the
    environment is printed once, for you to put wherever it is set."""
    rl = RunLab(url, retries=0)
    if not rl.token:
        print(f"not logged in to {rl.url}: run `{prog} login`", file=sys.stderr)
        return 1
    try:
        new = str(rl.request("POST", "/me/token/rotate")["token"])
    except RunLabError as exc:
        hint = (f": if it went through, the old token no longer works and `{prog} login` "
                "signs in again" if exc.status == 0 else "")
        print(f"error: {_printable(exc.message)}{hint}", file=sys.stderr)
        return 1
    saved_url, saved = saved_login()
    if saved and saved == rl.token and _same(rl.url, saved_url):
        print(f"Rotated: the new key is saved to {save_login(rl.url, new)}; the old one no "
              "longer works")
        return 0
    print(new)
    print("Rotated: the new token is above, shown once; the old one no longer works. Put it "
          "wherever RUNLAB_TOKEN is set (shell profile, .env, CI secret)", file=sys.stderr)
    return 0


def _cmd_login(args: Any) -> int:
    if getattr(args, "rotate", False):
        return _rotate_token(args.url, args.prog)
    try:
        who = login(args.url, browser=not args.no_browser)
    except RunLabError as exc:
        print(f"error: {_printable(exc.message)}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("stopped: nothing was saved", file=sys.stderr)
        return 130
    print(f"Logged in as {_printable(who['user'])}")
    return 0


def _cmd_whoami(args: Any) -> int:
    rl = RunLab(args.url)
    if not rl.token:
        print(f"not logged in to {rl.url}: run `{args.prog} login`", file=sys.stderr)
        return 1
    try:
        me = rl.me()
    except RunLabError as exc:
        hint = f": run `{args.prog} login`" if exc.status == 401 else ""
        print(f"error: {_printable(exc)}{hint}", file=sys.stderr)
        return 1
    print(f"{_printable(me.get('name'))} ({_printable(me.get('role'))}) at {rl.url}")
    if getattr(args, "keys", False):
        try:
            print(_keys_text(rl.request("GET", "/me/keys")["keys"], args.prog))
        except RunLabError as exc:
            print(f"error: {_printable(exc.message)}", file=sys.stderr)
            return 1
    return 0


def _cmd_logout(args: Any) -> int:
    if getattr(args, "key", None) is not None or getattr(args, "all", False):
        return _revoke_keys(None if args.all else args.key, args.prog)
    url, token = saved_login()
    if not token:
        print("not logged in on this machine")
        return 0
    try:
        RunLab(url, token, retries=0).request("DELETE", "/me/token")
        how = "key revoked"
    except RunLabError as exc:
        if exc.status == 400 and token.startswith("lr_"):     # a user token: rotate, not revoke
            forget_login()
            print(f"Logged out of {url} (forgotten here only)")
            print(f"note: your own token (lr_) still works: `{args.prog} login --rotate` "
                  "replaces it", file=sys.stderr)
            return 0
        if exc.status != 401:
            print(f"error: cannot revoke the key at {url}: {_printable(exc.message)}. It stays "
                  f"saved: run `{args.prog} logout` again, or delete {config_dir() / 'token'} to forget it "
                  "here only", file=sys.stderr)
            return 1
        how = "the key had already stopped working"
    forget_login()
    print(f"Logged out of {url} ({how})")
    if os.environ.get("RUNLAB_TOKEN"):
        print("note: RUNLAB_TOKEN is still set in this shell", file=sys.stderr)
    return 0


def _cmd_link(args: Any) -> int:
    rl = RunLab(args.url)
    try:
        if args.command == "link" and args.repo:
            out = rl.link(args.repo, args.project or None, replace=args.replace)
            how = "took over another user's link of" if out["replaced"] else "linked"
            print(f"{how} {out['repo']} to your projects {', '.join(out['projects'])}: its pull "
                  "requests get the `runlab verdict` check")
            return 0
        mine = rl.links()
        if args.command == "link":
            for x in mine:
                print(f"{x['repo']}  projects {', '.join(x['projects'])}")
            if not mine:
                print(f"no links: `{args.prog} link owner/name` adds one (a repository you own "
                      "needs none)")
            return 0
        found = [x for x in mine if x["repo"] == args.repo.strip().lower()]
        if not found:
            print(f"error: no link of yours for {args.repo}", file=sys.stderr)
            return 1
        rl.unlink(found[0]["id"])
        print(f"unlinked {found[0]['repo']}")
        return 0
    except RunLabError as exc:
        hint = f": run `{args.prog} login`" if exc.status == 401 else ""
        print(f"error: {_printable(exc)}{hint}", file=sys.stderr)
        return 1


DEMO_SEEDS = 10
QUICKSTART = ("https://github.com/omer-nachman/runlab-python/blob/main/examples/"
              "quickstart.py")


def _demo_train(arm: str, seed: int) -> float:
    """The demo's simulated training run, as in examples/quickstart.py: accuracy 0.80 with
    seed noise (sd 0.01), and the change ("treatment") adds +0.02."""
    rng = random.Random(f"{arm}-{seed}")
    return 0.80 + rng.gauss(0, 0.01) + (0.02 if arm == "treatment" else 0.0)


def _anonymous_demo(rl: RunLab, prog: str) -> int:
    """The demo's verdict without an account: RunLab judges its own simulated sample. Nothing
    is sent or stored, on this machine or in RunLab."""
    t0 = time.monotonic()
    try:
        d = rl.request("GET", "/demo/verdict")
    except RunLabError as exc:
        print(f"error: {_printable(exc)}", file=sys.stderr)
        if exc.status in (401, 404):             # a RunLab that has no demo without sign-in
            print(f"`{prog} login`, then `{prog} demo`, runs it in a project of yours.",
                  file=sys.stderr)
        return 1
    print(f"{d['seeds']} seeds per arm, treatment vs baseline on {d['metric']}. {d['note']}\n")
    print(d["text"])
    for c in d["claims"]:
        print(f"{c['status']}: {c['quote']}")
    print(f"\nDone in {time.monotonic() - t0:.1f} s, no sign-in, nothing stored.\n"
          f"Next, your own runs (W&B, MLflow or CSV):\n  {prog} login\n"
          f"  {prog} import runs.csv --project P --metric acc --compare A B")
    return 0


def _cmd_demo(args: Any) -> int:
    """The whole loop on simulated numbers: plan, record 10 seeds per arm, compare, check it is
    quotable; prints the verdict and where to go next. Signed in, it runs in --project; else
    RunLab judges the same numbers without an account."""
    def say(line: str) -> None:
        print(line, file=sys.stderr)

    t0, project = time.monotonic(), args.project
    try:
        rl = RunLab(args.url)
        if not rl.token:
            return _anonymous_demo(rl, args.prog)
        say(f"1/4 plan: treatment vs baseline on acc, {DEMO_SEEDS} seeds, one test at the end")
        rl.plan(project, "treatment", "baseline", "acc", n_max=DEMO_SEEDS, stopping="fixed",
                hypothesis="the change raises accuracy")
        say(f"2/4 record: {DEMO_SEEDS} seeds per arm (simulated: the change adds +0.02)")
        rl.record(project, [result_line(arm, "acc", round(_demo_train(arm, seed), 6), seed=seed)
                            for seed in range(DEMO_SEEDS) for arm in ("treatment", "baseline")])
        say("3/4 compare: paired test over the shared seeds")
        v = rl.compare(project, "treatment", "baseline", "acc")
        say("4/4 report: may a write-up quote it?")
        claims = rl.report(project, arm="treatment", metric="acc").get("claims") or []
        listed = rl.verdicts(project, limit=1)
        rows = listed.get("verdicts") if isinstance(listed, dict) else listed
    except RunLabError as exc:
        print(f"error: {_printable(exc)}", file=sys.stderr)
        return 1
    except ValueError as exc:                    # a project name RunLab cannot store
        print(f"error: {_printable(exc)}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("stopped", file=sys.stderr)
        return 130
    print()
    print(v.get("text") or v.get("verdict"))
    for c in claims:
        print(f"{c.get('status')}: {c.get('quote')}")
    vid = rows[0].get("id") if rows and isinstance(rows[0], dict) else None
    if vid is not None:
        print(f"\nThe verdict page: {rl.url}/v/{vid}")
    print(f"\nDone in {time.monotonic() - t0:.0f} s, in your project `{project}`. The numbers "
          "were simulated.\nNext, your own runs: replace train() in " + QUICKSTART)
    return 0


# ---------------------------------------------------------------- command line

def _cmd_mcp(args: Any) -> int:
    try:
        from . import mcp_server
    except ImportError as exc:     # the optional extra is missing (or too old)
        print(f"error: `{args.prog} mcp` needs the MCP SDK: pip install 'runlab-client[mcp]' "
              f"({exc})", file=sys.stderr)
        return 2
    mcp_server.serve(args.url, read_only=args.read_only)
    return 0


def _workflow_parsers(sub: Any) -> None:
    record = sub.add_parser("record", help="record a seed or RESULT lines from a log")
    record.add_argument("--project", help="the RunLab project (default: `runlab use`)")
    source = record.add_mutually_exclusive_group(required=True)
    source.add_argument("--arm", help="name of the arm for one seed")
    source.add_argument("--file", metavar="LOG", help="read only RESULT: lines (- for stdin)")
    record.add_argument("--seed", type=int, help="seed for --arm")
    record.add_argument("--metric", action="append", metavar="NAME=VALUE",
                        help="metric for --arm (repeatable)")
    history = sub.add_parser("history", help="list recorded verdicts, newest first")
    history.add_argument("--project", default="", help="limit to one project (default: all)")
    history.add_argument("--limit", type=int, default=50, help="maximum verdicts (default 50); "
                         "above 500 it asks for them page by page")
    history.add_argument("--recheck", action="store_true", help="check for stale verdicts")
    doctor = sub.add_parser("doctor", help="check local setup and optional integrations")
    doctor.add_argument("--online", action="store_true", help="also verify sign-in with RunLab")
    for command in (record, history, doctor):
        command.add_argument("--url", help="RunLab URL (default RUNLAB_URL or saved sign-in)")
        command.add_argument("--json", action="store_true", help="print machine-readable JSON")


def _record(rl: RunLab, args: Any) -> Recorded:
    if args.file is not None:
        if args.seed is not None or args.metric:
            raise ValueError("use --seed and --metric with --arm only")
        if args.file == "-":
            lines = _results(sys.stdin)
        else:
            with Path(args.file).open(encoding="utf-8") as log:
                lines = _results(log)
    else:
        if args.seed is None or not args.metric:
            raise ValueError("give --seed N and --metric NAME=VALUE with --arm")
        metrics: dict[str, float] = {}
        for pair in args.metric:
            key, _, value = pair.partition("=")
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]*", key) or not value:
                raise ValueError("give --metric NAME=VALUE, e.g. --metric acc=0.91")
            if key in {"reported", "seed"}:
                raise ValueError(f"reserved metric {key!r}")
            if key in metrics:
                raise ValueError(f"repeated metric {key!r}")
            metrics[key] = float(value)
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]*", args.arm):
            raise ValueError("arm must start with a letter and use letters, digits, _ . -")
        lines = [result_line(args.arm, key, val, seed=args.seed) for key, val in metrics.items()]
    return rl.record(args.project, lines)


def _results(log: Iterable[str]) -> list[str]:
    lines = [line.strip() for line in log if line.lstrip().startswith("RESULT:")]
    if not lines:
        raise ValueError("no RESULT: lines found")
    return lines


def _doctor(rl: RunLab, args: Any) -> dict[str, Any]:
    from importlib.util import find_spec

    oidc = all(os.environ.get("ACTIONS_ID_TOKEN_REQUEST_" + k) for k in ("TOKEN", "URL"))
    auth = "key present" if rl.token else "GitHub Actions OIDC" if oidc else "missing"
    out: dict[str, Any] = {
        "client": __version__, "python": sys.version.split()[0], "credentials": auth,
        "available": [name for name in ("wandb", "mlflow", "yaml", "mcp") if find_spec(name)]}
    if not rl.token and not oidc:
        out["next"] = f"{args.prog} login"
    elif args.online:
        out["role"] = rl.me()["role"]
    return out


def _history(rl: RunLab, args: Any) -> Any:
    """`--limit` verdicts, newest first, in as many calls of 500 as they take."""
    out: Any = rl.verdicts(args.project, min(args.limit, 500), args.recheck)
    rows = out["verdicts"]
    if args.limit > 500 and len(rows) == 500:
        rows = list(itertools.islice(rl.iter_verdicts(args.project, page=500), args.limit))
        out = {**out, "verdicts": rows}
        if out.get("stale") is not None:
            out["stale"] = sum(bool(v.get("stale")) for v in rows)
    if len(rows) == args.limit:
        print(f"the newest {args.limit}: --limit N lists more", file=sys.stderr)
    return out


def _run_workflow(args: Any) -> int:
    try:
        rl = RunLab(args.url)
        out: Any
        if args.command == "doctor":
            out = _doctor(rl, args)
            lines = [f"{k}: {v}" for k, v in out.items() if k != "available"]
            lines.append("optional modules: " + (", ".join(out["available"]) or "none"))
        elif args.command == "record":
            out = _record(rl, args)
            lines = [f"{out['stored']} stored, {out['already']} already recorded"]
        else:
            if args.limit < 1:
                raise ValueError("give a positive --limit")
            out = _history(rl, args)
            lines = [f"#{v['id']} {v['project']}  {v['a']} vs {v['b']} on {v['metric']}: "
                     f"{v['verdict']}" + (" (stale)" if v.get("stale") else "")
                     for v in out["verdicts"]] or ["No recorded verdicts."]
    except (RunLabError, ValueError, OSError, KeyError, TypeError) as exc:
        hint = ""
        if isinstance(exc, RunLabError) and exc.status == 401:
            hint = f" (run {args.prog} login)"
        print(f"error: {_printable(exc)}{hint}", file=sys.stderr)
        return 1 if isinstance(exc, RunLabError) else 2
    print(json.dumps(out) if args.json else "\n".join(map(_printable, lines)))
    return int(args.command == "doctor" and args.online and "role" not in out)


def main(argv: list[str] | None = None, prog: str | None = None) -> int:
    """`runlab login | whoami | logout | demo | plan | compare | report | record | history |
    doctor | import | verdict | worker | format | format check | link | unlink | mcp | guide |
    check-claims | open-work` (see the module doc); also installed as `runlab-client`, and run by
    `python -m runlab_client`. Every hint names `prog`, the
    command that was run (default: `runlab-client` when run under that name, else `runlab`),
    so following it reaches this client and not another `runlab` on PATH."""
    import argparse

    if prog is None:
        prog = "runlab-client" if Path(sys.argv[0]).name.startswith("runlab-client") else "runlab"
    from ._cli import Parser

    argv = sys.argv[1:] if argv is None else argv
    if list(argv[:2]) == ["format", "check"]:     # `format SOURCE` writes; `format check` reads
        from . import formatcheck

        return formatcheck.main(argv[2:], prog)
    ap = Parser(prog=prog, description="RunLab from the command line.", given=argv)
    ap.add_argument("--version", action="version", version=f"runlab-client {__version__}")
    ap.set_defaults(prog=prog)
    sub = ap.add_subparsers(dest="command", required=True)
    lg = sub.add_parser("login", help="sign this machine in with GitHub",
                        description="Print a link and a code, open the link when this machine "
                        "has a display, and wait while you sign in with GitHub and approve. "
                        "The key is saved to ~/.config/runlab/token, readable by you alone.")
    lg.add_argument("--url", help="your RunLab URL (default: env RUNLAB_URL, else the one you "
                    f"logged in to, else {DEFAULT_URL})")
    lg.add_argument("--no-browser", action="store_true", help="only print the link")
    lg.add_argument("--rotate", action="store_true", help="replace the key or token this "
                    "machine uses with a new one; the old one stops working at once")
    who = sub.add_parser("whoami", help="who this machine is signed in as")
    who.add_argument("--url", help="your RunLab URL (default: the one you logged in to)")
    who.add_argument("--keys", action="store_true", help="also list your live API keys, the "
                     "one this machine uses marked *")
    out = sub.add_parser("logout", help="revoke the saved key and delete it")
    g = out.add_mutually_exclusive_group()
    g.add_argument("--key", type=int, metavar="ID", help="revoke your API key ID instead (a "
                   f"lost laptop's), as `{prog} whoami --keys` lists them")
    g.add_argument("--all", action="store_true", help="sign out everywhere: revoke every API "
                   "key of yours and end every web sign-in")
    us = sub.add_parser("use", help="set the project that commands use without --project",
                        description="Save NAME as the default project on this machine, for "
                        "every command that takes --project except history, demo, link and "
                        "verdict. The commands name the project they took from it. With no "
                        "NAME: show the default. RUNLAB_PROJECT, when set, comes first.")
    us.add_argument("name", nargs="?", metavar="NAME", help="the project")
    us.add_argument("--clear", action="store_true", help="forget the default project")
    dm = sub.add_parser("demo", help="try RunLab in one command, no sign-in: a 10-seed "
                        "comparison on simulated numbers, ending in a verdict",
                        description="Judge 10 simulated seeds per arm and print the verdict. "
                        "Without a sign-in nothing is stored; signed in, it plans, records, "
                        "compares and reports in the project --project.")
    dm.add_argument("--project", default="runlab-demo",
                    help="signed in: the project to use (default: runlab-demo)")
    dm.add_argument("--url", help="your RunLab URL (default: env RUNLAB_URL, else the one you "
                    f"logged in to, else {DEFAULT_URL})")
    dm.add_argument("--no-browser", action="store_true", help=argparse.SUPPRESS)  # no sign-in
    ln = sub.add_parser("link", help="link a GitHub repository to your projects, or list "
                        "your links", description="Link a repository the RunLab GitHub App is "
                        "installed on, so its pull requests get the `runlab verdict` check from "
                        "your results. Needs full control of the repository on GitHub (its top "
                        "role). With no repository: list your links.")
    ln.add_argument("repo", nargs="?", help="owner/name")
    ln.add_argument("--project", action="append", metavar="NAME_OR_GLOB",
                    help="a project its checks may read (repeatable; default every one)")
    ln.add_argument("--replace", action="store_true", help="take over another user's link")
    ln.add_argument("--url", help="your RunLab URL (default: the one you logged in to)")
    ul = sub.add_parser("unlink", help="remove your link of a GitHub repository")
    ul.add_argument("repo", help="owner/name")
    ul.add_argument("--url", help="your RunLab URL (default: the one you logged in to)")
    w = sub.add_parser("worker", help="run a study's seed pairs on this machine",
                       description="Run seed pairs of a planned comparison here and post the "
                       "numbers to RunLab until its sequential test decides, n_max seeds ran "
                       "or the next pair would pass --max-usd.")
    w.add_argument("--url", help="your RunLab URL (default: env RUNLAB_URL, else the one you "
                   "logged in to)")
    w.add_argument("--token", help="your API token (default: env RUNLAB_TOKEN, else the key "
                   "runlab login saved)")
    w.add_argument("--cmd", required=True, help='the training command, with {arm}, {seed} and '
                   'param names as placeholders, e.g. "python train.py --arm {arm} --seed '
                   '{seed}"; it prints <metric>=<value>')
    w.add_argument("--study", help="work on this study (st_...) instead of starting one")
    w.add_argument("--project", help="the RunLab project (default: `runlab use`)")
    w.add_argument("--a", help="the treatment arm")
    w.add_argument("--b", help="the baseline arm")
    w.add_argument("--metric", help="the planned metric")
    w.add_argument("--max-usd", type=float, help="the study's dollar cap")
    w.add_argument("--usd-per-hour", type=float, help="what an hour of this machine costs")
    w.add_argument("--param", action="append", default=[], metavar="NAME=VALUE",
                   help="a placeholder's value for both arms (repeatable)")
    w.add_argument("--arm-param", action="append", default=[], metavar="ARM:NAME=VALUE",
                   help="a placeholder's value for one arm (repeatable)")
    w.add_argument("--worker", help="this worker's name; the same name resumes its pair")
    w.add_argument("--lease-s", type=float, help="seconds a pair stays reserved for this "
                   "worker (default 3600); set it above one pair's run time")
    w.add_argument("--timeout", type=float, help="seconds per run; a longer run counts as "
                   "failed")
    w.add_argument("--cwd", help="where the command runs (default: here)")
    mc = sub.add_parser("mcp", help="serve RunLab's verdict tools to your coding agent over "
                        "MCP (stdio)", description="RunLab's tools for a coding agent, "
                        "started by its MCP client, e.g. `claude mcp add runlab -- runlab-client "
                        "mcp`. Its tools call RunLab with this machine's sign-in. Needs the "
                        "extra: pip install 'runlab-client[mcp]'.")
    mc.add_argument("--url", help="your RunLab URL (default: env RUNLAB_URL, else the one you "
                    "logged in to)")
    mc.add_argument("--read-only", action="store_true", help="serve only the tools that read: "
                    "no plans, results, verdicts or studies are added")
    sub.add_parser("guide", help="print the guide for coding agents that ships with this version",
                   description="How a coding agent uses RunLab: sign-in, the loop from plan to "
                   "report, and the rules. The text of AGENTS.md for the installed version; "
                   "offline, no sign-in.")
    from . import claims, commands, openformat, openwork, trackers, verdict

    _workflow_parsers(sub)
    claims.add_parser(sub)
    commands.add_parser(sub)
    openwork.add_parser(sub)
    verdict.add_parser(sub)
    trackers.add_parser(sub)
    openformat.add_parser(sub)
    args, extra = ap.parse_known_args(argv)
    ap.finish(sub.choices[args.command], args, extra)
    try:
        return _run(ap, args)
    except _BadURL as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except (RunLabError, OSError):          # RunLab's answer or this machine, not a bug
        raise
    except Exception as exc:
        from . import crashreport

        crashreport.offer(exc, args.command, getattr(args, "url", None))
        raise


def _run(ap: Any, args: Any) -> int:
    from . import claims, commands, openformat, openwork, trackers, verdict

    if args.command in ("record", "history", "doctor"):
        return _run_workflow(args)
    if args.command == "verdict":
        return verdict.run(args)
    if args.command in commands.NAMES:
        return commands.run(args)
    if args.command == "open-work":
        return openwork.run(args)
    if args.command == "import":
        return trackers.run(args)
    if args.command == "format":
        return openformat.run(args)
    if args.command == "mcp":
        return _cmd_mcp(args)
    if args.command == "guide":
        print((Path(__file__).parent / "AGENTS.md").read_text(encoding="utf-8"), end="")
        return 0
    if args.command == "check-claims":
        return claims.run()
    if args.command != "worker":
        return {"login": _cmd_login, "whoami": _cmd_whoami, "logout": _cmd_logout,
                "demo": _cmd_demo, "use": _cmd_use, "link": _cmd_link, "unlink": _cmd_link}[args.command](args)
    try:
        rl = RunLab(args.url, args.token)
        sid = args.study
        if not sid:
            need = [f"--{k.replace('_', '-')}" for k in ("project", "a", "b", "metric",
                                                         "max_usd", "usd_per_hour")
                    if getattr(args, k) is None]
            if need:
                ap.error(f"give --study, or {' '.join(need)} to start one")
            bad = [x for x in args.param if "=" not in x] + [
                x for x in args.arm_param if ":" not in x or "=" not in x.partition(":")[2]]
            if bad:
                ap.error(f"give --param NAME=VALUE and --arm-param ARM:NAME=VALUE, not {bad[0]!r}")
            params = dict(kv.split("=", 1) for kv in args.param)
            per: dict[str, dict[str, str]] = {}
            for x in args.arm_param:
                arm, _, kv = x.partition(":")
                k, _, v = kv.partition("=")
                per.setdefault(arm, {})[k] = v
            other = sorted(set(per) - {args.a, args.b})
            if other:
                raise ValueError(f"--arm-param names {', '.join(other)}: give settings for "
                                 f"{args.a} or {args.b} (--a / --b)")
            template = shlex.split(args.cmd)
            for arm in (args.a, args.b):     # every placeholder filled before a study starts
                given = {**params, **per.get(arm, {})}
                if miss := sorted({m for w in template for m in _HOLE.findall(w)}
                                  - {"arm", "seed"} - set(given)):
                    raise ValueError(f"cmd needs {', '.join(miss)} for {arm}: give --param "
                                     f"{miss[0]}=VALUE (both arms) or --arm-param "
                                     f"{arm}:{miss[0]}=VALUE")
                fill(template, arm, 0, given)                   # names and values checked
            st = rl.start_worker_study(args.project, args.a, args.b, args.metric,
                                       args.max_usd, args.usd_per_hour, params=params,
                                       arm_params=per)
            sid = st["id"]
            print(f"study {sid}: {args.a} vs {args.b} on {args.metric}, up to "
                  f"{st.get('n_max')} seed pairs, cap ${args.max_usd:g}", file=sys.stderr)
        end = rl.run_worker(sid, args.cmd, worker=args.worker, cwd=args.cwd,
                            timeout=args.timeout, lease_s=args.lease_s,
                            log=lambda line: print(line, file=sys.stderr))
    except RunLabError as exc:
        print(f"error: {_printable(exc)}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"error: {_printable(exc)}", file=sys.stderr)
        return 2
    win = f", winner {end['winner']}" if end.get("winner") else ""
    print(f"study {sid}: {end.get('state')} ({end.get('decision')}{win}) after "
          f"{end.get('pairs')} pairs, ${float(end.get('usd') or 0):.4f}")
    print(json.dumps(end, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
