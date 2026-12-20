#!/usr/bin/env python3
"""Knowledge-base training, phase 1 of Datrics Text2SQL (arXiv:2506.12234).

  cd solution
  python -m nl2sql.train                 # everything that is not trained yet
  python -m nl2sql.train --force         # retrain everything (after changing the LLM or the embedding model)
  python -m nl2sql.train --only tables|rules|examples|embeddings|calibrate
  python -m nl2sql.train --export        # write db/kb_seed.json: the trained base, loaded by db.bootstrap on a
                                         # fresh database so `docker compose up` needs no training run

Steps
  tables     data_dictionary.md -> structured table documents + entities by multi-sample voting
  rules      business_rules.md  -> rules R1..R16 with the tables they touch
  examples   examples.jsonl     -> N, E, M (+details), V, O and >= 3 paraphrases per question -> SQL pair
  entity map minor / major entity -> table mappings derived from the examples
  embeddings several vectors per table and per example (the "cloud")
  calibrate  intra- vs inter-group similarity distributions -> thresholds P95 / P99 / P01

Needs the database (python -m db.bootstrap) and the LLM + embedding endpoint. The restricted tables
(employee_private, app_config) are never documented: the generator cannot know they exist.
Metrics are written to benchmarks/results/nl2sql_kb.json for the report."""
import argparse
import itertools
import json
import re
import sys
import time
from pathlib import Path

import numpy as np
import sqlglot
from psycopg.types.json import Jsonb
from sqlglot import exp

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402
from core import db, llm  # noqa: E402
from nl2sql import prompts  # noqa: E402
from nl2sql.kb import RESTRICTED  # noqa: E402

SEED = Path(config.DATA_DIR) / "nl2sql_seed"
RESULTS = Path(__file__).resolve().parents[1] / "benchmarks" / "results"
STATS: dict = {"llm_model": config.LLM_MODEL, "embedding_model": config.EMBEDDING_MODEL}


def must(result, what):
    if result is None:
        raise SystemExit(f"database write failed: {what}")
    return result


def norm_entity(e: str) -> str:
    return re.sub(r"\s+", " ", str(e).lower().strip(" .;:'\""))


# ------------------------------------------------------------------------------------------- tables
def dictionary_sections() -> dict[str, str]:
    text = (SEED / "data_dictionary.md").read_text(encoding="utf-8")
    parts = re.split(r"^## +(\w+)\s*$", text, flags=re.M)
    return {parts[i].strip(): f"## {parts[i].strip()}\n{parts[i + 1].strip()}" for i in range(1, len(parts), 2)}


def dictionary_columns() -> dict[str, list[str]]:
    """table -> column names, read from the markdown tables (no LLM): used for V and for rule detection."""
    out = {}
    for name, sec in dictionary_sections().items():
        cols = re.findall(r"^\|\s*([a-z_0-9]+)\s*\|", sec, flags=re.M)
        out[name] = [c for c in cols if c not in ("field",)]
    return out


def train_tables(force: bool):
    done = {r[0] for r in db.app_execute("SELECT name FROM kb.table_docs", fetch=True) or []}
    stab = []
    for name, section in dictionary_sections().items():
        if name in RESTRICTED or (name in done and not force):
            continue
        doc = llm_json(prompts.TABLE_DOC.format(section=section), f"table {name}", max_tokens=450)
        if not doc or "summary" not in doc:
            print(f"  ! {name}: table document failed, kept minimal")
            doc = {"name": name, "summary": section.split("\n")[2] if len(section.split("\n")) > 2 else "", "purpose": "",
                   "dependencies_thoughts": "", "keys": {}, "connected_tables": [], "columns": []}
        doc["name"] = name
        # Columns are too important to trust to the model: rebuild them from the markdown table.
        cols = re.findall(r"^\|\s*([a-z_0-9]+)\s*\|\s*([^|]+?)\s*\|\s*(.+?)\s*\|\s*$", section, flags=re.M)
        doc["columns"] = [{"name": c, "type": t, "description": d} for c, t, d in cols if c != "field"]
        samples = []
        for _ in range(config.NL2SQL_VOTE_SAMPLES):
            obj = llm_json(prompts.TABLE_ENTITIES.format(section=section), f"entities of {name}", temperature=0.8, max_tokens=300)
            ents = {norm_entity(e) for e in (obj or {}).get("entities", []) if isinstance(e, str) and e.strip()}
            if ents:
                samples.append(ents)
        votes = {}
        for s in samples:
            for e in s:
                votes[e] = votes.get(e, 0) + 1
        shares = {e: round(v / max(1, len(samples)), 2) for e, v in sorted(votes.items(), key=lambda x: -x[1])}
        strong = [e for e, s in shares.items() if s >= config.NL2SQL_VOTE_THRESHOLD]
        pairs = list(itertools.combinations(samples, 2))
        stability = float(np.mean([len(a & b) / len(a | b) for a, b in pairs])) if pairs else None
        if stability is not None:
            stab.append(stability)
        must(db.app_execute(
            "INSERT INTO kb.table_docs (name, doc, entities, strong_entities, vote_stability) VALUES (%s,%s,%s,%s,%s) "
            "ON CONFLICT (name) DO UPDATE SET doc = EXCLUDED.doc, entities = EXCLUDED.entities, "
            "strong_entities = EXCLUDED.strong_entities, vote_stability = EXCLUDED.vote_stability, updated_at = now()",
            (name, Jsonb(doc), Jsonb(shares), Jsonb(strong), stability)), name)
        print(f"  table {name:<22} entities {len(shares):>2}  strong {len(strong):>2}  stability {stability if stability is None else round(stability, 2)}")
    rows = db.app_execute("SELECT name, vote_stability, jsonb_array_length(strong_entities) FROM kb.table_docs", fetch=True) or []
    STATS["tables"] = {"n": len(rows), "vote_samples": config.NL2SQL_VOTE_SAMPLES, "vote_threshold": config.NL2SQL_VOTE_THRESHOLD,
                       "mean_vote_stability_jaccard": round(float(np.mean([r[1] for r in rows if r[1] is not None] or [0])), 3),
                       "per_table": {r[0]: {"stability": r[1], "strong_entities": r[2]} for r in rows}}


# -------------------------------------------------------------------------------------------- rules
def train_rules():
    text = (SEED / "business_rules.md").read_text(encoding="utf-8")
    columns = dictionary_columns()
    n = 0
    for rid, body in re.findall(r"^- (R\d+) (.+)$", text, flags=re.M):
        mentioned = set(re.findall(r"[a-z_]{3,}", " ".join(re.findall(r"`([^`]+)`", body))))
        tables = sorted(t for t, cols in columns.items() if t not in RESTRICTED and (t in mentioned or mentioned & set(cols) - {"employee_id"}))
        must(db.app_execute("INSERT INTO kb.rules (rule_id, text, tables) VALUES (%s,%s,%s) ON CONFLICT (rule_id) DO UPDATE "
                            "SET text = EXCLUDED.text, tables = EXCLUDED.tables WHERE kb.rules.origin = 'seed'",
                            (rid, body.replace("**", ""), Jsonb(tables))), rid)
        n += 1
    STATS["rules"] = {"n": n}
    print(f"  rules {n}")


# ----------------------------------------------------------------------------------------- examples
def sql_sources(sql: str) -> dict:
    """V: tables and columns used by the SQL, from the AST (no LLM)."""
    try:
        tree = sqlglot.parse_one(sql.replace("{me}", "0"), read="postgres")
    except Exception:  # noqa: BLE001
        return {"tables": [], "columns": []}
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    tables = sorted({t.name.lower() for t in tree.find_all(exp.Table)} - ctes)
    return {"tables": tables, "columns": sorted({c.name.lower() for c in tree.find_all(exp.Column)})}


def analyse_example(question: str, sql: str) -> dict:
    obj = llm_json(prompts.EXAMPLE_ANALYSIS.format(question=question, sql=sql, n=config.NL2SQL_PARAPHRASES),
                   f"example '{question[:40]}'", temperature=0.3, max_tokens=700)
    paraphrases = [p.strip() for p in obj.get("paraphrases", []) if isinstance(p, str) and p.strip() and p.strip() != question]
    return {"normalized": str(obj.get("normalized") or question).strip().lower(),
            "entities": sorted({norm_entity(e) for e in obj.get("entities", []) if isinstance(e, str)}),
            "main_clause": str(obj.get("main_clause") or "").strip().lower(),
            "details": obj.get("details") if isinstance(obj.get("details"), dict) else {},
            "operations": [str(o).lower() for o in obj.get("operations", []) if isinstance(o, (str, int))],
            "paraphrases": paraphrases[:max(config.NL2SQL_PARAPHRASES, 3) + 2]}


def upsert_example(question: str, sql: str, origin: str = "seed") -> None:
    a = analyse_example(question, sql)
    must(db.app_execute(
        "INSERT INTO kb.examples (question, sql_text, normalized, entities, main_clause, details, sources, operations, paraphrases, origin) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (question, origin) DO UPDATE SET sql_text = EXCLUDED.sql_text, "
        "normalized = EXCLUDED.normalized, entities = EXCLUDED.entities, main_clause = EXCLUDED.main_clause, details = EXCLUDED.details, "
        "sources = EXCLUDED.sources, operations = EXCLUDED.operations, paraphrases = EXCLUDED.paraphrases, active = true",
        (question, sql.strip().rstrip(";"), a["normalized"], Jsonb(a["entities"]), a["main_clause"], Jsonb(a["details"]),
         Jsonb(sql_sources(sql)), Jsonb(a["operations"]), Jsonb(a["paraphrases"]), origin)), question)
    print(f"  example  {question[:60]:<60} paraphrases {len(a['paraphrases'])}")


def train_examples(force: bool):
    """Seed examples from the kit, then the team's own examples (nl2sql/team_examples.jsonl): one verified
    question -> SQL pair per business rule, plus personal questions where {me} stands for the asking employee."""
    for origin, path in (("seed", SEED / "examples.jsonl"), ("team", Path(__file__).parent / "team_examples.jsonl")):
        if not path.exists():
            continue
        done = {r[0] for r in db.app_execute("SELECT question FROM kb.examples WHERE origin = %s", (origin,), fetch=True) or []}
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                e = json.loads(line)
                if force or e["question"] not in done:
                    upsert_example(e["question"], e["sql"], origin)
    rows = db.app_execute("SELECT entities, sources, jsonb_array_length(paraphrases) FROM kb.examples WHERE active", fetch=True) or []
    # Domain-specific instructions: entity -> table mappings. Major = the table backs most uses of the entity.
    count, pair = {}, {}
    for ents, src, _ in rows:
        for e in ents or []:
            count[e] = count.get(e, 0) + 1
            for t in (src or {}).get("tables", []):
                if t not in RESTRICTED:
                    pair[(e, t)] = pair.get((e, t), 0) + 1
    must(db.app_execute("DELETE FROM kb.entity_map"), "entity_map")
    for (e, t), n in pair.items():
        db.app_execute("INSERT INTO kb.entity_map (entity, table_name, strength, support) VALUES (%s,%s,%s,%s)",
                       (e, t, "major" if n / count[e] >= 0.6 else "minor", n))
    by_origin = dict(db.app_execute("SELECT origin, COUNT(*) FROM kb.examples WHERE active GROUP BY origin", fetch=True) or [])
    STATS["examples"] = {"n": len(rows), "by_origin": by_origin, "mean_paraphrases": round(float(np.mean([r[2] for r in rows] or [0])), 2),
                         "entities": len(count), "entity_table_mappings": len(pair),
                         "major_mappings": sum(1 for (e, _), n in pair.items() if n / count[e] >= 0.6)}


# --------------------------------------------------------------------------------------- embeddings
def train_embeddings():
    model = config.EMBEDDING_MODEL
    items = []  # (owner_type, owner_id, kind, seq, text)
    for eid, q, n, m, paras in db.app_execute("SELECT example_id, question, normalized, main_clause, paraphrases FROM kb.examples WHERE active", fetch=True) or []:
        items += [("example", str(eid), "question", 0, q), ("example", str(eid), "normalized", 0, n or q),
                  ("example", str(eid), "normalized_main", 0, f"{n or q} | {m or ''}")]
        items += [("example", str(eid), "paraphrase", i, p) for i, p in enumerate(paras or [])]
    for name, doc, ents, strong in db.app_execute("SELECT name, doc, entities, strong_entities FROM kb.table_docs", fetch=True) or []:
        desc = " ".join(str(doc.get(k) or "") for k in ("summary", "purpose", "dependencies_thoughts"))
        items += [("table", name, "description", 0, desc.strip() or name),
                  ("table", name, "entities", 0, ", ".join(strong or list((ents or {}).keys())[:8]) or name),
                  ("table", name, "connected_tables", 0, ", ".join(doc.get("connected_tables") or []) or name),
                  ("table", name, "table_name", 0, name.replace("_", " "))]
    for rid, text in db.app_execute("SELECT rule_id, text FROM kb.rules WHERE active", fetch=True) or []:
        items.append(("rule", rid, "text", 0, text))
    vecs = llm.embed([it[4] for it in items], model)
    must(db.app_execute("DELETE FROM kb.embeddings WHERE model = %s", (model,)), "embeddings")
    for it, v in zip(items, vecs):
        db.app_execute("INSERT INTO kb.embeddings (owner_type, owner_id, kind, seq, text, model, vec) VALUES (%s,%s,%s,%s,%s,%s,%s)", (*it, model, v))
    STATS["embeddings"] = {"n": len(items), "dimension": len(vecs[0]) if vecs else 0}
    print(f"  embeddings {len(items)} ({model})")


# ---------------------------------------------------------------------------------------- calibrate
def _dist(x) -> dict:
    x = np.asarray(x, dtype=np.float64)
    if not len(x):
        return {"n": 0}
    q = np.percentile(x, [1, 5, 25, 50, 75, 95, 99])
    return {"n": int(len(x)), "mean": round(float(x.mean()), 4), **{f"p{p:02d}": round(float(v), 4) for p, v in zip([1, 5, 25, 50, 75, 95, 99], q)},
            "histogram": {"bins": [round(b, 2) for b in np.linspace(0, 1, 21)], "counts": np.histogram(np.clip(x, 0, 1), bins=20, range=(0, 1))[0].tolist()}}


def calibrate():
    model = config.EMBEDDING_MODEL
    rows = db.app_execute("SELECT owner_id, kind, vec FROM kb.embeddings WHERE owner_type = 'example' AND model = %s", (model,), fetch=True) or []
    cloud = [(o, np.asarray(v, dtype=np.float32)) for o, k, v in rows if k in ("question", "normalized", "paraphrase")]
    nm = [(o, np.asarray(v, dtype=np.float32)) for o, k, v in rows if k == "normalized_main"]
    if len({o for o, _ in cloud}) < 2:
        raise SystemExit("not enough examples to calibrate")
    owners = np.array([o for o, _ in cloud])
    sims = np.vstack([v for _, v in cloud]) @ np.vstack([v for _, v in cloud]).T
    iu = np.triu_indices(len(cloud), k=1)
    same = owners[iu[0]] == owners[iu[1]]
    intra, inter = sims[iu][same], sims[iu][~same]
    nm_o = np.array([o for o, _ in nm])
    nm_s = np.vstack([v for _, v in nm]) @ np.vstack([v for _, v in nm]).T
    inter_nm = nm_s[np.triu_indices(len(nm), k=1)]
    th = {"p95_inter": float(np.percentile(inter, 95)), "p99_inter_nm": float(np.percentile(inter_nm, 99)),
          "p01_intra": float(np.percentile(intra, 1))}
    for k, v in th.items():
        db.app_execute("INSERT INTO kb.calibration (model, key, value) VALUES (%s,%s,%s) ON CONFLICT (model, key) DO UPDATE "
                       "SET value = EXCLUDED.value, updated_at = now()", (model, k, v))
    STATS["calibration"] = {"thresholds": {k: round(v, 4) for k, v in th.items()}, "intra_group": _dist(intra),
                            "inter_group": _dist(inter), "inter_group_normalized_main": _dist(inter_nm),
                            "separation_p01_intra_minus_p95_inter": round(th["p01_intra"] - th["p95_inter"], 4)}
    print("  thresholds", {k: round(v, 3) for k, v in th.items()})


def preflight(need_llm: bool, need_embeddings: bool):
    """Stop before doing anything if a model is missing: a wrong model name must never produce an empty base."""
    problems = []
    if need_llm:
        err = llm.check_model(config.LLM_MODEL)
        if not err:
            probe = llm.chat([{"role": "user", "content": "Reply with the single word: ok"}], max_tokens=5)
            err = probe["error"]
        if err:
            problems.append(f"LLM_MODEL: {err}")
    if need_embeddings:
        err = llm.check_model(config.EMBEDDING_MODEL, config.EMBEDDING_BASE_URL)
        if err:
            problems.append(f"EMBEDDING_MODEL: {err}")
    if problems:
        raise SystemExit("Cannot train:\n  " + "\n  ".join(problems) +
                         "\nSet LLM_MODEL / EMBEDDING_MODEL to a model listed above (PowerShell: $env:LLM_MODEL = \"...\"), "
                         "or pull it: docker compose exec ollama ollama pull <model>")


def llm_json(prompt: str, what: str, **kw) -> dict:
    """chat_json that stops the training on a transport or model error (an unparsable answer is tolerated)."""
    obj, info = llm.chat_json([{"role": "user", "content": prompt}], **kw)
    if info.get("error"):
        raise SystemExit(f"LLM call failed while training {what}: {info['error']}")
    return obj or {}


KB_TABLES = ["table_docs", "examples", "rules", "entity_map", "embeddings", "calibration"]
KB_SEED = Path(__file__).resolve().parents[1] / "db" / "kb_seed.json"


def export_kb():
    dump = {"llm_model": config.LLM_MODEL, "embedding_model": config.EMBEDDING_MODEL, "tables": {}}
    for t in KB_TABLES:
        # What was learned from feedback on this machine stays here: the committed seed must not carry the dev answers.
        keep = {"rules": " WHERE x.origin NOT LIKE 'feedback%%'", "examples": " WHERE x.origin NOT LIKE 'feedback%%'",
                "embeddings": " WHERE NOT (x.owner_type = 'rule' AND x.owner_id ~ '^F[0-9]+$')"}.get(t, "")
        rows = must(db.app_execute(f"SELECT to_jsonb(x) - 'updated_at' - 'created_at' FROM kb.{t} x{keep}", fetch=True), t)
        dump["tables"][t] = [r[0] for r in rows]
    KB_SEED.write_text(json.dumps(dump, ensure_ascii=False), encoding="utf-8")
    print(f"exported {sum(len(v) for v in dump['tables'].values())} rows to {KB_SEED}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--export", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--only", choices=["tables", "rules", "examples", "embeddings", "calibrate"])
    a = ap.parse_args()
    if a.export:
        return export_kb()
    t0 = time.time()
    steps = [a.only] if a.only else ["tables", "rules", "examples", "embeddings", "calibrate"]
    preflight(need_llm=bool({"tables", "examples"} & set(steps)), need_embeddings=bool({"embeddings"} & set(steps)))
    for s in steps:
        print(f"[{s}]")
        {"tables": lambda: train_tables(a.force), "rules": train_rules, "examples": lambda: train_examples(a.force),
         "embeddings": train_embeddings, "calibrate": calibrate}[s]()
    STATS["duration_s"] = round(time.time() - t0, 1)
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / "nl2sql_kb.json"
    prev = json.loads(out.read_text(encoding="utf-8")) if out.exists() and a.only else {}
    out.write_text(json.dumps({**prev, **STATS}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"done in {STATS['duration_s']} s, metrics in {out}")


if __name__ == "__main__":
    main()
