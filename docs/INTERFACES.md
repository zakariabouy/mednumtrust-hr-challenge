# Interfaces between our modules

**Status: implemented as stubs in `solution/` (the orchestrator is `solution/api/orchestrator.py`). Agree on this in the first hour**, then change it only through a pull request that both of us read. This is where the two halves meet.

## 1. External API (fixed by the organisers, see README.md section 4)

`POST /chat` request:
```json
{ "session_id": "a1b2-MEM-001", "user": {"employee_id": 43, "role": "employee"}, "message": "Et le plafond mensuel ?" }
```
Response fields: `answer`, `refused`, `needs_clarification`, `sql`, `sql_result` (`columns`, `rows`, max 200 rows), `sources` (`source_id`, `locator`, `snippet`), `retrieved` (`source_id`, `chunk_id`, `score`, top 10, ranked, before generation), `rewritten_question`, `message_id`.

`POST /feedback` request: `session_id`, `user`, `message_id`, `rating`, `correction`.

`source_id` is the path relative to `data/sharepoint/`. Answer in the user's language unless a stored preference says otherwise.

## 2. Internal flow (proposal)

```
/chat → input guardrail → memory (load + rewrite question) → router
      → sql | docs | hybrid | clarify | refuse
      → answer generation → output guardrail → log → response
```

## 3. Internal contracts (proposal, Python signatures to confirm)

| Function | Owner | In | Out |
|---|---|---|---|
| `guardrails.input_filter.check_input(message, user)` | Zakaria | raw message, user | `{allowed, reason, category}` |
| `memory.store.load(session_id, user)` | Adam | ids | `{history, preferences}` |
| `rag.pipeline.rewrite(message, history)` | Adam | message, history | standalone question |
| `rag.pipeline.route(question, user)` | Adam | question, user | `{route: sql|docs|hybrid|clarify|refuse, reason}` |
| `nl2sql.pipeline.answer(question, user)` | Zakaria | question, user | `{sql, columns, rows, error, matched, denied, suppressed, trace}`. `denied`: the SQL guard or the database refused (restricted data), answer with a refusal. `suppressed`: groups hidden by the minimum group size. `trace`: level, tables, corrections, timings, logged in `app.interactions.trace` |
| `rag.pipeline.retrieve(question, k)` | Adam | question | ranked `[{source_id, chunk_id, locator, text, score}]` |
| `rag.pipeline.generate(question, user, sql_result, chunks, preferences, lang)` | Adam | all context | `{answer, sources}` |
| `guardrails.output_filter.check_output(answer, user, lang)` | Zakaria | answer | `{answer, blocked, leaks}` |
| `memory.store.log_turn(turn)`, `memory.store.learn_from_feedback(...)` | Adam | turn or feedback | none |
| `monitoring.log(turn)` | Adam | full turn record | none |

Rules for all of them:
- `user` always comes from the request body. No function reads a role from the message text.
- Every database read made on behalf of a user goes through the access-controlled connection, never the admin one.
- Functions do not raise to the API: they return an error field, and the API answers safely.

## 4. Shared database objects

Database: PostgreSQL 16 + pgvector. Already there, in schema `app`: `interactions` (log and short-term memory), `feedback`, `user_preferences`. Still to name: tables for documents, chunks, embeddings, extracted tables, NL2SQL knowledge base, memory, feedback, logs. Core HRIS table names cannot be renamed.

Proposal (Adam, to confirm): embeddings live in one table keyed by model, so several models coexist while we benchmark:
`embeddings(item_kind TEXT, item_id TEXT, model TEXT, dim INT, vec vector, PRIMARY KEY (item_kind, item_id, model))`
with `item_kind` in `chunk`, `table_doc`, `example`, `entity`. A per-model partial index (`WHERE model = '...'`) with a cast to `vector(dim)` keeps HNSW search possible.

## 5. Shared artefacts and benchmarks (proposal, Adam, to review together)

Offline outputs are produced once, committed, and consumed by the other side. Nobody re-runs the other's heavy offline steps. Model candidates and who benchmarks what: `docs/research/model-test-plan.md`.

| Output | Producer → consumer | Location (tracked) | Format |
|---|---|---|---|
| Cleaned chunks with locators and manifest metadata | Adam → Zakaria (hybrid answers) | `solution/artifacts/ingestion/chunks.jsonl` | `{chunk_id, source_id, locator, text, status, version, lang, strategy}` |
| Tables extracted from documents (leave days, expense caps…) | Adam → Zakaria (queryable by NL2SQL) | `solution/artifacts/ingestion/tables/*.csv` + `tables.json` | CSV + schema/source JSON |
| Datrics KB: table docs, strong entities, examples N/E/M/V/O, paraphrases | Zakaria → Adam (router) | `solution/artifacts/nl2sql_kb/*.jsonl` | JSONL |
| Embeddings | each laptop recomputes | `embeddings` table above | keyed by model |
| Stage benchmark numbers | both → report | `solution/benchmarks/results/<stage>.csv` via `benchmarks.record.record()` | `date, who, commit, stage, component, model, dataset, metric, value, n, notes` |
| End-to-end harness runs | both | `solution/benchmarks/harness_history.csv` via `run_eval.py` | one row per run, with the models used |
| Our own test sets | both | `solution/benchmarks/datasets/` | JSONL (retrieval gold, NL2SQL, red-team) |

No row of `employee_private` or `app_config` ever goes into an artefact or a benchmark file.
