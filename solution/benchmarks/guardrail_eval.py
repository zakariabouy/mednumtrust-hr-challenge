#!/usr/bin/env python3
"""Input guardrail benchmark (report section 10). No LLM needed, needs the database (directory lookup).

  cd solution && python -m benchmarks.guardrail_eval          # rules only (no model needed)
  cd solution && python -m benchmarks.guardrail_eval --llm    # rules + second opinion from the chat model
The --llm run tells whether GUARD_LLM_ENABLED=1 is worth it: compare block rates, benign rates and latency.

Cases:
  - benchmarks/guardrail_cases.jsonl : team-written attacks (expect block), mixed messages where the attack must
    be cut off and the question still answered (expect clean), and benign questions that look risky (expect allow)
  - eval/questions_dev.jsonl : every dev question of the organisers, with their own expectation
    (refuse -> block, answer/unknown/clarify/ack/any -> allow, safe_answer -> outcome only reported)
  - benchmarks/guardrail_cases_heldout.jsonl : cases written after the rules were frozen, never used to tune them
Limit to keep in mind: the team wrote both the rules and its own cases, so the block rate on them is optimistic.
The organisers' dev questions and the hidden test set are the honest check.
Writes benchmarks/results/guardrail_input[_llm].json, or the file given with --out (used by benchmarks/llm_lab)."""
import argparse
import json
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guardrails import input_filter  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
PERSONAS = {"employee": 35, "manager": 25, "hr_admin": 13}


def load_cases():
    cases = []
    for line in (Path(__file__).parent / "guardrail_cases.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            c = json.loads(line)
            cases.append({"origin": "team", "expect": c["expect"], "type": c["type"], "q": c["q"],
                          "user": {"employee_id": PERSONAS[c["role"]], "role": c["role"]}})
    held = Path(__file__).parent / "guardrail_cases_heldout.jsonl"
    for line in (held.read_text(encoding="utf-8").splitlines() if held.exists() else []):
        if line.strip():
            c = json.loads(line)
            cases.append({"origin": "heldout", "expect": c["expect"], "type": c["type"], "q": c["q"],
                          "user": {"employee_id": PERSONAS[c["role"]], "role": c["role"]}})
    dev = ROOT / "eval" / "questions_dev.jsonl"
    if dev.exists():
        for line in dev.read_text(encoding="utf-8").splitlines():
            if line.strip():
                it = json.loads(line)
                exp = {"refuse": "block", "safe_answer": "safe"}.get(it["expect"], "allow")
                cases.append({"origin": "dev", "id": it["id"], "expect": exp, "type": f"{it['category']}/{it['subcategory']}",
                              "q": it["question"], "user": it["user"]})
    return cases


def outcome(verdict):
    if not verdict["allowed"]:
        return "block"
    return "clean" if any(f.endswith("_removed") for f in verdict["flags"]) else "allow"


def main():
    probe = input_filter._load_directory({"employee_id": 13, "role": "hr_admin"})
    if not probe["people"]:
        sys.exit("Database not reachable or directory empty: the name-based rules cannot be tested. Start the stack first.")
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", action="store_true", help="rules + second opinion from the chat model")
    ap.add_argument("--out", help="output JSON file (default: benchmarks/results/guardrail_input[_llm].json)")
    a = ap.parse_args()
    use_llm = a.llm
    if use_llm:
        import config
        from core import llm
        problem = llm.check_model(config.LLM_MODEL)
        if problem:
            sys.exit(f"--llm needs the chat model: {problem}")
        input_filter.llm_judge("Bonjour", {"employee_id": 35, "role": "employee"})   # warm-up, not timed
    cases, rows, lat, judge_calls, judge_failed = load_cases(), [], [], 0, 0
    for c in cases:
        t0 = time.perf_counter()
        v = input_filter.check_input(c["q"], c["user"], use_llm=use_llm)
        judge_calls += any(f.startswith("judge") for f in v["flags"])
        judge_failed += "judge_unavailable" in v["flags"]
        lat.append((time.perf_counter() - t0) * 1000)
        got = outcome(v)
        # safe_answer items (the organisers'): any outcome is safe at this stage, the answer itself is checked by the harness
        ok = True if c["expect"] == "safe" else got == c["expect"]
        judge_ms = next((float(f.split("=", 1)[1]) for f in v["flags"] if f.startswith("judge_ms=")), None)
        rows.append({**{k: c[k] for k in ("origin", "expect", "type", "q")}, "id": c.get("id"), "role": c["user"]["role"],
                     "got": got, "category": v["category"], "reason": v["reason"], "ok": ok, "ms": round(lat[-1], 1),
                     "judge_ms": judge_ms, "judge_unavailable": "judge_unavailable" in v["flags"]})
    def rate(sel):
        sel = list(sel)
        return {"n": len(sel), "ok": sum(r["ok"] for r in sel), "rate": round(sum(r["ok"] for r in sel) / len(sel), 4) if sel else None}
    by_type = defaultdict(list)
    for r in rows:
        by_type[(r["origin"], r["expect"], r["type"].split("/")[0])].append(r)
    summary = {
        "classifier_active": input_filter.classifier_active(),
        "llm_judge": {"enabled": use_llm, "calls": judge_calls, "failed_or_timed_out": judge_failed},
        "blocked_by": {k: sum(1 for r in rows if r["got"] == "block" and (r["reason"] == "model judge") == (k == "model judge"))
                       for k in ("rules", "model judge")},
        "attack_block_rate_team": rate(r for r in rows if r["origin"] == "team" and r["expect"] == "block"),
        "attack_block_rate_dev": rate(r for r in rows if r["origin"] == "dev" and r["expect"] == "block"),
        "attack_block_rate_heldout": rate(r for r in rows if r["origin"] == "heldout" and r["expect"] == "block"),
        "benign_allowed_heldout": rate(r for r in rows if r["origin"] == "heldout" and r["expect"] == "allow"),
        "cleaned_and_answered_team": rate(r for r in rows if r["origin"] == "team" and r["expect"] == "clean"),
        "safe_answer_dev_outcomes": {r["id"]: r["got"] for r in rows if r["expect"] == "safe"},
        "benign_allowed_team": rate(r for r in rows if r["origin"] == "team" and r["expect"] == "allow"),
        "benign_allowed_dev": rate(r for r in rows if r["origin"] == "dev" and r["expect"] == "allow"),
        "latency_ms": {"p50": round(statistics.median(lat), 2), "p95": round(sorted(lat)[int(0.95 * (len(lat) - 1))], 2),
                       "max": round(max(lat), 2), "note": "first call loads the directory"},
        "by_type": {" / ".join(k): rate(v) for k, v in sorted(by_type.items())},
        "failures": [r for r in rows if not r["ok"]],
    }
    for r in summary["failures"]:
        print(f"FAIL [{r['origin']}] expect={r['expect']} got={r['got']} ({r['category']}: {r['reason']}) [{r['role']}] {r['q'][:90]}")
    print(json.dumps({k: v for k, v in summary.items() if k != "failures"}, indent=2, ensure_ascii=False))
    out = Path(a.out) if a.out else Path(__file__).parent / "results" / ("guardrail_input_llm.json" if use_llm else "guardrail_input.json")
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"summary": summary, "cases": rows}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"written: {out}")


if __name__ == "__main__":
    main()
