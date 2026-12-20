"""Retrieval, phase 2 of Datrics Text2SQL.

Examples, progressive thresholds (calibrated by nl2sql.train on the embedding model in use):
  level 1  exact match of the question with a stored question or paraphrase         -> stored SQL reused as is
  level 2  normalized question similarity >= P95 of inter-group similarities
  level 3  normalized question + main clause similarity >= P99 of inter-group similarities
  level 4  expanded set, similarity >= P01 of intra-group similarities, then cross-encoder reranking
  level 0  nothing passed: documentation-driven generation

Documentation: multi-query search (N, M, E) over the table embeddings by category, union, deduplication,
entity -> table mappings, tables named by the relevant business rules, then optional LLM table refinement."""
import re
import unicodedata

import numpy as np

import config
from core import llm
from nl2sql import prompts
from nl2sql.kb import KB

_reranker = None


def norm_text(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9<>]+", " ", s).strip()


def analyse(question: str) -> tuple[dict, dict]:
    """One LLM call: N, M, E of the user question. Falls back to the raw question."""
    obj, info = llm.chat_json([{"role": "user", "content": prompts.QUESTION_ANALYSIS.format(
        question=question, today=config.REFERENCE_DATE.isoformat())}], max_tokens=250)
    obj = obj or {}
    return ({"normalized": str(obj.get("normalized") or question).strip().lower(),
             "main_clause": str(obj.get("main_clause") or "").strip().lower(),
             "entities": [str(e).lower().strip() for e in obj.get("entities", []) if isinstance(e, str)][:8]}, info)


def reranker():
    """Cross-encoder, loaded lazily. None when disabled or when sentence-transformers is not installed."""
    global _reranker
    if config.RERANKER_ENABLED == "0":
        return None
    if _reranker is None:
        try:
            from sentence_transformers import CrossEncoder
            _reranker = CrossEncoder(config.RERANKER_MODEL)
        except Exception:  # noqa: BLE001
            _reranker = False
    return _reranker or None


def _best_per_owner(ids: list[str], sims: np.ndarray) -> dict[str, float]:
    best: dict[str, float] = {}
    for i, s in zip(ids, sims):
        if s > best.get(i, -1.0):
            best[i] = float(s)
    return best


def exact_match(kb: KB, question: str):
    key = norm_text(question)
    for ex in kb.examples.values():
        if key == norm_text(ex["question"]) or any(key == norm_text(p) for p in ex["paraphrases"]):
            return ex
    return None


def retrieve_examples(kb: KB, question: str, analysis: dict, vecs: dict, levels: tuple = (2, 3, 4)) -> dict:
    """vecs: {"question", "normalized", "normalized_main"} query vectors. Returns {level, examples, scores}."""
    th = kb.thresholds
    t2, t3, t4 = th.get("p95_inter", 0.75), th.get("p99_inter_nm", 0.8), th.get("p01_intra", 0.6)
    ids, mat = kb.matrix("example", ("question", "normalized", "paraphrase"))
    if not ids:
        return {"level": 0, "examples": [], "scores": {}, "thresholds": th}
    cloud = _best_per_owner(ids, np.maximum(mat @ vecs["normalized"], mat @ vecs["question"]))
    nm_ids, nm_mat = kb.matrix("example", ("normalized_main",))
    nm = _best_per_owner(nm_ids, nm_mat @ vecs["normalized_main"]) if nm_ids else {}
    ranked = sorted(cloud.items(), key=lambda x: -x[1])
    trace = {"best_cloud": round(ranked[0][1], 4), "best_normalized_main": round(max(nm.values()), 4) if nm else None,
             "thresholds": {"level2": round(t2, 4), "level3": round(t3, 4), "level4": round(t4, 4)}}
    level, picked = 0, []
    l2 = [(i, s) for i, s in ranked if s >= t2]
    l3 = sorted(((i, s) for i, s in nm.items() if s >= t3), key=lambda x: -x[1])
    if l2 and 2 in levels:
        level, picked = 2, l2
    elif l3 and 3 in levels:
        level, picked = 3, l3
    elif 4 in levels:
        cand = [(i, s) for i, s in ranked if s >= min(t4, t2)][:12] or ranked[:6]
        rr = reranker()
        if rr is not None and cand:
            scores = rr.predict([(question, kb.examples[i]["question"]) for i, _ in cand])
            scores = 1 / (1 + np.exp(-np.asarray(scores, dtype=np.float64))) if np.min(scores) < 0 or np.max(scores) > 1 else scores
            rer = sorted(zip([i for i, _ in cand], [float(s) for s in scores]), key=lambda x: -x[1])
            trace["reranker"] = {"before": [i for i, _ in cand][:5], "after": [i for i, _ in rer][:5], "top_score": round(rer[0][1], 4)}
            picked = [(i, s) for i, s in rer if s >= config.RERANKER_MIN_SCORE]
            level = 4 if picked else 0
        else:
            picked = [(i, s) for i, s in cand if s >= t4]
            level = 4 if picked else 0
            trace["reranker"] = None
    if not picked:  # documentation-driven, the nearest examples are kept as weak hints only
        picked = ranked[:2]
    examples = [dict(kb.examples[i], score=round(s, 4)) for i, s in picked[:config.NL2SQL_MAX_EXAMPLES]]
    return {"level": level, "examples": examples, "scores": trace}


def retrieve_tables(kb: KB, question: str, analysis: dict, vecs: dict, example_tables: list[str]) -> dict:
    cands: dict[str, float] = {}

    def add(kind: str, vec, k: int = 3):
        ids, mat = kb.matrix("table", (kind,))
        if not ids:
            return
        sims = mat @ vec
        for j in np.argsort(-sims)[:k]:
            cands[ids[j]] = max(cands.get(ids[j], 0.0), float(sims[j]))

    add("description", vecs["normalized"])
    add("description", vecs["main"])
    add("entities", vecs["entities"])
    add("table_name", vecs["entities"], k=2)
    add("connected_tables", vecs["normalized"], k=2)
    for e in analysis["entities"]:
        for table, strength, _ in kb.entity_map.get(e, []):
            if strength == "major" and table in kb.tables:
                cands[table] = max(cands.get(table, 0.0), 0.99)
    rule_ids, rule_mat = kb.matrix("rule", ("text",))
    rules_hit = []
    if rule_ids:
        sims = rule_mat @ vecs["question"]
        for j in np.argsort(-sims)[:3]:
            rules_hit.append(rule_ids[j])
            for t in next((r["tables"] for r in kb.rules if r["rule_id"] == rule_ids[j]), []):
                if t in kb.tables:
                    cands.setdefault(t, float(sims[j]))
    for t in example_tables:
        if t in kb.tables:
            cands[t] = max(cands.get(t, 0.0), 1.0)
    tables = [t for t, _ in sorted(cands.items(), key=lambda x: -x[1])][:config.NL2SQL_MAX_TABLES + 2]
    return {"candidates": tables, "tables": tables[:config.NL2SQL_MAX_TABLES], "rules": rules_hit, "refined": False}


def refine_tables(kb: KB, question: str, found: dict) -> tuple[dict, dict | None]:
    """LLM table refinement over the candidate set. Keeps the candidates when the answer is unusable."""
    listing = "\n".join(f"- {t}: {kb.tables[t]['doc'].get('summary', '')} Joins: {', '.join(kb.tables[t]['doc'].get('connected_tables') or [])}"
                        for t in found["candidates"])
    obj, info = llm.chat_json([{"role": "user", "content": prompts.TABLE_REFINEMENT.format(question=question, tables=listing)}], max_tokens=120)
    chosen = [t for t in (obj or {}).get("tables", []) if t in found["candidates"]]
    if chosen:
        found = dict(found, tables=chosen, refined=True)
    return found, info
