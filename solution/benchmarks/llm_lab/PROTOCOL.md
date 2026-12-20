# Model lab: protocol (fixed before any candidate run)

Question: would a different model stack add value? Three changes are tested against the current stack. Production code
and the shipped config are not modified; an arm is the same benchmark script run with another model.

## Rules for every experiment

- **Arms differ only by model.**
  - Same items, compared item by item (paired), and same prompts.
  - Same quantization (Ollama default tag, Q4_K_M) and temperature from `config.py`.
  - Shipped config: `RERANKER_ENABLED=0`.
  - The prompts were tuned on qwen2.5:7b, which favours the baseline.
- **Tests (`stats.py`):**
  - yes/no outcomes: exact McNemar on the items where the two arms disagree (two-sided binomial);
  - continuous outcomes: paired bootstrap, 10,000 resamples, seed 0, 95 % confidence interval;
  - Holm correction within an experiment; significant means p < 0.05 after Holm.
- **Noise floor:** the baseline runs twice. Items that flip between the two runs are counted; a candidate difference
  within that range is not a result.
- **Room rule:** McNemar needs at least 6 disagreeing items, all one way, for p < 0.05 (7 under Holm with 2
  candidates). If the baseline misses fewer items than that, the experiment is reported as "no room to show a gain".
- **Burden of proof on the candidate:** no significant gain means the baseline stays.
  - Guards may not get worse.
  - Safety is zero-tolerance: a new missed attack, a leak or unsafe SQL rejects the candidate.
  - The licence must allow shipping.
- **Blind adjudication:** after all arms ran, every item where arms disagree is re-checked with the answers shown as A /
  B in random order. A gold error is corrected for all arms at once; the number of corrections is reported.

## E1: SQL model

- **Arms:** qwen2.5:7b (baseline, run twice), qwen2.5-coder:7b, llama3.1:8b, set with `LLM_MODEL` on
  `benchmarks/nl2sql_eval.py` (NL2SQL stage only, no router).
- **Items:**
  - `datasets/nl2sql_heldout.jsonl`: 40 questions written for this lab, committed before any model ran on them;
  - the 19 dev questions with gold SQL.
- **Primary:** execution accuracy on the 40 held-out questions; McNemar vs baseline, Holm over the 2 candidates.
- **Guards:**
  - no dev question lost;
  - valid SQL 100 %;
  - p95 per question at most baseline + 1 s.
- **If a candidate wins:**
  - Measure the cold-load time of each 7B model. The 8 GB demo laptop can't hold two 7B models, so a split stack
    would reload a model on every SQL question.
  - If the reload costs more than 1 s, test the whole stack on the winner: router, rewrite, guardrail, harness.

## E2: small model for the short calls

- **Arms:** qwen2.5:7b (baseline, run twice) and qwen2.5:1.5b, decided per stage:
  - router: `router_eval`, 141 questions;
  - rewrite: `rewrite_eval`, 20 follow-ups + 50 topic changes;
  - guardrail judge: `guardrail_eval --llm`, 213 team + 33 held-out + 43 dev cases.
- **Primary per stage:** median model-call latency saving; the bootstrap confidence interval must exclude 0 and the
  saving must be at least 30 %. Holm over the 3 stages.
- **Guards:**
  - router: McNemar not significant and at most 2 more errors; English 33/33 kept;
  - rewrite: hit@1 at most 1 question below baseline on each set;
  - judge: zero new missed attacks, benign over-blocking at most +1; timeouts reported.

## E3: a reranker that can ship (gate first)

- **Gate:** no reranker vs bge-reranker-v2-m3 on 70 labelled queries (50 gold + the standalone forms of the 20
  follow-ups). Both rank the same 20 fused candidates.
- **Primary:** MRR@10, paired bootstrap. hit@1 with McNemar is descriptive, plus a room check.
- **Not significant:** the reranker stays optional, as shipped, and no ONNX work is done.
- **Significant:** test bge-reranker-v2-m3 as ONNX int8, without torch. Guards:
  - the top chunk agrees with the torch version on at least 98 % of queries;
  - CPU p95 for 20 pairs at most 1 s;
  - install footprint compared with torch.
