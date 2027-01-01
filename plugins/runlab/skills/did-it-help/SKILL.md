---
name: did-it-help
description: Test whether a change to a model, dataset, training recipe or prompt really helped, over several seeds, with RunLab. Use it when the user asks if a change improved a metric, wants two runs, models or prompts compared, or before you write that something is better, faster or more accurate.
---

# Did the change help?

One run per arm cannot tell a gain from seed noise. Use the `runlab` MCP tools:

1. **Sign in** if a tool asks for it: call `login`, show the user the link and the code, and call
   it again once they have approved. Never approve for them.
2. **Look first:** `open_work` lists what is already started. If this comparison is there, do its
   next step instead of planning it again. `evidence` lists past studies of the same change;
   a replicated answer may be enough.
3. **Plan before any seed runs:** `plan_study` with `a` = the change, `b` = the baseline, the
   metric, a hypothesis and the number of seeds.
4. **Check one short run:** pass its log to `sanity`. Fix what fails before you pay for the rest.
5. **Run the same seeds for both arms**, then `record_results`. Results already in Weights &
   Biases, MLflow or a CSV: `import_from`.
6. **`compare` once**, after all the seeds. Calling it while seeds are still running weakens the
   result.
7. **Tell the user** the `safe_claim`, any `warnings`, and the `next_step`. Never write what
   `do_not_claim` names.

- No verdict yet: say how many runs there were and that it is not tested.
- `no_detectable_difference` is not "no effect".
- `refused`: read `why`, fix the cause, compare again. Never work around it.
- Per-item scores from one eval set (no seeds): `compare_evals`.
- Before you spend the user's money (`start_worker_study`, `start_request`), show them the price
  and wait for a yes.

Everything else, such as the Python and shell commands and pull-request checks:
`uvx runlab-client guide`.
