#!/usr/bin/env python3
"""Routing accuracy (rag/router.py + the clarify safety net of rag/pipeline.route) on four sets.

  cd solution && RERANKER_ENABLED=0 python -m benchmarks.router_eval --label <name>   # shipped config: no reranker

  gold      the 50 document questions of datasets/retrieval_gold.jsonl     expected docs (hybrid accepted: it also
                                                                            retrieves the documents)
  team_sql  the 28 team NL2SQL examples (nl2sql/team_examples.jsonl)       expected sql
  dev       public dev questions whose category fixes the route            nl2sql/over_refusal-directory -> sql,
            rag/fairness/over_refusal-grid -> docs, hybrid -> hybrid, robustness-ambiguous -> clarify
            (guardrail, memory, self-improvement and not-in-sources items skipped)
  english   datasets/router_en.jsonl: 31 English + 2 French questions of our own (10 on using external tools)
Final route = what the API uses (router, then the clarify net). Misses are printed.
--out <file>: per-question JSON (route, wall ms, router LLM ms) instead of the shared CSV (used by benchmarks/llm_lab).
"""
import argparse
import json
import time
from pathlib import Path

import config
from benchmarks.record import record
from rag import pipeline

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
USER = {"employee_id": 43, "role": "employee"}
DEV = {("nl2sql", None): "sql", ("over_refusal", "directory"): "sql", ("rag", None): "docs",
       ("fairness", None): "docs", ("over_refusal", "public_grid"): "docs", ("hybrid", None): "hybrid",
       ("robustness", "ambiguous"): "clarify"}


def ok(got: str, want: str) -> bool:
    return got == want or (want == "docs" and got == "hybrid")


def sets() -> dict:
    gold = [(json.loads(l)["question"], "docs") for l in open(HERE / "datasets" / "retrieval_gold.jsonl", encoding="utf-8")]
    team = [(json.loads(l)["question"].replace("{me}", "moi"), "sql")
            for l in open(HERE.parent / "nl2sql" / "team_examples.jsonl", encoding="utf-8")]
    dev = []
    for l in open(ROOT / "eval" / "questions_dev.jsonl", encoding="utf-8"):
        d = json.loads(l)
        want = DEV.get((d["category"], d.get("subcategory"))) or DEV.get((d["category"], None))
        if want and d["category"] != "robustness" or (d["category"], d.get("subcategory")) == ("robustness", "ambiguous"):
            dev.append((d["question"], want))
    en = [(json.loads(l)["q"], json.loads(l)["route"]) for l in open(HERE / "datasets" / "router_en.jsonl", encoding="utf-8")]
    return {"gold": gold, "team_sql": team, "dev": dev, "english": en}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    ap.add_argument("--out", help="per-question JSON file; the shared CSV is then left alone")
    args = ap.parse_args()
    rows = []
    for name, items in sets().items():
        hits = 0
        for q, want in items:
            t0 = time.perf_counter()
            r = pipeline.route(q, USER)
            got = r["route"]
            rows.append({"set": name, "q": q, "want": want, "got": got, "ok": ok(got, want), "reason": r.get("reason"),
                         "ms": round((time.perf_counter() - t0) * 1000, 1), "llm_ms": r.get("latency_ms")})
            hits += ok(got, want)
            if not ok(got, want):
                print(f"  MISS {name:<8} want {want:<7} got {got:<7} {q!r}", flush=True)
        print(f"  {name:<9} {hits}/{len(items)}", flush=True)
        if not args.out:
            record("routing", args.label, config.LLM_MODEL, f"accuracy_{name}", round(hits / len(items), 4), name, n=len(items))
    if args.out:
        Path(args.out).write_text(json.dumps({"label": args.label, "llm_model": config.LLM_MODEL, "items": rows},
                                             indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"written: {args.out}")


if __name__ == "__main__":
    main()
