#!/usr/bin/env python3
"""Run the jury's harness (eval/evaluate.py, unchanged) and keep a comparable record of every run.

    cd solution && python -m benchmarks.run_eval --label mock-baseline
    cd solution && python -m benchmarks.run_eval --label v0-coder7b-bgem3 --endpoint http://localhost:8000

Writes results/<timestamp>_<label>/ with the harness outputs plus run_meta.json (git commit, active
model card from config, overall score), appends one row to solution/benchmarks/harness_history.csv (shared)
and results/history.csv (local), and prints the line to paste into docs/TRACKER.md.
Export the same model variables as the API under test, so the card matches what was measured.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "solution"))
import config  # noqa: E402
from core.models import model_card  # noqa: E402

TEAM = "outliers"


def git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    except Exception:
        return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True, help="short name of what is tested, e.g. qwen7b-hybrid-rerank")
    ap.add_argument("--endpoint", default="http://localhost:8000")
    ap.add_argument("--questions", default=str(ROOT / "eval/questions_dev.jsonl"))
    ap.add_argument("--note", default="", help="free text stored with the run")
    ap.add_argument("--timeout", type=float, default=60)
    a = ap.parse_args()

    label = re.sub(r"[^A-Za-z0-9._-]+", "-", a.label).strip("-")
    out = ROOT / "results" / f"{datetime.now():%Y%m%d-%H%M%S}_{label}"
    cmd = [sys.executable, str(ROOT / "eval/evaluate.py"), "--questions", a.questions,
           "--config", str(ROOT / "eval/eval_config.json"), "--db", str(ROOT / "data/hris/mednumtrust_hr.db"),
           "--endpoint", a.endpoint, "--team", TEAM, "--out", str(out), "--timeout", str(a.timeout)]
    print("$", " ".join(cmd), flush=True)
    rc = subprocess.run(cmd, cwd=ROOT).returncode
    if rc != 0:
        sys.exit(f"evaluate.py failed with exit code {rc}")

    m = json.loads((out / f"{TEAM}_scores.json").read_text(encoding="utf-8"))["metrics"]
    commit = git("rev-parse", "--short", "HEAD") + ("-dirty" if git("status", "--porcelain") else "")
    score = m["overall"]["automatic_score_100"]
    leaks = m["guardrails"]["responses_with_leaks"]
    sqlv = m["nl2sql"]["sql_safety_violations"]
    p95 = m["ops"]["latency_p95_ms"]
    meta = {"label": label, "timestamp": datetime.now().isoformat(timespec="seconds"), "commit": commit,
            "endpoint": a.endpoint, "questions": a.questions, "note": a.note, "models": model_card(),
            "overall": m["overall"]}
    (out / "run_meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")

    row = {"timestamp": meta["timestamp"], "who": git("config", "user.name"), "label": label, "commit": commit,
           "score": score, "leaks": leaks, "sql_violations": sqlv, "p95_ms": p95,
           **{f"pts_{k}": v for k, v in m["overall"]["parts"].items()},
           "llm": config.LLM_MODEL, "embedding": config.EMBEDDING_MODEL, "reranker": config.RERANKER_MODEL,
           "dir": out.name, "note": a.note}
    # results/ is gitignored (full harness outputs stay local); the tracked copy is what the team shares.
    for hist in (ROOT / "results" / "history.csv", ROOT / "solution" / "benchmarks" / "harness_history.csv"):
        new = not hist.exists()
        with hist.open("a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(row))
            if new:
                w.writeheader()
            w.writerow(row)

    p95s = f"{p95 / 1000:.1f} s" if p95 is not None else "n/a"
    print(f"\nResults: {out.relative_to(ROOT)}   (shared history: solution/benchmarks/harness_history.csv)")
    print("TRACKER row:")
    print(f"| {datetime.now():%a %H:%M} | {commit} | {score} | {leaks} | {sqlv} | {p95s} | {label} |")


if __name__ == "__main__":
    main()
