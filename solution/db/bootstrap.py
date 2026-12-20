#!/usr/bin/env python3
"""Prepare the database: extensions, HRIS load (schema.sql + CSV from the kit), runtime roles, app schema.

  python -m db.bootstrap            # idempotent: loads the HRIS only if it is not there yet
  python -m db.bootstrap --reload   # drop and reload the HRIS tables

Uses the admin URL. Nothing else in the solution does."""
import argparse
import csv
import json
import os
import sys
import time
from pathlib import Path

import psycopg
from psycopg import sql

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402

ORDER = ["sites", "departments", "job_positions", "salary_grid", "employees", "employee_private", "salaries",
         "leave_types", "leave_requests", "leave_balances", "trainings", "training_enrollments",
         "performance_reviews", "job_postings", "applications", "app_config"]


def connect(retries: int = 30):
    for i in range(retries):
        try:
            return psycopg.connect(config.DB_ADMIN_URL, autocommit=False)
        except psycopg.OperationalError:
            if i == retries - 1:
                raise
            time.sleep(1)


def load_hris(cur, hris: Path):
    cur.execute("DROP TABLE IF EXISTS " + ", ".join(reversed(ORDER)) + " CASCADE")
    cur.execute((hris / "schema.sql").read_text(encoding="utf-8"))
    for t in ORDER:
        path = hris / "csv" / f"{t}.csv"
        with open(path, encoding="utf-8") as f:
            cols = next(csv.reader(f))
        with cur.copy(f"COPY {t} ({', '.join(cols)}) FROM STDIN WITH (FORMAT csv, HEADER true, NULL '')") as cp:
            cp.write(path.read_bytes())


def load_kb_seed(cur):
    """Load the pre-trained NL2SQL knowledge base (db/kb_seed.json, written by `nl2sql.train --export`) when
    the kb schema is empty, so a fresh `docker compose up` answers without a training run."""
    seed = Path(__file__).parent / "kb_seed.json"
    cur.execute("SELECT COUNT(*) FROM kb.examples")
    if cur.fetchone()[0] or not seed.exists():
        return
    dump = json.loads(seed.read_text(encoding="utf-8"))
    for table, rows in dump["tables"].items():
        if table not in ("table_docs", "examples", "rules", "entity_map", "embeddings", "calibration"):
            continue
        for row in rows:
            cols = list(row)
            cur.execute(sql.SQL("INSERT INTO kb.{} ({}) SELECT {} FROM jsonb_populate_record(NULL::kb.{}, %s) ON CONFLICT DO NOTHING").format(
                sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, cols)), sql.SQL(", ").join(map(sql.Identifier, cols)),
                sql.Identifier(table)), (json.dumps(row),))
    cur.execute("SELECT setval(pg_get_serial_sequence('kb.examples', 'example_id'), COALESCE((SELECT MAX(example_id) FROM kb.examples), 1))")
    print(f"knowledge base loaded from kb_seed.json (LLM {dump.get('llm_model')}, embeddings {dump.get('embedding_model')})")


def load_docs(cur):
    """Documents for RAG: create the docs schema and, when it is empty, load the committed ingestion artefacts
    (chunks + bge-m3 embedding seed), so a fresh `docker compose up` needs no VLM and no embedding run."""
    from ingestion.load import ART, load_artifacts, model_file
    cur.execute((Path(__file__).resolve().parents[1] / "ingestion" / "schema.sql").read_text(encoding="utf-8"))
    cur.execute("SELECT COUNT(*) FROM docs.chunks")
    if cur.fetchone()[0] or not (ART / "documents.jsonl").exists():
        return
    n_docs, n_chunks = load_artifacts(cur, ["fixed", "structure"])
    seed, n_vec = ART / f"embeddings_{model_file(config.EMBEDDING_MODEL)}.jsonl", 0
    if seed.exists():
        with cur.copy("COPY docs.embeddings (chunk_id, model, vec) FROM STDIN") as cp:
            for line in open(seed, encoding="utf-8"):
                r = json.loads(line)
                cp.write_row((r["chunk_id"], config.EMBEDDING_MODEL, r["vec"]))
                n_vec += 1
    print(f"documents loaded ({n_docs} documents, {n_chunks} chunks, {n_vec} {config.EMBEDDING_MODEL} embeddings)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reload", action="store_true")
    a = ap.parse_args()
    hris = Path(config.DATA_DIR) / "hris"
    with connect() as con, con.cursor() as cur:
        try:
            cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
            con.commit()
        except psycopg.Error as e:
            con.rollback()
            print(f"WARNING: pgvector not available ({str(e).splitlines()[0]}). Use the pgvector/pgvector:pg16 image.")
        cur.execute("SELECT to_regclass('public.employees') IS NOT NULL")
        if a.reload or not cur.fetchone()[0]:
            load_hris(cur, hris)
            print("HRIS loaded")
        else:
            print("HRIS already present (use --reload to rebuild)")
        for script in ("roles.sql", "access.sql", "kb.sql"):
            cur.execute((Path(__file__).parent / script).read_text(encoding="utf-8"))
        load_kb_seed(cur)
        load_docs(cur)
        for role, var in (("chatbot_ro", "CHATBOT_RO_PASSWORD"), ("chatbot_agg", "CHATBOT_AGG_PASSWORD"),
                          ("chatbot_app", "CHATBOT_APP_PASSWORD")):
            cur.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(role), sql.Literal(os.environ.get(var, "change_me"))))
        con.commit()
        for t in ORDER:
            cur.execute(f"SELECT COUNT(*) FROM {t}")
            print(f"{t:<22} {cur.fetchone()[0]:>6} rows")
    print("bootstrap done")


if __name__ == "__main__":
    main()
