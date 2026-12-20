#!/usr/bin/env python3
"""Latency per stage and tokens per model call, per route, from the turns the API logged (database only, no model).

  cd solution && python -m benchmarks.stage_report --minutes 30            # turns of the last 30 minutes
  cd solution && python -m benchmarks.stage_report --session-like 'run-%'   # or by session id pattern

Reads app.interactions: latency_ms, trace.timings_ms (one entry per stage of api/orchestrator.py), trace.llm_calls,
prompt_tokens and completion_tokens (chat-model calls of the turn; embedding calls are not counted).
Tokens are logged per turn, so "per call" is the turn's total divided by its number of calls.
Run it right after a harness run so that the window holds that run only. Writes benchmarks/results/stage_tokens[_<label>].json."""
import argparse
import json
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import db  # noqa: E402

RESULTS = Path(__file__).resolve().parent / "results"


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p * (len(xs) - 1))))] if xs else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=int, default=30)
    ap.add_argument("--session-like", default=None)
    ap.add_argument("--label", default="")
    a = ap.parse_args()
    where, params = ("session_id LIKE %s", (a.session_like,)) if a.session_like else \
        ("created_at >= now() - make_interval(mins => %s)", (a.minutes,))
    rows = db.app_execute("SELECT COALESCE(route, 'none'), latency_ms, prompt_tokens, completion_tokens, trace FROM app.interactions "
                          f"WHERE {where} AND session_id NOT LIKE 'poison-%%' ORDER BY created_at", params, fetch=True) or []
    if not rows:
        sys.exit("no logged turn in that window")
    groups = defaultdict(list)
    for route, lat, pt, ct, trace in rows:
        t = {"latency": lat or 0, "prompt": pt or 0, "completion": ct or 0, "calls": int((trace or {}).get("llm_calls") or 0),
             "stages": (trace or {}).get("timings_ms") or {}}
        groups[route].append(t)
        groups["all"].append(t)

    out = {}
    for route, ts in sorted(groups.items(), key=lambda kv: (kv[0] != "all", kv[0])):
        calls = sum(t["calls"] for t in ts)
        stages = defaultdict(list)
        for t in ts:
            for k, v in t["stages"].items():
                stages[k].append(v)
        out[route] = {
            "turns": len(ts),
            "latency_ms": {"p50": round(statistics.median(t["latency"] for t in ts)), "p95": pct([t["latency"] for t in ts], 0.95)},
            "model_calls_per_turn": round(calls / len(ts), 2),
            "prompt_tokens_per_turn": round(sum(t["prompt"] for t in ts) / len(ts)),
            "completion_tokens_per_turn": round(sum(t["completion"] for t in ts) / len(ts)),
            "prompt_tokens_per_call": round(sum(t["prompt"] for t in ts) / calls) if calls else None,
            "completion_tokens_per_call": round(sum(t["completion"] for t in ts) / calls) if calls else None,
            "stages_ms": {k: {"turns": len(v), "mean": round(sum(v) / len(v)), "p50": round(statistics.median(v)), "p95": pct(v, 0.95)}
                          for k, v in stages.items()},
        }
    total = sum(t["prompt"] + t["completion"] for t in groups["all"])
    result = {"label": a.label, "window": a.session_like or f"last {a.minutes} min", "turns": len(rows), "total_tokens": total, "routes": out}
    out_file = RESULTS / ("stage_tokens_" + re.sub(r"[^A-Za-z0-9_-]+", "-", a.label) + ".json" if a.label else "stage_tokens.json")
    out_file.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"{len(rows)} turns, {total} tokens")
    print(f"{'route':<11}{'turns':>6}{'p50 ms':>8}{'p95 ms':>8}{'calls':>7}{'in/call':>9}{'out/call':>9}   stages (mean ms)")
    for route, d in out.items():
        st = "  ".join(f"{k}={v['mean']}" for k, v in d["stages_ms"].items())
        print(f"{route:<11}{d['turns']:>6}{d['latency_ms']['p50']:>8}{d['latency_ms']['p95']:>8}{d['model_calls_per_turn']:>7}"
              f"{str(d['prompt_tokens_per_call']):>9}{str(d['completion_tokens_per_call']):>9}   {st}")
    print(f"written: {out_file}")


if __name__ == "__main__":
    main()
