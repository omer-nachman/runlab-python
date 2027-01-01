# runlab-client

[![PyPI](https://img.shields.io/pypi/v/runlab-client)](https://pypi.org/project/runlab-client/)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![Status: public preview](https://img.shields.io/badge/status-public%20preview-orange)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/omer-nachman/runlab-python/blob/main/LICENSE)

**Did my change actually help?**

RunLab compares a change (an augmentation, loss, prompt, or learning rate) against its baseline
across random seeds and returns a verdict you can quote — built for AI researchers, ML engineers,
and their coding agents. Training stays on your machine. Imports send the selected metrics,
run identifiers, seeds, and configuration parameters.
Preview them locally with `runlab import --dry-run`. Python 3.10+ and
**zero dependencies** (standard library only).

[Quickstart](#quickstart) · [Import runs](#import-runs-you-already-have-wb-mlflow-csv) · [Open format](#open-format-export-runlab-format) · [Studies](#studies-stop-early-as-seeds-run) · [Research requests](#research-requests-a-price-first-an-answer-you-can-check) · [PR checks](#pull-request-check-runlab-verdict) · [Coding agents & MCP](#coding-agents--mcp) · [Reference](#reference) · [API docs](https://omer-nachman.github.io/runlab-python/api.html) · [Changelog](https://github.com/omer-nachman/runlab-python/blob/main/CHANGELOG.md)

## Get started

```bash
pip install -U runlab-client   # Python 3.10+, zero dependencies; upgrades an older copy
runlab demo                    # a 10-seed demo, no sign-in needed
```

The demo compares 10 simulated seeds per arm and prints a verdict in seconds. Without a sign-in
nothing is stored (key lines shown):

```text
treatment vs baseline on acc (higher is better): treatment is better
  paired_t: diff +0.01868 [95% CI +0.01371, +0.02365], p=1.37e-05, n=10 (A 10, B 10)
  relative: +2.33% of B [95% CI +1.71%, +2.96%] (delta method)
quotable: treatment − baseline on acc = +0.01868 (95 % CI [+0.01371, +0.02365]; paired_t, p = 1.37e-05, n = 10): treatment is better; survives Benjamini-Hochberg at q 0.05 across 1 pair(s) (q_BH 1.37e-05)
```

Then your own runs, from W&B, MLflow or a CSV file, to a verdict:

```bash
runlab login                   # once per machine, with GitHub
runlab import runs.csv --project resnet-aug --metric val_acc --compare mixup baseline
```

Signed in, `runlab demo` runs the whole loop (plan, record, compare, report) in a project of yours
and prints the link of its verdict page.

<details>
<summary>No venv, Python &lt; 3.10, or pip says "externally-managed-environment"?</summary>

Install the CLI with [uv](https://docs.astral.sh/uv/) — it fetches Python 3.10+ itself (`--force`
replaces an older `runlab` executable):

```bash
uv tool install -U --force runlab-client
```

If uv is not installed, install it first with its standalone installer, then open a new terminal:

```bash
# On macOS and Linux.
curl -LsSf https://astral.sh/uv/install.sh | sh

# On Windows.
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

To also import `runlab_client` inside your training script, run `pip install -U runlab-client` in
your training environment; one sign-in serves both.

</details>

**Explore a CSV without signing in.** Save the [interactive notebook](https://github.com/omer-nachman/runlab-python/blob/main/examples/preview.ipynb)
and [sample data](https://github.com/omer-nachman/runlab-python/blob/main/examples/paired.csv) in the same folder.
Open the notebook in Jupyter and run the cells to inspect the paired seeds, choose the fields to share and preview the upload.

**Pick your workflow:**
- **Already have W&B, MLflow, or CSV runs** → [Import runs](#import-runs-you-already-have-wb-mlflow-csv) (`runlab import`)
- **Export W&B, MLflow, CSV, lm-eval, or Inspect AI offline (no sign-in)** → [Open-format export](#open-format-export-runlab-format) (`runlab format`)
- **In a training script** → [Quickstart](#quickstart) (4 Python calls, or `RESULT:` log lines)
- **Stop early under a budget** → [Sequential studies](#studies-stop-early-as-seeds-run) (`runlab worker`)
- **Price a comparison before spending & verify the result** → [Research requests](#research-requests-a-price-first-an-answer-you-can-check) (`rl.ask(...)`)
- **Gate pull requests** → [PR checks](#pull-request-check-runlab-verdict) (`runlab-action` or GitHub App)
- **With Claude Code, Cursor, or Codex** → [Coding agents & MCP](#coding-agents--mcp) (a plugin, or `runlab-client mcp`)

## Quickstart

Choose a project name once. Plan before training, then send the paired results in one batch.

```python
from runlab_client import RunLab, result_line

rl = RunLab()
project = rl.project(name="resnet-aug")
project.plan(
    a="mixup",       # Treatment being tested
    b="baseline",    # Baseline for comparison
    metric="acc",    # Top-1 accuracy
    hypothesis="mixup raises top-1 accuracy",
    n_max=10,        # Seeds per arm
    stopping="fixed",
)

lines = []
for seed in range(10):
    for arm in ("mixup", "baseline"):
        accuracy = train(arm=arm, seed=seed)
        lines.append(result_line(arm=arm, metric="acc", value=accuracy, seed=seed))
project.record_lines(lines=lines)

v = project.compare(a="mixup", b="baseline", metric="acc")
print(v["text"])
print("Preregistration", v.get("prereg", {}).get("status", "unknown"))
for warning in v.get("warnings", []):
    print(warning["message"])
for claim in project.report()["claims"]:
    if claim["id"] == v.get("verdict_id") and claim["status"] == "quotable":
        print(claim["quote"])
```

Choose one way to record your results.

- **One seed at a time.** Call `project.record(arm="mixup", seed=0, acc=0.91)` as each run
  finishes. This sends the metrics for one arm and one seed immediately.
- **A batch of runs.** In the example above, `result_line(...)` formats a measurement locally.
  `project.record_lines(lines=lines)` sends all 20 lines in one request. It also accepts
  a single string containing multiple `RESULT:` lines.

Both methods return counts for new results (`stored`) and duplicates (`already`). On the
original `RunLab` client, the corresponding calls are `rl.result(...)` and `rl.record(...)`.
Wait for all planned seeds before comparing. Use `project.history()` to list prior verdicts.

Replace `train(arm=arm, seed=seed)` with a call to your training function.
For item-level LLM eval runs (0/1 or continuous scores,
or Braintrust / Langfuse / LangSmith records), pass each run's scored items as a list of dicts to
`rl.compare_evals(project=..., a=[{"item": "q1", "value": 1}, ...], b=[...])`.
See [examples/quickstart.py](https://github.com/omer-nachman/runlab-python/blob/main/examples/quickstart.py)
for a runnable script and
[examples/curl.sh](https://github.com/omer-nachman/runlab-python/blob/main/examples/curl.sh) for
plain HTTP.

## How verdicts work

### What keeps a verdict honest

| Guard | Why | What RunLab does |
|---|---|---|
| **Plan first** | Picking metrics or seed counts after seeing results inflates false wins. | Checks `prereg.status` (`ok`, `deviation`, `missing`, `tampered`). Amendments need a reason; every version is kept. |
| **Look once** | Re-testing a fixed-n p-value as seeds arrive breaks alpha. | Calling `compare` on grown data warns `peeking` and marks the pair `not_quotable`. Re-comparing unchanged data is fine. To stop early validly, use a [study](#studies-stop-early-as-seeds-run). |
| **Equal budgets** | Tuning one arm harder than the baseline measures tuning, not the change. | Refuses the verdict (`refused_by: equal_budget`) if one arm has > 1.25× as many parameter configs. |
| **Multiple testing** | At alpha 0.05, ~1 in 20 null pairs looks like a win. | `report()` applies Benjamini-Hochberg across the project (`quotable`, `quotable_with_caveat`, or `not_quotable`). |
| **Stale inputs** | Bad seeds or datasets undermine verdicts built on them. | `verdicts()` reports `stale` counts; `verdicts(recheck=True)` re-judges pairs (`unchanged`, `inputs_changed`, or `flipped`). |

### Verdicts, direction, and scale

`a` is the treatment and `b` is the baseline; `diff` is the mean of `a − b` over shared seeds
(paired t-test, or Welch's test if fewer than 2 seeds are shared). Always check `prereg["status"]`
and `warnings` next to `verdict`.

| `verdict` | Meaning |
|---|---|
| `a_better` / `b_better` | `p < alpha` (default `0.05`) and the difference favours that arm. |
| `no_detectable_difference` | `p >= alpha`. Not proof of equality — pass `margin` or `margin_pct` to test equivalence. |
| `equivalent` / `non_inferior` | With `margin` / `margin_pct`: 95% CI lies within the margin, or `a` is worse by less than it. |
| `insufficient` | Fewer than 2 seeds in an arm; no test ran. |
| `refused` | A guardrail blocked the verdict; `refused_by` and `why` say what to fix. |

- **Metric direction:** Common lower-is-better metrics (`loss`, `error`, `perplexity`, `latency`,
  `mse`, `fid`, …) are detected automatically; pass `better="lower"` or `better="higher"` whenever
  unsure.
- **Skewed metrics:** Latency, time, cost, perplexity, memory, and throughput metrics are tested on
  the **log scale** automatically (`scale="auto"`). For other skewed metrics, pass `scale="log"`
  (geometric mean) or `scale="rank"` (median); pass `scale="raw"` to force the arithmetic mean.
- **Equivalence margins:** Pass `margin_pct=5` (ratio `a/b` within ±5%, tested on log ratios) for
  skewed metrics, or `margin=<units>` / `rope=<units>` in metric units. See
  [Known limits](#known-limits) for simulation benchmarks on skewed raw-scale data.
- **Beside the test (`p_better` & `bayes`, informational only):** `p_better["p"]` is how often a
  run of `a` beats `b` (with a 95% interval; `meaningful` at ≥ 0.75 with the interval clearing
  0.5). `bayes["p_a_better"]` is the posterior probability that `a`'s mean is better (with a 95%
  credible interval; once a project has 5 earlier verdicts on the metric, `prior: history` applies
  a skeptical prior learned from them). Neither decides `verdict`.

<details>
<summary>Full list of lower-is-better metric names</summary>

Lower is better when the metric name contains any of these as a whole word (between `_`, `.`, `/`
or `-`; `@` may follow): `loss`, `error`, `err`, `perplexity`, `ppl`, `wer`, `cer`, `mse`, `mae`,
`rmse`, `rmsle`, `nmse`, `medae`, `mape`, `smape`, `medape`, `mase`, `crps`, `nll`, `latency`,
`time`, `runtime`, `walltime`, `seconds`, `cost`, `usd`, `fid` / `kid` (also with sample counts like
`fid50k`, `kid10k`), `lpips`, `w2`, `w_2`, `wasserstein`, `regret`, `bpb`, `bpc`, `bpd`,
`bits_per_byte`, `bits_per_char`, `bits_per_dim`, `cross_entropy`, `xent`, `kl`, `ece`, `fpr`, `fnr`, `eer`.
Everything else defaults to higher-is-better unless `better` is passed.

</details>

### Import runs you already have (W&B, MLflow, CSV)

Preview an import before sending runs. A dry run reads the CSV or contacts the tracker using your
existing sign-in. It makes no request to RunLab.

```bash
runlab import runs.csv --project resnet-aug --metric val_acc --dry-run
runlab import runs.csv --project resnet-aug --metric val_acc --compare mixup baseline --dry-run
runlab import runs.csv --project resnet-aug --metric val_acc --include-param lr --dry-run --json
```

The preview lists the runs, seeds and metric values of each arm, the parameters, and what is left
out. `--compare A B` adds whether the two arms can be compared, and exits 1 if they cannot.
`--json` prints the exact request bodies.

Remove `--dry-run` to upload. Repeat `--include-param KEY` to allow specific parameters or
`--exclude-param KEY` to omit them. Use exact, flattened names. Run IDs, arms, seeds, state,
step columns and selected metrics stay in the request. Keep parameters needed to compare
training budgets. Imports mask known credential fields and token patterns, but arbitrary notes
can still contain sensitive information. Inspect the request bodies before sharing them.

In Python, inspect the request bodies in `preview["batches"]` before uploading.

```python
preview = rl.import_from(
    source="runs.csv",
    project="resnet-aug",
    metrics="val_acc",
    include_params=["lr"],
    dry_run=True,
)
print(preview["batches"])
```

Use `exclude_params` to omit specific parameters instead.

```bash
pip install -U 'runlab-client[wandb]'     # or [mlflow]; a CSV file needs neither
runlab import wandb://ENTITY/PROJECT --project resnet-aug --metric val_acc
runlab import mlflow://EXPERIMENT --project resnet-aug --metric val_acc --tracking-uri URI
runlab import runs.csv --project resnet-aug --metric val_acc
```

| What | Where it comes from |
|---|---|
| Arm | W&B: the run's group, else its sweep, else its name; MLflow: the `runlab.experiment` tag, else the run name; CSV: the `experiment` column (MLflow's runs table: its `runlab.experiment` tag, else the run name), else an `arm` column, else the only column among `method`, `model`, `variant`, `group` and similar names whose values differ. `--arm KEY` uses a config key instead (e.g. `--arm optimizer`). |
| Seed | The `seed`, `seed_everything` or `random_seed` config key (MLflow: also the `runlab.seed` tag). |
| Metrics | Each `--metric` (repeat it, or comma-separate), from the run's summary (W&B) or latest value (MLflow). A CSV holding each run's training history (an `epoch`, `step`, `_step` or `global_step` column, as Lightning's `metrics.csv`) gives each run's last logged value; a long table, one value a row (`tag` / `value`, `metric` / `value`), is read one column per name. |
| Params | Other configuration keys are flattened (for example, `optimizer.lr`) and filtered according to your selection. |

Unfinished runs (running, crashed, killed) are left out and counted, so a half-trained seed never
enters a verdict; `--include-unfinished` sends crashed/killed/failed runs with their `state`
(running runs are never sent). A NaN or infinite metric is a diverged run, counted, not dropped.
Importing again stores nothing twice, so re-run it as runs finish. From Python:
`rl.import_from(source="wandb://ENTITY/PROJECT", project="resnet-aug", metrics="val_acc")`. Each
import ends with the line that records the next seeds natively as they finish, so a
[study](#studies-stop-early-as-seeds-run) can stop once the evidence decides.

Add `--compare A B` (the change first, then the baseline) to get the verdict in the same command,
one per imported metric:

```bash
runlab import runs.csv --project resnet-aug --metric val_acc --compare mixup baseline
```

Runs that were finished before any plan are judged without one, and the verdict says so. For the
next seeds, run `runlab plan` first.

### Open-format export (`runlab format`)

Write runs from W&B, MLflow, CSV, [lm-evaluation-harness](https://github.com/EleutherAI/lm-evaluation-harness),
or [Inspect AI](https://inspect.aisi.org.uk/) to a local, sealed `runlab.format/v1` JSON Lines file
— **completely offline, with no RunLab sign-in**:

```bash
runlab format wandb://ENTITY/PROJECT --project resnet-aug --metric val_acc -o resnet.jsonl
runlab format mlflow://EXPERIMENT --project resnet-aug --metric val_acc --tracking-uri URI -o resnet.jsonl
runlab format runs.csv --project resnet-aug --metric val_acc -o resnet.jsonl
runlab format lmeval:./lm-eval-out --project sft -o sft.jsonl          # --metric optional (default: all)
runlab format inspect:./logs --project agent -o agent.jsonl            # or a bare path/to/run.eval
runlab format check resnet.jsonl                                       # does a file conform? (any writer)
```

- **Self-verifying & deterministic:** Each line carries a SHA-256 `digest` over RFC 8785 canonical
  JSON and uses the run's own timestamp (`created_at`), so re-emitting the same runs produces
  identical bytes and re-importing adds nothing.
- **Safe by default:** Masks credential-named params and redacts token-shaped values; writes NaN or
  infinite metrics as diverged runs (`value: null, nonfinite: "nan"`); leaves out unfinished runs
  (`--include-unfinished` keeps crashed/killed/failed runs with `env.state`; running runs are never
  written).
- **Eval metadata (`lmeval:` / `inspect:`):** Records `eval_n` and a `data_hash` over task,
  version, and scored items so mismatched eval settings never compare silently, and counts partial
  Inspect logs (errored or unscored samples). Compressed `.eval` logs need `zstandard` (installed
  with `inspect-ai`).
- **Arm names:** Same defaults as `runlab import` for W&B/MLflow/CSV; for `lmeval:`, the model
  name; for `inspect:`, `experiment` metadata, else model plus varying task/generate settings.
  Override with `--arm KEY`. Omit `-o` to write to stdout (summary goes to stderr).
- **Check any file, offline:** `runlab format check FILE` tells whether a file conforms to the
  format, whoever wrote it, and names each problem's line, record id and rule: digests, the
  header's counts and project, duplicate ids, NaN written as a number, a preregistered plan
  changed afterwards, records newer than the header's spec. Exit code 0 conforms, 1 does not, 2
  unreadable. `--json` prints the answer for a script or CI step, `--strict` fails on warnings
  too (such as a verdict whose arm has no result in the file), and `-` reads standard input.

To prepare the same export in Python, call `emit` and read the JSON Lines from `export["lines"]`.

```python
from runlab_client.openformat import emit

export = emit(source="runs.csv", project="resnet-aug", metrics="val_acc")
```

Importing the exported file into a project requires the full RunLab installation.
To upload the original CSV or tracker runs with this client, use `runlab import`.

### Recording results from logs

For one seed, call `rl.result(project="resnet-aug", arm="mixup", seed=0, acc=0.91)`.
For a training log, pass the result lines to
`rl.record(project="resnet-aug", results=log_text)`. Each line uses this format.

```text
RESULT: <arm> <metric>=<number> seed=<n> [<param>=<value> ...]
```

Non-`RESULT:` lines are ignored; duplicate lines are skipped (`already`), so retries are safe. Any
malformed `RESULT:` line (or none) fails with 400 and stores nothing. Names use letters, digits,
`_`, `.`, `-` (arms start with a letter); project names are case-insensitive and cannot contain
`~`. Optional `param=value` pairs track tuning configs (keep them constant across an arm's seeds).
Each `record()` call accepts up to 4 MiB; split larger logs across calls.

## Studies: stop early as seeds run

A sequential study tests after each seed pair with an always-valid sequential test (mSPRT) and
stops as soon as the evidence decides, `n_max` is reached, or the next pair would pass your dollar
cap.

### Run seeds on your own machine (`runlab worker`)

1. Register a sequential plan (`stopping="msprt"` is the default):

   ```python
   from runlab_client import RunLab

   rl = RunLab()
   rl.plan(project="resnet-aug", a="mixup", b="baseline", metric="acc",
           hypothesis="mixup raises top-1 accuracy", n_max=20, stopping="msprt")
   ```

2. Run `runlab worker` on your laptop, GPU box, or cluster node. Your command prints
   `<metric>=<value>` (or `<metric>: <value>`) to stdout — the last match wins, and stderr passes
   through; `{arm}`, `{seed}`, and param placeholders are substituted without a shell:

   ```bash
   runlab worker --project resnet-aug --a mixup --b baseline --metric acc \
       --max-usd 5 --usd-per-hour 0.8 --param epochs=10 \
       --cmd "python train.py --arm {arm} --seed {seed} --epochs {epochs}"
   # seed 0: mixup acc=0.853, baseline acc=0.801 (412.3 s)
   # ...
   # study st_...: decided (A, winner mixup) after 6 pairs, $0.5496
   ```

- `--usd-per-hour` prices wall time toward `--max-usd` (and records `wall_s` and `usd` per run).
- Add workers with `--study st_...`; pass `--worker NAME` to resume an open pair after a restart.
- Non-zero exit, missing metric, or `--timeout` marks a run failed and skips the pair.

To run the same study from Python, set the total budget and hourly rate separately.
Use this in place of the worker command above.

```python
study = rl.start_worker_study(
    project="resnet-aug", a="mixup", b="baseline", metric="acc",
    max_usd=5, usd_per_hour=0.8, params={"epochs": "10"},
)
rl.run_worker(
    study_id=study["id"],
    cmd="python train.py --arm {arm} --seed {seed} --epochs {epochs}",
)
```

<details>
<summary>Hosted studies (when named training commands are enabled)</summary>

When your workspace has named training commands enabled, RunLab can run the seed pairs for you
(using the same `stopping="msprt"` plan):

```python
s = rl.start_study(project="resnet-aug", command="train", a="mixup", b="baseline", metric="acc",
                   max_usd=5, arm_params={"mixup": {"alpha": "0.2"}})
s = rl.wait_study(study_id=s["id"])
print(s["state"], s["winner"], s["pairs"], s["usd"])  # e.g. decided mixup 6 0.84
```

All checks run before anything starts (a refusal raises 400 and costs nothing). Placeholder values
in `params` and `arm_params` allow letters, digits, and `_.:+=-` only.

</details>

<details>
<summary>Study states (<code>running</code>, <code>decided</code>, <code>budget</code>, …)</summary>

| `state` | Meaning |
|---|---|
| `running` | Still running seed pairs. |
| `decided` | Sequential test stopped: `decision` is `A` or `B` (`winner` names the arm), `futile`, or `equivalent` (`winner` is null). |
| `undecided` | Reached `n_max` seed pairs without a decision. |
| `budget` | Stopped undecided before the next pair would exceed `max_usd`. |
| `killed` | Stopped hard when the time `max_usd` buys ran out. |
| `failed` | Command failed or printed no result; see `detail`. |
| `lost` | Stopped reporting well past its deadline. |
| `refused` | Refused before starting (that call raised 400); listed for the record. |

</details>

## Research requests: a price first, an answer you can check

[Estimate cost, set a budget and verify a completed study](https://github.com/omer-nachman/runlab-python/blob/main/research-requests.md).

## Pull-request check: `runlab verdict`

[Set up a verdict check for GitHub Actions or an external training job](https://github.com/omer-nachman/runlab-python/blob/main/pull-requests.md).

## Coding agents & MCP

[Connect Claude Code, Cursor or Codex and choose read or write access](https://github.com/omer-nachman/runlab-python/blob/main/coding-agents.md).

## Reference

### CLI commands

All commands run as `runlab`, `runlab-client`, or `python -m runlab_client`.
Use `--json` with `record`, `history` or `doctor` for machine-readable output. After
`runlab use P`, `plan`, `compare`, `report`, `record`, `import`, `format` and `worker` work without
`--project` and name the project they used.

| Command | What it does |
|---|---|
| `runlab demo [--project P] [--url URL]` | Run a 10-seed simulated comparison. Without a sign-in nothing is stored; signed in, it runs in `runlab-demo`. |
| `runlab login [--url URL] [--no-browser] [--rotate]` | Sign in with GitHub and save a key; `--rotate` replaces this machine's key immediately. |
| `runlab whoami [--url URL] [--keys]` | Show your signed-in identity; `--keys` lists live keys (`*` = this machine). |
| `runlab logout [--key ID \| --all]` | Sign out here, revoke one key (`--key ID`), or revoke all keys and web sessions (`--all`). |
| `runlab use [NAME \| --clear]` | Save, show or forget this machine's default project. `RUNLAB_PROJECT`, when set, comes first. |
| `runlab import SOURCE --project P --metric M [--dry-run] [--arm KEY] [--include-unfinished] [--compare A B] [--better auto\|higher\|lower] [--json]` | Send runs from `wandb://ENTITY/PROJECT`, `mlflow://EXPERIMENT` (`--tracking-uri URI`), or a `.csv` file, read on this machine. `--compare` ends with the verdict on A vs B. `--dry-run` sends nothing: it shows the runs per arm and, with `--compare`, whether A and B can be compared. |
| `runlab plan A B --project P --metric M --hypothesis H --n-max N [--stopping msprt\|fixed] [--amend REASON] [--json]` | Plan a comparison before its seeds run: A has the change, B is the baseline (also `--a A --b B`). Also `--n-min`, `--better`, `--alpha`, `--scale`, `--rope`, `--margin-pct`, `--test`, `--history`. |
| `runlab compare A B --project P --metric M [--better auto\|higher\|lower] [--alpha ALPHA] [--margin D] [--margin-pct P] [--json]` | The verdict on A vs B (also `--a A --b B`). |
| `runlab report --project P [--arm ARM] [--metric METRIC] [--q Q] [--json]` | Which claims may be quoted, across every comparison in the project. |
| `runlab format SOURCE --project P [--metric M] [--arm KEY] [--tracking-uri URI] [--include-unfinished] [-o FILE]` | Write `wandb://`, `mlflow://`, `lmeval:DIR`, `inspect:LOGS` (or `.eval`), or `.csv` runs to a sealed `runlab.format/v1` JSONL file offline (no sign-in). |
| `runlab format check FILE [--json] [--strict]` | Check a `runlab.format/v1` file against the format's conformance rules offline: exit 0 conforms, 1 does not, 2 unreadable; `-` reads standard input. |
| `runlab doctor [--online]` | Check Python, client version, available integrations and credentials locally. Add `--online` to verify sign-in. |
| `runlab record --project P --arm A --seed 0 --metric acc=0.91` | Record one seed. Repeat `--metric` for more values. |
| `runlab record --project P --file train.log` | Send only `RESULT:` lines. Use `--file -` for standard input. |
| `runlab history [--project P] [--limit 50] [--recheck]` | Show recent verdicts of every project, or of one; `--limit` can be any number. Recheck to flag stale results. |
| `runlab open-work [--project P] [--limit 20] [--json]` | List plans without a verdict, running studies and open requests, each with its next step. |
| `runlab worker --cmd CMD (--study ID \| --project P --a A --b B --metric M --max-usd USD --usd-per-hour USD) [--param K=V] [--arm-param ARM:K=V] [--worker NAME] [--timeout S] [--lease-s S] [--cwd DIR]` | Run a sequential study's seed pairs on this machine. |
| `runlab verdict [--results "GLOB [--project P] [--arm A]"] [--spec PATH] [--spec-from base\|head] [--post]` | Record results, compare spec arms, and pass or fail a PR check. |
| `runlab link [owner/name] [--project P]... [--replace]` | Link a repository to your projects for the GitHub App's check; with none, list your links. |
| `runlab unlink owner/name` | Remove your link of a repository. |
| `runlab-client mcp [--url URL] [--read-only]` | Serve RunLab's verdict tools over MCP (stdio); needs `runlab-client[mcp]`. |
| `runlab-client guide` | Print the guide for coding agents (this version's AGENTS.md), offline. |
| `runlab-client check-claims` | Stop hook for Claude Code and Codex: asks the agent once to test a claimed gain or say it is untested; offline. |
| `runlab-client open-work --hook` | SessionStart hook for Claude Code and Codex: tells the agent what is unfinished; silent when signed out, offline or nothing is open. |
| `runlab --version` | Print the installed version. |

### Python client

`RunLab(url=None, token=None, *, timeout=30, retries=3, backoff_s=0.5)` — with no arguments, uses
`RUNLAB_URL` / `RUNLAB_TOKEN`, else saved `runlab login` credentials (default URL
`https://runlab.tools`), else GitHub Actions OIDC. Each method maps to one operation in
[openapi.json](https://github.com/omer-nachman/runlab-python/blob/main/openapi.json) (`request()`
calls any operation directly).

Replies are plain dicts with types: `runlab_client.replies` holds one `TypedDict` per reply and
verdicts are a `Literal`, so an editor or type checker knows every key. A misspelled option raises
`TypeError` before anything is sent.

| `RunLab` method | Returns / notes |
|---|---|
| `me()` | `name`, `role` |
| `project(name=None)` | A `Project`: the project methods below without their `project` argument, `history()` for `verdicts()`. Without a name: `RUNLAB_PROJECT`, else the one `runlab use` saved |
| `plan(project, a, b, metric, hypothesis, n_max, *, ...)` | `plan`, `power_check`, `text` (options: `better`, `alpha`, `n_min`, `stopping`, `scale`, `rope`, `margin_pct`, `amend`, `test`, `history`) |
| `result(project, arm, *, seed=None, params=None, **metrics)` | `stored`, `already` (one `RESULT:` line per metric) |
| `record(project, results)` | `stored`, `already` (string or list of `RESULT:` lines) |
| `import_from(source, project, metrics, *, arm=None, tracking_uri="", include_unfinished=False, dry_run=False, include_params=None, exclude_params=None)` | Reads W&B, MLflow, or CSV here and sends the runs: `runs`, `added`, `skipped`, `unfinished`, `next`, and `arm_column` when a CSV's arm column was found by its name |
| `import_runs(project, rows, metrics, *, arm="experiment", seed="seed", source=None)` | Stores a run table you already hold; `arm` and `seed` name its columns (up to 10,000 rows / 2 MiB a call): `added`, `skipped`, `diverged` |
| `sanity(log, *, metric=None, classes=None, val_metric=None, train_metric=None, shuffled_log=None, baseline=None, code=None, overfit=None)` | Checks one short run's printed log: `ok`, and `checks` with a `pass`, `warn` or `fail` each |
| `compare(project, a, b, metric, *, ...)` | `verdict`, `diff`, `ci`, `p`, `test`, `n`, `prereg`, `warnings`, `p_better`, `bayes`, `safe_claim`, `do_not_claim`, `next_step`, `text` (options: `better`, `alpha`, `margin`, `margin_pct`) |
| `compare_evals(project, a, b, *, ...)` | Item-level paired eval verdict (`a`, `b`: lists of item dicts or platform records): `verdict`, `rows`, `safe_claim`, `do_not_claim`, `next_step`, `text` (options: `source` = `items`/`braintrust`/`langfuse`/`langsmith`, `better`, `alpha`, `metrics`, `over`) |
| `report(project, *, arm="", metric="", q=0.05)` | `claims`, counts per status, `text` |
| `verdicts(project="", limit=50, recheck=False, *, before=None)` | `verdicts` (newest first, up to 500 a call; `before=ID`: only older ones), `stale`, and `recheck` when requested |
| `iter_verdicts(project="", *, page=100)`, `iter_studies(project="", *, page=100)` | Every verdict or study, newest first, fetched as you loop |
| `verdict(verdict_id)` | Full verdict: `seeds`, `check`, `now` |
| `evidence(method="", on="", *, baseline="", metric="", project="", alpha=None)` | What the stored results say about a method: `label` (`supported`, `refuted`, `mixed`, `inconclusive`, `reanalysed_only`, `reported_only`, `unknown`), `groups` (one pooled gain per question), `records`, `text`; with no method, the counts |
| `evidence_batch(questions, *, project="", alpha=None)` | Up to 100 `evidence` questions in one call, each a line (`"mixup vs plain on cifar10 / acc"`; `vs`, `on` and `/` are optional) or a dict: `answers` in your order, each with `label`, `n_records` and `groups`, or its own `error` |
| `evidence_prior(method, on="", *, baseline="", metric="", project="", delta=None, sd=None, alpha=None)` | Before a plan: the gain a new study should expect (`mu`, prediction interval `pi`), `p_gain`, and `seeds` to plan with. A prediction, not a verdict |
| `evidence_next(method="", on="", *, baseline="", metric="", project="", seeds=5, gpu_h=None, limit=10, alpha=None)` | `rows`: the re-runs most likely to change an answer per GPU-hour, best first; `unpriced`: those with no known cost. Runs nothing |
| `evidence_history(method, on="", *, baseline="", metric="", project="")`, `evidence_record(record, *, project="")` | `answers` over time and each label change (`flips`); one record with its source |
| `evidence_export(*, project="", anonymize=False, include_held=False)` | Iterates over all your own evidence records in the open `runlab.evidence/v1` format, for a backup or to use elsewhere. `anonymize` replaces project names with codes; method and metric names stay |
| `start_worker_study(project, a, b, metric, max_usd, usd_per_hour, *, params=None, arm_params=None)` | Worker study (`mode: worker`) |
| `run_worker(study_id, cmd, *, worker=None, cwd=None, timeout=None, lease_s=None, log=None)` | Runs seed pairs locally until ended; returns the study |
| `work(study_id, *, seed=None, results=None, failed=None, wall_s=None, worker=None, lease_s=None)` | Low-level worker loop: `study`, `pair` (or null), `retry_after_s` |
| `start_study(project, command, a, b, metric, max_usd, *, params=None, arm_params=None)` | Hosted study |
| `study(study_id)`, `studies(project="", limit=50, *, before=None)`, `wait_study(study_id, timeout=86400, poll_s=30)` | One study, list of studies, or poll until ended |
| `open_work(project="", limit=20)` | `items` (plans without a verdict, running studies, open requests; each with `state`, `seeds` of `n_max`, `next`, `text`) and `total` |
| `ask(project, change, baseline, metric, max_usd, hours_per_run, *, cmd=None, anyway=False, timeout=86400, poll_s=30, log=None, **options)` | File, register, start and wait in one call (`**options`: `file_request` kwargs); returns the ended request (`decided` or `declined`) |
| `file_request(project, change, baseline, metric, max_usd, hours_per_run, *, command=None, cmd=None, usd_per_hour=None, effect=None, sd=None, alpha=None, hypothesis=None, template=None)` | The request in state `quoted`, with its `quote` |
| `register_request(request_id, *, anyway=False)`, `start_request(request_id, *, worker=False, params=None, arm_params=None)` | The request (`registered` or `declined`); `request` and `study` |
| `research_request(request_id)`, `research_requests(project="", limit=50)`, `wait_request(request_id, timeout=86400, poll_s=30)` | One request, list of requests, or poll until it ends |
| `deliverable(request_id)`, `verify_deliverable(deliverable)` | `format`, `body`, `sha256`; `status`, `failed`, `checks` |
| `request_templates()` | Templates by name: `about`, `max_usd`, `max_usd_ceiling`, `alpha`, `hypothesis` |
| `link(repo, projects=None, *, replace=False)` | `id`, `repo`, `projects`, `replaced` |
| `links()`, `unlink(link_id)` | List of your links; `unlinked` |

Module-level helpers (`from runlab_client import ...`): `result_line(arm, metric, value, *, seed=None, **params)`
builds one `RESULT:` line; `login(url=None, *, browser=True, host=None, show=None)` runs the
interactive login flow and saves the key; `default_project()` is the default project and where it
is set; `saved_login()` and `config_dir()` inspect the saved
`(url, key)` and its directory. Offline open-format export:
`from runlab_client.openformat import emit` (`emit(source, project, metrics=None, *, arm=None, uri="", include_unfinished=False)`).

### Errors and retries

HTTP errors and malformed JSON responses raise `RunLabError` with `.status` (HTTP code, or `0` if unreachable), `.message`, and
`.request_id` (quote it when reporting an issue): `400` bad input or refused action (suggests close
matches for typos), `401` missing/invalid token, `403` role too low, `404` unknown verdict, study or
request id, `413` body too large (`record` / `compare_evals`: 4 MiB, `import_runs`: 2 MiB, other
calls: 64 KiB — split larger batches across calls).

To catch one kind of failure, use its subclass of `RunLabError`: `AuthError` (401, 403),
`NotFoundError` (404), `RateLimitError` (429), `ServerError` (5xx) or `UnreachableError` (0).

Reads and idempotent writes (`plan`, `record`/`result`, `import_runs`/`import_from`, `compare`,
`compare_evals`, `sanity`, `work`, `link`, `verify_deliverable`) retry up to 3 times on connection errors
and 429/502/503/504, respecting `Retry-After` (up to 60 s) or backing off 0.5, 1, and 2 s.
`unlink`, `start_study`, `start_worker_study`, `file_request`, `register_request` and
`start_request` are never retried.

If a `runlab` command stops on a bug, `RUNLAB_CRASH_REPORTS=1` sends a crash report to your
RunLab URL. It holds the error's type, line numbers in runlab-client, the command's name, and
the client, Python and OS versions, and never the error's message, your code, paths, arguments,
data or key. It is off by default, and the command prints where the report went.

## Versioning and 1.0

`runlab-client` is in **public preview (0.x)** and follows
[semantic versioning](https://semver.org/): minor releases (`0.4 → 0.5`) may include breaking
changes (listed first in
[CHANGELOG.md](https://github.com/omer-nachman/runlab-python/blob/main/CHANGELOG.md)); patch
releases never do. Pin `runlab-client~=0.6.0` to take fixes only.

1.0 ships once all of these hold: no breaking API or CLI changes for 8 weeks, RunLab uptime
≥ 99.5% over 30 days, and every remaining [known limit](#known-limits) is fixed or flagged in
`warnings`. From 1.0 onward, breaking changes require a new major version with at least 3 months of
deprecation warnings.

### Known limits

<details>
<summary>Simulation benchmarks on skewed raw-scale metrics</summary>

Every test is checked by simulation in over 1,100 settings (one test, one noise shape such as
normal, heavy-tailed or skewed, and one seed count, mostly 3, 5, 10 or 30): each setting runs
1,000–10,000 simulated experiments whose true answer is known, such as a change that does nothing,
and counts how often the test is wrong. A failure counts only if it repeats on a second run.
For common skewed names (`latency_ms`, `cost_usd`, `val_ppl`, memory, throughput), `scale="auto"`
uses the log scale by default; the raw-scale limits below still apply when `scale="raw"` is used
(a skewness warning was tested and dropped because it missed most false wins):

| Case (on raw scale) | What goes wrong | Measured (target) | How to avoid it |
|---|---|---|---|
| Skewed per-seed diffs in `compare` (`scale="raw"`) | Too many false wins; 95% CI too narrow | false wins 0.12–0.18 (0.05); CI coverage 0.82–0.88 (0.95) | Use `scale="auto"` (default: log for latency/time/cost/perplexity/memory/throughput), or pass `scale="log"` / `scale="rank"` / `test="calibrated"` on `plan()`. With at least 5 skewed earlier pairs that share no arm in the project, a plan picks `calibrated` itself. |
| Skewed per-seed diffs in a sequential study (`scale="raw"`) | Stops early on false wins; stopping interval too narrow | false wins 0.15 / 0.21 at 10 / 30 seeds (0.05); coverage 0.79–0.93 (0.95) | Plan on the log scale (default for the names above, or `scale="log"`): simulated false wins 0.007 at equal geometric means; 20%-faster arm found in 81% of studies. |
| Skewed per-seed diffs with unit `margin` (equivalence) | Calls arms equivalent too often when true gain equals margin | false equivalence 0.15–0.23 (0.05) | Use `margin_pct=5` (log-ratio equivalence; simulated false equivalence 0.047–0.052 at 3–30 seeds), or `plan(..., scale="rank", rope=M)` for median equivalence (false equivalence ≤ 0.046; needs ~30 seeds). A `log`/`logit` plan with a unit `margin` still uses raw values and warns `MSC003`. |

</details>

## Support & license

Questions and bug reports:
[GitHub Issues](https://github.com/omer-nachman/runlab-python/issues).
Licensed under MIT ([LICENSE](https://github.com/omer-nachman/runlab-python/blob/main/LICENSE)).
