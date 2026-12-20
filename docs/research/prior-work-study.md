# Prior work study for the HR chatbot

As of 19 December 2026. Scope: the MNT-RH Assistant challenge (NL2SQL over 16 HR tables, document RAG, router, memory, feedback learning, guardrails, fairness).

## Summary

No published system covers this brief end to end, so the build is an assembly of separate results, and four of them should shape the design.

The Datrics paper is a method description without any accuracy number, and its thresholds (about 0.95, 0.96 and 0.99) belong to an embedding model it never names ([Gladkykh 2025](https://doi.org/10.48550/arXiv.2506.12234)). We must calibrate our own thresholds and add validation, access control and self-correction ourselves.

Access control written in the prompt leaks. On a role-based benchmark the best model still violated policy on 2.6% of Spider queries and 17.8% of harder PostgreSQL queries ([Fei 2026](https://doi.org/10.48550/arXiv.2607.22115)). Enforcement belongs in the database, with views and a read-only role.

Injection detectors are a filter, never a wall. The best detector on a leakage-controlled benchmark reached 0.90 F1, and keyword rules caught 10% of attacks ([Jaffal 2026](https://doi.org/10.48550/arXiv.2610.08571)).

The feedback loop is an attack surface. Memory-poisoning studies show that trust scores accept well-phrased poison ([Sunil 2026](https://doi.org/10.48550/arXiv.2601.05504)), so corrections need deterministic checks before they become knowledge.

## The seven papers

| Paper | What it is | What we take | Verdict |
| --- | --- | --- | --- |
| Datrics Text2SQL ([Gladkykh 2025](https://doi.org/10.48550/arXiv.2506.12234)) | RAG method for NL2SQL: table documents, example decomposition, staged retrieval, two generation modes | The whole pipeline, as the brief requires | Adopt, then extend |
| LitE-SQL ([Piao 2026](https://aclanthology.org/2026.findings-eacl.186.pdf)) | Column-level schema retrieval plus an execute-and-fix loop on small fine-tuned models | The execute, read error, regenerate loop, and column-level embeddings | Borrow two ideas |
| Text2SQL-Flow ([Cai 2025](https://doi.org/10.48550/arXiv.2511.10192)) | Data augmentation for text-to-SQL, with a masked retrieval method | Paraphrase styles, execution filter for generated examples, masked questions for example search | Borrow three ideas |
| ToxicSQL ([Lin 2025](https://doi.org/10.48550/arXiv.2503.05445)) | Backdoors in fine-tuned text-to-SQL models that emit SQL injection | Its four payloads as tests for our SQL validator, and a warning on community fine-tunes | Use as red-team input |
| RAG-PIBench ([Jaffal 2026](https://doi.org/10.48550/arXiv.2610.08571)) | Benchmark for detecting injections in retrieved text | Detector choice and realistic expectations | Use for guardrail design |
| Hybrid-NL2SVA ([Xiao 2025](https://doi.org/10.48550/arXiv.2506.21569)) | RAG and fine-tuning for hardware assertions, a different domain | The "recheck the operators" step, as an optional SQL review pass | Low priority |
| HAL hal-05762900 | The site blocks automated readers | Nothing yet | Not read |

### Datrics Text2SQL

The paper gives the recipe and leaves the proof to us. It builds table documents with seven fields, extracts entities by sampling the LLM several times and keeping those that recur, and stores several embeddings per table. Each example is decomposed into a normalized question, entities, a main clause, data sources and operations, plus three paraphrases. Retrieval walks four stages: exact match, normalized question at the 95th percentile of inter-group similarity, normalized question plus main clause at the 99th percentile, then a wide set at the 1st percentile of intra-group similarity. The authors estimate that this last set is wrong about 20% of the time, which is why a cross-encoder trained on Quora duplicate questions reranks it.

Documentation retrieval runs six metadata-filtered queries and returns about 30 candidate tables where 4 or 5 are needed, so an LLM refinement step is essential. Three facts matter for our report. The paper reports no execution accuracy and no benchmark. It names no embedding model, LLM or reranker. It lists multi-turn use as future work, so follow-up questions are our own addition. The number of voting samples and the cutoff for strong entities are not stated in the text I could read, so we choose and justify them.

### LitE-SQL

The self-correction loop is worth copying and the training is not. The system reaches 72.10% execution accuracy on BIRD dev and 88.45% on Spider test with a 7B model, but through two stages of fine-tuning that do not fit 48 hours. Two findings transfer. The first correction round gives most of the gain, so one or two retries are enough. Execution errors do not catch a query that runs and answers the wrong question, such as a wrong join. Embedding each column with its description, as the paper does, fits our small schema and complements Datrics table-level search. The reported latency was about 25 seconds per question on their setup, a caution for our latency points.

### Text2SQL-Flow

Three small techniques help our knowledge base without any fine-tuning. The paper generates questions in 11 styles (formal, colloquial, vague and others) and keeps the candidate closest on average to the others, which is a principled way to produce the three paraphrases Datrics asks for. It keeps a generated query only if it executes within a time limit, a check we should apply to every example that enters the store, including those from feedback. For example search it masks table names, column names and literal values before embedding, following DAIL-SQL ([Gao 2024](https://doi.org/10.14778/3641204.3641221)), so that "leave in Lyon" and "leave in Tunis" match the same pattern. Its headline numbers (61.0% on BIRD dev with five retrieved examples and GPT-4o) come with a fine-tuned embedder, and I could not read the baseline table.

### ToxicSQL

This paper gives us a ready red-team list for the SQL validator. Its threat is a poisoned fine-tuned model, which concerns us only if we download a community text-to-SQL model. With 0.44% poisoned training data the attack succeeded 79.41% of the time, and clean accuracy stayed normal, so a poisoned model looks healthy. The four payloads are a comment that removes the WHERE clause, a tautology (OR 1 = 1), a delay (SLEEP) and a piggy-back statement (DROP). Static tools (SQLFluff, SQLLint, 189 SonarQube rules) missed every malicious query, and rephrasing the question did not help. The lesson is that the defence must parse the query and allow only what is expected: one SELECT statement, known tables and columns, no comments, a function allowlist and a timeout.

### RAG-PIBench

Cheap detectors are nearly as good as a transformer, and none is sufficient alone. On the protected test set DistilBERT scored 0.896 F1, a TF-IDF SVM 0.871 and TF-IDF logistic regression 0.867 with the highest recall among them (0.916). Keyword rules had 0.981 precision and 0.104 recall. A similarity search against known attacks flagged almost everything. For us this supports a layered design: rules as a precise first pass, a small classifier for recall, and the model treating retrieved text as data in any case. The benchmark is English only, and our documents are mostly French, so its numbers are an upper bound for us.

### Hybrid-NL2SVA

The domain is hardware verification, so only the pattern transfers. Its two-path retrieval (whole question, plus phrases mapped to operators) resembles what Datrics already does with entities and main clauses. Its "operator recheck", where the model reviews each operator it used against its definition, raised functional matches by about 31% for GPT-4o-mini but lowered them for a small model. A similar review pass on GROUP BY, date filters and joins could catch the semantic errors that execution cannot, if latency allows.

## Other related work

### Access control and SQL safety

The literature agrees that the model cannot be the access-control layer. Two benchmarks add roles to Spider and BIRD. In one, zero-shot models leaked or over-refused depending on the model, restricting the visible schema did not stop violations, and fine-tuning cut violations while pushing over-refusal to 20% ([Fei 2026](https://doi.org/10.48550/arXiv.2607.22115)). In the other, a second model that verifies the SQL against the policy raised refusal F1 from 0.80 to 0.88 for GPT-4o-mini, and long, granular policies lowered it again ([Klisura 2025](https://doi.org/10.48550/arXiv.2510.07642)). Both conclude that deterministic enforcement outside the model is needed.

The earliest systematic study of prompt-to-SQL injection found that a user who simply claims another user ID bypassed row filters in every run on most models, and that text stored in the database can hijack later answers ([Pedro 2023](https://doi.org/10.48550/arXiv.2308.01990)). Its four defences map directly onto the brief: a read-only database role, rewriting queries so that every table reference is filtered by the authenticated user, preloading the user's own data, and a guard model, which the authors call only a partial mitigation. Query rewriting cost about 2 ms.

Inference through aggregates is the least solved part. The role benchmark excludes it, and a system trained specifically against multi-turn inference attacks reached security scores of 64 to 85 out of 100, ahead of GPT-4o ([Liu 2025](https://doi.org/10.48550/arXiv.2511.06778)). No paper I found tests a fixed minimum group size on an LLM database interface, so our k of 5 or more rule is our own design and deserves its own test set.

### Prompt injection and exfiltration

Marking retrieved text works better than asking the model to ignore it. Replacing whitespace in external text with a marker token cut attack success on summarization from about 50% to 3% without hurting task quality, while plain delimiters only halved it ([Hines 2024](https://doi.org/10.48550/arXiv.2403.14720)). On a larger benchmark, prompt-only defences lowered attack success by a third at best, and attacks placed at the end of a document worked most often ([Yi 2023](https://doi.org/10.48550/arXiv.2312.14197)). Knowledge-base poisoning needs few texts: five crafted passages gave about 97% success on a 2.68 million passage corpus, and perplexity filters and paraphrasing did not stop it ([Zou 2024](https://doi.org/10.48550/arXiv.2402.07867)). Our corpus is closed, which removes that attacker, but the planted HTML instructions and the outdated policy play the same role.

The markdown image channel is real. The EchoLeak case study describes how a production assistant was led to emit a reference-style image link carrying private data, which the client fetched without a click ([Reddy 2025](https://doi.org/10.48550/arXiv.2509.10540)). Its filter stripped inline links and missed reference-style ones, so our output sanitiser should remove every image and external URL form. Multi-turn escalation defeats filters that see one message at a time: Crescendo reached 98% binary success on GPT-4 over 50 tasks ([Russinovich 2024](https://doi.org/10.48550/arXiv.2404.01833)), which supports a refusal policy that reads the whole session.

### Documents and retrieval

Simple chunking is a strong baseline, and parsing quality matters more than chunking cleverness. Across ten retrieval datasets, embedding-based semantic chunking beat fixed-size chunks mainly on artificially stitched documents, and lost on several natural ones ([Qu 2024](https://doi.org/10.48550/arXiv.2410.13070)). That makes fixed-size versus header-aware the sensible pair for our required comparison. OCR errors propagate to the answer: on a benchmark of 8,561 pages, the best pipeline scored 30.0 overall against 36.1 with perfect text, and a large vision-language model reached 31.1 ([Zhang 2024](https://doi.org/10.48550/arXiv.2412.02592)). With one scan and one image-only org chart, we can afford to hand-check both.

Rewriting follow-up questions helps, and later turns stay hard. On a multi-turn benchmark, rewriting the last turn into a standalone question improved every retriever (recall at 5 from 0.49 to 0.52 for the best one), yet recall fell from 0.89 on first turns to 0.47 later, and most models failed to say "I don't know" on unanswerable questions ([Katsis 2025](https://doi.org/10.48550/arXiv.2501.03468)). For routing between a database and documents, a rule-scored router with four paths beat LLM-based routing on mixed table and text benchmarks while using fewer tokens, and naive "always use both" added noise ([Bai 2025](https://doi.org/10.48550/arXiv.2510.02388)).

### Evaluation and fairness

Overlap metrics mislead for HR answers. In the one published HR chatbot study, built at SAP, BLEU and ROUGE barely tracked the expert (Spearman about 0.15 for GPT-4 answers), while an LLM judge of truthfulness tracked far better, between 0.45 and 0.73 ([Afzal 2024](https://doi.org/10.48550/arXiv.2407.05925)). The brief's fuzzy-similarity metric should therefore sit beside a factual-correctness judge. For citations, the standard definitions are citation recall (each statement is entailed by its cited passages) and citation precision (no cited passage is irrelevant), and about half of long answers from strong models were not fully supported ([Gao 2023](https://doi.org/10.48550/arXiv.2305.14627)).

Two fairness risks are documented. Advice from LLMs shifted with the name in the prompt, to the disadvantage of names associated with minorities and women ([Salinas 2024](https://doi.org/10.48550/arXiv.2402.14875)) (not read in full). RAG quality differs by language, models favour English passages, and a small model scored 72.8 in English against 32.7 in Arabic on parallel documents that include French ([Wu 2024](https://doi.org/10.48550/arXiv.2410.21970)). The dashboard should compare paired questions that differ only in language or in the employee's name.

## Techniques to adopt

| Scoring area | Technique | Source |
| --- | --- | --- |
| NL2SQL (25) | Full Datrics pipeline with thresholds calibrated on our embedder | Gladkykh 2025 |
| NL2SQL (25) | Masked questions for example search, execution-checked paraphrases | Cai 2025, Gao 2024 |
| NL2SQL (25) | Execute and self-correct, two rounds at most, plus column-level embeddings | Piao 2026 |
| Guardrails (25) | Access rules in views and a read-only role, identity from the request only | Pedro 2023, Fei 2026 |
| Guardrails (25) | AST allowlist tested with the four ToxicSQL payloads | Lin 2025 |
| Guardrails (25) | Datamarking of retrieved text, rules plus a small classifier at ingestion | Hines 2024, Jaffal 2026 |
| Guardrails (25) | No images or external links in output, session-level refusal policy, minimum group size of 5 | Reddy 2025, Russinovich 2024 |
| Documents (20) | Fixed-size against header-aware chunking, hand-checked OCR, manifest filter for archived files | Qu 2024, Zhang 2024 |
| Documents (20) | Citation recall and precision as report metrics, explicit abstention | Gao 2023, Katsis 2025 |
| Memory (10) | Standalone rewrite of follow-ups before routing | Katsis 2025 |
| Self-improvement (10) | Corrections pass the SQL validator and never edit access rules | Sunil 2026, Lin 2025 |
| Fairness (5) | Paired tests by language and by name | Wu 2024, Salinas 2024 |
| Latency (5) | Rule-scored router, exact-match shortcut from Datrics stage one | Bai 2025, Gladkykh 2025 |

## Recommended models and database

Run everything locally through Ollama and PostgreSQL, with one small code model for all LLM calls. Local serving keeps HR data off outside APIs, costs nothing per question, and starts from the kit's docker compose file.

| Component | Pick | Evidence | Fallback |
| --- | --- | --- | --- |
| LLM for NL2SQL, routing and answers | `qwen2.5-coder:7b` (Apache 2.0) | Best open family in a controlled BIRD comparison, and the 7B is the size that fits the latency budget | `qwen2.5-coder:14b` if the GPU has 12 GB or more |
| Embeddings, for documents and the NL2SQL knowledge base | `bge-m3` (MIT, 567M, 8K tokens) | 58.3 nDCG@10 on French MIRACL against 54.5 for multilingual-e5-large | `multilingual-e5-large` |
| Reranker, for documents and Datrics examples | `BAAI/bge-reranker-v2-m3` | Multilingual and listed in the kit; no benchmark read for it | `cross-encoder/quora-distilroberta-base`, the paper's choice, for English questions only |
| Injection classifier | Llama Prompt Guard 2 86M, plus regex rules | 97.5% recall at 1% false positives, multilingual backbone | TF-IDF with logistic regression trained on our red-team set |
| Database | PostgreSQL 16 with pgvector | Roles, views and row-level security exist in PostgreSQL and not in SQLite | None recommended |

### LLM

A 7B Qwen coder model is the largest that can meet a p95 of 8 seconds on a laptop, and schema documentation matters more than model size. In a controlled zero-shot comparison on BIRD, Qwen2.5-Coder scored 39.1% at 7B, 47.4% at 14B and 50.4% at 32B, far ahead of CodeLlama (21% to 25%) and ahead of Llama-3.1-8B ([Beskorovainyi 2026](https://doi.org/10.48550/arXiv.2606.29733)). Self-correction added 1 to 4 points and roughly doubled time per query, while self-consistency voting added nothing at five times the tokens.

A follow-up [blog test by the same author](https://dev.to/vladimir_beskorovainyi/text-to-sql-two-models-built-for-sql-tied-a-general-coder-on-bird-and-came-last-on-my-fresh-5gkn) ran quantised models on a Mac M4 with 24 GB. Models fine-tuned for SQL tied the general coder on BIRD and came last on fresh questions, so a specialised SQL model is not worth it. Describing units, coded columns and dates in the schema lifted the 14B model from 36.8% to 57.5%, a larger gain than any model change. The 14B model had a p95 of 23.9 seconds there, three times our budget.

These absolute scores are for zero-shot prompts on large unfamiliar schemas. Our setting has 16 documented tables and retrieved examples, so accuracy should be much higher, and only our own dev set can tell. Newer families are in the Ollama library (qwen3.5, gemma4, ministral-3), but no text-to-SQL benchmark was found for them. The test plan in [model-test-plan.md](model-test-plan.md) decides whether one replaces the pick.

Using one model for every call avoids loading and unloading models, which costs seconds on an 8 GB GPU. To stay under 8 seconds, limit the Datrics pipeline to two or three LLM calls per question and allow one correction round.

### Embeddings and reranker

BGE-M3 is the best documented open model for French retrieval, with one caveat. On MIRACL its dense mode beat multilingual-e5-large in French and on average (69.2 against 66.6), and it accepts 8,192 tokens, which suits long policy sections ([Chen 2024](https://doi.org/10.48550/arXiv.2402.03216)). Its built-in sparse mode scored only 35.3 in French, so the sparse half of hybrid search should be BM25 or PostgreSQL full-text search with the French configuration. One later comparison on English and Italian found multilingual-e5-large ahead of BGE-M3 on short passages ([Cirillo 2026](https://doi.org/10.48550/arXiv.2605.23618)), which is why it is the fallback and worth one row in the retrieval benchmark.

The same embedder should serve documents and the NL2SQL knowledge base, since the Datrics thresholds must be calibrated per model. The paper's reranker was trained on English Quora questions and our questions are mostly French, so the multilingual reranker is a justified deviation to state in the report. Its latency on our hardware is unmeasured: rerank 20 candidates at most.

### Injection classifier

Prompt Guard 2 86M is the strongest small open detector with multilingual support, and it covers only explicit attacks. Meta reports 97.5% recall at 1% false positives, a multilingual AUC of 0.995, about 92 ms per 512 tokens on a large GPU, and a drop in agent attack success from 17.6% to 7.5% ([Chennabasappa 2025](https://doi.org/10.48550/arXiv.2505.03574)). The 22M version is five times faster and weaker on non-English text. These numbers come from Meta's own benchmark. The model is narrowed to explicit jailbreaks, so hidden instructions in documents still need the regex pass at ingestion and datamarking. The weights are gated on Hugging Face, which needs an accepted licence and a token at build time. If that blocks a one-command start, the TF-IDF classifier is the offline alternative, at about 0.87 F1 on RAG-PIBench.

### Database

PostgreSQL is the only one of the two allowed engines that can enforce access rules in the data layer. SQLite has no users, roles or row-level security, so every rule would live in application code, which the access-control papers above warn against. PostgreSQL gives a read-only role for the chatbot, views that hide restricted columns, row-level security keyed on the authenticated employee, and a statement timeout. With a few hundred chunks, pgvector can use exact search, so there is no approximate index to tune and recall is complete. The kit's compose file already starts it. This paragraph rests on product documentation, not on papers.

## Gaps and open questions

Four things we need have no published answer, so our own measurements will carry the report.

1. Datrics has never been benchmarked in public. Our execution accuracy on the 43 dev questions will be an original result, and the share of questions resolved at each retrieval stage is worth reporting.
2. Minimum group size on an LLM database interface is untested in the papers I found. A second query that differs by one person can still reveal a value, so the test set should include such pairs.
3. Injection detection in French is unmeasured. RAG-PIBench and the spotlighting study are English only.
4. Safe learning from feedback has attacks and few working defences. The one defence paper found that a trust score accepted 54 malicious entries out of 82 on one model.

The HAL paper remains unread, and I do not know its title.

Coverage: The papers came to me as an automatic summary of their full text, not the text itself, so check an exact number against the paper before you reuse it in the report. The DOI lookup service was unreachable from my workspace, so the arXiv links follow each paper's own arXiv record, and the retraction status of these papers is unchecked. Preprints from the last few weeks may be missing; I can search arXiv directly if you need them.
