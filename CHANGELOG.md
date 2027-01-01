# Changelog

All notable changes to `runlab-client`. Breaking changes come first in each release.
[Semantic versioning](https://semver.org/); in 0.x a minor version may break something, a
patch never does (see "Versioning and 1.0" in the README).

## 0.6.2 (2027-01-01)

### Added
- `runlab open-work`, `RunLab.open_work()` and the MCP tool `open_work` list what was started and
  not finished: plans without a verdict, running studies and open research requests, each with its
  next step.
- The plugin `runlab` for Claude Code and Codex shows that list to the agent as a session starts,
  so that it goes on with a comparison instead of planning it again. Signed out, offline or with
  nothing open, it adds nothing. In Codex, approve the hook with `/hooks` first.

## 0.6.1 (2027-01-01)

### Added
- `evidence_batch(questions)`: up to 100 evidence questions in one call, answered in the order
  asked. A question that cannot be read gets its own `error`; the others are still answered. The
  MCP tool `evidence` takes the same list as `questions`.
- `evidence_export()`: iterates over all your own evidence records in the open
  `runlab.evidence/v1` format. `anonymize=True` replaces project names with codes.

## 0.6.0 (2026-12-31)

### Breaking
- `runlab import --dry-run` prints a readable preview: runs, seeds and metric values per arm,
  parameters, and what is left out. The request bodies it printed before are behind `--json`,
  unchanged. Python's `import_from(..., dry_run=True)` still returns them.

### Added
- `runlab import --dry-run --compare A B` tells whether the two arms can be compared, and seed by
  seed or not, before anything is uploaded. Exit code 1 if they cannot.
- `runlab import` and `runlab format` read the arms of a CSV without an `experiment` column from
  its `arm` column, else from the only column among `method`, `model`, `variant`, `group` and
  similar names whose values differ, and name the column used. Two candidates are refused with
  the `--arm` to add. Before, every such file needed `--arm`.
- `runlab use NAME` saves a default project: `plan`, `compare`, `report`, `record`, `import`,
  `format` and `worker` then work without `--project`, and name the project they used.
  `RUNLAB_PROJECT` comes first when set. In Python, `RunLab().project()` uses it too.
- `runlab format check FILE` checks an open-format file (`runlab.format/v1`, whoever wrote it)
  against the format's conformance rules, with no sign-in, network or extra package: digests, the
  header's counts and project, duplicate ids, NaN written as a number, a changed preregistered
  plan, records newer than the header's spec. Exit code 0 conforms, 1 does not, 2 unreadable.
  `--json` prints the answer as JSON, `--strict` fails on warnings too, `-` reads standard input.
- `runlab compare A B` and `runlab plan A B` name the arms without `--a` and `--b`.
- A misspelled option or command is answered with the closest one:
  `(did you mean --margin, not --margn?)`.
- `iter_verdicts()` and `iter_studies()` go through every verdict or study, and `verdicts()` and
  `studies()` take `before=ID` for the next page. `runlab history --limit` goes above 500, and
  says when it stopped at the limit.
- `AuthError`, `NotFoundError`, `RateLimitError`, `ServerError` and `UnreachableError`, subclasses
  of `RunLabError`: code that catches `RunLabError` works as before.
- `Project` has `import_runs`, `import_from`, `compare_evals`, `start_study`,
  `start_worker_study`, `studies`, `iter_verdicts` and `iter_studies`.

### Changed
- `import_runs(arm="column")` names the arm column, as `import_from` does. `experiment=` still
  works, with a `DeprecationWarning`.

### Fixed
- `runlab import` and `runlab format` refuse a CSV row that has more values than the header has
  columns, naming the line. In a comma-separated file with decimal commas, `base,0,0,85` was read
  as a metric of 0 and the 85 was dropped. Write decimals with a point, or put quotes around a
  cell that holds the separator. Empty cells after the last column are still accepted.

## 0.5.3 (2026-12-31)

### Security
- `runlab-client mcp`: the `import_from` tool reads MLflow only at the tracking URI that
  `MLFLOW_TRACKING_URI` names or from a store on this machine (`./mlruns`, `file:///...`,
  `sqlite:///...`), and refuses any other `tracking_uri`. MLflow's client sends your MLflow
  credentials to the tracking URI it is given, so in 0.4.19 to 0.5.2 a URI the agent chose
  could receive them. Upgrade if `runlab-client mcp` runs with MLflow credentials in its
  environment.
- `runlab login`, `runlab whoami` and every `error:` line (`logout`, `import`, `format`,
  `verdict`, `worker`, `demo`, `link`, `plan`, `compare`, `report`) print RunLab's words without
  terminal control characters, as the sign-in prompt has since 0.3.2: an escape sequence in a
  name or an error message could change what your terminal shows.
- RunLab's own tokens (starting with `lr_`, `lk_`, `ls_` or `lscim_`) are masked in the files the
  client writes and in the settings of the runs it imports. Until now only other services' keys,
  and values under a credential-like name, were masked.

## 0.5.2 (2026-12-31)

### Added
- Opt-in crash reports: with `RUNLAB_CRASH_REPORTS=1`, a `runlab` command that stops on a bug
  sends the error's type, line numbers in runlab-client, the command's name and versions to your
  RunLab URL. No message, code, path, argument or data is sent. Off by default.

### Fixed
- `runlab whoami` and `runlab unlink` with a URL that is not `http(s)://<host>` print
  `error: ...` and exit with 2, like the other commands, instead of a traceback.

## 0.5.1 (2026-12-31)

### Fixed
- Arm names written in non-Latin alphabets keep separate keys. In 0.5.0, `基线` and `新方法` both
  became `run`. Accented letters now keep their base letter (`é` becomes `e`), Greek letters are
  spelled out (`β` becomes `beta`), and other letters become codes (`模` becomes `u6a21`). Names
  with such letters therefore have different keys than in 0.5.0; other names keep theirs.

## 0.5.0 (2026-12-30)

### Changed
- Breaking only for calls with a misspelled or unknown option: they now raise `TypeError` before
  anything is sent (`compare(..., margn=0.05)`). Until now the option was sent along and ignored,
  so a misspelled `margin`, `alpha` or `better` changed the verdict without a word.
- Replies are typed (`runlab_client.replies`), and verdicts are `Literal`s. At run time they are
  the same plain dicts; a type checker may ask code that annotates them `dict[str, Any]` to use
  the new types.
- `runlab demo` needs no sign-in: it prints the verdict on simulated seeds and stores nothing.
  Signed in, it runs in a project of yours as before.

### Added
- `runlab plan`, `runlab compare` and `runlab report`: the loop from a shell, with `--json`.
- `runlab import SOURCE ... --compare A B`: import W&B, MLflow or CSV runs and get the verdict in
  one command, one per metric. `--better` sets the direction.
- `plan(test=..., history=...)`: pick the test, or name the earlier pairs that show a metric's
  shape. Left out, a plan uses `calibrated` when at least 5 earlier pairs of the project that
  share no arm are skewed.

## 0.4.25 (2026-12-30)

### Added
- Preview masked import batches with `runlab import --dry-run`. Select extra parameters with
  `--include-param` or `--exclude-param`. Python's `import_from` takes the same options.
- `runlab record` sends one seed or the RESULT lines from a log. `runlab history` lists
  verdicts and `runlab doctor` checks the local setup. All three support `--json`.
- `RunLab().project(name)` reuses a project name across calls. The Python quickstart now
  sends the results for both arms in one request.

### Fixed
- Imports now mask credential fields and recognized token patterns before sending rows.
- Invalid JSON responses raise `RunLabError` with the HTTP status and request ID.
- Export guidance distinguishes commands that need the full RunLab installation.

## 0.4.24 (2026-12-28)

### Added
- A plugin for Claude Code and Codex: `runlab@runlab` in the marketplace
  `omer-nachman/runlab-python` adds the MCP tools and a short skill, started with uv.
- `runlab-client mcp`: five more tools. `sanity` checks one short run's log, `evidence` says what
  past studies found, and `file_request`, `start_request` and `request_status` run a comparison
  under a dollar cap. `start_request` needs the approved cap repeated.
- `compare` and `compare_evals` return `safe_claim` (the sentence the data supports),
  `do_not_claim` and `next_step`, in the API and the MCP tools.
- `sanity(log)`: check one short run before you pay for its seeds (`POST /research/sanity`).
- `runlab-client guide` prints AGENTS.md, which now ships in the package.
- `runlab-client check-claims`: a Stop hook that asks a coding agent once to test a claimed gain
  or say it is untested. Off unless you install the plugin `runlab-check@runlab`.

### Changed
- AGENTS.md follows the MCP tools: it signs in with the `login` tool where there is one, and
  plans with the default `stopping="msprt"` instead of `"fixed"`.

## 0.4.23 (2026-12-25)

### Added
- The evidence graph from Python: `evidence(method)` answers what the stored results say about a
  method before you spend seeds on it, `evidence_prior(method)` predicts a new study's gain and
  how many seeds to plan, `evidence_next()` ranks the re-runs most likely to change an answer
  per GPU-hour, `evidence_history(method)` lists how an answer changed, and
  `evidence_record(record)` returns one record with its source. Five new operations under
  `/api/v1/research/evidence` in `openapi.json`.

## 0.4.22 (2026-12-25)

### Fixed
- `runlab import` and `runlab format` refuse a CSV file with two columns of one name, as a
  spreadsheet reads them (`Seed` and `SEED`, ` acc` and `acc`, full-width letters): the
  import kept only the last column's value, so a run could be sent with the wrong seed or
  metric. The error names both columns (`ambiguous CSV columns 2 and 3`), as
  `runlab research import` does. Empty header cells, which Excel writes after the last column
  used, are still read; two of them are refused only when one holds a value.

## 0.4.21 (2026-12-23)

### Security
- `runlab-client mcp`: the tool `import_from` reads only regular files. Given the path of a
  named pipe or a device, `runlab-client mcp` could stop answering. Added in 0.4.19: upgrade
  to 0.4.21.
- A CSV file over 256 MiB is refused instead of being read whole into memory (`import_from`,
  `runlab import`, `runlab format`).

## 0.4.20 (2026-12-21)

### Changed
- README intro states plainly that training, code, data, and weights stay on your machine and
  only the experiment results you record are sent to RunLab.

## 0.4.19 (2026-12-19)

### Added
- `runlab-client mcp` stores runs already logged: the tools `import_runs` (a run table in
  hand, one object per run) and `import_from` (W&B, MLflow or a CSV file, read on this machine
  as `runlab import` reads them), so `compare` judges them before any new seed runs.
- `runlab-client mcp` signs in from the agent: the tool `login` returns a link and a code for
  you to approve in a browser, and its next call saves the key as `runlab login` does (the key
  is never shown to the agent). A tool answering 401 now says to call it. `--read-only` serves
  it too.
- `runlab-client mcp` offers the prompt `did_it_help` (`/mcp__runlab__did_it_help` in Claude
  Code): sign-in, runs already logged, a plan before any seed, equal-budget seeds, the verdict
  and what a write-up may quote, in order.

## 0.4.18 (2026-12-19)

### Fixed
- `runlab import FILE.csv` and `runlab format FILE.csv` read MLflow's runs table (`mlflow
  experiments csv`, `mlflow.search_runs(...).to_csv()`) as `runlab import mlflow://` reads the
  same runs, and as RunLab's own CSV import now reads it: the `status` column is the run's
  state, so FAILED and KILLED runs are left out and counted and RUNNING runs are never sent;
  `params.seed` is the seed and every other `params.X` is the param `X` (so `params.epochs`
  enters the equal-budget check); `--metric acc` reads `metrics.acc`; with no `experiment`
  column the arm is the `runlab.experiment` tag, else the run name, else the run id. Before,
  the file sent no run (no `experiment` column); with `--arm tags.mlflow.runName`, failed and
  running runs went in as finished, and `runlab format` gave every run no seed, so a compare
  paired nothing and ran an unpaired test.

## 0.4.17 (2026-12-18)

### Fixed
- Docs: "Known limits" says what its simulation checks are: over 1,100 settings (a test, a
  noise shape, a seed count), each run on 1,000–10,000 simulated experiments with a known true
  answer.

## 0.4.16 (2026-12-18)

### Fixed
- Docs and API spec (`README.md`, `AGENTS.md`, `llms.txt`, `openapi.json`, `__init__.py`,
  `__main__.py`, `openformat.py`): documented `runlab format` (`openformat.emit`) across the
  README, CLI/Python references, `AGENTS.md`, `llms.txt`, and `__main__.py`; fixed the research
  requests example (`effect`/`sd`, distinct arm name, and `declined` guard), 4-pair cap math
  (3 test pairs + 1 headroom pair), worker step-by-step chain, `win_pending_audit`/`refused`
  wording, `fileRequest` metric auto-direction, and `request_templates()` `max_usd_ceiling`;
  synced the lower-is-better metric list and retry rules (`verify_deliverable`, `unlink`);
  expanded `runlab worker` flags, clarified `compare_evals` inputs and `runlab verdict`
  placeholders, tightened the README intro, and replaced ellipsis placeholders in the
  `runlab demo` output snippet with real output lines.

## 0.4.15 (2026-12-17)

### Security
- `runlab verdict` refuses a spec (`.runlab/verdict.yml`) that uses YAML aliases (`*name`):
  a few hundred bytes of nested aliases expanded to millions of values in memory. Write each
  value out instead.
- The `yaml` extra needs PyYAML 6.0.4 or later; 6.0.3 and earlier take seconds and gigabytes
  to load a few hundred bytes of nested merge keys (`<<`).

## 0.4.14 (2026-12-17)

### Fixed
- `runlab worker` (and `RunLab.run_worker`) reads the metric under its own name only: with
  `--metric acc`, a later `train/acc=0.99`, `val.acc=`, `val-acc=`, `--acc=` or `best_acc=`
  line is no longer read as `acc`. It also reads the forms training scripts print: a dict's
  `'acc': 0.8`, JSON's `"acc": 0.8`, `acc=tensor(0.8125)` and `acc: np.float64(0.5)`; before,
  these gave no value and the seed pair was posted as failed.
- `runlab logout` with a saved user token (`lr_...`), which logging out does not revoke: the
  token is forgotten on this machine, the command exits 0 and says that
  `runlab login --rotate` replaces it; before, it exited 1 and kept the token.
- `runlab import FILE.csv` and `runlab format FILE.csv` read a CSV as Excel saves it, as
  RunLab's own CSV import reads it: a UTF-8 BOM, `;` or a tab between cells, decimal commas
  (`0,85`) in a `;` file, UTF-16 ("Unicode Text") and cp1252 (ANSI) files, and header names in
  any case (`Experiment`, `Seed`). Before, a BOM or a `;` file sent no run ("6 runs with no
  arm").
- Seeds above 2**53 stay exact in `runlab import` and `runlab format`; read through a float,
  seeds 2**53 and 2**53 + 1 were one seed, so their runs were paired as one. A `True` value is
  no seed.
- `runlab format FILE.csv`: a `random_seed` or `seed_everything` column is the seed when there
  is no `seed` column, as in a W&B or MLflow config and `runlab import`; before, it was a
  setting and the runs had no seed, so a compare paired nothing and ran an unpaired test.
- `runlab format`: a metric value `81.5%` is 81.5 and a named metric holding `True` / `False`
  is 1 / 0, as RunLab's own CSV import stores them; before, both were counted unreadable.
- `runlab import --arm COLUMN` counts the unfinished runs it leaves out under that column's
  arms (`adam 2 crashed`), as `runlab format --arm` does; before, all of them were counted
  under `?`. An `--arm` column no run has is an error naming the closest columns
  (`no setting 'optimiser' in the 18 runs; closest: optimizer`); before, it said "no run to
  send".
- `runlab worker` checks its command before it starts a study: a `{placeholder}` that no
  `--param` or `--arm-param` fills, or an `--arm-param` for an arm that is neither `--a` nor
  `--b`, exits 2 naming what to give; before, the study started and was left running, or the
  error named neither arm.
- `runlab import FILE.csv` sends each run's training history (rows by `epoch`, `step`, `_step`,
  `global_step`, ...) in one call. Before, a history longer than one call (10,000 rows) was
  split between calls and each part was stored as a run of its own, so a compare counted extra
  seeds holding early-epoch values (6 runs stored as 9); two metrics logged on separate rows
  (`train_loss` on train steps, `val_acc` on validation steps) were stored as 12 runs of one
  metric each, not 6. A run larger than one call is refused, naming it, before anything is sent.
- `runlab import` of a training history says how many rows it folded into each run's last
  logged value (`--json`: `history_rows`); a run's steps that hold no metric (the train rows of
  Lightning's `metrics.csv`) are no longer counted as runs left out ("60 runs with no val_acc").
- `runlab import` reads a long table, one value a row (`tag` / `value` as TensorBoard exports
  scalars, a tidy `metric` / `value`), one column per name; before, it sent no run. A mistyped
  `--metric` on any CSV names the closest metric (`closest: val/acc`) instead of "no run to
  send".

## 0.4.13 (2026-12-11)

### Fixed
- `runlab format runs.csv` (and `openformat.emit` on a CSV file): a `state` column is the
  run's state, as `runlab import` reads it, never a param. A crashed or running row is left out
  and counted (`--include-unfinished` keeps a crashed one, with its `env.state`); before, it was
  written as a finished seed with a `state` param.

## 0.4.12 (2026-12-11)

### Added
- `runlab format SOURCE --project P --metric M [-o FILE]` (and `openformat.emit`): runs logged
  in W&B (`wandb://ENTITY/PROJECT`), MLflow (`mlflow://EXPERIMENT`) or a CSV file, or evals
  scored by lm-evaluation-harness (`lmeval:DIR`) or Inspect AI (`inspect:LOGS`, or a bare
  `.eval` file), written on your machine as an open-format `runlab.format/v1` file, with no
  RunLab account or sign-in.
  One sealed RESULT record per run and metric (SHA-256 over RFC 8785 canonical JSON); NaN or
  infinite metrics are written as diverged runs; unfinished runs are left out and counted
  (`--include-unfinished` keeps crashed ones); credential-named params are masked. Eval records
  carry the items scored (`eval_n`) and a data hash over the task, its version and the items,
  so arms scored on other settings never compare silently; Inspect logs scored on part of
  their samples are counted as partial. Compressed `.eval` logs need `zstandard` (installed
  with inspect-ai). Writing the same runs again gives the same bytes. On a RunLab install,
  `runlab research format check FILE` validates the file and
  `runlab research format import FILE` stores the same rows, diverged runs and verdict as
  `runlab import` from the same runs.

## 0.4.11 (2026-12-11)

### Added
- Research requests: ask "does `change` beat `baseline` on `metric` within `max_usd`?", get a
  price before anything runs, then an answer you can check. `ask(...)` files, registers, runs
  (on this machine with `cmd=`, or a hosted `command=`) and waits; each step is also a method:
  `file_request`, `register_request`, `start_request`, `research_request`,
  `research_requests`, `wait_request`, `deliverable`, `verify_deliverable`,
  `request_templates`. The quote is the chance the study's own sequential test decides within
  the cap, from simulation; an `unlikely` request is declined and costs nothing. Eight new
  operations in openapi.json (tag `requests`), 24 in all.

## 0.4.10 (2026-12-10)

### Added
- MCP tools `plan_study` and `compare` now expose `scale`, `rope`, and `margin_pct` (matching
  `RunLab.plan`, `RunLab.compare`, and `AGENTS.md`).
- `__all__` in `runlab_client` now exports `config_dir` and `saved_login`.

### Fixed
- `openapi.json`: fixed invalid `workOnStudy` request example (`RESULT: <arm> ...` syntax),
  documented `runlab login` in `info.description`, renamed `<experiment>` to `<arm>` in
  `recordResults`, and added concrete 200 response examples to all 16 operations.
- `mcp_server.py`: `compare` tool docstring now names the actual verdict values
  (`no_detectable_difference`, `equivalent`, `non_inferior`).
- `verdict.py`: 401 hint now names `RUNLAB_TOKEN` and keyless `permissions: id-token: write`
  (replacing the stale `RUNLAB_KEY` reference) and uses `arm` terminology.
- Docs and examples (`README.md`, `AGENTS.md`, `llms.txt`, `examples/curl.sh`, `__init__.py`,
  `__main__.py`): added workflow router, `runlab-action` snippet, chooser table, and `scale` /
  `margin_pct` / `413` / `link`-retry details; resolved `Known limits` contradiction and
  collapsed raw-scale simulation benchmarks under `#known-limits`; defaulted `RUNLAB_URL` and
  added step 4 (`GET /research/report`) in `examples/curl.sh`.

## 0.4.9 (2026-12-10)

### Added
- `runlab import wandb://ENTITY/PROJECT | mlflow://EXPERIMENT | runs.csv --project P --metric M`
  and `RunLab.import_from(...)`: runs already in an experiments tracker become results in one
  command. The client reads them on this machine with the tracker's own client and your own
  sign-in (`pip install -U 'runlab-client[wandb]'` or `[mlflow]`) and sends only the rows, up
  to 10,000 a call; RunLab never holds a tracker key. The arm is the W&B group (else sweep,
  else name), the MLflow `runlab.experiment` tag or run name, or `--arm KEY`; the seed is the
  `seed` config key. Unfinished runs are left out and counted (`--include-unfinished` sends
  them); a NaN metric is a diverged run; importing again stores nothing twice.
- `RunLab.import_runs(project, rows, metrics)` and the `importRuns` operation
  (`POST /research/import`): store a table of runs you already hold.
- `RunLab.compare_evals(project, a, b, **options)` and the MCP tool `compare_evals`: two eval
  runs compared item by item (McNemar on 0/1 scores, else a paired t), Holm across tasks.
- `compare` documents `p_better` (how often a run of `a` beats a run of `b`, with a 95 %
  interval) and `bayes` (the posterior probability that `a`'s mean is better, with a skeptical
  prior learned from the project's earlier verdicts once it has 5): both shown beside the
  test, neither decides the verdict.

### Fixed
- openapi.json: each operation's 413 names its own body limit (recordResults and compareEvals
  4 MiB, importRuns 2 MiB), and compareEvals says its 4 MiB body holds about 70,000 items a
  run (it said 64 KiB).

## 0.4.8 (2026-12-06)

### Fixed
- Docs: "No key needed in GitHub Actions" lists all four job permissions `--post` needs
  (granting only `id-token: write` turned the others off), the one-time `runlab login`, and the
  GitHub App as the keyless path for organization repositories.

## 0.4.7 (2026-12-06)

### Added
- `plan(..., margin_pct=P)` and `compare(..., margin_pct=P)`: an equivalence margin as a
  percentage of the baseline. The arms are equivalent when the ratio a/b (geometric mean over
  seeds) lies within ±P %, tested on per-seed log ratios, so skewed metrics (latency, cost,
  loss) keep the 0.05 false-equivalence rate: 0.047–0.052 at 3–30 seeds in simulation, where
  a margin in the metric's units gave 0.15–0.23. The verdict reads "equivalent within ±5 %
  (ratio A/B)". A plan with `margin_pct` is on the log scale.
- `plan(..., scale="rank", rope=M)`: the equivalence test on a margin in the metric's units
  becomes an exact sign test on the median per-seed gain, valid for any shape of the
  differences (false equivalence ≤ 0.046), at the cost of power: plan about 30 seeds.
- A `log` or `logit` plan with a margin in the metric's units warns (MSC003) that the test
  still runs on raw values.

## 0.4.6 (2026-12-06)

### Fixed
- `result` and `result_line` take the arm as `arm`, the name the README documents and the one
  `plan`, `compare` and `report` use: `rl.result(project="p", arm="mixup", acc=0.91, seed=3)`
  raised TypeError before. Calls that pass the arm by position are unchanged; the old keyword
  `experiment=` still works and warns (DeprecationWarning) until at least 1.0. One call
  changes meaning: `result(project, "mixup", arm=0.5)` sent a metric named `arm` and now
  raises TypeError; send such a metric with `record(project, [result_line("mixup", "arm",
  0.5)])`, as a metric named `experiment` always needed.

### Changed
- README Quickstart and `examples/quickstart.py` name every argument of `plan`, `result`,
  `compare` and `report` (`project`, `a`, `b`, `arm`, `metric`). The README comments what each
  `plan` argument is; both say that `acc=...` in `result` names the metric. The example records
  each arm with its own `result` call instead of a loop over the arms. No API change beyond
  the `arm=` fix above.

## 0.4.5 (2026-12-05)

### Changed
- `plan(..., scale=...)` defaults to `"auto"` in RunLab: time, latency, cost, perplexity,
  memory and throughput metric names (`latency_ms`, `cost_usd`, `val_ppl`) are compared on the
  log scale, which asks whether the typical (geometric-mean) value changed; other names stay
  on `"raw"`. The plan records the chosen scale before any data. Pass `scale="raw"` to test
  the arithmetic mean as before. `compare` with no plan applies the same rule, unless you give
  a `margin`.
- Seed studies stop on the plan's scale: on `log` or `logit` they use the sequential t test,
  which needs no prior in the metric's units, and on `rank` the sign-flip test. In simulation,
  a study of an arm that is 20 % faster called it in 81 % of runs (0 % before), with 0.7 %
  false wins when the geometric means are equal.

## 0.4.4 (2026-12-05)

### Added
- `runlab mcp` (also `runlab-client mcp`): RunLab's verdict tools for your coding agent over
  MCP (stdio), started by the agent's MCP client on your machine. Install the optional extra
  with `pip install -U 'runlab-client[mcp]'` (the official MCP Python SDK; the client itself
  still needs nothing beyond the standard library), then register it, e.g.
  `claude mcp add runlab -- runlab-client mcp`. Nine tools, each one API call made with your
  own sign-in: `whoami`, `research_verdicts`, `get_verdict`, `report`, `study_status`,
  `plan_study`, `record_results`, `compare` and `start_worker_study` (which returns the
  `runlab-client worker` command and runs nothing itself). `--read-only` serves the first
  five only.

## 0.4.3 (2026-12-02)

### Added
- `runlab link owner/name` (and `RunLab.link`, `links`, `unlink`; `runlab unlink`): link a
  GitHub repository to your projects so the RunLab GitHub App posts the `runlab verdict` check
  on its pull requests, with no workflow. Linking needs full control of the repository on
  GitHub, which RunLab checks through the App; a repository of your own GitHub account links
  itself when you sign in. New operations `linkRepository`, `listRepositoryLinks` and
  `unlinkRepository` in openapi.json.

## 0.4.2 (2026-12-01)

### Changed
- Simplified the README for faster onboarding: highlights Python 3.10+ with zero dependencies,
  shows `pip install -U runlab-client` and `runlab demo` output before collapsing the `uv`
  fallback, leads sequential studies with `runlab worker` (on your own machine) and its
  `plan()` step, collapses long reference tables (`<details>`), and separates module-level
  helpers (`result_line`, `login`, `saved_login`, `config_dir`) from `RunLab` methods.

## 0.4.1 (2026-11-29)

### Added
- Manage your own keys from the terminal: `runlab whoami --keys` lists your live API keys
  (this machine's marked `*`), `runlab logout --key ID` revokes one (a lost laptop's),
  `runlab logout --all` revokes every key and ends every web sign-in, and
  `runlab login --rotate` replaces the key this machine uses, the old one dead at once.

### Changed
- The install line is now `pip install -U runlab-client`: run again, it upgrades an older
  copy to the latest release (plain `pip install` kept the old one: "Requirement already
  satisfied").
- Where pip cannot install it (no venv and pip says "externally-managed-environment", as
  Homebrew's Python does; or Python 3.9, "No matching distribution"), the README now gives
  `uv tool install -U --force runlab-client`, the same on macOS, Linux and Windows: uv fetches
  Python 3.10+ and installs the command in its own environment. `-U` upgrades an older copy;
  `--force` replaces a `runlab` command an older install left in the same folder (uv otherwise
  stops: "Executables already exist").

## 0.4.0 (2026-11-27)

Nothing breaks: everything is added.

### Added
- `runlab verdict`: a pull-request check that answers "did this change help?". It reads
  `.runlab/verdict.yml` from the pull request's base commit, records the `RESULT:` lines of
  each `--results` file, compares each row's arms and passes or fails on the row's `expect`
  (`better`, `not_worse` with a margin, `different`). With `--post` it writes a check run and
  one pull-request comment. Exit status 0, 4 (a row failed) or 2 (an error). See
  "Pull-request check" in the README; the
  [runlab-action](https://github.com/omer-nachman/runlab-action) runs it on GitHub.
- The `yaml` extra (`pip install "runlab-client[yaml]"`) for a YAML spec; without it the
  spec is JSON. The client itself still needs only the standard library.
- `RunLab.agent`: text appended to the User-Agent, to name the tool making the calls.
- Keyless GitHub Actions: with no key, in a job granted `permissions: id-token: write`, the
  client sends the job's GitHub OIDC token (audience: your RunLab URL), cached until a minute
  before it expires. RunLab accepts it as the user bound to the repository owner's GitHub
  account, for `runlab verdict`'s calls only. A 401 in Actions with no credentials says what
  to add.

## 0.3.3 (2026-11-24)

### Fixed
- Results are no longer lost to a dropped connection: `plan`, `record` / `result`, `compare`
  and `work` are retried (3 times) on connection errors and on 429, 502, 503 and 504, like
  reads. RunLab stores each of them only once, so a retry is safe. Starting a study is still
  never retried.
- A 429 or 503 now waits what its `Retry-After` header asks (seconds or an HTTP date, at most
  60 s) instead of 0.5, 1 and 2 s, so a per-minute rate limit is waited out instead of failing.
- Type checkers (mypy, pyright) now read the client's type hints: the wheel ships `py.typed`.

### Added
- README: public-preview status, [Known limits](https://github.com/omer-nachman/runlab-python/blob/main/README.md#known-limits) with measured numbers,
  the versioning policy and the criteria for 1.0.
- `plan(..., scale=...)` documented ("log" or "rank" for skewed metrics).
- PyPI classifiers and links to the docs, changelog and issues.

## 0.3.2 (2026-11-21)

### Security
- `runlab login` opens a sign-in link in the browser only when it is an http(s) page on
  RunLab's own host (never plain http when the client uses https), and drops terminal control
  characters from what it prints. 0.2.0 to 0.3.1 opened any link and printed escape
  sequences as they came; upgrade.

### Changed
- README and PyPI summary open with the question the client answers: did my change actually
  help?

## 0.3.1 (2026-11-21)

### Changed
- README says who RunLab is for (AI researchers, ML engineers and their coding agents) and
  that training stays where it runs; signing in is one step that `runlab demo` does.

## 0.3.0 (2026-11-21)

### Added
- `runlab demo`: sign in if needed, then a 10-seed comparison on simulated numbers, ending in
  a verdict.

## 0.2.1 (2026-11-21)

### Added
- The `runlab-client` command (the same commands, for when another `runlab` comes first on
  PATH) and `python -m runlab_client`.

## 0.2.0 (2026-11-21)

### Added
- `runlab login`, `whoami` and `logout`: GitHub sign-in on any device; the key is saved for
  this machine only. `RunLab()` needs no arguments after a login.
- Worker studies: `start_worker_study`, `work`, `run_worker` and `runlab worker` run a study's
  seed pairs on your own machine until the sequential test decides.

### Security
- The bearer token is only sent to the URL that issued it; a redirect to another host drops it.

## 0.1.0 (2026-11-20)

First release: `RunLab` with `me`, `plan`, `record`, `result`, `compare`, `verdicts`,
`verdict`, `report`, `start_study`, `study`, `studies` and `wait_study`. Standard library only,
Python 3.10+.
