# Coding agents & MCP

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

As a session starts, the plugin tells the agent which of your comparisons are unfinished (a plan
still missing seeds, a running study, an open request) and the next step of each, so it goes on
with them instead of planning them again. It is one read with your sign-in: signed out, offline or
with nothing open, it adds nothing. In Codex, approve the hook with `/hooks` first.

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
characters). Pass `--read-only` to expose only the nine read tools and `login`. `runlab-client mcp`
runs no training commands itself — the agent (or you) runs the seeds or the `worker` command it
returns; `import_from` only reads runs you already logged, with your own tracker sign-in.

| Tool | Mode | What it does |
|---|---|---|
| `whoami` | read | Signed-in identity and RunLab URL. |
| `research_verdicts` | read | Recorded verdicts, newest first; `recheck` re-judges on today's results. |
| `get_verdict` | read | One verdict in full, with each seed's value per arm. |
| `report` | read | Which verdicts a write-up may quote after multiple-testing adjustment. |
| `study_status` | read | One study's state, or the newest studies. |
| `open_work` | read | What was started and not finished, each with its next step. |
| `sanity` | read | Checks one short run's log before you pay for its seeds: a flat or diverging loss, a wrong first loss, leakage. |
| `evidence` | read | What past studies say about a method, the gain and seeds to plan with, or which re-run is worth most. `questions` asks about up to 100 methods in one call. |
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
