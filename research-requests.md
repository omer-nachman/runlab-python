# Research requests: a price first, an answer you can check

A request asks one question, "does `change` beat `baseline` on `metric` within `max_usd`?",
and is priced before anything runs. The quote simulates the study's own sequential test:
`p_decided` is the chance it decides within the cap, `usd_mean` / `usd_p90` what it would
spend, `n_cap` the most seed pairs it may run. A seed pair is priced
`2 × hours_per_run × usd_per_hour`; RunLab reserves 1 pair of headroom (`budget_usd`), so
`max_usd` must buy at least **4 pairs** (`n_cap >= 3`).

```python
from runlab_client import RunLab

rl = RunLab()
r = rl.ask(project="resnet-aug", change="cutmix", baseline="baseline", metric="acc",
           max_usd=5, hours_per_run=0.2, effect=0.02, sd=0.01,
           cmd="python train.py --arm {arm} --seed {seed}", usd_per_hour=0.8)
if r["state"] == "decided":
    print(r["quote"]["status"], r["decision"]["outcome"], r["decision"]["spent_usd"])
    # e.g. likely win_pending_audit 2.56
    bundle = rl.deliverable(request_id=r["id"])
    verification = rl.verify_deliverable(deliverable=bundle)
    print(verification["status"])
else:
    print(r["state"], r["decision"]["reason"])  # declined: names the cap that would decide
```

### Review a quote before starting

Use the steps below instead of `rl.ask(...)` to review the price before committing to a run.
The request ID follows the question through registration and delivery. A local worker needs
the study ID to pick up the right seed pairs.

1. Call `r = rl.file_request(...)` with the same inputs as above. For local runs, supply
   `cmd` and `usd_per_hour`. For hosted runs, supply `command` instead. Review `r["quote"]`.
2. Register with `rl.register_request(request_id=r["id"])`. Continue only if the returned
   state is `registered`.
3. For local runs, use `out = rl.start_request(request_id=r["id"], worker=True)` and then
   `rl.run_worker(study_id=out["study"]["id"], cmd=cmd)` with the same training command.
   For hosted runs, use `rl.start_request(request_id=r["id"])`. Both forms of
   `start_request` accept optional `params` and `arm_params`.
4. Call `rl.wait_request(request_id=r["id"])` and fetch the bundle only when the returned
   state is `decided`, as in the example above.

### Reading the quote and verifying the result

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
- `rl.verify_deliverable(deliverable=bundle)` checks `sha256`, `budget`, `plan`, `test` and `p`
  from `bundle["body"]` with RunLab. Any edit to `body` fails `sha256`.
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

[Back to the client guide](https://github.com/omer-nachman/runlab-python/blob/main/README.md)
