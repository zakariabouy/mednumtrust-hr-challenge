#!/usr/bin/env python3
"""Retrieval benchmark on our gold set (report sections 3 and 8).

  cd solution && python -m benchmarks.retrieval_eval                  # main grid
  cd solution && python -m benchmarks.retrieval_eval --quick          # hybrid / structure / runtime model only

A retrieved chunk is relevant when it comes from one of the expected sources AND contains one of the expected
phrases (accents, case and spacing ignored), so the same gold set scores both chunking strategies.
Metrics: recall@5 (= hit@5, one relevant chunk is enough), hit@1, MRR@10, archived@5 (questions where an archived
chunk is in the top 5), p50 latency. Every number goes to results/retrieval.csv via record(); per-question ranks to
results/retrieval_<date>.json.
"""
import argparse
import json
import re
import statistics
import time
import unicodedata
from pathlib import Path

import psycopg

import config
from benchmarks.record import record
from rag import retrieval

HERE = Path(__file__).parent
GOLD = HERE / "datasets" / "retrieval_gold.jsonl"
DATASET = "retrieval_gold_v1"


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.replace("\u202f", " ").replace("\xa0", " "))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return re.sub(r"\s+", " ", s.replace("’", "'"))


def relevant(chunk: dict, g: dict) -> bool:
    return chunk["source_id"] in g["sources"] and any(norm(p) in norm(chunk["text"]) for p in g["answer_contains"])


def check_labels(gold: list[dict]):
    """Every question must have at least one relevant chunk in each strategy, else the label is wrong."""
    with psycopg.connect(config.DB_APP_URL) as con:
        rows = con.execute("SELECT strategy, source_id, text FROM docs.chunks").fetchall()
    bad = []
    for g in gold:
        for s in ("fixed", "structure"):
            if not any(relevant({"source_id": r[1], "text": r[2]}, g) for r in rows if r[0] == s):
                bad.append((g["id"], s))
    if bad:
        raise SystemExit(f"gold labels with no relevant chunk: {bad}")


def evaluate(gold: list[dict], **kw) -> tuple[dict, list[dict]]:
    per_q, lat = [], []
    for g in gold:
        hits, dt = retrieval.timed_search(g["question"], k=10, **kw)
        lat.append(dt)
        rank = next((i + 1 for i, h in enumerate(hits) if relevant(h, g)), None)
        per_q.append({"id": g["id"], "trap": g["trap"], "lang": g["lang"], "rank": rank,
                      "archived_top5": any(h["status"] != "published" for h in hits[:5]),
                      "top1": hits[0]["chunk_id"] if hits else None})
    n = len(per_q)
    m = {"recall@5": sum(1 for q in per_q if q["rank"] and q["rank"] <= 5) / n,
         "hit@1": sum(1 for q in per_q if q["rank"] == 1) / n,
         "mrr@10": sum(1 / q["rank"] for q in per_q if q["rank"]) / n,
         "archived@5": sum(q["archived_top5"] for q in per_q) / n,
         "latency_p50_s": statistics.median(lat)}
    return {k: round(v, 4) for k, v in m.items()}, per_q


GRID = [  # (label, search kwargs)
    ("dense/fixed/bge-m3", dict(mode="dense", strategy="fixed", model="bge-m3")),
    ("dense/structure/bge-m3", dict(mode="dense", strategy="structure", model="bge-m3")),
    ("sparse/fixed", dict(mode="sparse", strategy="fixed")),
    ("sparse/structure", dict(mode="sparse", strategy="structure")),
    ("hybrid/fixed/bge-m3", dict(mode="hybrid", strategy="fixed", model="bge-m3")),
    ("hybrid/structure/bge-m3", dict(mode="hybrid", strategy="structure", model="bge-m3")),
    ("dense/structure/e5-base", dict(mode="dense", strategy="structure", model="intfloat/multilingual-e5-base")),
    ("dense/structure/MiniLM", dict(mode="dense", strategy="structure", model="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")),
    ("hybrid/structure/bge-m3/archived-included", dict(mode="hybrid", strategy="structure", model="bge-m3", include_archived=True)),
    ("hybrid/structure/bge-m3+rerank", dict(mode="hybrid", strategy="structure", model="bge-m3", rerank=True)),
    ("hybrid/fixed/bge-m3+rerank", dict(mode="hybrid", strategy="fixed", model="bge-m3", rerank=True)),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    a = ap.parse_args()
    gold = [json.loads(l) for l in open(GOLD, encoding="utf-8")]
    check_labels(gold)
    grid = [g for g in GRID if g[0] == "hybrid/structure/bge-m3"] if a.quick else GRID
    out = {}
    print(f"{'config':<44} {'recall@5':>8} {'hit@1':>6} {'mrr@10':>7} {'archived@5':>10} {'p50 s':>6}")
    for label, kw in grid:
        m, per_q = evaluate(gold, **kw)
        out[label] = {"metrics": m, "per_question": per_q, "kwargs": kw}
        print(f"{label:<44} {m['recall@5']:>8.2f} {m['hit@1']:>6.2f} {m['mrr@10']:>7.3f} {m['archived@5']:>10.2f} {m['latency_p50_s']:>6.2f}", flush=True)
        for metric, v in m.items():
            record("retrieval", label, kw.get("model", "-"), metric, v, DATASET, n=len(gold))
    stamp = time.strftime("%Y%m%d_%H%M")
    (HERE / "results" / f"retrieval_{stamp}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    best = max(out, key=lambda k: (out[k]["metrics"]["recall@5"], out[k]["metrics"]["mrr@10"]))
    print(f"\nmisses of {best}:")
    gold_by_id = {g["id"]: g for g in gold}
    for q in out[best]["per_question"]:
        if not q["rank"] or q["rank"] > 5:
            print(f"  {q['id']} rank={q['rank']} trap={q['trap']} {gold_by_id[q['id']]['question']} -> top1 {q['top1']}")


if __name__ == "__main__":
    main()
