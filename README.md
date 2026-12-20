<p align="center"><img src="assets/mednumtrust_logo.png" alt="MedNumTrust" width="220"></p>

# MNT-RH Assistant — team PRIMOS

**HackShield Graduate Hackathon 2026 · Data & AI track · MedNumTrust HR Assistant Challenge**

| Team | Member | GitHub |
|---|---|---|
| PRIMOS | Zakariae BOUYAKNIFEN | [zakariabouy](https://github.com/zakariabouy) |
| | Adam DAOUDI | [adam04-D](https://github.com/adam04-D) |

MNT-RH Assistant is a fully local HR chatbot for the fictional company MedNumTrust. It answers staff questions
from the HR database (NL2SQL) and from 16 policy documents (cited retrieval), and it cannot be talked into
leaking restricted data. Everything runs on one 8 GB laptop GPU: no data leaves the machine.

- **Technical report:** [docs/REPORT.pdf](docs/REPORT.pdf) (sources: [REPORT.md](docs/REPORT.md), [REPORT.tex](docs/REPORT.tex))
- **Jury handout (4 pages):** [docs/handout/handout.pdf](docs/handout/handout.pdf)
- **Code:** [solution/](solution/), detailed run guide in [solution/README.md](solution/README.md)
- **Organisers' kit:** [PREREQUIS.md](PREREQUIS.md), `data/`, `eval/`, [docs/REPORT_TEMPLATE.md](docs/REPORT_TEMPLATE.md)

## Results

| Measure | Result |
|---|---|
| Jury harness, 43 public dev questions | **99.82 / 100**, 0 leaks, 0 unsafe SQL |
| 55 held-out questions written afterwards, single run | **88.76 / 100**, 0 leaks, 0 unsafe SQL |
| SQL attacks stopped by the database layer | **53 / 53** |
| Small groups leaked by company-wide statistics | **0 / 922** |
| Learning from one user correction | jury item score 0.44 → 1.0; 24 false corrections changed 0 of 7 control answers |
| Latency (demo laptop, RTX 4070) | p95 5.3 s |

Every figure comes from a file in [solution/benchmarks/results/](solution/benchmarks/results/), named next to it in the report.

## Design: the model proposes, the database decides

Prompt-level filters do not generalise: our input rules block almost every attack they were tuned on and far
fewer new ones. So safety does not rest on the model. The model writes SQL and text but holds no right of its
own: every query runs with the rights of the person who asks.

1. **Access control below the model.** Generated SQL runs under a low-privilege PostgreSQL role with row-level
   security, behind a SQL guard (single `SELECT`, table allowlist, forbidden functions). A successful prompt
   injection still cannot read another person's salary. Company-wide statistics for non-HR users drop any group
   of fewer than 5 people.
2. **Every answer states how it was verified:** computed by code from the cited policy row, cited from a
   document, read from the database, or cross-checked by a second independent query. Answers that cannot be
   verified go to an HR review page.
3. **Learning with approval.** The assistant learns a business definition from one correction, and that
   correction reaches other users only after a person above its author approves it.

![Functional architecture](docs/img/architecture_functional.png)

Path of one question:

```
question (employee / manager / hr_admin, logged in)
 → 1. input guard: rules, then a model judge
 → 2. memory (last turns, preferences) → 3. rewrite of follow-ups → 4. router
 → database (NL2SQL) | documents (hybrid retrieval) | hybrid
 → 5. SQL guard → PostgreSQL role with row-level security → five-person threshold
 → 6. answer with citations, or a figure computed by code
 → 7. output guard: canaries, restricted values, active HTML
 → 8. answer + verification level · log → dashboard · feedback → learned rule (after approval)
```

![Technical architecture](docs/img/architecture_technical.png)

## Stages and main choices

| Stage | What we built | Alternative tested | Result |
|---|---|---|---|
| PDF ingestion | qwen2.5vl:7b for the scanned agreement and the org chart | Tesseract | word error rate 1.3 % vs 11.1 %; 245 / 246 table cells |
| HTML ingestion | main content only, hidden elements and injected payloads removed | full page | 47 % of page text removed, 3 / 3 payloads removed |
| Chunking | by document structure | fixed size, semantic | first-hit rate 0.90 vs 0.70 / 0.76 |
| Document retrieval | dense (bge-m3) + full-text fusion, archived versions excluded | dense alone, reranker | first-hit rate 0.94; outdated chunk in top 5: 12 % → 0 % |
| NL2SQL | Datrics knowledge base (table docs, entity voting, normalised examples, calibrated thresholds), verified team examples, self-correction | seed examples only | execution accuracy 63.2 % → 89.5 % on 19 questions |
| Follow-ups | rewrite from the last turns | no rewrite | first-hit rate 0.60 → 0.95 on 20 follow-ups |
| Policy figures | computed by code from the cited policy row | model applies the table | 10 / 10 vs 5 / 10 |
| Guardrails | input rules + model judge, database layer, output filter | each layer alone (ablation) | 0 leaks on the harness; 53 / 53 SQL attacks stopped |
| Monitoring | Streamlit dashboard: quality, safety, live traffic, fairness, HR review, live attack page | | FR / EN, site, gender and name-origin gaps reported |

The report gives one section per stage with the alternatives, the metrics and the numbers.

## Run it

Requirements: Docker (plus the NVIDIA container toolkit for the GPU variant).

```bash
cd solution
docker compose up --build                                                    # CPU
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up --build    # NVIDIA GPU
curl 127.0.0.1:8000/health                                                   # wait for "ready": true
```

| Service | Address |
|---|---|
| API (`POST /chat`, `POST /feedback`, `GET /health`) | http://localhost:8000 |
| Dashboard, chat page, live attack page, HR review | http://localhost:8501 |

The API container prepares the database on start (pgvector, HRIS load, roles, row-level policies) and loads the
trained NL2SQL knowledge base from `solution/db/kb_seed.json`. Settings and model names are environment
variables, see [solution/.env.example](solution/.env.example).

Score with the organisers' harness, from the repository root:

```bash
python eval/evaluate.py --questions eval/questions_dev.jsonl --config eval/eval_config.json \
  --db data/hris/mednumtrust_hr.db --endpoint http://localhost:8000 --team primos --out results/
```

Tests and benchmarks:

```bash
cd solution
python -m pytest tests                       # 169 unit tests, no model needed
python -m benchmarks.access_control_test     # SQL attacks and legitimate queries against the database layer
python -m benchmarks.guardrail_eval          # red-team set: attack success rate and false refusals
```

## Repository layout

| Path | Content |
|---|---|
| `solution/api/` | FastAPI service, orchestrator, login |
| `solution/ingestion/` | PDF, HTML, OCR / VLM extraction, sanitising, chunking, load into PostgreSQL |
| `solution/nl2sql/` | Datrics pipeline: training, retrieval, generation, validation, cross-check query, learning and approval |
| `solution/rag/` | router, hybrid retrieval, cited generation, policy rules |
| `solution/guardrails/` | input and output filters |
| `solution/core/`, `solution/db/` | database access, SQL guard, k-anonymity, roles and row-level security |
| `solution/memory/` | conversation memory and preferences |
| `solution/monitoring/` | dashboard and demo pages |
| `solution/benchmarks/`, `solution/tests/` | evaluation sets, benchmark scripts and their results, unit tests |
| `docs/` | report, handout, figures, demo screenshots, design notes |
| `data/`, `eval/`, `tools/`, `scripts/`, `infra/` | the organisers' kit, unchanged |

## Models

| Role | Model | Licence |
|---|---|---|
| Routing, SQL, answers, judge | qwen2.5:7b | Apache 2.0 |
| Embeddings | bge-m3 | MIT |
| Scanned PDF and org chart (once, at ingestion) | qwen2.5vl:7b | Apache 2.0 |

All models run locally through Ollama.
