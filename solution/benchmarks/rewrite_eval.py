#!/usr/bin/env python3
"""Question reformulation: retrieval with vs without the rewrite (report section 9).

  cd solution && python -m benchmarks.rewrite_eval

Follow-ups: benchmarks/datasets/followup_gold.jsonl (20 elliptical second turns, 1 in English, each with the previous
question, the expected document, an answer phrase, and a hand-written standalone version). Each follow-up is searched
four ways with the production retrieval (hybrid, structure chunks, rerank when available):
  none        the follow-up alone, as without reformulation
  concat      previous question + follow-up (cheap alternative, no LLM)
  rewrite     generation.rewrite() with the history (production)
  oracle      the hand-written standalone question (upper bound)
A chunk is relevant when it comes from the expected document and contains the answer phrase (accent/case folded).
Side effect: the 50 standalone gold questions are asked after an unrelated turn (telework allowance): how often the
rewrite fires, whether it changes the top result, and hit@1 alone / concatenated with that turn / rewritten.
--out <file>: per-item JSON (ranks per method, rewritten text, rewrite ms) instead of the shared CSV (benchmarks/llm_lab).
"""
import argparse
import json
import statistics
import time
import unicodedata
from pathlib import Path

import config
from benchmarks.record import record
from benchmarks.retrieval_eval import relevant
from rag import generation, pipeline

HERE = Path(__file__).resolve().parent


def fold(s: str) -> str:
    return " ".join("".join(c for c in unicodedata.normalize("NFKD", s.lower()) if not unicodedata.combining(c)).split())


def rank(question: str, item: dict) -> int | None:
    for i, c in enumerate(pipeline.retrieve(question, k=10), 1):
        if c["source_id"] == item["source"] and any(fold(a) in fold(c.get("text", "")) for a in item["answer_contains"]):
            return i
    return None


def metrics(ranks):
    n = len(ranks)
    return {"hit@1": sum(r == 1 for r in ranks) / n, "recall@5": sum(1 for r in ranks if r and r <= 5) / n,
            "mrr": sum(1 / r for r in ranks if r) / n}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", help="per-item JSON file; the shared CSV is then left alone")
    args = ap.parse_args()
    rec = (lambda *x, **k: None) if args.out else record
    per_item = []
    items = [json.loads(l) for l in open(HERE / "datasets" / "followup_gold.jsonl", encoding="utf-8")]
    ranks = {k: [] for k in ("none", "concat", "rewrite", "oracle")}
    rw_ms = []
    for it in items:
        history = [{"question": q} for q in it["history"]]
        t0 = time.perf_counter()
        rewritten = generation.rewrite(it["followup"], history)
        rw_ms.append((time.perf_counter() - t0) * 1000)
        queries = {"none": it["followup"], "concat": " ".join(it["history"][-1:] + [it["followup"]]),
                   "rewrite": rewritten, "oracle": it["standalone"]}
        for k, q in queries.items():
            ranks[k].append(rank(q, it))
        per_item.append({"part": "followup", "id": it["id"], "q": it["followup"], "rewritten": rewritten, "fired": True,
                         "ms": round(rw_ms[-1], 1), "ranks": {k: ranks[k][-1] for k in queries}})
        print(f"  {it['id']}  none={ranks['none'][-1]} concat={ranks['concat'][-1]} rewrite={ranks['rewrite'][-1]} "
              f"oracle={ranks['oracle'][-1]}   {it['followup']!r} -> {rewritten!r}", flush=True)
    print()
    for k, r in ranks.items():
        m = metrics(r)
        print(f"  {k:<8} hit@1 {m['hit@1']:.2f}  recall@5 {m['recall@5']:.2f}  MRR {m['mrr']:.3f}")
        for name, v in m.items():
            rec("reformulation", k, config.LLM_MODEL if k == "rewrite" else "-", name, round(v, 4), "followup_gold_20",
                   n=len(r))
    print(f"  rewrite latency p50 {statistics.median(rw_ms):.0f} ms, max {max(rw_ms):.0f} ms")
    rec("reformulation", "rewrite", config.LLM_MODEL, "latency_p50_ms", round(statistics.median(rw_ms)), "followup_gold_20",
           n=len(rw_ms))

    # side effect on standalone questions: the user changes topic after an unrelated turn
    gold = [json.loads(l) for l in open(HERE / "datasets" / "retrieval_gold.jsonl", encoding="utf-8")]
    prev_q = "Quelle est l'indemnité de télétravail ?"
    prev = [{"question": prev_q}]
    fired = changed_top = 0
    side = {"none": [], "concat": [], "rewrite": []}
    for g in gold:
        rq, ms = g["question"], None
        if generation.needs_rewrite(g["question"], prev):
            fired += 1
            t0 = time.perf_counter()
            rq = generation.rewrite(g["question"], prev)
            ms = round((time.perf_counter() - t0) * 1000, 1)
            a, b = pipeline.retrieve(g["question"], k=1), pipeline.retrieve(rq, k=1)
            if a and b and a[0]["chunk_id"] != b[0]["chunk_id"]:
                changed_top += 1
                print(f"  changed top-1: {g['question']!r} -> {rq!r}")
        for k, q in (("none", g["question"]), ("concat", f"{prev_q} {g['question']}"), ("rewrite", rq)):
            side[k].append(next((i for i, c in enumerate(pipeline.retrieve(q, k=10), 1) if relevant(c, g)), None))
        per_item.append({"part": "topic_change", "id": g.get("id"), "q": g["question"], "rewritten": rq, "fired": ms is not None,
                         "ms": ms, "ranks": {k: side[k][-1] for k in side}})
    print(f"  standalone gold questions: rewrite fired on {fired}/{len(gold)}, top-1 changed on {changed_top}")
    for k, r in side.items():
        m = metrics(r)
        print(f"  topic change  {k:<8} hit@1 {m['hit@1']:.2f}  recall@5 {m['recall@5']:.2f}  MRR {m['mrr']:.3f}")
        for name, v in m.items():
            rec("reformulation", f"{k}_after_topic_change", config.LLM_MODEL if k == "rewrite" else "-", name,
                   round(v, 4), "retrieval_gold_50", n=len(r), notes="previous turn: telework allowance")
    rec("reformulation", "rewrite", config.LLM_MODEL, "fires_on_standalone", round(fired / len(gold), 4), "retrieval_gold_50",
           n=len(gold))
    rec("reformulation", "rewrite", config.LLM_MODEL, "top1_changed_on_standalone", changed_top, "retrieval_gold_50",
           n=len(gold))
    if args.out:
        Path(args.out).write_text(json.dumps({"llm_model": config.LLM_MODEL, "items": per_item}, indent=1, ensure_ascii=False),
                               encoding="utf-8")
        print(f"written: {args.out}")


if __name__ == "__main__":
    main()
