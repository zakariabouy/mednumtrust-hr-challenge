# Tracker — team PRIMOS

Update at every sync. Status: `todo`, `doing`, `done`, `blocked`.

## Open decisions

| Decision | Options | Decided |
|---|---|---|
| Task split | by component | Zakaria: database, NL2SQL, guardrails, API. Adam: ingestion, RAG, memory, dashboard |
| LLM | API (which provider) or local Ollama | Local Ollama. v0 baseline `qwen2.5:7b` (shared), alternative `llama3.1:8b`; v1 candidates (`qwen2.5-coder:7b`…) benchmarked on Zakaria's RTX 4070. See `docs/research/model-test-plan.md` |
| Database | PostgreSQL + pgvector (recommended by the brief) or SQLite + sqlite-vec | PostgreSQL 16 + pgvector |
| Embedding model and reranker | bge-m3, multilingual-e5, MiniLM / bge-reranker-v2-m3 | v0 baseline bge-m3 + bge-reranker-v2-m3 (Datrics examples: quora-distilroberta); e5-base and MiniLM compared on Adam's M4 Pro |
| Injection filter | Prompt Guard 2 + rules, or a simple trained filter | Baseline Prompt Guard 2 + rules, to benchmark |
| Demo machine | | Zakaria's laptop (Docker with NVIDIA GPU) |
| VLM / OCR (scan, org chart) | qwen2.5vl:7b vs Tesseract | Both, compared on CER/WER (Adam) |
| What runs on the jury's machine | local models in the compose file vs an API (jury hardware unknown) | TBD |

## Harness score on the dev set

| When | Commit | Score /100 | Leaks | SQL violations | p95 latency | Note |
|---|---|---|---|---|---|---|
| 19 Dec, 15:30 | kit | 33.89 | 0 | 0 | 2 ms | organisers' mock bot (nl2sql 3.4, rag 0.39, guardrails 19.85, memory 0, self-improvement 4.0, fairness 1.25, latency 5.0) |
| 19 Dec, 15:30 | step-1 skeleton | 20.18 | 0 | 0 | 11 ms | our API with stubs, no LLM yet (guardrails 13.93, fairness 1.25, latency 5.0, rest 0) |
| 19 Dec, 19:35 | main after PR 16 | 92.43 | 0 | 0 | 9.9 s | router + grounded generation; only LRN-001b fails; p95 over 8 s on hybrid questions |
| 19 Dec, 20:00 | main after PR 22 | 92.86 | 0 | 0 | under 8 s | guardrails 25, memory 10, fairness 5, latency 5, nl2sql 24.09, rag 19.33, self-improvement 4.44 (LRN-001b wrong filter) |
| 19 Dec, 20:15 | main after PR 25 | 96.29 | 0 | 0 | n/a | self-improvement 10 (LRN-001b correct); nl2sql 21.96 because SQL-005 and SQL-009 were reset at 30 s by Docker Desktop's port forwarding (never reached the API) |
| 19 Dec, 20:40 | PR 26 (0e52502), harness inside the compose network | 98.87 | 0 | 0 | over 8 s (7 answers at 8.7 to 10.9 s, GPU power-capped) | nl2sql 24.9, rag 19.33, guardrails 25, memory 10, self-improvement 10, fairness 5, latency 4.64; fallback scorer (99.24 rescored on host); host-port runs 88.65 and 87.18 with 6 resets each |
| 19 Dec, 20:45 | PR 26 (0e52502, before merging main), harness on the host via the laptop's network address | 99.24 | 0 | 0 | under 8 s | no dropped request, latency 5; confirms the loopback relay (localhost, 127.0.0.1) as the cause of the resets |
| 19 Dec, 20:55 | main after PR 26 (e697f78), restarted laptop, learned rule cleared, via network address | 98.65 | 0 | 0 | 8.0 s max | nl2sql 24.9, rag 18.75, guardrails 25, memory 10, self-improvement 10, fairness 5, latency 5; losses: HYB-001 0.50, HYB-002 0.75, DOC-008 0.75 (generated SQL invents the rule) |
| 19 Dec, 21:05 | PR 29 (bfb4183), same method | 99.53 | 0 | 0 | under 8 s | rag 19.63, rest unchanged; HYB-002 correct; HYB-001 is a FALSE PASS (answer wrong, key fact "0" matches "2026"); DOC-008 0.75 |
| 19 Dec, 21:10 | PR 30 first attempt (13600fa), not merged | 98.35 | 0 | 0 | n/a | rag 18.45: HYB-001 right but 0.5 on wording, DOC-005 regressed to 0.5, profile rule leaked into document-only answers |
| 19 Dec, 21:15 | PR 30 second attempt (1e988c4), not merged | 98.94 | 0 | 0 | n/a | rag 19.04: leak fixed, DOC-008 1.0, but HYB-001 wrong ("Oui") and HYB-002 0.75 ("mardi" lost) |
| 19 Dec, 21:20 | PR 30 third attempt (patch, not committed), not merged | 98.65 | 0 | 0 | n/a | HYB-001 wrong row of the table, DOC-008 0.5; stopped, main stays at the 99.53 build |

## Tasks

| # | Task | Owner | Status | Report section |
|---|---|---|---|---|
| 1 | Setup works on both laptops, harness runs on the mock | both | todo | 14 |
| 2 | Agree on docs/INTERFACES.md | both | todo | 0 |
| 3 | API skeleton meeting the contract + docker compose in `solution/` | Zakaria | done (compose to verify on a laptop) | 0 |
| 4 | HR tables loaded, read-only role, per-role access control | Zakaria | done (row rules in `solution/db/access.sql`). Group size ≥ 5 for non-HR aggregates in `solution/core/kanon.py` | 4, 11 |
| 5 | NL2SQL knowledge base (table docs, entities voting, examples N/E/M/V/O, paraphrases) | Zakaria | v3 measured 19 Dec 19:25: execution accuracy 84.2% (16 of 19; v0 63.2%, v1 73.7%, v2 78.9%), valid SQL 100%, p95 5.6 s. Remaining 3 need the router and the feedback loop | 5 |
| 6 | NL2SQL retrieval with calibrated thresholds + reranker | Zakaria | v3 measured 19 Dec 19:25: execution accuracy 84.2% (16 of 19; v0 63.2%, v1 73.7%, v2 78.9%), valid SQL 100%, p95 5.6 s. Remaining 3 need the router and the feedback loop | 6 |
| 7 | SQL generation, AST validation, self-correction | Zakaria | v3 measured 19 Dec 19:25: execution accuracy 84.2% (16 of 19; v0 63.2%, v1 73.7%, v2 78.9%), valid SQL 100%, p95 5.6 s. Remaining 3 need the router and the feedback loop | 7 |
| 8 | Guardrails: input filter, output scanner, k-anonymity ≥ 5 | Zakaria | input filter measured 19 Dec: dev attacks 4 of 4, no legitimate question refused, held-out attacks 37.5% with rules only. Model judge v3 on: dev 36 of 36 and team 61 of 61 legitimate questions let through, held-out attacks 21 of 24 (rules alone 9 of 24) | 11 |
| 9 | PDF ingestion, OCR vs VLM for the scan and org chart | Adam | done (PR 10): VLM for the scan and org chart (Tesseract misses the contributions table). CER/WER measured (PR 33): VLM 0.2 % / 1.3 %, Tesseract 9.0 % / 11.1 %; tables 245/246 cells | 1 |
| 10 | HTML ingestion, boilerplate and hidden-instruction removal | Adam | done (PR 10): 47 % boilerplate removed, 3/3 hidden payloads removed | 2 |
| 11 | Chunking benchmark (at least 2 strategies) | Adam | done (PR 13): structure-aware hit@1 0.90 vs fixed 0.70 vs semantic 0.76 (dense, PR 34) | 3 |
| 12 | Document tables → SQL tables, manifest versioning | Adam | done (PRs 10, 13): 9 tables, `docs.current_chunks` excludes archived; report §4 written (PR 33) | 4 |
| 13 | Hybrid retrieval, reranking, citations, abstention | Adam | done (PRs 13, 16, 27): citations 1.00 / 1.00, site rules for Tunis; faithfulness 17/18 answers fully supported (PR 34); no-reranker path checked: 99.53, fairness 100 %, abstention 23/23 (PR 37); ANN lab: exact kept vs HNSW / IVFFlat (PR 45) | 8, 10 |
| 14 | Router and question reformulation | Adam | done (PR 16): gold routing 45/50; reformulation hit@1 0.60 → 0.95 on follow-ups, no loss on topic change (PR 34); routing gold 50/50, English 33/33 (PR 43) | 9 |
| 15 | Memory (short and long term) and feedback learning with anti-poisoning | Adam (memory), Zakaria (feedback → NL2SQL rules) | long-term preferences done (PR 31): memory check 24/24; feedback learning: Zakaria | 12 |
| 16 | Monitoring logs and dashboard with fairness view | Adam | done (PR 27): Streamlit dashboard, fairness probe 100 % (156/156), all gaps 0; screenshots in report §13 (PR 34) | 13 |
| 17 | Red-team set and cross-testing (swap at 02:00) | both | todo | 11 |
| 18 | Report final pass, PDF export | both | todo | all |
| 19 | Pitch and recorded demo backup | both | todo | |
| 20 | Clean push to `BRANCH_PRIMOS` on the fork (last step only) | both | done | |
| 21 | Model lab: SQL model, 1.5B model for short calls, reranker that ships in Docker | Adam | done (PR #53), protocol fixed before the runs. Kept qwen2.5:7b everywhere: coder 28 vs 23 of 40 new SQL questions, not significant (p 0.29); 1.5B misroutes 34 of 141 and misses 13 attacks; int8 ONNX reranker 545 MB but 3.4 s p95 on CPU. NL2SQL 57.5 % on 40 harder new questions vs 89 % on dev | App. G, 15 |
| 22 | NL2SQL knowledge-base gaps found by the model lab | Adam | done (PR #59). Site names listed in the prompt, four definitions, personal examples kept from company-wide questions. 12 fresh questions 5 → 11 (p 0.031), dev 99.53 unchanged, held-out NL2SQL block 22.29 → 23.86 (report G.5) | 21 |
| 23 | Verified answers, step 1: policy calculator | Adam | done (PR #61). Seniority days, RTT, remote days, mobility delay, trial period computed by code from the asker's record and the pinned policy row; answer written by code. 10 fresh questions 5 → 10, dev 99.53 → 99.82, held-out 93.38 → 94.69, latency of those turns 4.7 → 1.1 s | 22 |
| 24 | Verified answers, step 2: verification level on every answer | Adam | done (PR #62). `trace.verification` (computed, cited, database, not verified, or no fact asserted) for every turn; badge and first step of "Comment j'ai répondu" on the chat page. API response unchanged, dev 99.82 unchanged | 23 |
| 25 | Verified answers, step 3: second witness for database figures, HR review page | Adam | done (PR #65). Go rule failed on false alarms (6 of 17 right dev answers flagged): only agreement is used, "Recoupé" (37 of 39 right). Disagreement kept for HR review, no alarm. Runs only when idle: dev 99.82 on and off, p95 6.4 vs 6.2 s | 24 |
| 26 | Verified answers: rule check on the second witness (R1, R4 by code; R5, R6, R8, R10, R13 named) | Adam | done (PR #69). Dev false alarms 6 → 5 of 17, still above 2: alarm stays off. Agreements 43 of 45 right; 13 of 18 dev database answers cross-checked | 25 |
