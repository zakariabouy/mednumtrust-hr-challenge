"""Document retrieval over the docs schema (filled by ingestion).

  dense   cosine between the question and the chunk embeddings of one model (vectors L2-normalised, REAL[] in Postgres,
          held in memory: the corpus is about a hundred chunks per strategy)
  sparse  Postgres full-text search, French stemming, words OR-ed (an AND query finds nothing as soon as one word of
          the question is absent: "plafond" and "plafonnée" do not even share a stem)
  hybrid  reciprocal rank fusion of both lists
  rerank  optional cross-encoder (bge-reranker-v2-m3) on the fused top candidates

Versioning (brief): archived documents are left out unless include_archived=True, so the 2024 telework page never
competes with the 2026 policy. Sites: a chunk stating a rule for the asker's site gets a small boost; nothing is
filtered on site.
"""
import time
from functools import lru_cache

import psycopg

import config

RRF_K = 60
SITE_BOOST = 1.15


def _conn():
    return psycopg.connect(config.DB_APP_URL, autocommit=True, connect_timeout=config.DB_CONNECT_TIMEOUT_S)


def _query_text(question: str, model: str) -> str:
    return f"query: {question}" if "e5" in model.lower() else question


@lru_cache(maxsize=16)
def _matrix(model: str, strategy: str, include_archived: bool) -> tuple[list[dict], list[list[float]]]:
    view = "docs.chunks" if include_archived else "docs.current_chunks"
    with _conn() as con:
        rows = con.execute(f"SELECT c.chunk_id, c.source_id, c.locator, c.context, c.text, c.status, c.sites, c.kind, e.vec "
                           f"FROM {view} c JOIN docs.embeddings e USING (chunk_id) "
                           f"WHERE e.model = %s AND c.strategy = %s ORDER BY c.chunk_id", (model, strategy)).fetchall()
    meta = [{"chunk_id": r[0], "source_id": r[1], "locator": r[2], "context": r[3], "text": r[4], "status": r[5],
             "sites": r[6], "kind": r[7]} for r in rows]
    return meta, [r[8] for r in rows]


def clear_cache():
    """Call after re-running ingestion.load in the same process."""
    _matrix.cache_clear()


def dense(question: str, strategy: str, model: str, include_archived: bool, n: int) -> list[tuple[dict, float]]:
    from core.models import get_embedder
    meta, vecs = _matrix(model, strategy, include_archived)
    if not meta:
        return []
    provider = "sentence_transformers" if "/" in model else "openai_compat"
    q = get_embedder(model, provider).embed([_query_text(question, model)])[0]
    scored = [(m, sum(a * b for a, b in zip(q, v))) for m, v in zip(meta, vecs)]
    return sorted(scored, key=lambda x: -x[1])[:n]


def sparse(question: str, strategy: str, include_archived: bool, n: int) -> list[tuple[dict, float]]:
    view = "docs.chunks" if include_archived else "docs.current_chunks"
    sql = (f"WITH q AS (SELECT NULLIF(replace(plainto_tsquery('french', %s)::text, '&', '|'), '')::tsquery AS q) "
           f"SELECT c.chunk_id, c.source_id, c.locator, c.context, c.text, c.status, c.sites, c.kind, ts_rank_cd(c.tsv, q.q) "
           f"FROM {view} c, q WHERE q.q IS NOT NULL AND c.strategy = %s AND c.tsv @@ q.q ORDER BY 9 DESC LIMIT %s")
    with _conn() as con:
        rows = con.execute(sql, (question, strategy, n)).fetchall()
    return [({"chunk_id": r[0], "source_id": r[1], "locator": r[2], "context": r[3], "text": r[4], "status": r[5],
              "sites": r[6], "kind": r[7]}, float(r[8])) for r in rows]


def rrf(*ranked: list[tuple[dict, float]]) -> list[tuple[dict, float]]:
    score, meta = {}, {}
    for lst in ranked:
        for rank, (m, _) in enumerate(lst):
            score[m["chunk_id"]] = score.get(m["chunk_id"], 0.0) + 1.0 / (RRF_K + rank + 1)
            meta[m["chunk_id"]] = m
    return sorted(((meta[c], s) for c, s in score.items()), key=lambda x: -x[1])


def search(question: str, k: int = 5, strategy: str = "structure", model: str | None = None, mode: str = "hybrid",
           rerank: bool = False, include_archived: bool = False, user_site: str | None = None,
           candidates: int = 20) -> list[dict]:
    """Ranked chunks: [{source_id, chunk_id, locator, text, context, score, dense, status, sites, kind}].
    `score` is the ranking score (RRF, or reranker); `dense` the bge-m3 cosine (0 when the chunk came from full text only)."""
    model = model or config.EMBEDDING_MODEL
    cos = {}                                       # bge-m3 cosine per chunk: a calibrated relevance even without rerank
    if mode == "dense":
        hits = dense(question, strategy, model, include_archived, candidates)
        cos = {m["chunk_id"]: s for m, s in hits}
    elif mode == "sparse":
        hits = sparse(question, strategy, include_archived, candidates)
    else:
        d = dense(question, strategy, model, include_archived, candidates)
        cos = {m["chunk_id"]: s for m, s in d}
        hits = rrf(d, sparse(question, strategy, include_archived, candidates))[:candidates]
    if user_site:
        hits = sorted(((m, s * (SITE_BOOST if user_site in (m["sites"] or []) else 1.0)) for m, s in hits), key=lambda x: -x[1])
    if rerank and hits:
        from core.models import get_reranker
        scores = get_reranker(config.RERANKER_MODEL).rerank(question, [f"{m['context']}\n\n{m['text']}" for m, _ in hits])
        hits = sorted(zip([m for m, _ in hits], scores), key=lambda x: -x[1])
    return [{**m, "score": round(float(s), 4), "dense": round(float(cos.get(m["chunk_id"], 0.0)), 4)} for m, s in hits[:k]]


def timed_search(question: str, **kw) -> tuple[list[dict], float]:
    t0 = time.perf_counter()
    out = search(question, **kw)
    return out, time.perf_counter() - t0
