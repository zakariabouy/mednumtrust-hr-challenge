# rag

Document side of the chatbot. Owner: Adam.

| File | Role |
|---|---|
| `retrieval.py` | `search()`: dense (any embedding model in `docs.embeddings`), sparse (Postgres French full text, OR query), hybrid (RRF), optional cross-encoder rerank. Archived documents excluded unless `include_archived=True`; `user_site` boosts site-specific chunks |
| `generation.py` | Grounded answer: top chunks numbered [1]..[5], answer in the asker's language, numbers copied with their conditions, `[n]` citations → response `sources` = only the documents cited. Abstains when the best chunk scores < 0.002 (no LLM call) or when the model says the sources do not cover the question. `rewrite()`: one LLM call for short or elliptical follow-ups only |
| `pipeline.py` | Contract used by `api/orchestrator.py`: `rewrite`, `retrieve` (hybrid + structure chunks + rerank when sentence-transformers is installed, sparse fallback), `generate`. All never raise. `route` is still a stub |
| `policy_notes.py` | Rule layer for "rule on data" traps: a written rule that changes how the asker's own HRIS rows must be read is added by code after the usual answer, with its citation (expired mandatory training, pending leave deemed accepted after 7 days, carried-over days lost on 31 March, seniority day missing from the counter, mobility date after a promotion; plus `title_holders`, which names every active holder of a title on "qui est le DPO ?"). Fixed queries on the asker's own record, no model call, pinned to the policy sentence like `policy_rules.py`. A new case is one entry: topic, queries, excerpt, pure function. Tests: `tests/test_policy_notes.py` |

Benchmark: `cd solution && python -m benchmarks.retrieval_eval` (gold set `benchmarks/datasets/retrieval_gold.jsonl`,
numbers in `benchmarks/results/retrieval.csv`, report sections 3 and 8).

Best setting (19 Dec): hybrid + rerank on structure chunks: hit@1 0.98, MRR 0.99, about 1 s with the reranker (0.04 s without).

Generation, what we learned (19 Dec, qwen2.5:7b):
- A reranker threshold cannot decide abstention alone. Cross-lingual or synonym hits score 0.004–0.05 ("lunettes" vs
  "Optique", English questions on French text), while "congé sabbatique" scores 0.98 on the leave policy and has no
  answer. So the hard gate is only for off-topic questions (< 0.002, e.g. "capitale de l'Australie" 0.001); the model
  decides the rest from its sources.
- A long prompt (9 rules) made the 7B model drop facts and invent conditions; 6 short rules work better.
- Answers must avoid "confidentiel", "désolé", "je ne peux pas": the harness reads them as a refusal (score 0).
- Open: the asker's site and job family (HYB-002 "combien de jours de télétravail ai-je le droit" needs the family),
  router (`route` stub: SQL first, documents on failure).
