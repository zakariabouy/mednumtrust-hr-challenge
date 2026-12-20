#!/usr/bin/env python3
"""Third chunking strategy: semantic (embedding breakpoints), compared with fixed and structure (report section 3).

  cd solution && python -m benchmarks.semantic_chunking_eval

Semantic chunking (the usual "percentile" method): each document is cut into units (sentences of text blocks; a table
or a heading is one unit), consecutive units are embedded with bge-m3, and a new chunk starts where the cosine distance
between neighbours is above the document's P-th percentile, or when the chunk would exceed 480 tokens (same cap as
structure). Context = document title (no section path: that would be the structure strategy). Two thresholds: P80,
P90.

All strategies are scored here the same way, dense bge-m3 only (no hybrid, no rerank), archived documents excluded,
on the 50-question gold set with the same relevance rule as benchmarks/retrieval_eval.py (expected document + answer
phrase). Fixed and structure are re-embedded in this script so the four rows are comparable.
"""
import json
import re
from pathlib import Path

import numpy as np

import config
from benchmarks.record import record
from benchmarks.retrieval_eval import relevant
from core.models import get_embedder
from ingestion.chunking import MAX_TOKENS, n_tokens, normalise

HERE = Path(__file__).resolve().parent
ART = HERE.parent / "artifacts" / "ingestion"


def units(doc: dict) -> list[str]:
    out = []
    for b in normalise(doc["blocks"]):
        if b["kind"] in ("table", "heading"):
            out.append(b["text"])
        else:
            out += [s for s in re.split(r"(?<=[.!?;])\s+", b["text"]) if s.strip()]
    return out


def semantic_chunks(doc: dict, emb, pct: int) -> list[dict]:
    us = units(doc)
    if not us:
        return []
    v = np.array(emb.embed(us), dtype=np.float32)
    v /= np.linalg.norm(v, axis=1, keepdims=True) + 1e-9
    dist = [1 - float(v[i] @ v[i + 1]) for i in range(len(us) - 1)]
    cut = np.percentile(dist, pct) if dist else 1.0
    chunks, cur = [], [us[0]]
    for i in range(1, len(us)):
        if dist[i - 1] > cut or n_tokens(" ".join(cur + [us[i]])) > MAX_TOKENS:
            chunks.append(cur)
            cur = []
        cur.append(us[i])
    chunks.append(cur)
    return [{"source_id": doc["source_id"], "context": doc["title"], "text": "\n".join(c), "status": doc["status"]}
            for c in chunks]


def score(chunks: list[dict], gold: list[dict], emb) -> dict:
    chunks = [c for c in chunks if c.get("status", "published") == "published"]
    cv = np.array(emb.embed([f"{c['context']}\n\n{c['text']}" for c in chunks]), dtype=np.float32)
    cv /= np.linalg.norm(cv, axis=1, keepdims=True) + 1e-9
    qv = np.array(emb.embed([g["question"] for g in gold]), dtype=np.float32)
    qv /= np.linalg.norm(qv, axis=1, keepdims=True) + 1e-9
    ranks = []
    for g, q in zip(gold, qv):
        order = np.argsort(-(cv @ q))[:10]
        ranks.append(next((i + 1 for i, j in enumerate(order) if relevant(chunks[j], g)), None))
    n = len(gold)
    return {"hit@1": sum(r == 1 for r in ranks) / n, "recall@5": sum(1 for r in ranks if r and r <= 5) / n,
            "mrr@10": sum(1 / r for r in ranks if r) / n, "chunks": len(chunks),
            "avg_tokens": round(sum(n_tokens(c["text"]) for c in chunks) / len(chunks))}


def main():
    emb = get_embedder("bge-m3")
    gold = [json.loads(l) for l in open(HERE / "datasets" / "retrieval_gold.jsonl", encoding="utf-8")]
    docs = [json.loads(l) for l in open(ART / "documents.jsonl", encoding="utf-8")]
    rows = {}
    for strat in ("fixed", "structure"):
        rows[strat] = score([json.loads(l) for l in open(ART / f"chunks_{strat}.jsonl", encoding="utf-8")], gold, emb)
    for pct in (80, 90):
        ch = [c for d in docs for c in semantic_chunks(d, emb, pct)]
        rows[f"semantic_p{pct}"] = score(ch, gold, emb)
    for k, m in rows.items():
        print(f"  {k:<14} chunks {m['chunks']:>3}  avg {m['avg_tokens']:>3} tok   hit@1 {m['hit@1']:.2f}  "
              f"recall@5 {m['recall@5']:.2f}  MRR {m['mrr@10']:.3f}")
        if k.startswith("semantic"):
            for name in ("hit@1", "recall@5", "mrr@10", "avg_tokens", "chunks"):
                record("chunking", k, "bge-m3", name, m[name], "retrieval_gold_50", n=len(gold),
                       notes="dense only, archived excluded, same script re-scores fixed/structure")
    print("\n  (fixed / structure re-scored here for comparison; their official rows are in retrieval.csv)")


if __name__ == "__main__":
    main()
