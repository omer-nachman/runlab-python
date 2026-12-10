#!/usr/bin/env bash
# The 4-step loop over plain HTTP: plan, record 5 seeds per arm, compare, report.
# Needs RUNLAB_TOKEN (after `runlab login`: export RUNLAB_TOKEN=$(cat ~/.config/runlab/token));
# RUNLAB_URL defaults to https://runlab.tools.
set -euo pipefail
RUNLAB_URL="${RUNLAB_URL:-https://runlab.tools}"
: "${RUNLAB_TOKEN:?set RUNLAB_TOKEN (or run: runlab login)}"

api() {   # api METHOD PATH [JSON]: one call; prints the JSON response, fails on an HTTP error
  curl -sS --fail-with-body -X "$1" "$RUNLAB_URL/api/v1$2" \
    -H "Authorization: Bearer $RUNLAB_TOKEN" -H 'Content-Type: application/json' \
    ${3:+--data "$3"}
  echo
}

api GET /me                                    # {"name": ..., "role": ...}

# 1. Pre-register before any seed runs.
api POST /research/plans '{"project": "curl-demo", "a": "treatment", "b": "baseline",
  "metric": "acc", "hypothesis": "the change raises accuracy", "n_max": 5,
  "stopping": "fixed"}'

# 2. Record each seed's metric for both arms (newline-escaped RESULT lines).
treatment=(0.820 0.831 0.822 0.833 0.824)
baseline=(0.800 0.801 0.802 0.803 0.804)
lines=""
for s in 0 1 2 3 4; do
  lines+="RESULT: treatment acc=${treatment[$s]} seed=$s\\nRESULT: baseline acc=${baseline[$s]} seed=$s\\n"
done
api POST /research/results "{\"project\": \"curl-demo\", \"results\": \"$lines\"}"

# 3. Compare once, after all planned seeds finish.
api POST /research/compare '{"project": "curl-demo", "a": "treatment", "b": "baseline",
  "metric": "acc"}'

# 4. Check which wins a write-up may quote (FDR-adjusted across the project).
api GET "/research/report?project=curl-demo"
