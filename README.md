# runlab-client

[![PyPI](https://img.shields.io/pypi/v/runlab-client)](https://pypi.org/project/runlab-client/)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![Status: public preview](https://img.shields.io/badge/status-public%20preview-orange)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/omer-nachman/runlab-python/blob/main/LICENSE)

**Did my change actually help?**

RunLab compares a change (an augmentation, loss, prompt, or learning rate) against its baseline
across random seeds and returns a verdict you can quote — built for AI researchers, ML engineers,
and their coding agents. Your training stays where it runs today: code, data, and weights never
leave your machine. Only the experiment results you record are sent to RunLab. Python 3.10+ and
**zero dependencies** (standard library only).

[Quickstart](#quickstart) · [Import runs](#import-runs-you-already-have-wb-mlflow-csv) · [Open format](#open-format-export-runlab-format) · [Studies](#studies-stop-early-as-seeds-run) · [Research requests](#research-requests-a-price-first-an-answer-you-can-check) · [PR checks](#pull-request-check-runlab-verdict) · [Coding agents & MCP](#coding-agents--mcp) · [Reference](#reference) · [API docs](https://omer-nachman.github.io/runlab-python/api.html) · [Changelog](https://github.com/omer-nachman/runlab-python/blob/main/CHANGELOG.md)

## Get started

```bash
pip install -U runlab-client   # Python 3.10+, zero dependencies; upgrades an older copy
runlab demo                    # signs in with GitHub, then runs a 10-seed demo
```

The first time, a browser opens to sign in with GitHub. The demo plans, records 10 simulated seeds
per arm, compares them, and prints a verdict in seconds (key lines shown):

```text
treatment vs baseline on acc (higher is better): treatment is better
  paired_t: diff +0.01868 [95% CI +0.01371, +0.02365], p=1.37e-05, n=10 (A 10, B 10)
  relative: +2.33% of B [95% CI +1.71%, +2.96%] (delta method)
  pre-registered: follows plan 979193bc0c6d
quotable: treatment − baseline on acc = +0.01868 (95 % CI [+0.01371, +0.02365]; paired_t, p = 1.37e-05, n = 10): treatment is better; survives Benjamini-Hochberg at q 0.05 across 1 pair(s) (q_BH 1.37e-05)

The verdict page: https://runlab.tools/v/42
```

To sign in without running the demo, run `runlab login`.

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

**Pick your workflow:**
- **Already have W&B, MLflow, or CSV runs** → [Import runs](#import-runs-you-already-have-wb-mlflow-csv) (`runlab import`)
- **Export W&B, MLflow, CSV, lm-eval, or Inspect AI offline (no sign-in)** → [Open-format export](#open-format-export-runlab-format) (`runlab format`)
- **In a training script** → [Quickstart](#quickstart) (4 Python calls, or `RESULT:` log lines)
- **Stop early under a budget** → [Sequential studies](#studies-stop-early-as-seeds-run) (`runlab worker`)
- **Price a comparison before spending & verify the result** → [Research requests](#research-requests-a-price-first-an-answer-you-can-check) (`rl.ask(...)`)
- **Gate pull requests** → [PR checks](#pull-request-check-runlab-verdict) (`runlab-action` or GitHub App)
- **With Claude Code, Cursor, or Codex** → [Coding agents & MCP](#coding-agents--mcp) (a plugin, or `runlab-client mcp`)

## Quickstart

Four calls take an experiment from plan to quotable verdict:

```python
from runlab_client import RunLab

rl = RunLab()  # uses `runlab demo` / `runlab login` credentials, or RUNLAB_TOKEN

# 1. Pre-register before any seed runs. Every name is a string you choose.
rl.plan(project="resnet-aug",  # groups related comparisons
        a="mixup",             # arm a, the treatment: the change you test
        b="baseline",          # arm b, the baseline it is compared against
        metric="acc",          # the number each seed's run records
        hypothesis="mixup raises top-1 accuracy",
        n_max=10, stopping="fixed")  # fixed: compare once after all 10 seeds

# 2. Record each seed's metric for both arms (same seeds for both). train() is your own
#    training run; acc=... names the metric (the plan's metric="acc") and gives its value.
for seed in range(10):
    rl.result(project="resnet-aug", arm="mixup", acc=train("mixup", seed), seed=seed)
    rl.result(project="resnet-aug", arm="baseline", acc=train("baseline", seed), seed=seed)

# 3. Compare once, after all planned seeds finish.
v = rl.compare(project="resnet-aug", a="mixup", b="baseline", metric="acc")
print(v["verdict"], v["prereg"]["status"])  # a_better ok
print(v["text"])

# 4. Check which wins a write-up may quote (adjusted across all pairs in the project).
for c in rl.report(project="resnet-aug")["claims"]:
    print(c["status"], c["quote"])  # quotable mixup − baseline on acc = ...
```

Replace `train` with your training function. For item-level LLM eval runs (0/1 or continuous scores,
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

Runs already logged to an experiments tracker go in with one command. The client reads them on
your machine with the tracker's own client and your own sign-in, and sends RunLab only the rows:
RunLab never holds a tracker key.

```bash
pip install -U 'runlab-client[wandb]'     # or [mlflow]; a CSV file needs neither
runlab import wandb://ENTITY/PROJECT --project resnet-aug --metric val_acc
runlab import mlflow://EXPERIMENT --project resnet-aug --metric val_acc --tracking-uri URI
runlab import runs.csv --project resnet-aug --metric val_acc
```

| What | Where it comes from |
|---|---|
| Arm | W&B: the run's group, else its sweep, else its name; MLflow: the `runlab.experiment` tag, else the run name; CSV: the `experiment` column (MLflow's runs table: its `runlab.experiment` tag, else the run name). `--arm KEY` uses a config key instead (e.g. `--arm optimizer`). |
| Seed | The `seed`, `seed_everything` or `random_seed` config key (MLflow: also the `runlab.seed` tag). |
| Metrics | Each `--metric` (repeat it, or comma-separate), from the run's summary (W&B) or latest value (MLflow). A CSV holding each run's training history (an `epoch`, `step`, `_step` or `global_step` column, as Lightning's `metrics.csv`) gives each run's last logged value; a long table, one value a row (`tag` / `value`, `metric` / `value`), is read one column per name. |
| Params | Every other config key, flattened (`optimizer.lr`); they make the equal-budget check work. |

Unfinished runs (running, crashed, killed) are left out and counted, so a half-trained seed never
enters a verdict; `--include-unfinished` sends crashed/killed/failed runs with their `state`
(running runs are never sent). A NaN or infinite metric is a diverged run, counted, not dropped.
Importing again stores nothing twice, so re-run it as runs finish. From Python:
`rl.import_from(source="wandb://ENTITY/PROJECT", project="resnet-aug", metrics="val_acc")`. Each
import ends with the line that records the next seeds natively as they finish, so a
[study](#studies-stop-early-as-seeds-run) can stop once the evidence decides.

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
- **From Python:** `from runlab_client.openformat import emit` (`emit(source, project, metrics=...)`).
  On a RunLab install, validate with `runlab research format check FILE` and import with
  `runlab research format import FILE`.

### Recording results from logs

Prefer `rl.result(...)` from Python. If your training script prints logs instead, emit `RESULT:`
lines and pass the whole log to `rl.record(project, log_text)`:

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

   RunLab().plan(project="resnet-aug", a="mixup", b="baseline", metric="acc",
                 hypothesis="mixup raises top-1 accuracy", n_max=20)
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
- From Python: `s = rl.start_worker_study(...)`, then `rl.run_worker(s["id"], cmd)`.

<details>
<summary>Hosted studies (when named training commands are enabled)</summary>

When your workspace has named training commands enabled, RunLab can run the seed pairs for you
(using the same `stopping="msprt"` plan):

```python
s = rl.start_study(project="resnet-aug", command="train", a="mixup", b="baseline", metric="acc",
                   max_usd=5, arm_params={"mixup": {"alpha": "0.2"}})
s = rl.wait_study(s["id"])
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

A request asks one question, "does `change` beat `baseline` on `metric` within `max_usd`?",
and is priced before anything runs. The quote simulates the study's own sequential test:
`p_decided` is the chance it decides within the cap, `usd_mean` / `usd_p90` what it would
spend, `n_cap` the most seed pairs it may run. A seed pair is priced
`2 × hours_per_run × usd_per_hour`; RunLab reserves 1 pair of headroom (`budget_usd`), so
`max_usd` must buy at least **4 pairs** (`n_cap >= 3`).

```python
r = rl.ask(project="resnet-aug", change="cutmix", baseline="baseline", metric="acc",
           max_usd=5, hours_per_run=0.2, effect=0.02, sd=0.01,
           cmd="python train.py --arm {arm} --seed {seed}", usd_per_hour=0.8)
if r["state"] == "decided":
    print(r["quote"]["status"], r["decision"]["outcome"], r["decision"]["spent_usd"])
    # e.g. likely win_pending_audit 2.56
    d = rl.deliverable(r["id"])                 # request, quote, plan, per-seed values, decision
    print(rl.verify_deliverable(d)["status"])   # pass: sha256, budget, plan, test, p
else:
    print(r["state"], r["decision"]["reason"])  # declined: names the cap that would decide
```

`ask` files, registers, starts and waits. With `cmd` the seeds run on this machine (as in
`run_worker`); without it, name a hosted `command=`. To inspect the quote before registering, or to
pass `params` / `arm_params`, run the steps one at a time:
- **On your machine:** `file_request(..., cmd=..., usd_per_hour=...)` → `register_request(id)` →
  `out = start_request(id, worker=True, params=...)` → `run_worker(out["study"]["id"], cmd)` →
  `wait_request(id)` → `deliverable(id)`.
- **Hosted:** `file_request(..., command=...)` → `register_request(id)` →
  `start_request(id, params=...)` → `wait_request(id)` → `deliverable(id)`.

- `effect` (the smallest gain worth finding) and `sd` (the per-seed spread of the gain) set the
  quote; omit them only when ≥ 2 pilot seeds per arm are already recorded (otherwise filing returns
  400). Metric direction follows the same auto-detection rules as `plan()`.
- `quote["status"]`: `likely` (P(decide) ≥ 80 %), `coin_flip` (≥ 50 %) or `unlikely`. An
  `unlikely` request is declined at registration and costs nothing; `decision["reason"]` names
  the cap that would make a decision likely. Pass `anyway=True` to run it all the same.
- Registering fixes the plan (`plan["sha256"]`) before any seed runs (use fresh arm names if a
  different plan already exists for that pair). Each seed pair starts only while the mean run time
  so far fits under `budget_usd` (`max_usd` minus 1 headroom pair); spending more than `max_usd`
  anyway (e.g. a pair far longer than declared) is reported as `over_budget`.
- `verify_deliverable(d)` calls RunLab's verification endpoint to check `sha256`, `budget`, `plan`,
  `test`, and `p` from `d["body"]`; any edit to `body` fails `sha256`.
- `request_templates()` lists named starting points (e.g. `ablation`) for `template=`, including
  each template's `max_usd_ceiling`; template fields only fill values you omit.

<details>
<summary>Request outcomes (<code>supported</code>, <code>win_pending_audit</code>, <code>no_effect</code>, …)</summary>

| `decision["outcome"]` | Meaning |
|---|---|
| `supported` | The change won, and a re-run on fresh seeds agreed. |
| `win_pending_audit` | The change won the sequential test; not yet replicated on fresh seeds. |
| `not_replicated` | The change won, but the re-run did not agree. |
| `refused` | Automated review flagged a flaw in the win (`decision["review"]`); the deliverable names it. |
| `worse` | The baseline won. |
| `no_effect` | Stopped as futile at this cap, or equivalent within the margin. |
| `inconclusive` | The cap or `n_cap` came first; the always-valid interval at the stop is reported. |
| `over_budget` | Spent more than `max_usd`, whatever the data say. |
| `declined` | The quote said a decision within the cap was unlikely; nothing ran. |
| `error` | The run ended without a decision. |

</details>

## Pull-request check: `runlab verdict`

`runlab verdict` turns a comparison into a GitHub pull-request check (difference, 95% CI, and
pass/fail status). Choose the path that matches where your seeds run:

| Where seeds train | Setup |
|---|---|
| **Inside GitHub Actions** | Commit `.runlab/verdict.yml` + add [`runlab-action@v1`](https://github.com/omer-nachman/runlab-action) (keyless on personal repos) |
| **Outside CI** (GPU box / cluster) | Commit `.runlab/verdict.yml` + install the RunLab GitHub App (`runlab link` for org repos) — no workflow YAML |

### 1. Commit `.runlab/verdict.yml` to your default branch

```yaml
paths: ["train/**", "configs/**"]   # other changes get a neutral check
project: my-model
checks:
  - a: "pr-{pr}-{sha7}"             # this PR's seeds
    b: "base-{pr}-{sha7}"           # base branch's seeds, from the same job
    metric: val_acc
    expect: better
```

The spec is always read from the PR's **base** commit so a PR cannot loosen its own bar; `{sha7}`
gives each push fresh arm names to avoid `peeking`; and `refused`, `insufficient` (< 2 seeds), and
unknown spec keys always fail.

### 2a. GitHub Actions (`runlab-action`)

Train both arms in CI (printing `RESULT:` lines with `seed=`), then add
[runlab-action](https://github.com/omer-nachman/runlab-action):

```yaml
permissions:            # list all four: GitHub turns off any you leave out
  contents: read        # check out the code
  checks: write         # post the check
  pull-requests: write  # post the comment
  id-token: write       # prove to RunLab which repository this job runs in

# ... after training both arms:
- uses: omer-nachman/runlab-action@v1
  with:
    results: |
      out/pr/*.txt --arm pr-{pr}-{sha7}
      out/base/*.txt --arm base-{pr}-{sha7}
```

**No key needed on personal repositories:** run `runlab login` once and leave `runlab-key` /
`RUNLAB_TOKEN` unset; RunLab accepts the job via GitHub OIDC for recording, planning, and comparing
results only. For an organization repository, use the GitHub App below (also no key) or pass a
key from `runlab login` as a secret (`runlab-key:` / `RUNLAB_TOKEN`). Pull requests from forks get
no verdict.

<details>
<summary>Run <code>runlab verdict</code> directly without <code>runlab-action</code></summary>

```bash
pip install -U "runlab-client[yaml]"
runlab verdict --post \
  --results "out/pr/*.txt --arm pr-{pr}-{sha7}" \
  --results "out/base/*.txt --arm base-{pr}-{sha7}"
```

</details>

### 2b. Without a workflow: the RunLab GitHub App

When the RunLab GitHub App is installed on the repository, it posts the same `runlab verdict` check
on every PR using the base branch's `.runlab/verdict.yml` and the results you record from anywhere
(`result()`, `record()`, `runlab import`, or `runlab worker`). Personal repositories link
automatically when you sign in; for an organization repository, link it once:

```bash
pip install -U runlab-client
runlab login                       # sign in with GitHub
runlab link acme/resnet            # every project of yours; or --project "resnet-*"
```

<details>
<summary>GitHub App link rules (org permissions, scoping, <code>--replace</code>, <code>unlink</code>)</summary>

- An organization repository can be linked by anyone with full control of it on GitHub (its top
  role, the one that changes settings). RunLab verifies installation and role through GitHub as the
  App — nothing to store or rotate.
- Checks read only your linked projects; a spec row outside the link fails as not granted without
  reading it.
- One link per repository: re-linking updates its projects; pass `--replace` to take over another
  user's link (after the same permission check).
- `runlab link` (no arguments) lists your links; `runlab unlink acme/resnet` removes one. Unlinked
  repositories receive a neutral "Not set up" check that never blocks merges.

</details>

<details>
<summary>Spec keys, flags, and exit codes</summary>

`runlab verdict` writes a table to the job summary; `--post` also updates a `runlab verdict` check
run and one PR comment. Use `--spec-from head` to test a spec before merging. Placeholders `{pr}`,
`{sha}`, `{sha7}`, and `{branch}` expand in spec fields (`project`, `a`, `b`, `metric`) and in
`--results` `--project P` / `--arm A` values (not in file globs). JSON specs work without the
`[yaml]` extra.

| Spec key | Default | Meaning |
|---|---|---|
| `paths` | all paths | Globs (`*`, `**`, `dir/`). PRs touching none get a neutral check and record nothing. |
| `project` | none | Default project for rows that omit `project`. |
| `a`, `b` | required | Treatment and baseline arm names. |
| `metric` | required | Metric to compare. |
| `expect` | `better` | `better` (`a_better`), `not_worse` (`a_better`/`equivalent`/`non_inferior`, needs `margin`), or `different` (`a_better`/`b_better`). |
| `margin` | none | Smallest difference that matters, in metric units. |
| `better` | `auto` | `higher`, `lower`, or `auto`. |
| `alpha` | `0.05` | Significance level (CI is `1 − alpha`). |
| `missing` | `failure` | Result when an arm has no results yet: `failure` or `neutral`. |

Exit codes: `0` every row met `expect` (or no verdict needed), `4` a row failed, `2` spec, results
file, RunLab, or GitHub error.

</details>

## Coding agents & MCP

- [AGENTS.md](https://github.com/omer-nachman/runlab-python/blob/main/AGENTS.md) — short rules for
  Claude Code, Codex, and other coding agents (offline: `runlab-client guide`).
- [llms.txt](https://github.com/omer-nachman/runlab-python/blob/main/llms.txt) — compact repo index
  for LLM tools.

**Plugin for Claude Code and Codex.** Two commands add RunLab's tools and a short skill that has
the agent test a change before it calls it a gain. It needs [uv](https://docs.astral.sh/uv/), which
fetches `runlab-client` on first use. The first time, the agent shows you a sign-in link and a code.

```bash
# Claude Code
claude plugin marketplace add omer-nachman/runlab-python
claude plugin install runlab@runlab

# Codex
codex plugin marketplace add omer-nachman/runlab-python
codex plugin add runlab@runlab
```

Then ask as usual: "did mixup help accuracy?"

A second, optional plugin, `runlab-check@runlab` (installed the same way), looks at the agent's
closing message. If it says a metric improved and quotes no verdict, the agent is asked once to
test the change or say it is untested. The check reads the words only, on your machine, so it can
miss a claim. In Codex, approve the hook with `/hooks` first.

**Any other agent, or without uv.** Register the same tools over
[MCP](https://modelcontextprotocol.io) (stdio):

```bash
pip install -U 'runlab-client[mcp]'          # adds the official MCP Python SDK
runlab login                                 # once per machine (or the agent calls `login`)
claude mcp add runlab -- runlab-client mcp   # Claude Code; other clients: same stdio command
```

Other MCP clients (Codex, Cursor, VS Code, …) take the same command, `runlab-client mcp` (identical
to `runlab mcp`, and safer in MCP configs where `PATH` varies). Each tool makes one API call with
your sign-in (saved key or `RUNLAB_TOKEN` / `RUNLAB_URL`) and returns compact JSON (at most 60,000
characters). Pass `--read-only` to expose only the eight read tools and `login`. `runlab-client mcp`
runs no training commands itself — the agent (or you) runs the seeds or the `worker` command it
returns; `import_from` only reads runs you already logged, with your own tracker sign-in.

| Tool | Mode | What it does |
|---|---|---|
| `whoami` | read | Signed-in identity and RunLab URL. |
| `research_verdicts` | read | Recorded verdicts, newest first; `recheck` re-judges on today's results. |
| `get_verdict` | read | One verdict in full, with each seed's value per arm. |
| `report` | read | Which verdicts a write-up may quote after multiple-testing adjustment. |
| `study_status` | read | One study's state, or the newest studies. |
| `sanity` | read | Checks one short run's log before you pay for its seeds: a flat or diverging loss, a wrong first loss, leakage. |
| `evidence` | read | What past studies say about a method, the gain and seeds to plan with, or which re-run is worth most. |
| `request_status` | read | One research request's state, or the newest requests. |
| `login` | sign-in | Sign this machine in: returns a link and a code for you to approve in a browser; the next call saves the key (never shown to the agent). |
| `plan_study` | write | Pre-register a comparison before any seed runs (`scale`, `rope`, `margin_pct`, `stopping`). |
| `record_results` | write | Store `RESULT:` lines (a training log works); repeats are skipped. |
| `import_runs` | write | Store a run table already in hand (one object per run: arm, seed, metrics, params); repeats are skipped. |
| `import_from` | write | Read runs already logged in W&B, MLflow or a CSV file on this machine and store them (as `runlab import`). |
| `compare` | write | Verdict on the recorded seeds (`margin`, `margin_pct`); counts as a look. Also returns `safe_claim` (the sentence the data supports), `do_not_claim` and `next_step`. |
| `compare_evals` | write | Two eval runs (benchmark or LLM-judged answers) compared item by item, sent inline; verdict is recorded, with the same three fields. |
| `start_worker_study` | write | Start a local worker study and return the `runlab-client worker` command to run. |
| `file_request` | write | Quote a comparison under a dollar cap: its cost and its chance of a decision. Runs nothing. |
| `start_request` | write | Start a quoted request once you have approved its cap; for a study on your machine, returns the command to run. |

The prompt `did_it_help` (arguments `change`, `baseline`, `metric`, `project`, all optional)
walks the agent through the whole test: sign-in, runs already logged, a plan before any seed,
equal-budget seeds, the verdict, and what a write-up may quote. In Claude Code:
`/mcp__runlab__did_it_help mixup baseline acc`, or with no arguments to let the agent ask. The
plugin's skill covers the same steps, and the agent picks it up from your question.

## Reference

### CLI commands

All commands run as `runlab`, `runlab-client`, or `python -m runlab_client`.

| Command | What it does |
|---|---|
| `runlab demo [--project P] [--url URL] [--no-browser]` | Sign in if needed, then run a 10-seed simulated comparison in `runlab-demo`. |
| `runlab login [--url URL] [--no-browser] [--rotate]` | Sign in with GitHub and save a key; `--rotate` replaces this machine's key immediately. |
| `runlab whoami [--url URL] [--keys]` | Show your signed-in identity; `--keys` lists live keys (`*` = this machine). |
| `runlab logout [--key ID \| --all]` | Sign out here, revoke one key (`--key ID`), or revoke all keys and web sessions (`--all`). |
| `runlab import SOURCE --project P --metric M [--arm KEY] [--include-unfinished] [--json]` | Send runs from `wandb://ENTITY/PROJECT`, `mlflow://EXPERIMENT` (`--tracking-uri URI`), or a `.csv` file, read on this machine. |
| `runlab format SOURCE --project P [--metric M] [--arm KEY] [--tracking-uri URI] [--include-unfinished] [-o FILE]` | Write `wandb://`, `mlflow://`, `lmeval:DIR`, `inspect:LOGS` (or `.eval`), or `.csv` runs to a sealed `runlab.format/v1` JSONL file offline (no sign-in). |
| `runlab worker --cmd CMD (--study ID \| --project P --a A --b B --metric M --max-usd USD --usd-per-hour USD) [--param K=V] [--arm-param ARM:K=V] [--worker NAME] [--timeout S] [--lease-s S] [--cwd DIR]` | Run a sequential study's seed pairs on this machine. |
| `runlab verdict [--results "GLOB [--project P] [--arm A]"] [--spec PATH] [--spec-from base\|head] [--post]` | Record results, compare spec arms, and pass or fail a PR check. |
| `runlab link [owner/name] [--project P]... [--replace]` | Link a repository to your projects for the GitHub App's check; with none, list your links. |
| `runlab unlink owner/name` | Remove your link of a repository. |
| `runlab-client mcp [--url URL] [--read-only]` | Serve RunLab's verdict tools over MCP (stdio); needs `runlab-client[mcp]`. |
| `runlab-client guide` | Print the guide for coding agents (this version's AGENTS.md), offline. |
| `runlab-client check-claims` | Stop hook for Claude Code and Codex: asks the agent once to test a claimed gain or say it is untested; offline. |
| `runlab --version` | Print the installed version. |

### Python client

`RunLab(url=None, token=None, *, timeout=30, retries=3, backoff_s=0.5)` — with no arguments, uses
`RUNLAB_URL` / `RUNLAB_TOKEN`, else saved `runlab login` credentials (default URL
`https://runlab.tools`), else GitHub Actions OIDC. Each method maps to one operation in
[openapi.json](https://github.com/omer-nachman/runlab-python/blob/main/openapi.json) (`request()`
calls any operation directly).

| `RunLab` method | Returns / notes |
|---|---|
| `me()` | `name`, `role` |
| `plan(project, a, b, metric, hypothesis, n_max, **options)` | `plan`, `power_check`, `text` (options: `better`, `alpha`, `n_min`, `stopping`, `scale`, `rope`, `margin_pct`, `amend`) |
| `result(project, arm, *, seed=None, params=None, **metrics)` | `stored`, `already` (one `RESULT:` line per metric) |
| `record(project, results)` | `stored`, `already` (string or list of `RESULT:` lines) |
| `import_from(source, project, metrics, *, arm=None, tracking_uri="", include_unfinished=False)` | Reads W&B, MLflow, or CSV here and sends the runs: `runs`, `added`, `skipped`, `unfinished`, `next` |
| `import_runs(project, rows, metrics, *, experiment="experiment", seed="seed", source=None)` | Stores a run table you already hold (up to 10,000 rows / 2 MiB a call): `added`, `skipped`, `diverged` |
| `sanity(log, *, metric=None, classes=None, val_metric=None, train_metric=None, shuffled_log=None, baseline=None, code=None, overfit=None)` | Checks one short run's printed log: `ok`, and `checks` with a `pass`, `warn` or `fail` each |
| `compare(project, a, b, metric, **options)` | `verdict`, `diff`, `ci`, `p`, `test`, `n`, `prereg`, `warnings`, `p_better`, `bayes`, `safe_claim`, `do_not_claim`, `next_step`, `text` (options: `better`, `alpha`, `margin`, `margin_pct`) |
| `compare_evals(project, a, b, **options)` | Item-level paired eval verdict (`a`, `b`: lists of item dicts or platform records): `verdict`, `rows`, `safe_claim`, `do_not_claim`, `next_step`, `text` (options: `source` = `items`/`braintrust`/`langfuse`/`langsmith`, `better`, `alpha`, `metrics`, `over`) |
| `report(project, *, arm="", metric="", q=0.05)` | `claims`, counts per status, `text` |
| `verdicts(project="", limit=50, recheck=False)` | `verdicts`, `stale`, and `recheck` when requested |
| `verdict(id)` | Full verdict: `seeds`, `check`, `now` |
| `evidence(method="", on="", *, baseline="", metric="", project="", alpha=None)` | What the stored results say about a method: `label` (`supported`, `refuted`, `mixed`, `inconclusive`, `reanalysed_only`, `reported_only`, `unknown`), `groups` (one pooled gain per question), `records`, `text`; with no method, the counts |
| `evidence_prior(method, on="", *, baseline="", metric="", project="", delta=None, sd=None, alpha=None)` | Before a plan: the gain a new study should expect (`mu`, prediction interval `pi`), `p_gain`, and `seeds` to plan with. A prediction, not a verdict |
| `evidence_next(method="", on="", *, baseline="", metric="", project="", seeds=5, gpu_h=None, limit=10, alpha=None)` | `rows`: the re-runs most likely to change an answer per GPU-hour, best first; `unpriced`: those with no known cost. Runs nothing |
| `evidence_history(method, on="", *, baseline="", metric="", project="")`, `evidence_record(record, *, project="")` | `answers` over time and each label change (`flips`); one record with its source |
| `start_worker_study(project, a, b, metric, max_usd, usd_per_hour, *, params=None, arm_params=None)` | Worker study (`mode: worker`) |
| `run_worker(id, cmd, *, worker=None, cwd=None, timeout=None, lease_s=None, log=None)` | Runs seed pairs locally until ended; returns the study |
| `work(id, *, seed=None, results=None, failed=None, wall_s=None, worker=None, lease_s=None)` | Low-level worker loop: `study`, `pair` (or null), `retry_after_s` |
| `start_study(project, command, a, b, metric, max_usd, *, params=None, arm_params=None)` | Hosted study |
| `study(id)`, `studies(project="", limit=50)`, `wait_study(id, timeout=86400, poll_s=30)` | One study, list of studies, or poll until ended |
| `ask(project, change, baseline, metric, max_usd, hours_per_run, *, cmd=None, anyway=False, timeout=86400, poll_s=30, log=None, **options)` | File, register, start and wait in one call (`**options`: `file_request` kwargs); returns the ended request (`decided` or `declined`) |
| `file_request(project, change, baseline, metric, max_usd, hours_per_run, *, command=None, cmd=None, usd_per_hour=None, effect=None, sd=None, alpha=None, hypothesis=None, template=None)` | The request in state `quoted`, with its `quote` |
| `register_request(id, *, anyway=False)`, `start_request(id, *, worker=False, params=None, arm_params=None)` | The request (`registered` or `declined`); `request` and `study` |
| `research_request(id)`, `research_requests(project="", limit=50)`, `wait_request(id, timeout=86400, poll_s=30)` | One request, list of requests, or poll until it ends |
| `deliverable(id)`, `verify_deliverable(d)` | `format`, `body`, `sha256`; `status`, `failed`, `checks` |
| `request_templates()` | Templates by name: `about`, `max_usd`, `max_usd_ceiling`, `alpha`, `hypothesis` |
| `link(repo, projects=None, *, replace=False)` | `id`, `repo`, `projects`, `replaced` |
| `links()`, `unlink(id)` | List of your links; `unlinked` |

Module-level helpers (`from runlab_client import ...`): `result_line(arm, metric, value, *, seed=None, **params)`
builds one `RESULT:` line; `login(url=None, *, browser=True, host=None, show=None)` runs the
interactive login flow and saves the key; `saved_login()` and `config_dir()` inspect the saved
`(url, key)` and its directory. Offline open-format export:
`from runlab_client.openformat import emit` (`emit(source, project, metrics=None, *, arm=None, uri="", include_unfinished=False)`).

### Errors and retries

Failures raise `RunLabError` with `.status` (HTTP code, or `0` if unreachable), `.message`, and
`.request_id` (quote it when reporting an issue): `400` bad input or refused action (suggests close
matches for typos), `401` missing/invalid token, `403` role too low, `404` unknown verdict, study or
request id, `413` body too large (`record` / `compare_evals`: 4 MiB, `import_runs`: 2 MiB, other
calls: 64 KiB — split larger batches across calls).

Reads and idempotent writes (`plan`, `record`/`result`, `import_runs`/`import_from`, `compare`,
`compare_evals`, `sanity`, `work`, `link`, `verify_deliverable`) retry up to 3 times on connection errors
and 429/502/503/504, respecting `Retry-After` (up to 60 s) or backing off 0.5, 1, and 2 s.
`unlink`, `start_study`, `start_worker_study`, `file_request`, `register_request` and
`start_request` are never retried.

## Versioning and 1.0

`runlab-client` is in **public preview (0.x)** and follows
[semantic versioning](https://semver.org/): minor releases (`0.4 → 0.5`) may include breaking
changes (listed first in
[CHANGELOG.md](https://github.com/omer-nachman/runlab-python/blob/main/CHANGELOG.md)); patch
releases never do. Pin `runlab-client~=0.4.16` to take fixes only.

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
| Skewed per-seed diffs in `compare` (`scale="raw"`) | Too many false wins; 95% CI too narrow | false wins 0.12–0.18 (0.05); CI coverage 0.82–0.88 (0.95) | Use `scale="auto"` (default: log for latency/time/cost/perplexity/memory/throughput), or pass `scale="log"` / `scale="rank"` on `plan()`. |
| Skewed per-seed diffs in a sequential study (`scale="raw"`) | Stops early on false wins; stopping interval too narrow | false wins 0.15 / 0.21 at 10 / 30 seeds (0.05); coverage 0.79–0.93 (0.95) | Plan on the log scale (default for the names above, or `scale="log"`): simulated false wins 0.007 at equal geometric means; 20%-faster arm found in 81% of studies. |
| Skewed per-seed diffs with unit `margin` (equivalence) | Calls arms equivalent too often when true gain equals margin | false equivalence 0.15–0.23 (0.05) | Use `margin_pct=5` (log-ratio equivalence; simulated false equivalence 0.047–0.052 at 3–30 seeds), or `plan(..., scale="rank", rope=M)` for median equivalence (false equivalence ≤ 0.046; needs ~30 seeds). A `log`/`logit` plan with a unit `margin` still uses raw values and warns `MSC003`. |

</details>

## Support & license

Questions and bug reports:
[GitHub Issues](https://github.com/omer-nachman/runlab-python/issues).
Licensed under MIT ([LICENSE](https://github.com/omer-nachman/runlab-python/blob/main/LICENSE)).
