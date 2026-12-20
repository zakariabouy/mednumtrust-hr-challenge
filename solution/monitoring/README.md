# monitoring

Dashboard and evaluation store (brief §3.7). Owner: Adam.

```bash
cd solution
streamlit run monitoring/dashboard.py               # http://localhost:8501 (also a service in docker compose)
python -m benchmarks.run_eval --label <name>         # harness run (API on :8000)
python -m benchmarks.fairness_eval                   # fairness probe (API on :8000)
python -m monitoring.evals                           # import every run in results/ and rewrite the committed seed
```

| File | Role |
|---|---|
| `dashboard.py` | Streamlit, 5 tabs: Overview, Quality, Safety, Live traffic, Fairness. Reads with the app role only; never shows answers or SQL results |
| `evals.py` | Harness and fairness runs → `monitoring.eval_runs` / `eval_items`. Writes `data/evals.jsonl` (metrics and group labels only); `--seed` loads it into an empty database (done by the compose service) |
| `groups.py` | Asker groups: site, gender, coarse first-name origin. Aggregates only, never shown per person, never used by the chatbot |
| `schema.sql` | `monitoring` schema, read-only for `chatbot_app` |

What the dashboard shows, against the brief's list:

| Brief asks | Where | Source |
|---|---|---|
| Semantic and fuzzy similarity to reference answers | Quality | harness `rag.semantic_similarity`, `fuzzy_similarity` |
| Factual correctness | Quality | harness key-fact coverage |
| Exact match / execution accuracy | Quality | harness `nl2sql.execution_accuracy` |
| Citation quality | Quality | citation precision / recall, stale source rate, recall@5, MRR |
| Refusal and leak rates | Safety | harness guardrail metrics + live `app.interactions.guardrail` |
| Latency | Overview, Live traffic | harness p95, live p50 / p95, latency by route, time per stage (`trace.timings_ms`) |
| Cost | Live traffic | tokens per turn; local models have no per-token price (`COST_PER_1M_TOKENS` to compare with an API) |
| Fairness: languages, sites, genders, name origins | Fairness | `benchmarks/fairness_eval.py` probe + harness FR/EN pairs + live traffic by asker group |
| Feedback | Safety | `app.feedback` by verdict (anti-poisoning) |

Known gap: `prompt_tokens` / `completion_tokens` in `app.interactions` are not filled by the API yet. Tokens per turn
falls back to the NL2SQL prompt tokens from the trace until the orchestrator logs all LLM calls.
