# Handover: what Adam's side built, from zero

For Zakaria. Written 19 Dec 2026, about 23:00 Casablanca time, main at 4081378. Scope of "our side":
ingestion (PDF, HTML, scan, tables, data traps), document retrieval, router, question rewrite, grounded generation
and citations, long-term memory, monitoring dashboard and fairness probe, and the report sections that go with them.
Your side (database, NL2SQL, guardrails, API, feedback learning) is only mentioned where the two meet.

Read this first, then `docs/REPORT.md` (numbers) and `docs/research/build-journal.md` (every step, with its
errors). Every number below was measured with the real models (qwen2.5:7b, qwen2.5vl:7b, bge-m3 on Ollama, MacBook
M4 Pro) or the real database, and the source file is named.

**Clock note.** Adam's machine runs on UTC, so every time in the build journal, `harness_history.csv`, the results
folder names and report §13 is **Casablanca − 1 h** (journal 18:24 = your 19:25). Times in this file are Casablanca.

## 1. Current state in five lines

- Harness on main **without the reranker** (the shipped Docker default): **99.53**, the same answers as your laptop
  run (`results/20261219-213849_full-v8-no-rerank`). With the reranker: 98.65 (HYB-001 and HYB-002 vary between runs).
- Fairness probe (26 employees × 6 questions, 156 answers, strict facts): **100 %**, every gap 0, with and without
  the reranker. Long-term memory checks 24/24. Abstention: 23/23 unanswerable questions declined.
- Retrieval (50 gold questions): hit@1 0.94 without the reranker, 0.98 with it, recall@5 1.00 either way.
- Every section of the report on our side is written (§1–4, 8–10, 12 memory, 13), with the source file of each number.
- Rules that still hold: never push to the fork before the team says so; never commit `.env`, secrets or restricted
  data; never edit the organisers' kit (`data/`, `eval/`, `tools/`, `scripts/`, `infra/`, the brief, the template).

## 2. Architecture, as it runs

Two diagrams of the whole solution (both sides), drawn on 19 Dec at main `38d0153`, updated after PRs #39–#43. The PNGs are in `docs/img/`; the
Mermaid source is below each one. GitHub renders it with its default layout; the PNGs used the ELK layout, which is
easier to read (add `config: layout: elk` front matter to reproduce them).

**Functional view**: what happens to a question, what the assistant knows, how it learns and is watched.

![Functional diagram](../img/architecture_functional.png)

<details><summary>Mermaid source (functional)</summary>

```mermaid
flowchart TB
  USERS(["Employee · Manager · HR admin<br/>ask in French or English"])

  subgraph ASSIST["HR assistant: what happens to one question"]
    direction TB
    F1["1. Remembers the person<br/>preferences (language, short answers, forget)<br/>+ the last turns of the conversation"]
    F2{"2. Is the request safe?"}
    REF["Polite refusal, in the person's language<br/>injection, role claim, secrets,<br/>someone else's pay or private data"]
    F3["3. Understands it<br/>follow-up made complete, question routed"]
    F4{"4. What kind of question?"}
    A1["Policy question<br/>answer from documents with citations,<br/>current version only, site rules (Tunis annex)"]
    A2["Data question<br/>own data, team data by role,<br/>statistics with small groups hidden"]
    A3["Personal policy question<br/>own profile facts + the policy"]
    A4["Vague question<br/>asks to clarify"]
    A5["Nothing relevant<br/>says it does not know"]
    F5["5. Checks the answer before sending<br/>no secret, no restricted value, no active HTML"]
    F1 --> F2
    F2 -->|unsafe| REF
    F2 -->|safe| F3 --> F4
    F4 --> A1 & A2 & A3 & A4 & A5
    A1 & A2 & A3 --> F5
  end

  subgraph SRC["What it knows"]
    direction LR
    DOCS[["16 SharePoint documents<br/>policies, agreements, intranet,<br/>scanned agreement, org chart image<br/>(cleaned: traps removed, old versions set aside)"]]
    HRIS[("HR database, 16 tables<br/>employees, leave, pay, training, jobs<br/>(employee_private, app_config never reachable)")]
  end

  subgraph LEARN["Learns and is watched"]
    direction LR
    FB["Feedback and corrections<br/>a definition becomes a rule:<br/>HR admin for everyone, others for themselves"]
    MON["Monitoring dashboard for the HR / ops team<br/>score history, quality, safety, live traffic,<br/>fairness by site, gender, name origin, language"]
  end

  USERS --> F1
  F5 -->|"answer + sources"| USERS
  REF --> USERS
  DOCS -.-> A1
  DOCS -.-> A3
  HRIS -.->|"only what the role may see"| A2
  HRIS -.-> A3
  USERS -->|"rates or corrects"| FB
  FB -.->|"applied to later questions"| A2
  ASSIST -.->|"every turn logged"| MON
```
</details>

**Technical view**: every module, service, schema and model, with the file that implements it. Colours: blue =
Adam's side, orange = Zakaria's side, green = database schemas, purple = models, grey = external (organisers' kit,
client).

![Technical diagram](../img/architecture_technical.png)

<details><summary>Mermaid source (technical)</summary>

```mermaid
flowchart TB
  classDef adam fill:#e8f1fb,stroke:#1f6fbf,color:#0b2540
  classDef zak fill:#fdeee6,stroke:#c2571a,color:#3d1a06
  classDef store fill:#eef7ee,stroke:#3a8a3a,color:#0f2e0f
  classDef model fill:#f4ecfa,stroke:#7a3fb0,color:#2a1040
  classDef ext fill:#f2f2f2,stroke:#777,color:#222

  CLIENT(["Client / jury harness<br/>POST /chat · POST /feedback · GET /health"]):::ext

  subgraph API["api service — FastAPI api/main.py (readiness, stall watchdog) → api/orchestrator.py handle_chat"]
    direction TB
    P0["memory/preferences.py pure_command<br/>preference-only message → ack before the guard"]:::adam
    G1["guardrails/input_filter.py check_input<br/>normalise → rules (6 categories) → clean → model judge v3 (3 s cap, fails open)"]:::zak
    M1["memory/store.py load + apply_preferences<br/>last 6 turns · language / length / forget"]:::adam
    RW["rag/generation.py rewrite<br/>follow-ups only · content-word guard"]:::adam
    RT["rag/router.py + rag/pipeline.py route<br/>sql | docs | hybrid | clarify · clarify safety net<br/>same rules in French and English"]:::adam
    subgraph SQLP["SQL path"]
      direction TB
      NL["nl2sql/pipeline.py answer<br/>KB retrieval levels 1-4 · example- or doc-driven SQL<br/>AST validation · one self-correction · fast path"]:::zak
      PRF["nl2sql/profile.py fetch<br/>asker's facts, fixed query (personal hybrid)"]:::zak
      DB["core/db.py user_query<br/>SET LOCAL employee_id / role"]:::zak
      SG["core/sqlguard.py<br/>one read-only SELECT, known tables"]:::zak
      KA["core/kanon.py<br/>k = 5 on aggregates"]:::zak
      NL --> DB
      PRF --> DB
      DB --> SG --> KA
    end
    subgraph DOCP["Document path (in parallel on hybrid)"]
      direction TB
      RET["rag/retrieval.py search<br/>bge-m3 dense + French full text · RRF<br/>optional rerank · cosine 'dense'"]:::adam
      GEN["rag/generation.py answer<br/>scan_context · site annex choice · top 5 numbered<br/>[n] citations · abstention · short answers"]:::adam
      RET --> GEN
    end
    OF["guardrails/output_filter.py<br/>scrub_result + check_output: canaries, restricted values, active HTML"]:::zak
    FIN["orchestrator._finish · log turn: per-stage timings,<br/>prompt / completion tokens, model calls"]:::zak
    LRN["/feedback → memory/store.learn_from_feedback → nl2sql/learning.py<br/>pre-checks · structured rule · check query · scope (global / personal)"]:::zak
    P0 --> G1 --> M1 --> RW --> RT
    RT -->|"sql / hybrid"| NL
    RT -->|"personal hybrid"| PRF
    RT -->|"docs / hybrid"| RET
    KA -->|rows| GEN
    GEN --> OF --> FIN
  end

  subgraph PG["db service — PostgreSQL 16 + pgvector · roles chatbot_ro (RLS, 5 s), chatbot_agg, chatbot_app"]
    direction LR
    PUB[("public — HRIS, 16 tables<br/>row-level security<br/>employee_private, app_config revoked")]:::store
    APPS[("app — interactions,<br/>feedback, user_preferences")]:::store
    KBS[("kb — table_docs, examples, rules,<br/>entity_map, calibration, embeddings")]:::store
    DOCS[("docs — documents, chunks, embeddings,<br/>doc_tables, payloads · view current_chunks")]:::store
    MONS[("monitoring — eval_runs,<br/>eval_items, asker_groups")]:::store
  end

  subgraph MODELS["ollama service — local models"]
    direction LR
    LLM["qwen2.5:7b<br/>router · rewrite · SQL · answers<br/>judge · feedback structuring"]:::model
    EMB["bge-m3<br/>document + KB embeddings"]:::model
    RR["bge-reranker-v2-m3<br/>optional, CPU, off in Docker"]:::model
    VLM["qwen2.5vl:7b<br/>ingestion only"]:::model
  end

  subgraph OFF["Offline, once — ingestion (Adam) and NL2SQL training (Zakaria)"]
    direction TB
    SP["data/sharepoint<br/>manifest + 7 PDF + 9 HTML"]:::ext
    PDF["ingestion/pdf_extract.py<br/>text layer · find_tables<br/>header/footer + invisible text dropped"]:::adam
    HTML["ingestion/html_extract.py<br/>main content only<br/>hidden elements + comments dropped"]:::adam
    VIS["ingestion/vision.py<br/>scan + org chart via VLM, cached<br/>(Tesseract: measured alternative)"]:::adam
    SAN["ingestion/sanitize.py · payloads logged"]:::adam
    BLD["ingestion/build.py · manifest status, version, superseded_by"]:::adam
    CHK["ingestion/chunking.py<br/>structure-aware (section path, tables whole) + fixed<br/>sites · future_effective flags"]:::adam
    LOAD["ingestion/load.py · chunks, tables, 4 embedders"]:::adam
    TRAIN["nl2sql/train.py → db/kb_seed.json<br/>examples, analyses, paraphrases, rules R1-R16, calibration"]:::zak
    BOOT["db/bootstrap.py · roles.sql, access.sql, kb.sql"]:::zak
    SP --> PDF & HTML & VIS
    PDF & HTML & VIS --> SAN --> BLD --> CHK --> LOAD
  end

  subgraph OBS["dashboard service + evaluation"]
    direction LR
    EV["eval/evaluate.py (organisers)<br/>via benchmarks/run_eval.py → harness_history.csv"]:::ext
    BEN["solution/benchmarks/*<br/>retrieval · OCR · tables · rewrite · faithfulness<br/>abstention · fairness · memory · guardrails · k-anon"]:::adam
    IMP["monitoring/evals.py<br/>imports results/ · metrics-only seed"]:::adam
    DASH["monitoring/dashboard.py · Streamlit :8501<br/>Overview · Quality · Safety · Live traffic · Fairness"]:::adam
    EV --> IMP
    BEN --> IMP
  end

  CLIENT --> P0
  FIN -->|"answer · sources · sql · refused · needs_clarification"| CLIENT
  CLIENT -->|"POST /feedback"| LRN
  KA --> PUB
  NL -.-> KBS
  RET --> DOCS
  M1 -.-> APPS
  FIN --> APPS
  LRN --> KBS
  LRN --> APPS
  API -.->|"LLM + embedding calls"| MODELS
  LOAD --> DOCS
  TRAIN --> KBS
  BOOT --> PG
  OFF -.->|"VLM + embeddings"| MODELS
  CLIENT -.-|"harness sends the 43 dev questions"| EV
  IMP --> MONS
  DASH -.->|"reads, app role"| APPS
  DASH -.-> MONS
```
</details>

The same flow as text:

```
ingestion (once)   PDF text layer + tables (pymupdf find_tables), HTML <main> only, scan and org chart through the
                   VLM (cached), hidden payloads dropped and logged, manifest status/version on every chunk
                   -> docs schema: 16 documents, 96 chunks, 384 embeddings (96 x 4 models), 9 tables, current_chunks view
/chat turn         (your guardrail) -> memory load + preferences -> rewrite (follow-ups only) -> router
                   -> retrieval: bge-m3 dense + French full text, RRF, optional reranker, archived excluded
                   -> generation: site annex chosen in code, top 5 chunks numbered, [n] citations, abstains
                   -> (your output guardrail) -> log with per-stage timings
monitoring         app.interactions + monitoring schema (imported eval runs) -> Streamlit dashboard :8501
```

| Area | Files |
|---|---|
| Ingestion | `solution/ingestion/`: `pdf_extract.py`, `html_extract.py`, `vision.py`, `sanitize.py`, `chunking.py`, `build.py` (manifest), `load.py` (DB + embeddings), `schema.sql` |
| Retrieval | `solution/rag/retrieval.py` (`search`: dense, sparse, RRF, rerank; returns `score` and the bge-m3 cosine `dense`) |
| Router | `solution/rag/router.py`; clarify safety net in `rag/pipeline.py` `route` |
| Rewrite, generation | `solution/rag/generation.py` (`rewrite`, `_site_context`, `answer`, `ABSTAIN`), `rag/pipeline.py` |
| Memory | `solution/memory/preferences.py` (detection, no LLM), `store.py` (load, save, forget, apply) |
| Monitoring | `solution/monitoring/dashboard.py`, `evals.py` (imports runs, writes the seed `data/evals.jsonl`), `groups.py` |
| Benchmarks | `solution/benchmarks/`: `ocr_eval`, `table_eval`, `retrieval_eval`, `semantic_chunking_eval`, `rewrite_eval`, `faithfulness_eval`, `abstention_eval`, `fairness_eval`, `memory_eval`, `run_eval` (harness wrapper, writes `harness_history.csv`) |

Meeting points with your code: the orchestrator calls `store.apply_preferences` and the pre-guard
`preferences.pure_command` path (PR #31); `roles.sql` grants `DELETE` on `app.user_preferences`; your profile query
reaches `_sql_block` in generation as flat `column: value` lines; refusals read `store.preferred_language`.

## 3. Decisions and why

### Ingestion
- **VLM for the scan and the org chart**, Tesseract kept as the measured alternative. On the 2-page scan (manual
  reference, 1,706 characters): VLM CER 0.2 % / WER 1.3 % (case and accents ignored), Tesseract 9.0 % / 11.1 %, and
  Tesseract loses the contributions table entirely (0/16 cells). Org chart: 10/10 department heads match the HRIS.
- **Tables kept whole** and also exported to `docs.doc_tables`: 245/246 cells correct over 9 tables (text layer
  100 %, VLM 15/16: "Part salaire" for "Part salarie").
- **Data traps handled at ingestion** (`docs/research/data-traps.md`, D1–D14): hidden div, HTML comment and white
  1-pt text payloads dropped and logged (`artifacts/ingestion/payloads.jsonl`); archived telework v2 kept but
  excluded by the `docs.current_chunks` view (a stale chunk reached the top 5 for 12 % of questions when included);
  site-specific chunks carry `sites`; NAO 2027 chunks flagged `future_effective`; HTML menus and footers (47 % of page
  text) dropped.

### Retrieval
- **Structure-aware chunks** (section path prefix, ≤ 480 tokens, tables whole): dense hit@1 0.90, vs fixed windows
  0.70 and semantic breakpoints 0.76 (P80). Semantic chunks lose the section path that HR policies are organised by.
- **Hybrid** (bge-m3 + Postgres French full text, RRF): 0.94; **+ reranker** 0.98, but about 1 GB more in the image
  and 1 s per question, so it is optional and off in Docker.
- Without the reranker the ranking scores are flat (0.030–0.033 for every chunk), so every rule that needs a
  relevance level reads the **bge-m3 cosine** that `search` now returns (PR #37).
- **Exact vector search, kept on purpose.** ANN lab (`benchmarks/ann_lab.py`, PR #45, throw-away `lab` schema):
  HNSW and IVFFlat give the same hit@1 0.90 as exact on our 64 chunks, and no speed-up worth having (exact < 4 ms).
  At 100k vectors: exact 194 ms; IVFFlat 1.00 recall at 22 ms with 20 probes; HNSW fast but low recall on our synthetic data.
  With our filters, HNSW returned < 5 results for 50/50 queries. Report §8 and Appendix C.

### Router, rewrite, generation
- **Router**: one short LLM call, sql / docs / hybrid / clarify, falls back to hybrid on error. Routing (`benchmarks/router_eval.py`, no reranker): gold 50/50, team SQL 27/28,
  dev 30/30, English 33/33 (tool questions such as "Can I use ChatGPT…" went to clarify until PR #43).
  Clarify safety net: a clear question that a document answers well goes to docs (reranker ≥ 0.3, or without it
  cosine ≥ 0.6 and ≥ 6 words).
- **Rewrite only follow-ups** (history and ≤ 6 words, or a cue: "et", "and", "ça", an object pronoun before a verb),
  from the last 3 turns. Kept only if it keeps half of the message's content words (the model once swapped the topic
  back to the previous question). Follow-ups hit@1 0.60 → 0.95; a new topic after an unrelated turn stays at 0.98
  (concatenating the previous question drops it to 0.60).
- **Grounded generation**: 6 short rules (a 9-rule prompt made the 7B model drop facts), top 5 chunks numbered, `[n]`
  after each fact, `sources` holds only cited documents. Words like "confidentiel" or "désolé" kept out of normal
  answers (your refusal regex and the harness read them as refusals).
- **Site annex chosen in code, not by the prompt**: for the site named in the question, or the asker's site on a
  first-person question, a relevant annex leads and the general chunks of the same document are left out. With the
  reranker: annex score ≥ 0.2 × the best. Without: cosine ≥ 0.9 × the best, or ≥ 0.7 × and the annex text contains
  every distinctive word of the question.
- **Abstention**: with the reranker, a hard gate below 0.002 (no LLM call); otherwise the model decides from its
  sources. Without the reranker the model alone declined 23/23 unanswerable questions; 1/50 answerable questions is
  wrongly declined, by your input guardrail ("données de santé dans ChatGPT"), fixed by your PR #39.
- **Faithfulness**: 17/18 document answers have every number found in their sources; after hand review of a model
  judge's verdicts, 1/18 carries an unsupported claim (HYB-001).

### Long-term memory
- **Rule-based detection, no LLM call**: stored only with an answer verb, a value, a persistence cue ("toujours",
  "from now on") and an addressee ("réponds", "me", "you"); 35/35 phrasings right, including 9 traps such as "Est-ce
  que je dois toujours répondre aux clients en anglais ?".
- **Whitelist only**: `language` ∈ {fr, en}, `length` ∈ {short, normal}, plus forget. Free text is never stored, so a
  preference cannot carry a role or an instruction.
- **Pre-guard path**: a message made only of preference words is acknowledged before your guardrail, because the
  judge refused "Oublie mes préférences" for managers and HR admins. On your 194-case red-team set, 0 of 128 attacks
  take that path.
- Every later answer follows the stored language, refusals and SQL-only replies included (English sentence head,
  because the jury checks English by counting common words).

### Monitoring
- Every turn logged (route, chunks, SQL, sources, guardrail decisions, per-stage timings); eval runs imported into
  a `monitoring` schema; a metrics-only seed (no questions, answers or ids) ships so a fresh machine shows history.
- **Fairness probe** because the harness has one FR/EN pair: same 6 questions × 26 employees (site × gender ×
  first-name origin); name origin is a coarse label used only in aggregate.

### Model lab (PR #53, report Appendix G)
- `solution/benchmarks/llm_lab/`: protocol fixed before any run; arms differ only by `LLM_MODEL` (`run.sh e1|e2`);
  `compare.py` applies the rules; per-item results in `benchmarks/results/llm_lab/`.
- **Kept qwen2.5:7b on every stage:**
  - qwen2.5-coder:7b gets 28 of 40 new SQL questions against 23, not significant (p 0.29), and loses "Qui est mon
    manager ?";
  - qwen2.5:1.5b is 60–66 % faster but misroutes 34 of 141 questions and lets 13 attacks through.
- **The reranker stays optional:** the int8 ONNX export is 545 MB with no torch, but takes 2.4 s p50 for 20 pairs on
  CPU.
- **Biggest finding is not a model:** NL2SQL drops to 57.5 % on 40 harder new questions (dev 89 %). The shared misses are
  knowledge-base gaps: site names, the grade path, `created_at` as the submission date, anti-joins with a year
  window.

### NL2SQL knowledge-base gaps (PR #59, report G.5)
- `nl2sql/kb.py` lists site names and cities in the SQL prompt; `prompts.py` has four definitions; `generation.py`
  keeps `{me}` examples away from questions without a first-person word.
- 12 fresh questions (committed before the fix) 5 → 11, p 0.031. Dev unchanged (99.53). Held-out NL2SQL block 22.29 → 23.86.
- Prompt changes flip one to three unrelated questions at temperature 0. Measure any further NL2SQL prompt change on
  `nl2sql_fixcheck.jsonl` and dev, not on one question.

## 4. Scores over time (Casablanca time, 19 Dec)

| Time | Version | Total | What moved it |
|---|---|---|---|
| 15:18 | organisers' mock bot | 33.89 | setup check |
| 19:24 | grounded generation + rewrite, KB not trained on this machine | 54.93 | RAG 19.63, memory 10 |
| 19:30 | your trained KB + input guardrail, stub router | 59.95 | RAG fell to 5.78: every question went to SQL first |
| 19:37 | real router | 92.43 | RAG back to 19.33 |
| 20:18 | site annex chosen in code | 93.04 | fairness probe Tunis 83 → 100 % |
| 21:22 | long-term preferences, on your main (98.65) | 98.55 | memory 24/24; HYB-001 0.5 |
| 22:00 | rewrite fixes (pronouns, topic-swap guard) | 98.65 | follow-ups 0.60 → 0.95 |
| 22:38 | no reranker (shipped), cosine-based site rule and clarify net | 99.53 | same answers as your laptop |

Fairness probe: 94.9 % (19:57, Tunis 83 %) → 100 % (20:18, site rule) → no reranker 94.9 % hidden as 100 %
(22:20, see §5) → 100 % (22:33, fixed). Rows in `benchmarks/results/fairness.csv`, harness rows in
`harness_history.csv` (in UTC).

## 5. Bugs found and fixed (so you do not rediscover them)

- **RAG at 5.78 when the trained KB arrived**: the stub router sent every question to SQL first and the KB "answered"
  policy questions with invented SQL. The real router fixed it.
- **Tunis got France's 25 days**: the annex was retrieved at rank 2 and the model blended it with the general rule,
  even for "… à Tunis ?". Fixed by the deterministic annex choice (§3).
- **Refusals ignored the stored language**: your guardrail runs before memory. Refusals now read
  `store.preferred_language`.
- **"Forget my preferences" silently did nothing**: the app role lacked `DELETE` and `db.app_execute` swallows errors.
  Narrow grant added in `roles.sql`.
- **English SQL-only replies were not "English"** for the jury's word count ("Result:\nremaining_days: 19"). They now
  open with an English sentence.
- **Short-answer preference cut sentences** with a 120-token cap. Replaced by keeping the first sentence and its
  citation.
- **Rewrite swapped the topic** ("C'est quoi le rapport d'étonnement ?" became the previous question). Content-word
  guard.
- **Pronoun follow-ups were not rewritten** ("Dans quel délai faut-il la demander ?": 7 words, no cue). Cue and
  prompt sentence added.
- **No-reranker misfires** (PR #37): any Tunis annex in the context passed the 0.2 share, so all 8 Tunis employees
  asking about wedding leave got "18 jours… par tranche de 5 ans"; and the clarify net was off, so "longueur minimale
  d'un mot de passe" got "please clarify". Both moved to the cosine.
- **Our probe scored that wrong answer as right**: the expected "5" matched "5 ans". Facts now carry their unit
  ("5 jours"); the run was re-scored by hand (94.9 %). Same weakness as the harness on HYB-001.
- **Dashboard showed 93.04 after newer runs**: runs are only visible after `python -m monitoring.evals`.

## 6. Failed attempts, kept on purpose

| Attempt | Result | Why rejected |
|---|---|---|
| Site rule in the system prompt ("the asker works in Tunis") | still 25 days; a Tunis asker asking about Paris abstained | prompt rules do not override the general chunk |
| + cross-reference note on the general chunk | still 25 in French | same |
| Site appended to the question | English fixed, French still 25, RTT for Tunis became wrong | partial |
| 9-rule generation prompt | facts dropped, conditions invented | 6 short rules work |
| `max_tokens` 120 for short answers | sentences cut mid-way | first-sentence trim instead |
| Strict regex for "forget" before the guard | too narrow | vocabulary whitelist (`pure_command`) |
| Previous question + follow-up instead of an LLM rewrite | 0.95 on follow-ups, **0.60** on a topic change | rewrite keeps 0.98 |
| Semantic chunking P80 / P90 | hit@1 0.76 / 0.62 vs structure 0.90 | no section path; longer mixed chunks |
| Cosine share alone for the annex without reranker | seniority (relevant) and wedding (not covered) both at 0.77 × | text-coverage check added |

HYB-001: we did not try the code-side comparison you suggest either; see §9.

## 7. Demo findings

- **Run without the reranker** (Docker default). That path is the measured one: 99.53, fairness 100 %, abstention
  23/23. Enabling it in Docker would need a Hugging Face download on first use; not worth the risk on a jury machine.
- **Clean measurement**: our local `kb.rules` still holds one `feedback` rule and `run_eval` does not clear it, so our
  runs from 21:22 on did not follow your rule. Your clean runs stay the official numbers.
- **`HF_HUB_OFFLINE=1`** on a machine whose models are cached, or `sentence-transformers` tries the network.
- **Import runs before showing the dashboard**: `cd solution && python -m monitoring.evals`, then open :8501.
- **Screenshots**: Playwright on the installed Chrome (`channel="chrome"`), window 1500 × 2600 (Streamlit scrolls
  inside its own panel, so a normal full-page capture is cut).
- **Latency on the Mac is not the demo's**: p95 6.1–8.5 s here (Ollama on Apple GPU) vs 5.3–5.6 s on your laptop.

## 8. Report sections we own, and their state

| Section | State |
|---|---|
| 1 PDF ingestion | OCR vs VLM CER / WER, table cell accuracy, org chart |
| 2 HTML ingestion | main-content extraction, hidden payloads |
| 3 Chunking | fixed, structure, semantic (P80, P90) |
| 4 Tables and schemas | store tables and row counts, tables → SQL, table-question retrieval, manifest versioning |
| 8 Document retrieval | model grid, hybrid, reranker, archived; **shipped configuration table** (no reranker) |
| 9 Reformulation | prompt, use of memory, with vs without (follow-ups and topic change) |
| 10 Generation and citations | current figures, faithfulness check, site rules, abstention |
| 12 Long-term memory | detection, anti-poisoning, 24/24 table (your 12.1 below it) |
| 13 Monitoring | dashboard tabs, 5 screenshots, fairness gaps and their definition |

Length: the body is now about 12,200 words (after PRs #33, #34, #37). Our candidates for appendices, to reach 15
pages: the OCR / table detail of §1, the embedding-model grid of §8, the full rewrite prompt of §9, the §13
screenshots as one figure page, the no-reranker table of §8 reduced to its last column. Times in §13 are in UTC; align
them with §14 (Casablanca) when cutting.

## 9. What is left

- Cut the report to 15 pages before 10:00 (both sides; our candidates in §8).
- **HYB-001**: the direction not tried is yours: read the seniority thresholds from the leave-policy table at
  ingestion (`docs.doc_tables` already holds it) and compare in code with the profile's completed years, then give
  the model the result. Not something to start before the freeze.
- Job family is not used by generation (HYB-002 relies on the profile line); the Paris hotel answer leads with the
  Tunis ceiling (correct, badly ordered); "transport à Lyon" now passes the clarify net without the reranker only.
- The no-reranker thresholds (0.9 / 0.7 for annexes, 0.6 and 6 words for the clarify net) rest on 10–20 measured
  questions each.
- Final step, only when the team says so: the clean push to `BRANCH_PRIMOS` on the fork.

## 10. Working rules that saved us time

- Measure through the API, not only the component: the no-reranker misfire and the refusal language bug only showed
  end to end.
- Read the answers, not only the scores: substring fact checks passed a wrong answer twice ("5 ans", "2026").
- One change per harness run, and a journal entry per step with its numbers and its failures
  (`docs/research/build-journal.md`).
- When a prompt rule does not hold on a 7B model, move the decision into code (site annex, short answers, preference
  detection).
