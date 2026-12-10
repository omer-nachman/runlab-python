# AGENTS.md: using RunLab from a coding agent

Use this when a user asks whether a change (to a model, data, training recipe or prompt)
actually helped. RunLab turns per-seed numbers into a verdict with a 95 % confidence
interval, checked against a plan registered before the seeds ran.

## Setup

- `pip install -U runlab-client` in the venv or conda env that runs the code (Python 3.10+,
  no dependencies). It installs both the `runlab` command and `runlab_client`; `-U` upgrades
  an older copy to the latest release, so run it again to update.
- No venv, Python older than 3.10, or pip says "externally-managed-environment" (Homebrew):
  `uv tool install -U --force runlab-client` installs the command (uv fetches Python 3.10+;
  `--force` replaces a `runlab` an older install left behind). Code that imports
  `runlab_client` still needs the pip line in its own environment; one `runlab login` serves
  both.
- Access: the user runs `runlab login` once (it needs them to sign in with GitHub in a
  browser and approve, so ask them to run it; never approve for them). After that,
  `RunLab()` finds the saved key with no settings; `runlab whoami` shows who it signs in as.
  `runlab demo` signs in the same way, then runs the loop on simulated numbers in project
  `runlab-demo`: a check that everything works, not a result to report.
  In CI, `RUNLAB_TOKEN` (and `RUNLAB_URL`) are used instead; a GitHub Actions job with
  `permissions: id-token: write` in a repository of the user's own GitHub account needs no
  token once they have run `runlab login` (keyless; organization repositories use the GitHub
  App or a key).
  Never print, log or commit the token or `~/.config/runlab/token`.
- `RunLab().me()` checks access. It returns `{"name": ..., "role": "agent"}`. A 401 means a
  bad or revoked key; ask the user to run `runlab login` again, don't retry.
- Over MCP instead of Python: with `pip install -U 'runlab-client[mcp]'`, the user adds
  `runlab-client mcp` to the agent's MCP settings as a stdio command (Claude Code:
  `claude mcp add runlab -- runlab-client mcp`). Its tools follow the same loop:
  `plan_study`, `record_results`, `compare`, `report`, plus `whoami`, `research_verdicts`,
  `get_verdict`, `study_status`, `start_worker_study` and `compare_evals` (two eval runs
  scored item by item). The rules below apply unchanged.

## The loop

1. **Plan before any seed runs.** Pick the arms, the metric and the seed count. Call
   `plan(project, a, b, metric, hypothesis=..., n_max=N, stopping="fixed")`. `a` is the
   change, `b` the baseline. Registering the same plan again is harmless; a changed plan
   for the same pair needs `amend="<reason>"`, and you should tell the user why.
2. **Run seeds 0..N-1 for both arms**, with the same seeds for both. Change nothing else
   between arms; the same params on every seed of an arm. After each run, call
   `result(project, arm, seed=s, <metric>=value)`, or send the training log's
   `RESULT: <arm> <metric>=<value> seed=<n>` lines with `record(project, text)`.
   Seeds the user already ran and logged to W&B, MLflow or a CSV file go in with
   `runlab import wandb://ENTITY/PROJECT --project P --metric M` (or `mlflow://EXPERIMENT`,
   or the `.csv` path); it leaves unfinished runs out and says how many.
3. **Compare once, after all N seeds**: `v = compare(project, a, b, metric)`.
4. **Report** to the user, quoting `v["text"]`, then:
   - `v["verdict"]`;
   - `v["prereg"]["status"]`;
   - every `v["warnings"]` entry.
5. **Before writing that a change helps** in a paper, PR or summary, call `report(project)`.
   Quote only claims whose `status` is `quotable`, and use their `quote`.

## Rules

- Don't call `compare` while seeds are still coming in. Its p-value is valid for one look.
  A second look on more data warns `peeking` and makes the pair `not_quotable` in
  `report()`. To stop early, use a study:
  plan with `stopping="msprt"`, then call `start_study(...)` and `wait_study(id)`.
  To run the seeds on this machine instead, run `runlab worker --project ... --a ... --b ...
  --metric ... --max-usd ... --usd-per-hour ... --cmd "<train command with {arm} {seed}>"`;
  the command must print `<metric>=<value>`.
- `no_detectable_difference` is not "no effect". Say "no detectable difference at n seeds".
  If the user cares about equality, compare with `margin=<smallest difference that
  matters>`, or for a skewed metric (latency, cost, loss) `margin_pct=<that difference as a
  % of the baseline>`.
- `refused` is not an error to work around. Read `refused_by` and `why`, fix the cause
  (e.g. tune both arms with the same budget), then compare again.
- `insufficient` means an arm has fewer than 2 seeds. Run more seeds.
- On a 400, read the message. It names what is wrong and, for an unknown name, the closest
  match.
- The client retries `plan`, `record`, `import_runs`, `compare`, `compare_evals` and `work`
  on connection errors and on 429, 502, 503 and 504; it never retries starting a study.
  Re-sending the same RESULT lines is safe: they are counted in `already` and not stored twice.
- To check a pull request, use `runlab verdict` (README, "Pull-request check"). Name the arms
  with `{sha7}` so each push is its own pair and is compared once.

## Reference

- [README.md](https://github.com/omer-nachman/runlab-python/blob/main/README.md): every method, verdict, field and error.
- [openapi.json](https://github.com/omer-nachman/runlab-python/blob/main/openapi.json): the HTTP contract (16 operations under `/api/v1`).
- [examples/quickstart.py](https://github.com/omer-nachman/runlab-python/blob/main/examples/quickstart.py): the full loop in Python.
- [examples/curl.sh](https://github.com/omer-nachman/runlab-python/blob/main/examples/curl.sh): the loop over HTTP.
