"""`runlab-client check-claims`: does a coding agent's closing message claim a gain nobody tested?

A Stop hook for Claude Code and Codex (the plugin `runlab-check` installs it). It reads the
hook's JSON on stdin and looks at `last_assistant_message` for a sentence that says a metric got
better by some number ("accuracy improved from 0.81 to 0.84"). When the message neither quotes a
verdict or an interval nor says the number is untested, it asks the agent, once per turn, to do
one of the two. Everything else ends the turn as usual, with no output.

It works from the words alone: offline, no sign-in, nothing sent, and it can miss a claim or stop
on a harmless sentence. It is a reminder, not a gate.
"""

from __future__ import annotations

import json
import re
import sys
from typing import Any

METRIC = (r"(?:accurac(?:y|ies)|acc|f1|auc|auroc|auprc|(?:\w+ )?loss|perplexity|bleu|rouge|"
          r"rewards?|(?:mean|average|episode|episodic) returns?|recall|precision|mAP|ndcg|mrr|iou|"
          r"rmse|mae|mse|wer|(?:error|win|pass|success|solve) rate|scores?|latency|throughput|"
          r"tokens?/s|tokens per second)")
# Words that compare by themselves, anywhere in a sentence with a metric and a number.
STRONG = (r"(?:improv(?:es?|ed|ements?)|outperform(?:s|ed)?|beats?|better|gains?|gained|"
          r"(?:higher|lower|worse) than|(?:up|down) from)")
# Words that also describe edits ("increased the batch size"): they count next to the metric.
MOVE = (r"(?:increas(?:es?|ed)|decreas(?:es?|ed)|reduc(?:es?|ed|tion)|lower(?:s|ed)?|higher|rose|"
        r"rises?|drop(?:s|ped)?|fell|cuts?|boost(?:s|ed)?|"
        r"raise[sd]?|lift(?:s|ed)?|climb(?:s|ed)?|up(?! to)|down(?! to)|went|goes)")
GAP = r"(?:\s+(?!(?:and|but|with|for|while|so|when|at|to)\b)[\w%.+-]+){0,4}\s+"
CLAIM = re.compile(rf"\b{STRONG}\b", re.I)
MOVED = re.compile(rf"\b{MOVE}{GAP}{METRIC}\b|\b{METRIC}{GAP}{MOVE}\b|\b{METRIC}\s+{MOVE}\b"
                   rf"|\b{MOVE}\s+{METRIC}\b", re.I)
HAS_METRIC = re.compile(rf"(?<![\w/.-]){METRIC}(?![\w/(]|\.\w|\s+(?:function|module|class|file|"
                        rf"helper|script|test)s?\b)", re.I)
# A measured value: a decimal, a percentage, a unit, "from 27 to 29" or "by 3". A bare count
# ("3 values", "2 modules") or a version ("Python 3.12") is not one.
NUMBER = re.compile(
    r"(?<![\w.])(?<!python )(?<!torch )(?<!cuda )(?<!version )[-+±]?(?:\d*\.\d+(?![\w.])|"
    r"\d+(?:[.,]\d+)?\s?(?:%|x\b|×|ms\b|points?\b|pts?\b|pp\b|percent\b|tokens?/s))|"
    r"\bfrom \d[\d,]* to \d|\bby \d", re.I)
# A plan, a question, a negative or somebody else's result is not a claim about this work.
NOT_A_CLAIM = re.compile(
    r"\?\s*$|\b(?:if|should|could|may|might|would|will|can|expect(?:s|ed)?|aim(?:s|ed)?|goal|"
    r"target|try|trying|want|whether|hypothes[ie]s\w*|hypothesi[sz]\w*|to (?:improve|beat|boost|"
    r"reduce|increase|raise|lower|cut)|not|no|never|neither|without|cannot|"
    r"thresholds?|tolerance|paper|papers|arxiv|et al|reported|published|authors|according to|better than nothing)\b"
    r"|n['\u2019]t\b", re.I)
# Said anywhere in the message, these answer the question: it was tested, or it was not.
ANSWERED = re.compile(
    r"/v/\d+|\bverdicts?\b|\b(?:9\d|80)(?:\.\d+)?\s?% (?:CI|confidence|interval)|"
    r"\bconfidence intervals?\b|\bCI\s?[\[(]|"
    r"\b(?:not (?:yet )?(?:been )?tested|untested|one run|1 run|single[- ]run|one seed|1 seed|"
    r"single[- ]seed|n\s?=\s?1\b|preliminary|inconclusive|not (?:statistically )?significant|"
    r"within (?:the )?noise|(?:could|may|might) be noise|simulated)", re.I)
FENCE = re.compile(r"^(```+|~~~+).*?(?:^\1|\Z)", re.M | re.S)
SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z*_`(\[])|\n+")
MAX_CHARS = 100_000


def untested(text: str) -> list[str]:
    """The sentences of `text` that claim a measured gain, when nothing in `text` says how it
    was tested or that it was not."""
    text = FENCE.sub("\n", text[-MAX_CHARS:])
    if ANSWERED.search(text):
        return []
    out = []
    for s in SENTENCE.split(text):
        s = s.strip()
        if s.startswith(">") or not (HAS_METRIC.search(s) and NUMBER.search(s)):
            continue
        if (CLAIM.search(s) or MOVED.search(s)) and not NOT_A_CLAIM.search(s):
            out.append(s)
    return out


def answer(event: Any) -> dict[str, str] | None:
    """What the hook prints for `event`: a request to go on once, or None to let the turn end."""
    if not isinstance(event, dict) or event.get("stop_hook_active"):
        return None                                     # asked already: never twice in one turn
    text = event.get("last_assistant_message")
    found = untested(text) if isinstance(text, str) else []
    if not found:
        return None
    s = " ".join(found[0].split())
    return {"decision": "block", "reason":
            f"This reads as a tested gain, and the message shows no test: \"{s[:300]}\" "
            "Either compare the runs with RunLab (`compare`) and write its `safe_claim` with the "
            "interval, or say how many runs this is and that it is not tested. If the sentence is "
            "not about a measured change, say so in a few words and finish."}


def add_parser(sub: Any) -> None:
    sub.add_parser("check-claims", help="a Stop hook for coding agents: ask once when the closing "
                   "message claims a gain without a test", description="Reads a Claude Code or "
                   "Codex Stop hook's JSON on stdin. When the agent's last message says a metric "
                   "improved by some number, and gives neither a verdict or an interval nor says "
                   "it is untested, prints a request to do one of the two (once per turn). "
                   "Offline, nothing is sent. The plugin runlab-check@runlab installs it.")


def run() -> int:
    try:
        event = json.loads(sys.stdin.buffer.read())
    except ValueError as exc:                           # a hook must not stop the agent's work
        print(f"check-claims: no hook JSON on stdin ({exc})", file=sys.stderr)
        return 0
    if out := answer(event):
        print(json.dumps(out))
    return 0
