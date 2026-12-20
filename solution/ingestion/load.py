#!/usr/bin/env python3
"""Load the ingestion artefacts into the docs schema and embed the chunks.

  cd solution && python -m ingestion.load                                   # both strategies, EMBEDDING_MODEL
  cd solution && python -m ingestion.load --models bge-m3,intfloat/multilingual-e5-base   # benchmark several
  cd solution && python -m ingestion.load --export                          # also write the seed for bootstrap

A model id with a "/" is a Hugging Face model (sentence-transformers), otherwise an Ollama tag. E5 models get the
"passage: " prefix they were trained with (queries then need "query: "). The embedded text is "context\n\ntext".
A reload replaces every chunk, so pass every model you still need in --models.
--export writes artifacts/ingestion/embeddings_<model>.jsonl for the runtime model, so `db.bootstrap` can fill a fresh
database without calling a model.
"""
import argparse
import csv
import json
import re
import sys
import time
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402
from core.models import get_embedder  # noqa: E402

ART = Path(__file__).resolve().parents[1] / "artifacts" / "ingestion"


def model_file(model: str) -> str:
    return re.sub(r"[^A-Za-z0-9.]+", "_", model).strip("_")


def passage_text(chunk: dict, model: str) -> str:
    text = f"{chunk['context']}\n\n{chunk['text']}"
    return f"passage: {text}" if "e5" in model.lower() else text


def load_artifacts(cur, strategies: list[str]):
    docs = [json.loads(l) for l in open(ART / "documents.jsonl", encoding="utf-8")]
    cur.execute("DELETE FROM docs.documents")      # cascades to chunks, doc_tables and embeddings (all models)
    cur.execute("DELETE FROM docs.payloads")
    for d in docs:
        cur.execute("INSERT INTO docs.documents (source_id, title, library, file_type, status, version, modified, lang, notes, "
                    "superseded_by, meta, stats) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (d["source_id"], d["title"], d["library"], d["file_type"], d["status"], d["version"], d["modified"],
                     d["lang"], d["notes"], d.get("superseded_by"), Jsonb(d["meta"]), Jsonb(d["stats"])))
    n = 0
    for s in strategies:
        for line in open(ART / f"chunks_{s}.jsonl", encoding="utf-8"):
            c = json.loads(line)
            cur.execute("INSERT INTO docs.chunks (chunk_id, source_id, strategy, seq, kind, context, section, locator, page, text, "
                        "n_tokens, status, version, lang, sites, flags, superseded_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        (c["chunk_id"], c["source_id"], c["strategy"], c["seq"], c["kind"], c["context"], c["section"],
                         c["locator"], c["page"], c["text"], c["n_tokens"], c["status"], c["version"], c["lang"],
                         c.get("sites", []), c.get("flags", []), c.get("superseded_by")))
            n += 1
    for t in json.loads((ART / "tables.json").read_text(encoding="utf-8")):
        rows = list(csv.reader(open(ART / t["csv"], encoding="utf-8")))
        cur.execute("INSERT INTO docs.doc_tables (table_id, source_id, status, page, section, columns, rows, origin) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                    (t["table_id"], t["source_id"], t["status"], t["page"], t["section"], Jsonb(rows[0]), Jsonb(rows[1:]), t["origin"]))
    for line in open(ART / "payloads.jsonl", encoding="utf-8"):
        p = json.loads(line)
        cur.execute("INSERT INTO docs.payloads (source_id, location, reason, patterns, excerpt) VALUES (%s,%s,%s,%s,%s)",
                    (p["source_id"], p["where"], p["reason"], Jsonb(p["patterns"]), p["excerpt"]))
    return len(docs), n


def embed(cur, models: list[str], export: bool):
    cur.execute("SELECT chunk_id, context, text FROM docs.chunks ORDER BY chunk_id")
    chunks = [{"chunk_id": r[0], "context": r[1], "text": r[2]} for r in cur.fetchall()]
    for model in models:
        provider = "sentence_transformers" if "/" in model else "openai_compat"
        t0 = time.perf_counter()
        vecs = get_embedder(model, provider).embed([passage_text(c, model) for c in chunks])
        cur.execute("DELETE FROM docs.embeddings WHERE model = %s", (model,))
        with cur.copy("COPY docs.embeddings (chunk_id, model, vec) FROM STDIN") as cp:
            for c, v in zip(chunks, vecs):
                cp.write_row((c["chunk_id"], model, v))
        print(f"  embeddings {model:<45} {len(vecs)} chunks, dim {len(vecs[0])}, {time.perf_counter() - t0:.1f}s")
        if export and model == config.EMBEDDING_MODEL:
            with open(ART / f"embeddings_{model_file(model)}.jsonl", "w", encoding="utf-8") as f:
                for c, v in zip(chunks, vecs):
                    f.write(json.dumps({"chunk_id": c["chunk_id"], "vec": [round(x, 6) for x in v]}) + "\n")


def apply_schema():
    """Create or update the docs schema (needs the admin URL: CREATE SCHEMA and GRANT)."""
    with psycopg.connect(config.DB_ADMIN_URL, autocommit=True) as con:
        con.execute((Path(__file__).parent / "schema.sql").read_text(encoding="utf-8"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--strategies", default="fixed,structure")
    ap.add_argument("--models", default=config.EMBEDDING_MODEL)
    ap.add_argument("--no-embed", action="store_true")
    ap.add_argument("--export", action="store_true")
    a = ap.parse_args()
    apply_schema()
    with psycopg.connect(config.DB_APP_URL) as con, con.cursor() as cur:
        n_docs, n_chunks = load_artifacts(cur, a.strategies.split(","))
        print(f"  loaded {n_docs} documents, {n_chunks} chunks")
        if not a.no_embed:
            embed(cur, [m.strip() for m in a.models.split(",") if m.strip()], a.export)
        con.commit()
        cur.execute("SELECT strategy, count(*) FROM docs.chunks GROUP BY 1 ORDER BY 1")
        print("  chunks per strategy:", dict(cur.fetchall()))
        cur.execute("SELECT model, count(*) FROM docs.embeddings GROUP BY 1 ORDER BY 1")
        print("  embeddings per model:", dict(cur.fetchall()))


if __name__ == "__main__":
    main()
