#!/usr/bin/env python3
"""E3 gate: is the current reranker's gain over the shipped no-reranker order significant? (PROTOCOL.md)

  cd solution && HF_HUB_OFFLINE=1 python -m benchmarks.llm_lab.rerank_gate

70 labelled queries: the 50 gold questions (datasets/retrieval_gold.jsonl) and the hand-written standalone forms of the
20 follow-ups (datasets/followup_gold.jsonl). For each query the same 20 fused candidates (hybrid RRF, structure
chunks, published only) are ranked twice: as they come (shipped config) and by bge-reranker-v2-m3 on the production
input (context + text). Relevance rule of retrieval_eval: expected document and answer phrase.
Primary: MRR@10, paired bootstrap. hit@1 McNemar is descriptive. Writes results/llm_lab/e3_gate.json.
"""
import json
import time
from pathlib import Path

import config
from benchmarks.llm_lab.stats import bootstrap, mcnemar
from benchmarks.retrieval_eval import relevant
from core.models import get_reranker
from rag import retrieval

HERE = Path(__file__).resolve().parents[1]
OUT = HERE / "results" / "llm_lab" / "e3_gate.json"


def queries() -> list[dict]:
    qs = [{"id": g["id"], "q": g["question"], "sources": g["sources"], "answer_contains": g["answer_contains"]}
          for g in map(json.loads, open(HERE / "datasets" / "retrieval_gold.jsonl", encoding="utf-8"))]
    qs += [{"id": f["id"], "q": f["standalone"], "sources": [f["source"]], "answer_contains": f["answer_contains"]}
           for f in map(json.loads, open(HERE / "datasets" / "followup_gold.jsonl", encoding="utf-8"))]
    return qs


def first_relevant(chunks: list[dict], item: dict, k: int = 10) -> int | None:
    return next((i for i, c in enumerate(chunks[:k], 1) if relevant(c, item)), None)


def main():
    reranker = get_reranker(config.RERANKER_MODEL)
    rows = []
    for it in queries():
        cands = retrieval.search(it["q"], k=20, strategy="structure", mode="hybrid", rerank=False, candidates=20)
        t0 = time.perf_counter()
        scores = reranker.rerank(it["q"], [f"{c['context']}\n\n{c['text']}" for c in cands])
        ms = (time.perf_counter() - t0) * 1000
        reranked = [c for c, _ in sorted(zip(cands, scores), key=lambda x: -x[1])]
        r0, r1 = first_relevant(cands, it), first_relevant(reranked, it)
        rows.append({"id": it["id"], "q": it["q"], "rank_none": r0, "rank_rerank": r1, "rerank_ms": round(ms, 1),
                     "top_score": round(float(max(scores)), 4) if len(scores) else None})
        if r0 != r1:
            print(f"  {it['id']:<4} none={r0} rerank={r1}  {it['q'][:80]!r}", flush=True)
    mrr = lambda r: (1 / r) if r else 0.0  # noqa: E731
    m0, m1 = [mrr(r["rank_none"]) for r in rows], [mrr(r["rank_rerank"]) for r in rows]
    h0, h1 = [r["rank_none"] == 1 for r in rows], [r["rank_rerank"] == 1 for r in rows]
    primary = bootstrap(m0, m1)
    hit = mcnemar(h0, h1)
    room = sum(not x for x in h0)
    summary = {"n": len(rows), "mrr_none": round(sum(m0) / len(rows), 4), "mrr_rerank": round(sum(m1) / len(rows), 4),
               "hit1_none": sum(h0), "hit1_rerank": sum(h1), "primary_mrr_bootstrap": primary, "hit1_mcnemar": hit,
               "room_none_misses_rank1": room, "significant": primary["p"] < 0.05 and primary["ci_low"] > 0,
               "device_note": "reranker on the default device (quality only; CPU latency is measured only if the gate passes)"}
    print(json.dumps(summary, indent=2))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"summary": summary, "items": rows}, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"written: {OUT}")


if __name__ == "__main__":
    main()
