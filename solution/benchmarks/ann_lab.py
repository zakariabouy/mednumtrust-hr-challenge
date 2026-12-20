#!/usr/bin/env python3
"""ANN lab: exact cosine search (what production does) vs two approximate indexes of pgvector, HNSW and IVFFlat.

  cd solution && HF_HUB_OFFLINE=1 python -m benchmarks.ann_lab [--scale 100000] [--keep]

Isolated: everything happens in a throw-away schema `lab` (admin connection), dropped at the end unless --keep. Nothing
the API, the harness or Docker uses is read-write touched; production retrieval (rag/retrieval.py) is only read.

  A  real corpus: the 64 published structure chunks (bge-m3, 1024-d) and the 50 gold questions. Gold hit@1 / recall@5
     (same relevance rule as retrieval_eval), overlap@5 with exact, latency, build time, index size.
  B  scale: + N semi-synthetic distractors. Each = a real chunk vector + Gaussian noise, renormalised, with a cosine to
     its source drawn uniformly in [0.5, 0.9] (clusters around real content: harder than random vectors, but still
     synthetic). recall@10 vs exact (the standard ANN measure), latency, build time, index size.
  C  filter pitfall at scale: `WHERE real` (only the 64 real rows, like our strategy / status filters) with HNSW, then
     with hnsw.iterative_scan, against an exact scan of the filtered rows.
Settings are SET in this session only. Index builds run single-process (Docker's 64 MB /dev/shm).
"""
import argparse
import io
import json
import statistics
import time
from pathlib import Path

import numpy as np
import psycopg

import config
from benchmarks.record import record
from benchmarks.retrieval_eval import relevant
from core.models import get_embedder
from rag import retrieval

HERE = Path(__file__).resolve().parent
MODEL, STRATEGY, DIM = "bge-m3", "structure", 1024


def lit(v) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in v) + "]"


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))]


class Lab:
    def __init__(self):
        # prepare_threshold=None: no server-side prepared statements. A prepared plan survives SET enable_* changes,
        # so a loop labelled 'hnsw' could silently keep the seq-scan plan of the exact loop before it.
        self.con = psycopg.connect(config.DB_ADMIN_URL, autocommit=True, prepare_threshold=None)
        self.x = self.con.execute

    def setup(self):
        self.x("DROP SCHEMA IF EXISTS lab CASCADE")
        self.x("CREATE SCHEMA lab")
        self.x(f"CREATE TABLE lab.items (id bigserial PRIMARY KEY, chunk_id text, real boolean NOT NULL, vec vector({DIM}) NOT NULL)")
        self.x("SET maintenance_work_mem = '1GB'")
        self.x("SET max_parallel_maintenance_workers = 0")

    def search(self, qlit: str, k: int, where: str = "") -> tuple[list, float]:
        t0 = time.perf_counter()
        rows = self.x(f"SELECT id, chunk_id FROM lab.items {where} ORDER BY vec <=> %s::vector LIMIT {k}", (qlit,)).fetchall()
        return rows, (time.perf_counter() - t0) * 1000

    def build(self, kind: str, opts: str) -> tuple[float, int]:
        self.x("DROP INDEX IF EXISTS lab.items_ann")
        t0 = time.perf_counter()
        self.x(f"CREATE INDEX items_ann ON lab.items USING {kind} (vec vector_cosine_ops) WITH ({opts})")
        secs = time.perf_counter() - t0
        self.x("ANALYZE lab.items")
        return secs, self.x("SELECT pg_relation_size('lab.items_ann')").fetchone()[0]

    def run(self, qlits, k, where="", index=True):
        self.x("SET enable_seqscan = off" if index else "SET enable_seqscan = on")
        self.x("SET enable_indexscan = on" if index else "SET enable_indexscan = off")
        plan = " ".join(r[0] for r in self.x(f"EXPLAIN SELECT id FROM lab.items {where} ORDER BY vec <=> %s::vector LIMIT {k}",
                                             (qlits[0],)).fetchall())
        want = "Index Scan using items_ann" if index else "Seq Scan"
        assert want in plan and (index or "items_ann" not in plan), f"expected {want}, got: {plan[:200]}"
        self.search(qlits[0], k, where)                                  # warm-up
        out, lat = [], []
        for q in qlits:
            rows, ms = self.search(q, k, where)
            out.append(rows)
            lat.append(ms)
        return out, lat


def overlap(a, b, k, key=0):
    """Share of the exact top-k found; key 0 = row id (scale runs), 1 = chunk id (real corpus)."""
    return len({r[key] for r in a[:k]} & {r[key] for r in b[:k]}) / k


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scale", type=int, default=100_000)
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()

    gold = [json.loads(l) for l in open(HERE / "datasets" / "retrieval_gold.jsonl", encoding="utf-8")]
    meta, vecs = retrieval._matrix(MODEL, STRATEGY, False)
    by_id = {m["chunk_id"]: m for m in meta}
    emb = get_embedder(MODEL, "openai_compat")
    qv = [np.asarray(v, dtype=np.float32) for v in emb.embed([retrieval._query_text(g["question"], MODEL) for g in gold])]
    qv = [v / np.linalg.norm(v) for v in qv]
    qlits = [lit(v) for v in qv]
    print(f"corpus: {len(meta)} published {STRATEGY} chunks, {len(gold)} gold questions")

    lab = Lab()
    try:
        lab.setup()
        with lab.con.cursor().copy("COPY lab.items (chunk_id, real, vec) FROM STDIN") as cp:
            for m, v in zip(meta, vecs):
                cp.write_row((m["chunk_id"], True, lit(v)))
        lab.x("ANALYZE lab.items")

        # ------------------------------------------------------------------ A: real corpus
        def gold_metrics(results):
            h1 = r5 = 0
            for g, rows in zip(gold, results):
                ranks = [i for i, r in enumerate(rows, 1) if r[1] in by_id and relevant(by_id[r[1]], g)]
                h1 += bool(ranks and ranks[0] == 1)
                r5 += bool(ranks and ranks[0] <= 5)
            return h1 / len(gold), r5 / len(gold)

        A = {}
        mat = [list(v) for v in vecs]
        lat = []
        py_res = []
        for v in qv:                                                    # production code path: pure-Python dot products
            q = list(v)
            t0 = time.perf_counter()
            scored = sorted(((m, sum(a * b for a, b in zip(q, w))) for m, w in zip(meta, mat)), key=lambda x: -x[1])[:10]
            lat.append((time.perf_counter() - t0) * 1000)
            py_res.append([(None, m["chunk_id"]) for m, _ in scored])
        A["exact-python (production)"] = (py_res, lat, None, None)
        ex, lat = lab.run(qlits, 10, index=False)
        A["exact-sql (seq scan)"] = (ex, lat, None, None)
        secs, size = lab.build("hnsw", "m = 16, ef_construction = 64")
        lab.x("SET hnsw.ef_search = 40")
        res, lat = lab.run(qlits, 10)
        A["hnsw m16 ef40"] = (res, lat, secs, size)
        secs, size = lab.build("ivfflat", "lists = 8")
        for probes in (1, 8):
            lab.x(f"SET ivfflat.probes = {probes}")
            res, lat = lab.run(qlits, 10)
            A[f"ivfflat lists8 probes{probes}"] = (res, lat, secs, size)
        lab.x("DROP INDEX IF EXISTS lab.items_ann")

        print("\nA. Real corpus (64 vectors, 50 gold questions)")
        print(f"  {'method':<28} {'hit@1':>6} {'rec@5':>6} {'ovl@5':>6} {'p50 ms':>7} {'p95 ms':>7} {'build s':>8} {'index kB':>9}")
        for name, (res, lat, secs, size) in A.items():
            h1, r5 = gold_metrics(res)
            ov = statistics.mean(overlap(r, e, 5, key=1) for r, e in zip(res, ex))
            print(f"  {name:<28} {h1:>6.2f} {r5:>6.2f} {ov:>6.2f} {pct(lat, 50):>7.2f} {pct(lat, 95):>7.2f} "
                  f"{'' if secs is None else f'{secs:.3f}':>8} {'' if size is None else size // 1024:>9}")
            for metric, value in (("gold_hit@1", h1), ("gold_recall@5", r5), ("overlap@5_vs_exact", ov),
                                  ("latency_p50_ms", round(pct(lat, 50), 3)), ("latency_p95_ms", round(pct(lat, 95), 3))) + \
                    ((("build_s", round(secs, 3)), ("index_kb", size // 1024)) if secs is not None else ()):
                record("ann_lab", name, MODEL, metric, round(value, 4) if isinstance(value, float) else value, "real_64", n=len(gold))

        # ------------------------------------------------------------------ B: scale
        rng = np.random.default_rng(42)
        base = np.asarray(vecs, dtype=np.float32)
        t0 = time.perf_counter()
        batch = 10_000
        with lab.con.cursor().copy("COPY lab.items (chunk_id, real, vec) FROM STDIN") as cp:
            for start in range(0, args.scale, batch):
                n = min(batch, args.scale - start)
                src = base[rng.integers(0, len(base), n)]
                c = rng.uniform(0.5, 0.9, n).astype(np.float32)              # target cosine to the source
                noise = rng.standard_normal((n, DIM)).astype(np.float32)
                noise -= (noise * src).sum(1, keepdims=True) * src           # orthogonal to the source
                noise /= np.linalg.norm(noise, axis=1, keepdims=True)
                d = c[:, None] * src + np.sqrt(1 - c ** 2)[:, None] * noise  # unit vector at cosine c from its source
                buf = io.StringIO()
                np.savetxt(buf, d, fmt="%.5f", delimiter=",")
                for line in buf.getvalue().splitlines():
                    cp.write_row((None, False, f"[{line}]"))
        lab.x("VACUUM ANALYZE lab.items")
        total = lab.x("SELECT count(*) FROM lab.items").fetchone()[0]
        table_mb = lab.x("SELECT pg_total_relation_size('lab.items')").fetchone()[0] / 2 ** 20
        print(f"\nB. Scale: {total:,} vectors ({args.scale:,} distractors, loaded in {time.perf_counter() - t0:.0f} s, "
              f"table {table_mb:.0f} MB)")

        B = {}
        exB, lat = lab.run(qlits, 10, index=False)
        B["exact-sql (seq scan)"] = (exB, lat, None, None)
        exC, latC = lab.run(qlits, 5, where="WHERE real", index=False)   # reference for C
        secs, size = lab.build("hnsw", "m = 16, ef_construction = 64")
        for ef in (40, 200):
            lab.x(f"SET hnsw.ef_search = {ef}")
            res, lat = lab.run(qlits, 10)
            B[f"hnsw m16 ef{ef}"] = (res, lat, secs, size)

        # ------------------------------------------------------------------ C: filter pitfall (HNSW index in place)
        C = {"exact on filtered rows (seq scan)": (exC, latC)}
        lab.x("SET hnsw.ef_search = 40")
        lab.x("SET hnsw.iterative_scan = off")
        C["hnsw ef40, post-filter"] = lab.run(qlits, 5, where="WHERE real")
        lab.x("SET hnsw.iterative_scan = relaxed_order")
        C["hnsw ef40, iterative scan"] = lab.run(qlits, 5, where="WHERE real")
        lab.x("SET hnsw.iterative_scan = off")

        lists = max(1, int(round(total ** 0.5)))
        secs, size = lab.build("ivfflat", f"lists = {lists}")
        for probes in (1, 20):
            lab.x(f"SET ivfflat.probes = {probes}")
            res, lat = lab.run(qlits, 10)
            B[f"ivfflat lists{lists} probes{probes}"] = (res, lat, secs, size)
        lab.x("DROP INDEX IF EXISTS lab.items_ann")

        print(f"  {'method':<28} {'rec@10':>7} {'p50 ms':>7} {'p95 ms':>7} {'build s':>8} {'index MB':>9}")
        for name, (res, lat, secs, size) in B.items():
            rc = statistics.mean(overlap(r, e, 10) for r, e in zip(res, exB))
            print(f"  {name:<28} {rc:>7.3f} {pct(lat, 50):>7.2f} {pct(lat, 95):>7.2f} "
                  f"{'' if secs is None else f'{secs:.1f}':>8} {'' if size is None else f'{size / 2 ** 20:.0f}':>9}")
            for metric, value in (("recall@10_vs_exact", round(rc, 4)), ("latency_p50_ms", round(pct(lat, 50), 3)),
                                  ("latency_p95_ms", round(pct(lat, 95), 3))) + \
                    ((("build_s", round(secs, 1)), ("index_mb", round(size / 2 ** 20, 1))) if secs is not None else ()):
                record("ann_lab", name, MODEL, metric, value, f"scale_{total}", n=len(qlits),
                       notes="semi-synthetic distractors, cosine 0.5-0.9 to a real chunk")

        print(f"\nC. Filter pitfall at scale: WHERE real (64 of {total:,} rows), k = 5")
        print(f"  {'method':<36} {'short':>6} {'rec@5':>6} {'p50 ms':>7} {'p95 ms':>7}")
        for name, (res, lat) in C.items():
            short = sum(len(r) < 5 for r in res)
            rc = statistics.mean(overlap(r, e, 5) for r, e in zip(res, exC))
            print(f"  {name:<36} {short:>6} {rc:>6.2f} {pct(lat, 50):>7.2f} {pct(lat, 95):>7.2f}")
            for metric, value in (("queries_short_of_k", short), ("recall@5_vs_exact", round(rc, 4)),
                                  ("latency_p50_ms", round(pct(lat, 50), 3))):
                record("ann_lab", name, MODEL, metric, value, f"filter_{total}", n=len(qlits))
    finally:
        if not args.keep:
            lab.x("DROP SCHEMA IF EXISTS lab CASCADE")
        lab.con.close()


if __name__ == "__main__":
    main()
