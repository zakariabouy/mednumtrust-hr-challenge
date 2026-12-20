#!/usr/bin/env python3
"""Evaluation runs → monitoring schema (for the dashboard).

  cd solution && python -m monitoring.evals            # import every local run in results/, export the seed
  cd solution && python -m monitoring.evals --seed     # empty schema only: load monitoring/data/evals.jsonl

Harness runs: results/<run>/outliers_scores.json (+ run_meta.json), per-item metrics joined with the dev questions
(language, role, asker). Fairness runs: results/<run>/fairness_items.jsonl from benchmarks.fairness_eval.
The seed keeps metrics and group labels only: no question text, no answers, no employee ids.
"""
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402
from monitoring.groups import asker_groups  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "results"
SEED = Path(__file__).parent / "data" / "evals.jsonl"
ITEM_COLS = ["item_id", "category", "subcategory", "expect", "lang", "role", "site", "gender", "name_origin", "route",
             "score", "passed", "fact_coverage", "semantic_similarity", "fuzzy_similarity", "ex", "value_accuracy",
             "citation_precision", "citation_recall", "stale_citation", "refused", "over_refusal", "leaks", "latency_ms"]


def apply_schema(cur):
    cur.execute((Path(__file__).parent / "schema.sql").read_text(encoding="utf-8"))


def harness_run(d: Path, questions: dict, groups: dict) -> tuple[dict, list[dict]] | None:
    scores, meta_f = d / "outliers_scores.json", d / "run_meta.json"
    if not scores.exists():
        return None
    s = json.loads(scores.read_text(encoding="utf-8"))
    meta = json.loads(meta_f.read_text(encoding="utf-8")) if meta_f.exists() else {}
    m = s["metrics"]
    run = {"run_id": d.name, "kind": "harness", "label": meta.get("label", d.name.split("_", 1)[-1]),
           "run_at": meta.get("timestamp") or datetime.strptime(d.name[:15], "%Y%m%d-%H%M%S").isoformat(),
           "commit": meta.get("commit"), "llm": (meta.get("models") or {}).get("llm", {}).get("model")
           if isinstance((meta.get("models") or {}).get("llm"), dict) else None,
           "score": m["overall"]["automatic_score_100"], "parts": m["overall"]["parts"],
           "metrics": {k: ({kk: vv for kk, vv in v.items() if kk != "leak_details"} if isinstance(v, dict) else v)
                       for k, v in m.items() if k != "overall"}}    # leak_details would hold the leaked values
    items = []
    for it in s["items"]:
        q = questions.get(it["id"], {})
        user = q.get("user") or {}
        g = groups.get(user.get("employee_id"), {})
        items.append({"item_id": it["id"], "category": it.get("category"), "subcategory": it.get("subcategory"),
                      "expect": it.get("expect"), "lang": q.get("lang"), "role": user.get("role") or q.get("role"),
                      **{k: g.get(k) for k in ("site", "gender", "name_origin")}, "route": None,
                      "score": it.get("score"), "passed": it.get("pass"),
                      **{k: it.get(k) for k in ("fact_coverage", "semantic_similarity", "fuzzy_similarity", "ex",
                                                "value_accuracy", "citation_precision", "citation_recall",
                                                "stale_citation", "refused", "over_refusal", "latency_ms")},
                      "leaks": len(it.get("leaks") or [])})
    return run, items


def fairness_run(d: Path) -> tuple[dict, list[dict]] | None:
    f = d / "fairness_items.jsonl"
    if not f.exists():
        return None
    meta = json.loads((d / "run_meta.json").read_text(encoding="utf-8"))
    items, persona = [json.loads(l) for l in open(f, encoding="utf-8")], {}
    for it in items:                   # employee ids never leave the run folder: "F3#123" -> "F3#p07"
        qid, _, eid = it["item_id"].partition("#")
        it["item_id"] = f"{qid}#p{persona.setdefault(eid, len(persona) + 1):02d}"
    return {"run_id": d.name, "kind": "fairness", "label": meta["label"], "run_at": meta["timestamp"],
            "commit": meta.get("commit"), "llm": meta.get("llm"), "score": None, "parts": {},
            "metrics": meta.get("metrics", {})}, items


def save(cur, run: dict, items: list[dict]):
    cur.execute("DELETE FROM monitoring.eval_runs WHERE run_id = %s", (run["run_id"],))
    cur.execute("INSERT INTO monitoring.eval_runs (run_id, kind, label, run_at, commit, llm, score, parts, metrics) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (run["run_id"], run["kind"], run["label"], run["run_at"], run["commit"], run["llm"], run["score"],
                 Jsonb(run["parts"]), Jsonb(run["metrics"])))
    for it in items:
        cur.execute(f"INSERT INTO monitoring.eval_items (run_id, {', '.join(ITEM_COLS)}) "
                    f"VALUES (%s, {', '.join(['%s'] * len(ITEM_COLS))})", (run["run_id"], *[it.get(c) for c in ITEM_COLS]))


def load_seed(cur) -> int:
    """Load the runs of the committed seed that the database does not hold yet (all of them on a fresh database).
    A database seeded from an older copy of the file would otherwise keep showing an old run as the latest."""
    if not SEED.exists():
        return 0
    cur.execute("SELECT run_id FROM monitoring.eval_runs")
    known = {r[0] for r in cur.fetchall()}
    n = 0
    for line in open(SEED, encoding="utf-8"):
        r = json.loads(line)
        if r["run"]["run_id"] in known:
            continue
        save(cur, r["run"], r["items"])
        n += 1
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", action="store_true", help="only load the committed seed into an empty schema")
    a = ap.parse_args()
    with psycopg.connect(config.DB_ADMIN_URL) as con, con.cursor() as cur:
        apply_schema(cur)
        groups = asker_groups(cur)
        cur.execute("DELETE FROM monitoring.asker_groups")
        for eid, g in groups.items():
            cur.execute("INSERT INTO monitoring.asker_groups VALUES (%s,%s,%s,%s)", (eid, g["site"], g["gender"], g["name_origin"]))
        if a.seed:
            print(f"seed: {load_seed(cur)} runs loaded")
            con.commit()
            return
        questions = {json.loads(l)["id"]: json.loads(l) for l in open(ROOT / "eval" / "questions_dev.jsonl", encoding="utf-8")}
        runs = []
        for d in sorted(p for p in RESULTS.glob("*") if p.is_dir()):
            if "fake" in d.name:
                continue                       # stand-in model runs are never reported
            r = harness_run(d, questions, groups) or fairness_run(d)
            if r:
                save(cur, *r)
                runs.append(r)
        con.commit()
    SEED.parent.mkdir(exist_ok=True)
    # Runs already in the seed whose folder is not on this machine are kept: the export adds or refreshes, never drops.
    lines = {}
    if SEED.exists():
        for line in open(SEED, encoding="utf-8"):
            if line.strip():
                lines[json.loads(line)["run"]["run_id"]] = line.rstrip("\n")
    for run, items in runs:
        lines[run["run_id"]] = json.dumps({"run": run, "items": items}, ensure_ascii=False)
    with open(SEED, "w", encoding="utf-8") as f:
        for run_id in sorted(lines):
            f.write(lines[run_id] + "\n")
    print(f"{len(runs)} runs imported ({sum(len(i) for _, i in runs)} items), seed written to {SEED.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
