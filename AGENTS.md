# AGENTS.md: using RunLab from a coding agent

Use this when a user asks whether a change (to a model, data, training recipe or prompt)
actually helped. RunLab turns per-seed numbers into a verdict with a 95 % confidence
interval, checked against a plan registered before the seeds ran.

## Setup

- **Install:** `pip install -U runlab-client` in the project's venv/conda env (Python 3.10+, zero
  dependencies). If pip refuses (`externally-managed-environment` or Python < 3.10), install the
  CLI with `uv tool install -U --force runlab-client` (code importing `runlab_client` still uses
  pip inside its own env).
- **Sign in:** Ask the user to run `runlab login` once (opens GitHub sign-in in a browser; never
  approve for them). After that, `RunLab()` uses the saved key automatically and `runlab whoami`
  confirms identity. `runlab demo` signs in and runs a simulated comparison in `runlab-demo` (a
  smoke check only, never report its numbers).
- **CI / auth check:** In CI, set `RUNLAB_TOKEN` (and optional `RUNLAB_URL`, default
  `https://runlab.tools`), or grant `permissions: id-token: write` in GitHub Actions on a personal
  repo for keyless sign-in. Never print, log, or commit any token or `~/.config/runlab/token`.
  `RunLab().me()` returns `{"name": ..., "role": ...}` (`agent` can write; `viewer` is read-only).
  On 401, ask the user to run `runlab login` again — don't retry.
- **MCP (optional):** With `pip install -U 'runlab-client[mcp]'`, register `runlab-client mcp` as
  a stdio MCP command (e.g. `claude mcp add runlab -- runlab-client mcp`). Its tools follow the
  same loop (`plan_study`, `record_results`, `compare`, `compare_evals`, `report`, plus `whoami`,
  `research_verdicts`, `get_verdict`, `study_status`, `start_worker_study`, `import_runs`,
  `import_from` for runs already logged) and rules below. Not signed in: call `login` and show
  the user the link and code it returns, then call it again. The prompt `did_it_help` walks
  the whole test.

## The loop

1. **Plan before any seed runs.** Call
   `plan(project=..., a=..., b=..., metric=..., hypothesis=..., n_max=N, stopping="fixed")`. `a` is
   the change, `b` is the baseline. (`plan` defaults to `stopping="msprt"` for sequential studies
   and `scale="auto"`, which uses `log` for latency/cost/perplexity/memory/throughput metrics and
   `raw` otherwise.) Re-sending the same plan is safe; changing a plan needs `amend="<reason>"`
   (tell the user why).
2. **Record or import seeds `0..N-1` for both arms**, using the same seeds for both and constant
   params across an arm's seeds:
   - From Python: `result(project=..., arm=..., seed=s, <metric>=value)` or `record(project=..., results=text)` with `RESULT: <arm> <metric>=<value> seed=<n>` lines.
   - From existing tracker runs: `runlab import wandb://ENTITY/PROJECT --project P --metric M` (or
     `mlflow://EXPERIMENT`, or a `.csv` path); unfinished runs are left out and counted.
   - For offline export (no sign-in, including `lmeval:DIR` and `inspect:LOGS` / `.eval`):
     `runlab format SOURCE --project P [--metric M] -o FILE` writes a sealed `runlab.format/v1` file.
3. **Compare once, after all N seeds:** `v = compare(project=..., a=..., b=..., metric=...)`.
4. **Report** to the user: quote `v["text"]`, then state `v["verdict"]`, `v["prereg"]["status"]`,
   and every entry in `v["warnings"]`.
5. **Before claiming a win** in a paper, PR, or summary, call `report(project=...)`. Quote only
   claims with `status == "quotable"`, using their `quote`.

## Rules

- Don't call `compare` while seeds are still running. Its p-value is valid for one look; calling it
  again on grown data warns `peeking` and makes the pair `not_quotable` in `report()`. To stop
  early validly, plan with `stopping="msprt"`, then either run seeds locally with
  `runlab worker --project ... --a ... --b ... --metric ... --max-usd ... --usd-per-hour ... --cmd "<cmd with {arm} {seed}>"`
  (stdout prints `<metric>=<value>`) or call `start_study(...)` and `wait_study(id)`.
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
  "decided"`, fetch and check the bundle with `deliverable(r["id"])` and `verify_deliverable(d)`.
  Report `win_pending_audit` as a win not yet replicated on fresh seeds, never as `supported`.
- The client retries reads and idempotent writes (`plan`, `record`/`result`, `import_runs`/
  `import_from`, `compare`, `compare_evals`, `work`, `link`, `verify_deliverable`) on connection
  errors and 429/502/503/504; it never retries `unlink`, starting a study, or filing, registering,
  or starting a request. Re-sending `RESULT:` lines or imported rows is safe (duplicates are skipped).
- For pull-request checks, use `runlab verdict` (README, "Pull-request check") with `{sha7}` in arm
  names so each push is compared once.

## Reference

- [README.md](https://github.com/omer-nachman/runlab-python/blob/main/README.md): full guide, verdicts, CLI, and Python client reference.
- [API reference](https://omer-nachman.github.io/runlab-python/api.html) / [openapi.json](https://github.com/omer-nachman/runlab-python/blob/main/openapi.json): the HTTP contract (24 operations under `/api/v1`).
- [examples/quickstart.py](https://github.com/omer-nachman/runlab-python/blob/main/examples/quickstart.py): the full loop in Python.
- [examples/curl.sh](https://github.com/omer-nachman/runlab-python/blob/main/examples/curl.sh): the loop over HTTP.
