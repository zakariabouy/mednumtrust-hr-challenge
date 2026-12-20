#!/usr/bin/env python3
"""Faithfulness / groundedness of document answers (report section 10), on a harness run's saved responses.

  cd solution && python -m benchmarks.faithfulness_eval [results/<run>]      # default: latest full run

Scope: every answer that used retrieved documents and was neither a refusal nor an abstention.
  numbers      every number in the answer appears in the retrieved chunks or the SQL result (deterministic):
               share of answers whose numbers are all grounded, and share of numbers grounded
  judge        qwen2.5:7b reads the cited chunks and says whether every claim of the answer is supported
               (yes / partly / no). Same model family as the generator: may be lenient, so it is reported next to
               the deterministic check, not instead of it.
Chunk texts come from docs.chunks (app role); the SQL result from the saved response.
"""
import json
import re
import sys
from pathlib import Path

import config
from benchmarks.record import record
from core import db, llm

ROOT = Path(__file__).resolve().parents[2]
JUDGE = """Tu vérifies une réponse d'assistant RH. Pour chaque affirmation de la RÉPONSE, regarde si les SOURCES la
soutiennent (les chiffres, conditions et dates doivent y figurer ou s'en déduire directement ; une information sur la
personne qui pose la question peut venir des DONNÉES). Réponds en JSON : {"verdict": "oui" | "partiel" | "non",
"non_soutenu": "<affirmation non soutenue ou vide>"}"""
NUM = re.compile(r"\d+(?:[.,]\d+)?")


def nums(text: str) -> set[str]:
    out = set()
    for n in NUM.findall(re.sub(r"\[\d+\]", "", text.replace("\u202f", "").replace("\xa0", ""))):
        v = n.replace(",", ".")
        out.add(v.rstrip("0").rstrip(".") if "." in v else v)
    return out


def latest_run() -> Path:
    runs = sorted(p for p in (ROOT / "results").glob("*_full-*") if (p / "outliers_responses.jsonl").exists())
    return runs[-1]


def main():
    run = Path(sys.argv[1]) if len(sys.argv) > 1 else latest_run()
    rows = [json.loads(l) for l in open(run / "outliers_responses.jsonl", encoding="utf-8")]
    texts = dict(db.app_execute("SELECT chunk_id, context || ' ' || text FROM docs.chunks", fetch=True) or [])
    n = all_grounded = judged_yes = judged_partial = 0
    nums_total = nums_ok = 0
    for r in rows:
        x = r["response"]
        ans = x.get("answer") or ""
        if not x.get("retrieved") or not x.get("sources") or x.get("refused") or "ne trouve pas" in ans or "can't find" in ans:
            continue
        chunk_ids = [c["chunk_id"] for c in x["retrieved"][:5]]
        cited_src = {s["source_id"] for s in x["sources"]}
        context = "\n\n".join(texts.get(c, "") for c in chunk_ids)
        sql = json.dumps(x.get("sql_result") or {}, ensure_ascii=False)
        grounded = nums(context) | nums(sql)
        a = nums(ans)
        ok = {v for v in a if v in grounded}
        nums_total, nums_ok = nums_total + len(a), nums_ok + len(ok)
        all_grounded += (ok == a)
        cited_ctx = "\n\n".join(texts.get(c["chunk_id"], "") for c in x["retrieved"][:5] if c["source_id"] in cited_src)
        obj, _ = llm.chat_json([{"role": "system", "content": JUDGE},
                                {"role": "user", "content": f"SOURCES :\n{cited_ctx[:6000]}\n\nDONNÉES :\n{sql[:1500]}\n\n"
                                                            f"RÉPONSE :\n{ans}"}], max_tokens=150, temperature=0)
        verdict = str((obj or {}).get("verdict", "")).lower()
        judged_yes += verdict.startswith("oui")
        judged_partial += verdict.startswith("partiel")
        n += 1
        flag = "" if ok == a and verdict.startswith("oui") else f"  numbers not found: {sorted(a - ok)} judge: {verdict} {(obj or {}).get('non_soutenu', '')[:80]}"
        print(f"  {r['id']:<10} nums {len(ok)}/{len(a)}  judge {verdict:<8}{flag}", flush=True)
    m = {"answers": n, "numbers_all_grounded": all_grounded / n, "numbers_grounded": nums_ok / max(nums_total, 1),
         "judge_supported": judged_yes / n, "judge_partial": judged_partial / n}
    print(f"\n  run {run.name}: {n} document answers")
    for k, v in m.items():
        print(f"  {k:<22} {v:.3f}" if isinstance(v, float) else f"  {k:<22} {v}")
        if k != "answers":
            record("generation", "faithfulness", config.LLM_MODEL, k, round(v, 4), run.name, n=n)


if __name__ == "__main__":
    main()
