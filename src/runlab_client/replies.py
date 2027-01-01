"""Typed replies of the RunLab API: what each `RunLab` method returns.

Generated from openapi.json; do not edit. At run time every reply is a plain dict: these
names exist for type checkers and editors.

    from runlab_client.replies import Comparison, VerdictCode
"""

from __future__ import annotations

from typing import Any, Literal, TypedDict

__all__ = [
    "ApiWarning", "CI", "Comparison", "ComparisonBayes", "ComparisonPBetter",
    "ComparisonPrereg", "Deliverable", "DeliverableCheck", "EvalComparison",
    "EvalComparisonFindingsItem", "EvalComparisonRowsItem", "EvalVerdictCode", "EvidenceBatch",
    "EvidenceBatchAnswersItem", "EvidenceBatchAnswersItemGroupsItem",
    "EvidenceBatchAnswersItemGroupsItemPooled", "EvidenceBatchAnswersItemSuggest",
    "EvidenceExport", "EvidenceHistory", "EvidenceHistoryAnswersItem",
    "EvidenceHistoryFlipsItem", "EvidenceLabel", "EvidenceNext", "EvidenceNextRow",
    "EvidencePage", "EvidencePageGroupsItem", "EvidencePageGroupsItemPooled",
    "EvidencePageSuggest", "EvidencePrior", "EvidencePriorQuestion", "EvidenceRecord",
    "EvidenceRecordCost", "EvidenceRecordEffect", "EvidenceTrust", "Imported", "Me", "OpenWork",
    "OpenWorkItem", "PlanReply", "PlanReplyPlan", "PlanReplyPlanStopping",
    "PlanReplyPowerCheck", "Recorded", "Report", "ReportClaimsItem", "RepositoryLink",
    "RepositoryLinks", "RepositoryLinksLinksItem", "RequestList", "RequestListRequestsItem",
    "RequestStarted", "RequestTemplates", "RequestTemplatesTemplatesValue", "ResearchRequest",
    "ResearchRequestDecision", "ResearchRequestHistoryItem", "ResearchRequestPlan",
    "ResearchRequestQuote", "ResearchRequestRequest", "SanityReport", "SanityReportChecksItem",
    "Study", "StudyList", "StudyWork", "StudyWorkPair", "Trust", "Unlinked", "Verdict",
    "VerdictCheck", "VerdictCode", "VerdictList", "VerdictListRecheck",
    "VerdictListRecheckPairsItem", "VerdictListVerdictsItem", "VerdictNow", "VerdictSeedsItem",
]


class Me(TypedDict):
    name: str
    role: str


class PlanReplyPlanStopping(TypedDict):
    rule: Literal["msprt", "fixed"]


class PlanReplyPlan(TypedDict):
    project: str
    treatment: str
    baseline: str
    metric: str
    statement: str
    n_min: int
    n_max: int
    alpha: float
    direction: Literal["higher", "lower"]
    stopping: PlanReplyPlanStopping
    sha256: str
    versions: int
    registered_at: float


class _PlanReplyPowerCheck(TypedDict):
    result: Literal["adequate", "underpowered", "unknown"]
    n_max: int
    pilot_seeds: int
    min_power: float


class PlanReplyPowerCheck(_PlanReplyPowerCheck, total=False):
    power: float
    seeds_needed: int
    why: str


class ApiWarning(TypedDict):
    kind: str
    message: str


class _PlanReply(TypedDict):
    plan: PlanReplyPlan
    power_check: PlanReplyPowerCheck
    text: str


class PlanReply(_PlanReply, total=False):
    warnings: list[ApiWarning]


class Recorded(TypedDict):
    project: str
    stored: int
    already: int


class _Imported(TypedDict):
    project: str
    runs: int
    added: int
    skipped: int


class Imported(_Imported, total=False):
    diverged: int
    unreadable: int
    unreadable_examples: list[str]
    experiments: list[str]


VerdictCode = Literal[
    "a_better", "b_better", "no_detectable_difference", "equivalent", "non_inferior",
    "insufficient", "refused"]

CI = list[float | None] | None

Trust = Literal["solid", "tentative", "unreliable"]


class ComparisonPrereg(TypedDict, total=False):
    status: Literal["ok", "deviation", "missing", "tampered"]
    ok: bool
    sha256: str
    issues: list[ApiWarning]


class ComparisonPBetter(TypedDict, total=False):
    p: float
    ci: list[float]
    delta: float
    method: Literal["paired", "auc"]
    n: int
    meaningful: bool


class ComparisonBayes(TypedDict, total=False):
    prior: Literal["flat", "history"]
    p_a_better: float
    ci: list[float]
    mean: float
    k: int
    tau: float
    flat: dict[str, Any]


class _Comparison(TypedDict):
    project: str
    a: str
    b: str
    metric: str
    verdict: VerdictCode


class Comparison(_Comparison, total=False):
    text: str
    diff: float | None
    ci: CI
    p: float | None
    test: str
    n: int
    n_a: int
    n_b: int
    alpha: float
    lower_better: bool
    looks: int
    warnings: list[ApiWarning]
    trust: Trust
    safe_claim: str
    do_not_claim: str
    next_step: str
    prereg: ComparisonPrereg
    refused_by: str
    why: str
    p_better: ComparisonPBetter | None
    bayes: ComparisonBayes | None


EvalVerdictCode = Literal[
    "a_better", "b_better", "no_detectable_difference", "mixed", "insufficient", "refused"]


class _EvalComparisonRowsItem(TypedDict):
    task: str
    metric: str
    verdict: EvalVerdictCode
    ci: CI
    p: float | None


class EvalComparisonRowsItem(_EvalComparisonRowsItem, total=False):
    n: int
    mean_a: float
    mean_b: float
    diff: float | None
    se: float | None
    p_holm: float | None
    significant: bool
    test: str
    clusters: int
    seeds: int
    formats: int
    only_a: int
    only_b: int
    naive_p_holm: float | None
    naive_significant: bool
    change: Literal["kept", "lost", "gained", "none"]
    note: str
    judge_gate: dict[str, Any]


class EvalComparisonFindingsItem(TypedDict, total=False):
    id: str
    detail: str


class _EvalComparison(TypedDict):
    project: str
    verdict: EvalVerdictCode
    alpha: float
    better: Literal["higher", "lower"]
    over: Literal["items", "formats"]
    tests: int
    rows: list[EvalComparisonRowsItem]
    only_a: list[str]
    only_b: list[str]
    text: str


class EvalComparison(_EvalComparison, total=False):
    findings: list[EvalComparisonFindingsItem]
    trust: Trust
    safe_claim: str
    do_not_claim: str
    next_step: str
    refused: list[str]
    warnings: list[ApiWarning]


class _SanityReportChecksItem(TypedDict):
    id: str
    status: Literal["pass", "warn", "fail"]
    detail: str


class SanityReportChecksItem(_SanityReportChecksItem, total=False):
    check: str
    hints: list[str]


class _SanityReport(TypedDict):
    ok: bool
    points: int
    checks: list[SanityReportChecksItem]
    text: str


class SanityReport(_SanityReport, total=False):
    first: float
    last: float


class VerdictListRecheckPairsItem(TypedDict):
    a: str
    b: str
    metric: str
    was: str
    now: str
    result: Literal["unchanged", "inputs_changed", "flipped"]


class VerdictListRecheck(TypedDict):
    unchanged: int
    inputs_changed: int
    flipped: int
    pairs: list[VerdictListRecheckPairsItem]


class _VerdictListVerdictsItem(TypedDict):
    id: int
    ts: float
    project: str
    a: str
    b: str
    metric: str
    verdict: VerdictCode
    n_a: int
    n_b: int
    text: str


class VerdictListVerdictsItem(_VerdictListVerdictsItem, total=False):
    diff: float | None
    ci: CI
    p: float | None
    stale: bool


class _VerdictList(TypedDict):
    stale: int | None
    verdicts: list[VerdictListVerdictsItem]


class VerdictList(_VerdictList, total=False):
    project: str
    recheck: VerdictListRecheck


class VerdictSeedsItem(TypedDict):
    seed: int
    a: float
    b: float
    d: float


class VerdictCheck(TypedDict):
    diff: float | None
    agrees: bool


class _VerdictNow(TypedDict):
    status: Literal["unchanged", "inputs_changed", "flipped", "unknown"]


class VerdictNow(_VerdictNow, total=False):
    verdict: str


class _Verdict(TypedDict):
    id: int
    project: str
    a: str
    b: str
    metric: str
    verdict: VerdictCode
    words: str
    seeds: list[VerdictSeedsItem]
    check: VerdictCheck
    now: VerdictNow


class Verdict(_Verdict, total=False):
    ts: float
    trust: Trust
    safe_claim: str
    do_not_claim: str
    next_step: str


class ReportClaimsItem(TypedDict):
    id: int
    a: str
    b: str
    metric: str
    verdict: VerdictCode
    status: Literal["quotable", "quotable_with_caveat", "not_quotable"]
    why: list[str]
    caveats: list[str]
    next: str
    quote: str


class Report(TypedDict):
    project: str
    m: int
    quotable: int
    quotable_with_caveat: int
    not_quotable: int
    claims: list[ReportClaimsItem]
    text: str


EvidenceLabel = Literal[
    "unknown", "reported_only", "reanalysed_only", "inconclusive", "supported", "refuted",
    "mixed"]


class _EvidencePageGroupsItemPooled(TypedDict):
    k: int
    mu: float
    lo: float
    hi: float


class EvidencePageGroupsItemPooled(_EvidencePageGroupsItemPooled, total=False):
    se: float
    tau2: float | None
    i2: float | None
    pi: list[float] | None


class EvidencePageGroupsItem(TypedDict):
    method: str
    baseline: str
    task: str
    metric: str
    label: EvidenceLabel
    trust: dict[str, int]
    why: str
    measured: int
    pooled: EvidencePageGroupsItemPooled | None
    records: list[str]
    conflict: bool


EvidenceTrust = Literal["reported", "re-analysed", "re-run", "replicated"]


class EvidenceRecordEffect(TypedDict, total=False):
    gain: float | None
    ci: CI
    se: float | None
    n: int | None
    level: float | None


class EvidenceRecordCost(TypedDict, total=False):
    gpu_h: float | None
    usd: float | None


class EvidenceRecord(TypedDict):
    schema: Literal["runlab.evidence/v1"]
    id: str
    method: str
    baseline: str
    task: str
    metric: str
    direction: Literal["higher", "lower"]
    trust: EvidenceTrust
    outcome: Literal["supports", "refutes", "inconclusive", "claimed"]
    effect: EvidenceRecordEffect | None
    cost: EvidenceRecordCost
    source: dict[str, Any]
    lineage: list[str]
    held: bool
    ts: float


class EvidencePageSuggest(TypedDict, total=False):
    methods: list[str]
    tasks: list[str]


class _EvidencePage(TypedDict):
    project: str


class EvidencePage(_EvidencePage, total=False):
    label: EvidenceLabel
    groups: list[EvidencePageGroupsItem]
    records: list[EvidenceRecord]
    held: int
    suggest: EvidencePageSuggest | None
    text: str
    claims: dict[str, int]
    questions: dict[str, int]


class EvidenceBatchAnswersItemGroupsItemPooled(TypedDict):
    k: int
    mu: float
    lo: float
    hi: float


class _EvidenceBatchAnswersItemGroupsItem(TypedDict):
    method: str
    baseline: str
    task: str
    metric: str
    label: EvidenceLabel
    trust: dict[str, int]
    why: str


class EvidenceBatchAnswersItemGroupsItem(_EvidenceBatchAnswersItemGroupsItem, total=False):
    measured: int
    pooled: EvidenceBatchAnswersItemGroupsItemPooled
    conflict: bool


class EvidenceBatchAnswersItemSuggest(TypedDict, total=False):
    methods: list[str]
    tasks: list[str]


class _EvidenceBatchAnswersItem(TypedDict):
    question: dict[str, Any] | str


class EvidenceBatchAnswersItem(_EvidenceBatchAnswersItem, total=False):
    error: str
    label: EvidenceLabel
    n_records: int
    groups: list[EvidenceBatchAnswersItemGroupsItem]
    more: int
    held: int
    suggest: EvidenceBatchAnswersItemSuggest


class EvidenceBatch(TypedDict):
    project: str
    answers: list[EvidenceBatchAnswersItem]
    labels: dict[str, int]
    errors: int


class EvidencePriorQuestion(TypedDict, total=False):
    method: str
    baseline: str
    task: str
    metric: str


class _EvidencePrior(TypedDict):
    project: str
    question: EvidencePriorQuestion | None
    k: int
    records: list[str]
    source: str | None
    mu: float | None
    pi: list[float] | None
    p_gain: float | None
    p_delta: float | None
    delta: float
    sd: float | None
    assurance: dict[str, float]
    seeds: int | None
    note: str
    text: str


class EvidencePrior(_EvidencePrior, total=False):
    unit: str | None
    k_family: int
    sd_source: str | None
    seeds_assurance: float | None


class EvidenceHistoryAnswersItem(TypedDict):
    ts: float
    label: EvidenceLabel
    records: int


EvidenceHistoryFlipsItem = TypedDict("EvidenceHistoryFlipsItem", {
    "ts": float,
    "from": EvidenceLabel,
    "to": EvidenceLabel,
})


class EvidenceHistory(TypedDict):
    project: str
    answers: list[EvidenceHistoryAnswersItem]
    flips: list[EvidenceHistoryFlipsItem]
    text: str


class _EvidenceNextRow(TypedDict):
    method: str
    baseline: str
    task: str
    metric: str
    label: EvidenceLabel
    measured: int
    chance: float
    seeds: int
    asked: float
    gpu_h: float | None


class EvidenceNextRow(_EvidenceNextRow, total=False):
    score: float | None


class _EvidenceNext(TypedDict):
    project: str
    rows: list[EvidenceNextRow]
    unpriced: list[EvidenceNextRow]
    questions: int
    seeds: int
    text: str


class EvidenceNext(_EvidenceNext, total=False):
    skipped: dict[str, int]


class EvidenceExport(TypedDict):
    schema: Literal["runlab.evidence/v1"]
    anonymized: bool
    total: int
    records: list[EvidenceRecord]
    next: str


class _Study(TypedDict):
    id: str
    state: Literal["running", "decided", "undecided", "budget", "killed", "failed", "lost", "refused"]
    project: str
    a: str
    b: str
    metric: str
    command: str
    max_usd: float
    started_at: float
    deadline_at: float | None
    detail: str


class Study(_Study, total=False):
    mode: Literal["hosted", "worker"]
    usd_per_hour: float | None
    n_max: int | None
    ended_at: float | None
    decision: str | None
    winner: str | None
    pairs: int | None
    usd: float | None


class StudyList(TypedDict):
    studies: list[Study]


class StudyWorkPair(TypedDict):
    seed: int
    arms: list[str]
    params: dict[str, Any]


class _StudyWork(TypedDict):
    study: Study
    pair: StudyWorkPair | None


class StudyWork(_StudyWork, total=False):
    retry_after_s: float


class OpenWorkItem(TypedDict):
    kind: Literal["plan", "study", "request"]
    id: str
    state: Literal["ready", "seeds_missing", "not_started", "running", "quoted", "registered", "queued"]
    project: str
    a: str
    b: str
    metric: str
    next: str
    last_at: float
    idle_days: float
    seeds: int | None
    n_max: int | None
    text: str


class OpenWork(TypedDict):
    items: list[OpenWorkItem]
    total: int


class _ResearchRequestRequest(TypedDict):
    project: str
    change: str
    baseline: str
    metric: str
    max_usd: float
    mode: str


class ResearchRequestRequest(_ResearchRequestRequest, total=False):
    hours_per_run: float
    usd_per_hour: float
    effect: float | None
    sd: float | None
    alpha: float
    hypothesis: str
    template: str


class ResearchRequestQuote(TypedDict, total=False):
    status: Literal["likely", "coin_flip", "unlikely"]
    p_decided: float
    p_futile_if_null: float
    n_cap: int
    usd_mean: float
    usd_p90: float


class ResearchRequestPlan(TypedDict, total=False):
    n_max: int
    alpha: float
    tau: float
    sha256: str


class ResearchRequestDecision(TypedDict, total=False):
    outcome: Literal["supported", "win_pending_audit", "not_replicated", "refused", "worse", "no_effect", "inconclusive", "over_budget", "declined", "error"]
    spent_usd: float | None
    unspent_usd: float | None
    pairs: int | None
    ci: CI
    p_final: float | None
    reason: str


class ResearchRequestHistoryItem(TypedDict):
    action: str
    state: str
    ts: float


class _ResearchRequest(TypedDict):
    id: str
    state: Literal["filed", "quoted", "registered", "running", "decided", "delivered", "declined"]
    request: ResearchRequestRequest
    history: list[ResearchRequestHistoryItem]


class ResearchRequest(_ResearchRequest, total=False):
    quote: ResearchRequestQuote | None
    plan: ResearchRequestPlan | None
    study: dict[str, Any] | None
    decision: ResearchRequestDecision | None


class _RequestListRequestsItem(TypedDict):
    id: str
    state: str
    project: str
    change: str
    baseline: str
    metric: str
    max_usd: float
    outcome: str


class RequestListRequestsItem(_RequestListRequestsItem, total=False):
    p_decided: float | None
    spent_usd: float | None


class RequestList(TypedDict):
    requests: list[RequestListRequestsItem]


class RequestTemplatesTemplatesValue(TypedDict, total=False):
    about: str
    max_usd_ceiling: float


class RequestTemplates(TypedDict):
    templates: dict[str, RequestTemplatesTemplatesValue]


class RequestStarted(TypedDict):
    request: ResearchRequest
    study: Study


class Deliverable(TypedDict):
    format: str
    body: dict[str, Any]
    sha256: str


class _DeliverableCheck(TypedDict):
    status: Literal["pass", "fail"]
    failed: list[str]
    checks: dict[str, Any]


class DeliverableCheck(_DeliverableCheck, total=False):
    outcome: str | None
    spent_usd: float | None
    max_usd: float | None


class RepositoryLink(TypedDict):
    id: int
    repo: str
    projects: list[str]
    replaced: bool


class _RepositoryLinksLinksItem(TypedDict):
    id: int
    repo: str
    projects: list[str]
    created_at: float


class RepositoryLinksLinksItem(_RepositoryLinksLinksItem, total=False):
    updated_at: float | None


class RepositoryLinks(TypedDict):
    links: list[RepositoryLinksLinksItem]


class Unlinked(TypedDict):
    unlinked: int
