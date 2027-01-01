# AGENTS.md: using RunLab from a coding agent

Use this when a user asks whether a change (to a model, data, training recipe or prompt)
actually helped. RunLab turns per-seed numbers into a verdict with a 95 % confidence
interval, checked against a plan registered before the seeds ran. `runlab-client guide` prints
this page as it was when the installed version was released (offline, no sign-in).

## Setup

- **Install:** `pip install -U runlab-client` in the project's venv/conda env (Python 3.10+, zero
  dependencies). If pip refuses (`externally-managed-environment` or Python < 3.10), install the
  CLI with `uv tool install -U --force runlab-client` (code importing `runlab_client` still uses
  pip inside its own env).
- **Sign in:** with the MCP tools, call `login`, show the user the link and the code it returns,
  and call it again once they have approved. Without them, ask the user to run `runlab login`
  (opens GitHub sign-in in a browser). Never approve for them. After that, `RunLab()` and the MCP
  tools use the saved key, and `runlab whoami` confirms identity.
  `runlab demo` needs no sign-in: it judges simulated seeds (a smoke check only, never report its
  numbers).
- **CI / auth check:** In CI, set `RUNLAB_TOKEN` (and optional `RUNLAB_URL`, default
  `https://runlab.tools`), or grant `permissions: id-token: write` in GitHub Actions on a personal
  repo for keyless sign-in. Never print, log, or commit any token or `~/.config/runlab/token`.
  `RunLab().me()` returns `{"name": ..., "role": ...}` (`agent` can write; `viewer` is read-only).
  On 401, sign in again as above — don't retry.
- **Plugin (Claude Code and Codex):** a short skill plus the MCP tools, started by
  [uv](https://docs.astral.sh/uv/), so nothing else to install:
  `claude plugin marketplace add omer-nachman/runlab-python`, then
  `claude plugin install runlab@runlab`; in Codex `codex plugin marketplace add
  omer-nachman/runlab-python`, then `codex plugin add runlab@runlab`. As a session starts, a hook
  lists the user's unfinished comparisons (in Codex, approve it with `/hooks`).
- **MCP without the plugin:** `pip install -U 'runlab-client[mcp]'`, then register
  `runlab-client mcp` as a stdio MCP command (e.g. `claude mcp add runlab -- runlab-client mcp`).
- **MCP tools**, by step of the loop below: `login`, `whoami`; `open_work` (what is started
  and unfinished); `evidence` (what past studies found; `questions` asks about up to 100
  methods at once); `plan_study`; `sanity` (one short run's log, before you pay for its seeds);
  `record_results`, `import_runs`, `import_from`, or `start_worker_study` and `study_status`;
  `compare`, `compare_evals`; `research_verdicts`, `get_verdict`, `report`; and `file_request`,
  `start_request`, `request_status` for a study under a dollar cap. The prompt `did_it_help`
  walks the whole test.

## The loop

1. **Plan before any seed runs.** Call `open_work()` first (`runlab open-work` in a shell): if this
   comparison is already started, do its `next` step instead of planning it again. Then look at
   past studies (`evidence`): a replicated answer may be enough. Then call `plan(project=..., a=..., b=..., metric=..., hypothesis=..., n_max=N)`. `a`
   is the change, `b` is the baseline. The default `stopping="msprt"` lets a worker or a study stop
   as soon as the evidence decides; `stopping="fixed"` always runs all N seeds. The default
   `scale="auto"` uses `log` for latency/cost/perplexity/memory/throughput metrics and `raw`
   otherwise. Re-sending the same plan is safe; changing a plan needs `amend="<reason>"` (tell the
   user why). Before spending seeds, run one short run and pass its log to `sanity(log=...)`; fix
   what fails.
2. **Record or import seeds `0..N-1` for both arms**, using the same seeds for both and constant
   params across an arm's seeds:
   - From Python: `result(project=..., arm=..., seed=s, <metric>=value)` or `record(project=..., results=text)` with `RESULT: <arm> <metric>=<value> seed=<n>` lines.
   - From existing tracker runs: `runlab import wandb://ENTITY/PROJECT --project P --metric M` (or
     `mlflow://EXPERIMENT`, or a `.csv` path); unfinished runs are left out and counted.
     Add `--compare A B` for the verdict in the same command.
   - For offline export (no sign-in, including `lmeval:DIR` and `inspect:LOGS` / `.eval`):
     `runlab format SOURCE --project P [--metric M] -o FILE` writes a sealed `runlab.format/v1` file.
3. **Compare once:** `v = compare(project=..., a=..., b=..., metric=...)`, after all N seeds, or
   when a worker or a study says it has stopped. From a shell, `runlab plan`, `runlab compare` and
   `runlab report` do the same (`--json`).
4. **Report** to the user: write `v["safe_claim"]`, never what `v["do_not_claim"]` names, and do
   `v["next_step"]`. Add `v["verdict"]`, `v["prereg"]["status"]` and every entry in
   `v["warnings"]`; `v["text"]` is the full wording.
5. **Before claiming a win** in a paper, PR, or summary, call `report(project=...)`. Quote only
   claims with `status == "quotable"`, using their `quote`.

## Rules

- Don't call `compare` while seeds are still running. Its p-value is valid for one look; calling it
  again on grown data warns `peeking` and makes the pair `not_quotable` in `report()`. To stop
  early validly, keep the default `stopping="msprt"` and let the seeds run under
  `runlab worker --project ... --a ... --b ... --metric ... --max-usd ... --usd-per-hour ... --cmd "<cmd with {arm} {seed}>"`
  (stdout prints `<metric>=<value>`) or call `study = start_study(...)` and
  `wait_study(study_id=study["id"])`.
- Without a verdict, don't write that a change improved anything: say how many runs there were and
  that it is not tested. `runlab-client check-claims` looks for such a sentence before an agent
  finishes (a Stop hook, off unless you install the plugin `runlab-check@runlab`).
- `no_detectable_difference` is not "no effect". Say "no detectable difference at N seeds". To test
  equivalence, pass `margin=<smallest difference that matters>` (metric units) or, for skewed
  metrics (latency, cost, loss), `margin_pct=<percent of baseline>`.
- `refused` is not an error to bypass. Read `refused_by` and `why`, fix the cause (e.g. equal
  tuning budgets for both arms), then compare again.
- `insufficient` means fewer than 2 seeds in an arm. Run more seeds.
- For item-level eval comparisons (0/1 or continuous per-item scores, or Braintrust / Langfuse /
  LangSmith experiment records), use `compare_evals(project=..., a=..., b=..., source=...)`.
- On a 400, read the message — it explains what is wrong and suggests the closest match for typos.
- When the user names a budget rather than a seed count ("is it worth $20 to find out?"), use a
  research request: `r = ask(project=..., change=..., baseline=..., metric=..., max_usd=...,
  hours_per_run=..., effect=..., sd=..., cmd="<train command with {arm} {seed}>", usd_per_hour=...)`.
  Pass `effect` and `sd` unless ≥ 2 pilot seeds per arm are already recorded; `max_usd` must buy at
  least 4 pairs (3 + 1 headroom). Tell the user the quote (`r["quote"]["status"]`, `p_decided`,
  `usd_mean`) and `r["decision"]["outcome"]`. A `declined` request ran nothing (do not call
  `deliverable` on it); its `decision["reason"]` names the cap that would decide. When `state ==
  "decided"`, fetch the bundle with `bundle = deliverable(request_id=r["id"])` and check it
  with `verify_deliverable(deliverable=bundle)`.
  Report `win_pending_audit` as a win not yet replicated on fresh seeds, never as `supported`.
- The client retries reads and idempotent writes (`plan`, `record`/`result`, `import_runs`/
  `import_from`, `compare`, `compare_evals`, `work`, `link`, `verify_deliverable`) on connection
  errors and 429/502/503/504; it never retries `unlink`, starting a study, or filing, registering,
  or starting a request. Re-sending `RESULT:` lines or imported rows is safe (duplicates are skipped).
- For pull-request checks, use `runlab verdict` (README, "Pull-request check") with `{sha7}` in arm
  names so each push is compared once.

## Reference

- [README.md](https://github.com/omer-nachman/runlab-python/blob/main/README.md): full guide, verdicts, CLI, and Python client reference.
- [API reference](https://omer-nachman.github.io/runlab-python/api.html) / [openapi.json](https://github.com/omer-nachman/runlab-python/blob/main/openapi.json): the HTTP contract (33 operations under `/api/v1`).
- [examples/quickstart.py](https://github.com/omer-nachman/runlab-python/blob/main/examples/quickstart.py): the full loop in Python.
- [examples/curl.sh](https://github.com/omer-nachman/runlab-python/blob/main/examples/curl.sh): the loop over HTTP.
