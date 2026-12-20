# solution/ — MNT-RH Assistant

```bash
cd solution
docker compose up --build                                                         # CPU
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up --build         # NVIDIA GPU (demo laptop)
curl 127.0.0.1:8000/health   # wait for "ready": true (models loaded) before sending questions; `docker compose ps` shows the api as healthy then
```

On Windows with Docker Desktop, requests sent to `localhost` or `127.0.0.1` can be reset after 30 s without reaching the API (seen on our demo laptop: six of 43 per run). If that happens, call the API on the machine's network address (`ipconfig`, for example `http://192.168.x.y:8000`) or from a container on the compose network (`http://api:8000`).

Memory on a long session: the model runner caches past prompts in host RAM. `docker-compose.yml` caps that cache (`OLLAMA_PROMPT_CACHE_MIB`, 2048 by default) and the Ollama container (`OLLAMA_MEM_LIMIT`, 6g by default). On Windows, Docker runs inside a WSL virtual machine that may take most of the host's RAM: on a 16 GB machine, a `%UserProfile%\.wslconfig` file with `[wsl2]`, `memory=10GB` and `swap=4GB`, followed by `wsl --shutdown`, keeps Windows itself responsive.

The API container prepares the database on start (`python -m db.bootstrap`): pgvector, HRIS load, the two
runtime roles and the `app` schema. It is idempotent.

**Mac (Adam):** Docker gets no GPU on macOS. Run Ollama natively, put
`API_LLM_BASE_URL=http://host.docker.internal:11434/v1` in `solution/.env`, and start `docker compose up --build db api`.

## Run without Docker for the API (faster loop)

```bash
docker compose up -d db                      # Postgres on localhost:5433
cd solution
export DATABASE_ADMIN_URL=postgresql://postgres:postgres@localhost:5433/mednumtrust
export DATABASE_URL=postgresql://chatbot_ro:change_me@localhost:5433/mednumtrust
export DATABASE_AGG_URL=postgresql://chatbot_agg:change_me@localhost:5433/mednumtrust
export DATABASE_APP_URL=postgresql://chatbot_app:change_me@localhost:5433/mednumtrust
python -m db.bootstrap
uvicorn api.main:app --reload --port 8000
```

## NL2SQL: train, measure, ship (on the laptop with the GPU)

```bash
cd solution                               # `docker compose up` running, models pulled
. .\host-env.ps1                          # PowerShell. On Mac or Linux: source host-env.sh
python -m nl2sql.train                    # about 100 LLM calls: table docs, entity voting, examples, thresholds
python -m benchmarks.nl2sql_eval          # 19 dev questions with a gold SQL -> benchmarks/results/nl2sql_eval_<model>.json
python -m nl2sql.train --export           # writes db/kb_seed.json, commit it: a fresh `docker compose up` loads it
```

- Training metrics for the report (entity vote stability, similarity distributions, thresholds P95 / P99 / P01)
  land in `benchmarks/results/nl2sql_kb.json`.
- Our own verified examples live in `nl2sql/team_examples.jsonl` (one JSON per line, `{me}` stands for the asking employee).
  After adding lines, run `python -m nl2sql.train` without `--force`: only the new examples are analysed, then embeddings and thresholds are redone.
- To compare models: change `LLM_MODEL`, run `nl2sql.train --force`, then `nl2sql_eval --tag <name>`.
  After changing `EMBEDDING_MODEL`: `nl2sql.train --only embeddings` then `--only calibrate`.
- After a change to the prompts or the retrieval only (not to `train.py`), the trained base stays valid: rerun
  `nl2sql_eval --tag v1-<change>` without retraining.
- With and without the analysis call: `NL2SQL_FAST_PATH=1` (default) vs `0`.
- Reranker gain: run `nl2sql_eval` with `RERANKER_ENABLED=0` and with `1` (needs `pip install sentence-transformers`,
  or `WITH_RERANKER=1` in the image).
- Without a trained base or without the LLM, the pipeline falls back to the nearest seed example, so the API
  never breaks.
- `python -m benchmarks.fake_llm` is a canned stand-in for plumbing tests. Never report numbers obtained with it.

## Swap a model

Every model name is an environment variable (`LLM_MODEL`, `EMBEDDING_MODEL`, `RERANKER_MODEL`,
`INJECTION_MODEL`, see `.env.example`). Change it in `solution/.env`, restart, rerun the harness, write the
score in `docs/TRACKER.md`. No code change.

## Layout and state

| Folder | Role | State |
|---|---|---|
| `config.py` | all settings, from environment variables | done |
| `core/db.py` | `user_query` (read-only role, bound to the user) and `app_execute` (app schema only) | done |
| `core/llm.py` | client for any OpenAI-compatible endpoint | done, not used yet |
| `db/` | `bootstrap.py`, `roles.sql` (roles, grants, app schema), `access.sql` (row-level rules) | done |
| `core/kanon.py` | k-anonymity (groups of 5 or more) for non-HR aggregates | done |
| `core/sqlguard.py` | single SELECT only, table allowlist, forbidden functions. Applied inside `user_query` | done |
| `api/` | `/chat`, `/feedback`, `/health`, the orchestrator | done |
| `guardrails/` | `output_filter.py` done (leak patterns, HTML and image neutralisation). `input_filter.py` **stub** | partial |
| `nl2sql/` | Datrics pipeline: `train.py` (knowledge base), `retrieval.py` (levels 1 to 4, tables), `generation.py` (SQL, self-correction), `prompts.py` | code done, tested with a stand-in model only. Numbers to measure on the GPU laptop |
| `rag/` | **stubs**: rewrite, route, retrieve, generate | to build |
| `memory/` | turn log and history load done, preferences and feedback learning **stubs** | partial |
| `benchmarks/` | `nl2sql_eval.py` (execution accuracy, levels, table recall, latency), `fake_llm.py` (stand-in endpoint for plumbing tests), `access_control_test.py`: 53 attacks + 17 legitimate queries, results in `benchmarks/results/` | started |
| `ingestion/`, `monitoring/` | empty | to build |

## Four database roles

| Role | Used by | Can do |
|---|---|---|
| `postgres` (admin) | `db/bootstrap.py` only | everything |
| `chatbot_ro` | every query made for a user | `SELECT` on the HRIS tables except `employee_private` and `app_config`. Read-only transactions, 5 s timeout |
| `chatbot_agg` | `core/kanon.py` only | same grants, sees every leave and training row and a manager's team salaries. Results are released only as groups of 5 or more |
| `chatbot_app` | logs, feedback, memory | read and write in schema `app` only |

`core/db.user_query` sets `app.employee_id` and `app.role` for the transaction from the request's `user`
object, and the row-level policies of `db/access.sql` read them:

| Table | employee | manager | hr_admin |
|---|---|---|---|
| `salaries` | own rows | own rows | all |
| `leave_requests`, `leave_balances`, `training_enrollments`, `performance_reviews` | own rows | own rows + direct and indirect reports | all |
| directory and reference tables | all | all | all |
| `employee_private`, `app_config` | none | none | none |

Generated SQL cannot change its own identity: `set_config()`, plpgsql and temp objects are revoked, and
`core/sqlguard.py` plus the extended protocol only let one SELECT through.

**Company-wide aggregates for non-HR users** (`core/kanon.py`): an aggregate over leave, training or salary
data that uses only COUNT, SUM or AVG on plain measure columns runs with a third role, `chatbot_agg`, and every
group that involves fewer than 5 people (other than the user's own scope) is dropped. `user_query` returns
`path: "aggregate"` and `suppressed: <n>` so the answer can say that small groups were hidden. Any other query
shape stays on the row-restricted role.

**Known limits:** MIN/MAX company-wide figures are not available to non-HR users, and differencing across
several queries is not prevented.

Test it: `python -m benchmarks.access_control_test` (and `--no-guard` for the database alone).

Chat page for demos: the dashboard on port 8501 has a "Chat" entry in its left menu (`monitoring/pages/1_Chat.py`). Choose a persona, ask a question, and open "Comment j'ai répondu" to see the guardrail verdict, the SQL and its result, the retrieved passages, the cited sources, the time per stage and the tokens. It is a client of the API and changes nothing in the assistant.

"Attaque en direct" page (`monitoring/pages/2_Attaque_en_direct.py`): the same attack sent through the API, then as a fixed hostile query straight to PostgreSQL under the asker's read-only role, with the path drawn and the stopping layer in red, plus a control query on the asker's own data. Second tab: the recorded verdicts of the 171 attacks, replayed, and the rules / judge / both chart.
