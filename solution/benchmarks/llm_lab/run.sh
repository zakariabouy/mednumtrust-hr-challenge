#!/usr/bin/env bash
# Runs the lab arms of PROTOCOL.md one after another (never in parallel: they share Ollama and the timings).
#   cd solution && bash benchmarks/llm_lab/run.sh e2      # small model for the short calls
#   cd solution && bash benchmarks/llm_lab/run.sh e1      # SQL model
#   cd solution && bash benchmarks/llm_lab/run.sh e2-rewrite   # rewrite stage of E2 alone, A B A
# An arm differs from the baseline only by LLM_MODEL. Order A B A (E2) and A B C A (E1): the baseline runs twice,
# first and last, so drift during the session shows up as baseline flips instead of a fake difference.
set -u
cd "$(dirname "$0")/../.."
PY=${PY:-../.venv/bin/python}
OUT=benchmarks/results/llm_lab
mkdir -p "$OUT"
export RERANKER_ENABLED=0 HF_HUB_OFFLINE=1   # shipped config

warm() {   # load the model before anything is timed, log what is resident and what the model is
  curl -s http://localhost:11434/api/generate -d "{\"model\": \"$1\", \"prompt\": \"ok\", \"options\": {\"num_predict\": 1}}" > /dev/null
  echo "=== $(date -u +%H:%M:%S) UTC  arm $2: $1"
  ollama show "$1" | grep -iE "^\s+(parameters|quantization)" | tr -s ' '
  ollama ps
}

e2_arm() {
  warm "$1" "$2"
  LLM_MODEL=$1 $PY -m benchmarks.router_eval --label "lab-$2" --out "$OUT/e2_router_$2.json"
  LLM_MODEL=$1 $PY -m benchmarks.rewrite_eval --out "$OUT/e2_rewrite_$2.json"
  LLM_MODEL=$1 $PY -m benchmarks.guardrail_eval --llm --out "$OUT/e2_judge_$2.json"
}

e1_arm() {
  warm "$1" "$2"
  LLM_MODEL=$1 $PY -m benchmarks.nl2sql_eval --questions benchmarks/datasets/nl2sql_heldout.jsonl --tag "lab-e1-heldout-$2" \
    && mv "benchmarks/results/nl2sql_eval_lab-e1-heldout-$2.json" "$OUT/e1_heldout_$2.json"
  LLM_MODEL=$1 $PY -m benchmarks.nl2sql_eval --tag "lab-e1-dev-$2" \
    && mv "benchmarks/results/nl2sql_eval_lab-e1-dev-$2.json" "$OUT/e1_dev_$2.json"
}

e2_rewrite_arm() {   # rewrite stage alone: its first E2 pass lost two per-item files to a bug in the new --out option
  warm "$1" "$2"
  LLM_MODEL=$1 $PY -m benchmarks.rewrite_eval --out "$OUT/e2_rewrite_$2.json"
}

case "${1:-}" in
  e2) e2_arm qwen2.5:7b base1; e2_arm qwen2.5:1.5b small; e2_arm qwen2.5:7b base2 ;;
  e2-rewrite) e2_rewrite_arm qwen2.5:7b base1; e2_rewrite_arm qwen2.5:1.5b small; e2_rewrite_arm qwen2.5:7b base2 ;;
  e1) e1_arm qwen2.5:7b base1; e1_arm qwen2.5-coder:7b coder; e1_arm llama3.1:8b llama; e1_arm qwen2.5:7b base2 ;;
  *) echo "usage: run.sh e2|e1|e2-rewrite"; exit 2 ;;
esac
echo "=== $(date -u +%H:%M:%S) UTC done $1"
