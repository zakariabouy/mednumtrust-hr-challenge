#!/usr/bin/env python3
"""Two witnesses, offline proof before shipping (step 3 of "verified answers").

    cd solution && python -m benchmarks.witness_eval --label witness-v1

For each SQL question with a gold result: the shipped answer (nl2sql.pipeline.answer, first derivation) and a second
derivation written from the documentation alone (nl2sql/witness.py: same tables and rules, no example). Both are
scored with the jury's results_match; agreement is the harness' match one way or the other.

Sets: the model lab's 40 harder questions (datasets/nl2sql_heldout.jsonl), the 12 fresh ones of the knowledge-base fix
(datasets/nl2sql_fixcheck.jsonl), and the 19 dev items nl2sql_eval.py scores.

Go rule, written before the first run:
  1. on the 40 lab questions, when both agree the shipped answer is right in >= 90 % of cases;
  2. at least 70 % of the shipped answers that are wrong on the 40 are flagged (they disagree);
  3. at most 2 of the 19 dev answers are flagged.
If any fails, the witness does not ship and the database badge stays "not cross-checked".
"""
import argparse
import json
import time
from pathlib import Path

from benchmarks.nl2sql_eval import load_harness
from core import llm
from nl2sql import pipeline, witness

HERE = Path(__file__).resolve().parent
SETS = {"lab40": HERE / "datasets" / "nl2sql_heldout.jsonl", "fresh12": HERE / "datasets" / "nl2sql_fixcheck.jsonl",
        "dev19": HERE.parent.parent / "eval" / "questions_dev.jsonl"}
OUT = HERE / "results" / "witness"


def items(path: Path) -> list[dict]:
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    return [it for it in rows if it.get("gold_sql") and it.get("gold_result") and it.get("expect", "answer") == "answer"]


def summary(rows: list[dict]) -> dict:
    checked = [r for r in rows if r["witness"]]
    agree = [r for r in checked if r["agree"]]
    wrong = [r for r in checked if not r["first_ok"]]
    right = [r for r in checked if r["first_ok"]]
    return {"n": len(rows), "level1_skipped": len(rows) - len(checked), "first_correct": sum(r["first_ok"] for r in rows),
            "agree": len(agree), "agree_correct": sum(r["first_ok"] for r in agree),
            "wrong": len(wrong), "wrong_flagged": sum(not r["agree"] for r in wrong),
            "right": len(right), "right_flagged": sum(not r["agree"] for r in right),
            "second_correct": sum(r["second_ok"] for r in checked)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="witness")
    ap.add_argument("--sets", default="lab40,fresh12,dev19")
    a = ap.parse_args()
    harness = load_harness()
    llm.chat([{"role": "user", "content": "ok"}], max_tokens=1)      # warm-up
    out = {}
    for name in a.sets.split(","):
        rows = []
        for it in items(SETS[name]):
            first = pipeline.answer(it["question"], it["user"])
            tr = first.get("trace") or {}
            gold = it["gold_result"]["rows"]
            first_ok = bool(harness.results_match(gold, first["rows"] if not first.get("error") else None))
            row = {"id": it["id"], "question": it["question"], "first_sql": first.get("sql"), "first_ok": first_ok,
                   "level": tr.get("level"), "witness": witness.applies(tr), "agree": None, "second_ok": None}
            if row["witness"]:
                t0 = time.perf_counter()
                sec = witness.second(it["question"], it["user"], tr)
                row.update(rules_applied=sec.get("rules_applied"), rules_named=sec.get("rules_named"),
                           second_sql=sec.get("sql"), second_ms=round((time.perf_counter() - t0) * 1000),
                           second_ok=bool(harness.results_match(gold, sec["rows"] if not sec.get("error") else None)),
                           agree=(not first.get("error") and not sec.get("error")
                                  and witness.agree(first["rows"], sec["rows"])))
            rows.append(row)
            print(f"{name:8} {it['id']:<9} first={'ok ' if first_ok else 'BAD'} level={tr.get('level')} "
                  f"witness={'skip' if not row['witness'] else ('agree' if row['agree'] else 'DIFFER')} "
                  f"second={'-' if row['second_ok'] is None else ('ok' if row['second_ok'] else 'bad')}")
        out[name] = {"summary": summary(rows), "items": rows}
        print(name, out[name]["summary"])
    lab, dev = out.get("lab40", {}).get("summary"), out.get("dev19", {}).get("summary")
    if lab and dev:
        g1 = lab["agree"] and lab["agree_correct"] / lab["agree"] >= 0.90
        g2 = lab["wrong"] and lab["wrong_flagged"] / lab["wrong"] >= 0.70
        g3 = dev["right_flagged"] + dev["wrong_flagged"] <= 2
        out["go"] = {"agree_precision_90": bool(g1), "wrong_flagged_70": bool(g2), "dev_flagged_le_2": bool(g3),
                     "ship": bool(g1 and g2 and g3)}
        print("GO RULE:", out["go"])
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{a.label}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
