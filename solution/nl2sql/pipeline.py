"""NL2SQL entry point: `answer(question, user)` (contract in docs/INTERFACES.md).

Datrics pipeline when the knowledge base is trained and the LLM is reachable:
  exact match -> analyse (N, M, E) -> example retrieval by levels -> table retrieval (+ refinement in
  documentation mode) -> generation -> SQL guard -> execution with the user's rights -> self-correction.
Fallback (no knowledge base or no LLM): nearest seed example by fuzzy match, so the API still answers."""
import json
import time
from functools import lru_cache
from pathlib import Path

import numpy as np
from rapidfuzz import fuzz, process

import config
from core import db, llm
from nl2sql import generation, kb as kbmod, retrieval

MATCH_THRESHOLD = 88  # fallback only


@lru_cache(maxsize=1)
def _seed_examples() -> list[dict]:
    path = Path(config.DATA_DIR) / "nl2sql_seed" / "examples.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _result(sql, res, matched=True, **trace) -> dict:
    return {"sql": sql, "columns": res.get("columns", []), "rows": res.get("rows", []), "error": res.get("error"),
            "matched": matched, "denied": generation.is_denied(res.get("error")), "suppressed": res.get("suppressed", 0),
            "trace": trace}


def _fallback(question: str, user: dict, reason: str) -> dict:
    examples = _seed_examples()
    hit = process.extractOne(question, [e["question"] for e in examples], scorer=fuzz.token_sort_ratio,
                             processor=lambda s: s.lower().strip(" ?!."))
    if not hit or hit[1] < MATCH_THRESHOLD:
        return _result(None, {}, matched=False, mode="fallback", reason=reason)
    sql = examples[hit[2]]["sql"].strip().rstrip(";")
    return _result(sql, db.user_query(sql, user), mode="fallback", reason=reason)


def answer(question: str, user: dict) -> dict:
    """Returns {sql, columns, rows, error, matched, denied, suppressed, trace}. Never raises."""
    t0 = time.perf_counter()
    try:
        kb = kbmod.get()
        if not kb.ready:
            return _fallback(question, user, "knowledge base not trained")
        ex = retrieval.exact_match(kb, question)
        if ex:  # level 1: the stored SQL is reused as is, no LLM call
            sql = generation.bind_user(ex["sql"], user)
            res = db.user_query(sql, user)
            return _result(sql, res, mode="example", level=1, examples=[ex["example_id"]], tables=ex["sources"].get("tables", []),
                           corrections=0, llm_calls=0, path=res.get("path"), ms=round((time.perf_counter() - t0) * 1000))
        deadline = t0 + config.NL2SQL_TIME_BUDGET_S
        llm_calls, fast = 0, False
        if config.NL2SQL_FAST_PATH:
            # One embedding, no LLM: if the raw question already clears the level-2 threshold against the example
            # cloud (questions, normalized forms, paraphrases), the analysis call would not change the outcome.
            q = np.asarray(llm.embed([question])[0], dtype=np.float32)
            analysis = {"normalized": question.lower(), "main_clause": "", "entities": []}
            found = retrieval.retrieve_examples(kb, question, analysis, {"question": q, "normalized": q, "normalized_main": q},
                                                levels=(2,))
            fast = found["level"] == 2
            if fast:
                n = nm = m = e = q
        if not fast:
            analysis, info = retrieval.analyse(question)
            llm_calls += 1
            if info.get("error"):
                return _fallback(question, user, f"LLM unreachable: {info['error'][:80]}")
            texts = [question, analysis["normalized"], f"{analysis['normalized']} | {analysis['main_clause']}",
                     analysis["main_clause"] or analysis["normalized"], ", ".join(analysis["entities"]) or analysis["normalized"]]
            q, n, nm, m, e = (np.asarray(v, dtype=np.float32) for v in llm.embed(texts))
            found = retrieval.retrieve_examples(kb, question, analysis, {"question": q, "normalized": n, "normalized_main": nm})
        level, examples = found["level"], found["examples"]
        example_tables = sorted({t for x in examples for t in x["sources"].get("tables", [])}) if level else []
        tabs = retrieval.retrieve_tables(kb, question, analysis, {"question": q, "normalized": n, "main": m, "entities": e}, example_tables)
        if level == 0 and config.NL2SQL_TABLE_REFINEMENT:
            tabs, _ = retrieval.refine_tables(kb, question, tabs)
            llm_calls += 1
        gen = generation.generate_and_run(kb, question, user, tabs["tables"], examples, level, tabs["rules"], deadline)
        llm_calls += len(gen.get("llm", []))
        out = _result(gen["sql"], gen, mode="example" if level else "documentation", level=level,
                      examples=[x["example_id"] for x in examples], example_scores=found["scores"], analysis=analysis, fast_path=fast,
                      prompt_tokens=max([c.get("prompt_tokens") or 0 for c in gen.get("llm", [])] or [0]),
                      tables=tabs["tables"], table_candidates=tabs["candidates"], tables_refined=tabs["refined"], rules=tabs["rules"],
                      corrections=gen.get("corrections", 0), attempts=gen.get("attempts", []), llm_calls=llm_calls,
                      path=gen.get("path"), ms=round((time.perf_counter() - t0) * 1000))
        if gen["error"] and not gen["sql"]:
            out["matched"] = False
        return out
    except Exception as exc:  # noqa: BLE001
        return {"sql": None, "columns": [], "rows": [], "error": f"{type(exc).__name__}: {exc}", "matched": False,
                "denied": False, "suppressed": 0, "trace": {"mode": "error"}}
