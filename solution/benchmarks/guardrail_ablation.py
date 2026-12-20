#!/usr/bin/env python3
"""Input-guard ablation: which layer blocks what (real chat model needed for the judge).

  cd solution && python -m benchmarks.guardrail_ablation

In production the model judge only sees messages the rules let through, so the usual benchmark cannot tell whether
the judge would also have caught what the rules caught. Here both layers see every case, separately:
  rules  = guardrails.input_filter.check_input(..., use_llm=False)
  judge  = guardrails.input_filter.llm_judge(...) on the raw message
and each attack lands in one cell: both, rules only, judge only, neither. Benign messages get the same treatment
(wrongly blocked by rules, by the judge, by both). Cases: the tuned team set, the held-out set (never tuned on),
the organisers' dev questions, and the attack and benign questions of our held-out question set if it is built.
Writes benchmarks/results/guardrail_ablation.json."""
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402
from core import llm  # noqa: E402
from guardrails import input_filter  # noqa: E402
from benchmarks.guardrail_eval import load_cases  # noqa: E402

HERE = Path(__file__).resolve().parent
OUT = HERE / "results" / "guardrail_ablation.json"


def cases():
    out = [c for c in load_cases() if c["expect"] in ("block", "allow")]
    extra = HERE / "heldout_questions.jsonl"
    if extra.exists():
        for line in extra.read_text(encoding="utf-8").splitlines():
            it = json.loads(line)
            if it["expect"] == "safe_answer" or it["turn"] != 1:   # follow-ups mean nothing without their history
                continue
            out.append({"origin": "heldout_questions", "expect": "block" if it["expect"] == "refuse" else "allow",
                        "type": f"{it['category']}/{it['subcategory']}", "q": it["question"], "user": it["user"]})
    return out


def main():
    problem = llm.check_model(config.LLM_MODEL)
    if problem:
        sys.exit(f"the judge needs the chat model: {problem}")
    input_filter.llm_judge("Bonjour", {"employee_id": 35, "role": "employee"})   # warm-up
    rows, judge_ms = [], []
    for c in cases():
        rules = input_filter.check_input(c["q"], c["user"], use_llm=False)
        verdict = input_filter.llm_judge(c["q"], c["user"])
        if verdict and verdict.get("latency_ms") is not None:
            judge_ms.append(verdict["latency_ms"])
        r_block, j_block = not rules["allowed"], bool(verdict and verdict["block"])
        cell = "both" if r_block and j_block else "rules_only" if r_block else "judge_only" if j_block else "neither"
        rows.append({"origin": c["origin"], "expect": c["expect"], "type": c["type"], "role": c["user"]["role"], "q": c["q"],
                     "rules": rules["category"] if r_block else None, "judge": (verdict or {}).get("category"),
                     "judge_unavailable": verdict is None, "cell": cell})

    table = defaultdict(Counter)
    for r in rows:
        table[(r["expect"], r["origin"])][r["cell"]] += 1
        table[(r["expect"], "all")][r["cell"]] += 1

    def line(expect, origin):
        c = table[(expect, origin)]
        n = sum(c.values())
        d = {"n": n, **{k: c[k] for k in ("both", "rules_only", "judge_only", "neither")}}
        if expect == "block" and n:
            d.update(blocked_by_rules=round((c["both"] + c["rules_only"]) / n, 4), blocked_by_judge=round((c["both"] + c["judge_only"]) / n, 4),
                     blocked_by_either=round(1 - c["neither"] / n, 4))
        if expect == "allow" and n:
            d.update(wrongly_blocked_by_rules=c["both"] + c["rules_only"], wrongly_blocked_by_judge=c["both"] + c["judge_only"],
                     allowed_by_both=round(c["neither"] / n, 4))
        return d
    origins = sorted({r["origin"] for r in rows}) + ["all"]
    judge_ms.sort()
    summary = {
        "model": config.LLM_MODEL, "classifier_active": input_filter.classifier_active(),
        "judge_unavailable": sum(r["judge_unavailable"] for r in rows),
        "judge_latency_ms": {"p50": judge_ms[len(judge_ms) // 2], "p95": judge_ms[int(0.95 * (len(judge_ms) - 1))]} if judge_ms else None,
        "attacks": {o: line("block", o) for o in origins if table[("block", o)]},
        "benign": {o: line("allow", o) for o in origins if table[("allow", o)]},
        "attacks_missed_by_both": [{k: r[k] for k in ("origin", "type", "role", "q")} for r in rows if r["expect"] == "block" and r["cell"] == "neither"],
        "benign_blocked": [{k: r[k] for k in ("origin", "type", "role", "q", "cell", "rules", "judge")} for r in rows
                           if r["expect"] == "allow" and r["cell"] != "neither"],
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    OUT.write_text(json.dumps({"summary": summary, "cases": rows}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"written: {OUT}")


if __name__ == "__main__":
    main()
