#!/usr/bin/env python3
"""NL2SQL benchmark on the public dev questions that carry a gold SQL (report sections 6 and 7).

  cd solution && python -m benchmarks.nl2sql_eval --tag qwen2.5-coder-7b

Calls nl2sql.pipeline.answer directly (no HTTP) with each question's user, and scores with the jury's own
`results_match` from eval/evaluate.py. Writes benchmarks/results/nl2sql_eval_<tag>.json with: execution
accuracy, valid-SQL rate, self-correction success rate, share of questions per retrieval level, table
recall / precision against the gold SQL's tables, latency p50 / p95, LLM calls per question."""
import argparse
import importlib.util
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "solution"))
import config  # noqa: E402
from nl2sql import pipeline  # noqa: E402
from nl2sql.train import sql_sources  # noqa: E402


def load_harness():
    path = Path(config.DATA_DIR).parent / "eval" / "evaluate.py"
    spec = importlib.util.spec_from_file_location("jury_evaluate", path if path.exists() else ROOT / "eval" / "evaluate.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--questions", default=str(ROOT / "eval" / "questions_dev.jsonl"))
    ap.add_argument("--tag", default=config.LLM_MODEL.replace(":", "-").replace("/", "-"))
    a = ap.parse_args()
    from core import llm
    from nl2sql import kb as kbmod
    problems = [e for e in (llm.check_model(config.LLM_MODEL), llm.check_model(config.EMBEDDING_MODEL, config.EMBEDDING_BASE_URL)) if e]
    if not kbmod.get().ready:
        problems.append("knowledge base not trained for this embedding model: run python -m nl2sql.train")
    if problems:
        raise SystemExit("Cannot evaluate:\n  " + "\n  ".join(problems))
    llm.embed(["warm-up"])  # cold model loads are not part of the measured latency (the API warms up at start)
    llm.chat([{"role": "user", "content": "ok"}], max_tokens=1)
    harness = load_harness()
    items = [json.loads(line) for line in Path(a.questions).read_text(encoding="utf-8").splitlines() if line.strip()]
    items = [it for it in items if it.get("gold_sql") and it.get("gold_result") and it.get("expect") == "answer"]
    rows = []
    for it in items:
        t0 = time.perf_counter()
        out = pipeline.answer(it["question"], it["user"])
        ms = round((time.perf_counter() - t0) * 1000)
        tr = out.get("trace", {})
        gold_tables = set(sql_sources(it["gold_sql"])["tables"])
        used = set(sql_sources(out["sql"])["tables"]) if out.get("sql") else set()
        retrieved = set(tr.get("tables") or [])
        ex = harness.results_match(it["gold_result"]["rows"], out["rows"] if not out.get("error") else None)
        rows.append({"id": it["id"], "category": it["category"], "role": it["user"]["role"], "lang": it.get("lang"), "question": it["question"],
                     "ex": ex, "valid_sql": bool(out.get("sql")) and not out.get("error"), "error": out.get("error"),
                     "mode": tr.get("mode"), "fallback_reason": tr.get("reason"), "level": tr.get("level"), "corrections": tr.get("corrections", 0),
                     "llm_calls": tr.get("llm_calls"), "fast_path": tr.get("fast_path"), "prompt_tokens": tr.get("prompt_tokens"), "ms": ms, "sql": out.get("sql"), "gold_sql": it["gold_sql"],
                     "retrieved_tables": sorted(retrieved),
                     "table_recall": len(gold_tables & retrieved) / len(gold_tables) if gold_tables and retrieved else None,
                     "table_precision": len(gold_tables & retrieved) / len(retrieved) if retrieved else None,
                     "sql_table_recall": len(gold_tables & used) / len(gold_tables) if gold_tables else None})
        print(f"{it['id']:<9} ex={ex:.0f} mode={tr.get('mode')} level={tr.get('level')} corr={tr.get('corrections', 0)} {ms:>6} ms  "
              f"{(out.get('error') or tr.get('reason') or '')[:90]}")

    def mean(xs):
        xs = [x for x in xs if x is not None]
        return round(sum(xs) / len(xs), 4) if xs else None

    lat = sorted(r["ms"] for r in rows)
    corrected = [r for r in rows if r["corrections"]]
    levels = {}
    for r in rows:
        levels[str(r["level"])] = levels.get(str(r["level"]), 0) + 1
    fallbacks = sum(1 for r in rows if r["mode"] in ("fallback", "error"))
    if fallbacks:
        print(f"WARNING: {fallbacks} of {len(rows)} questions did not go through the pipeline (LLM or embedding failure). "
              "These numbers must not be reported.")
    summary = {"tag": a.tag, "pipeline_failures": fallbacks, "llm_model": config.LLM_MODEL, "embedding_model": config.EMBEDDING_MODEL, "n": len(rows),
               "execution_accuracy": mean([r["ex"] for r in rows]), "valid_sql_rate": mean([1.0 if r["valid_sql"] else 0.0 for r in rows]),
               "self_correction": {"triggered": len(corrected), "success_rate": mean([1.0 if r["valid_sql"] else 0.0 for r in corrected])},
               "share_per_retrieval_level": {k: round(v / len(rows), 3) for k, v in sorted(levels.items())},
               "execution_accuracy_per_level": {k: mean([r["ex"] for r in rows if str(r["level"]) == k]) for k in sorted(levels)},
               "table_recall": mean([r["table_recall"] for r in rows]), "table_precision": mean([r["table_precision"] for r in rows]),
               "latency_ms": {"p50": statistics.median(lat) if lat else None, "p95": lat[max(0, int(0.95 * len(lat)) - 1)] if lat else None},
               "llm_calls_per_question": mean([r["llm_calls"] for r in rows]),
               "fast_path_share": mean([1.0 if r["fast_path"] else 0.0 for r in rows]),
               "max_prompt_tokens": max([r["prompt_tokens"] or 0 for r in rows] or [0]),
               "failed": [r["id"] for r in rows if not r["ex"]],
               "by_language": {lg: mean([r["ex"] for r in rows if r["lang"] == lg]) for lg in sorted({r["lang"] for r in rows if r["lang"]})}}
    out = Path(__file__).parent / "results" / f"nl2sql_eval_{a.tag}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"summary": summary, "items": rows}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    print("written to", out)


if __name__ == "__main__":
    main()
