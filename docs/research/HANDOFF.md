# Handoff — Adam's side (19 Dec, 20:30)

Full handover of this side for Zakaria: `docs/research/HANDOFF_ADAM_SIDE.md` (his: `HANDOFF_ZAKARIA_SIDE.md`).

Read this first, then `docs/research/build-journal.md` (every step, numbers, errors) and `CONTRIBUTING.md`.

## Where we are
- main holds everything up to PR #31 (long-term memory, merged without review at Adam's request; it touches
  `solution/api/orchestrator.py` and `solution/db/roles.sql`, so tell Zakaria).
- Dev harness **98.55 / 100** with PR #31, 0 leaks, 0 unsafe SQL, p95 8.4 s
  (`results/20261219-201755_full-v5-preferences`); Zakaria's main: 98.65. Only HYB-001 fails. The 43 public dev
  questions only: the jury's test set is hidden.
- Fairness probe 100 % (156/156), memory check 24/24.
- Freeze: Sat 20 Dec 06:00. Report due 10:00.

## Team split
- Zakaria (`zakariabouy`): API / orchestrator, NL2SQL, guardrails, feedback learning (done, PR #20).
- Adam (`adam04-D`): ingestion, RAG (retrieval, router, generation), memory, monitoring.

## Rules (keep)
- Commits and PRs: short one-line conventional messages.
- Append a build-journal entry after every finished step, in the same PR, plus a score timeline row when the
  harness ran.
- Squash-merge PRs directly, without waiting for review (Adam's instruction, 19 Dec), and tell Zakaria about changes in his folders.
- Never edit `data/`, `eval/`, `tools/`, `scripts/`, `infra/`, `docs/CHALLENGE_BRIEF.md`, `docs/REPORT_TEMPLATE.md`.
- Never commit `.env`, secrets, or `employee_private` / `app_config` data. Never push to the fork.

## How to run (from `solution/`, venv at `../.venv`, native Ollama via brew)
```bash
HF_HUB_OFFLINE=1 ../.venv/bin/uvicorn api.main:app --port 8000          # API
../.venv/bin/streamlit run monitoring/dashboard.py                      # dashboard :8501
HF_HUB_OFFLINE=1 ../.venv/bin/python -m benchmarks.run_eval --label <name> --note "<why>"   # harness (~5 min)
HF_HUB_OFFLINE=1 ../.venv/bin/python -m benchmarks.fairness_eval --label <name>             # probe (~10 min)
../.venv/bin/python -m monitoring.evals                                 # import runs into the dashboard
```
If the KB looks stale: empty the `kb.*` tables, then `python -m db.bootstrap` (the seed loads only into an empty schema).

## Next (in order)
1. **Latency**: p95 8.4–10 s around the 8 s limit. Ideas: skip the model judge when the rules already decide,
   skip rerank when dense is confident. Coordinate with Zakaria (judge and orchestrator are his).
2. Report: all of Adam's sections are written (§1, §3, §4, §9, §10 figures, §13 screenshots, PRs 33–34).
   If the code changes again, retake the screenshots with Playwright on the installed Chrome (`channel="chrome"`).
3. Ask Zakaria to log `prompt_tokens` / `completion_tokens` in `app.interactions` (cost panel).
4. Small open items: HYB-001 seniority days; router sends "transport à Lyon" to clarify; job family not used;
   Paris hotel answer leads with the Tunis ceiling.
