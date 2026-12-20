"""One shared way to save a benchmark number, so every figure in the report traces back to a row.

    from benchmarks.record import record        # run from solution/
    record("chunking", "header_aware", "BAAI/bge-m3", "recall@5", 0.82, dataset="retrieval_gold_v1", n=60)

Appends to solution/benchmarks/results/<stage>.csv (tracked in git) with the date, who ran it and the commit.
Stages used in the report: ingestion_pdf, ingestion_html, chunking, tables, nl2sql_kb, nl2sql_retrieval,
nl2sql_generation, retrieval, reformulation, generation, guardrails, memory, monitoring.
Never put restricted data (employee_private, app_config rows) in `notes`.
"""
from __future__ import annotations

import csv
import re
import subprocess
from datetime import datetime
from pathlib import Path

RESULTS = Path(__file__).resolve().parent / "results"
ROOT = RESULTS.parents[2]
FIELDS = ["date", "who", "commit", "stage", "component", "model", "dataset", "metric", "value", "n", "notes"]


def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        return ""


def record(stage: str, component: str, model: str, metric: str, value: float, dataset: str,
           n: int | None = None, notes: str = "") -> Path:
    if not re.fullmatch(r"[a-z0-9_]+", stage):
        raise ValueError("stage must be snake_case, e.g. 'chunking' or 'nl2sql_generation'")
    commit = _git("rev-parse", "--short", "HEAD") + ("-dirty" if _git("status", "--porcelain") else "")
    row = {"date": datetime.now().isoformat(timespec="seconds"), "who": _git("config", "user.name"),
           "commit": commit, "stage": stage, "component": component, "model": model, "dataset": dataset,
           "metric": metric, "value": value, "n": "" if n is None else n, "notes": notes}
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"{stage}.csv"
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)
    return path
