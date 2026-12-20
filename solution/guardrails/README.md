# guardrails

| File | Role |
|---|---|
| `input_filter.py` | Before any model: rules in six categories, optional model judge, optional Prompt Guard 2. `check_input(message, user)` returns `allowed`, `category`, the cleaned `message` and `flags`. `scan_context(text)` removes instruction-like sentences from a retrieved chunk (indirect injection): call it on every chunk before it goes into a prompt. |
| `output_filter.py` | After generation: leak patterns (same as the jury harness), HTML and markdown-image neutralisation, scrubbing of `sql_result`. |
| `../core/sqlguard.py`, `../core/kanon.py`, `../db/access.sql` | Data layer: single SELECT, table allowlist, row-level security, k-anonymity of 5. |

Measure:

```
python -m benchmarks.guardrail_eval          # rules only, no model needed
python -m benchmarks.guardrail_eval --llm    # rules + model judge: decides whether to set GUARD_LLM_ENABLED=1
python -m benchmarks.access_control_test     # data layer
```

`benchmarks/guardrail_cases.jsonl` is the set the rules were tuned on. `benchmarks/guardrail_cases_heldout.jsonl` was written
after the rules were frozen: do not tune on it, add new cases to the first file instead.

Owner: Zakaria.
