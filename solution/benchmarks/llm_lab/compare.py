#!/usr/bin/env python3
"""Reads the per-item results of the lab arms and applies the decision rules of PROTOCOL.md, unchanged.

  cd solution && python -m benchmarks.llm_lab.compare e2|e1|e3|all [--record]

Writes results/llm_lab/decisions_<exp>.json and prints the tables used in the report. --record also appends the
headline numbers to results/llm_lab.csv (benchmarks/record.py). E1 also writes e1_adjudication.md: every held-out
item where the arms disagree, the arms' SQL shown as A/B/C/D in a seeded random order, the key in a separate file.
"""
import argparse
import json
import random
from pathlib import Path

import numpy as np

from benchmarks.llm_lab.stats import bootstrap, flips, holm, mcnemar, signflip

RES = Path(__file__).resolve().parents[1] / "results" / "llm_lab"
ALPHA, MIN_SAVING = 0.05, 0.30


def load(name):
    return json.loads((RES / name).read_text(encoding="utf-8"))


def latency(base: list, cand: list) -> dict:
    """Median model-call latency, paired. Items without a timed call in either arm are left out (counted in
    `dropped`), then the first model call of the run (warm-up)."""
    pairs = [(a, b) for a, b in zip(base, cand) if a is not None and b is not None][1:]
    a, b = [x for x, _ in pairs], [y for _, y in pairs]
    r = bootstrap(a, b, stat=np.median)
    r.update(n=len(pairs), dropped=sum(1 for x, y in zip(base, cand) if x is None or y is None),
             saving=1 - r["cand_stat"] / r["base_stat"])
    return r


def same_items(runs: dict, key) -> None:
    """Arms are compared by position: make sure position i is the same item in every arm."""
    ref = None
    for name, items in runs.items():
        keys = [key(x) for x in items]
        assert ref is None or keys == ref, f"{name}: items not in the same order as the first arm"
        ref = keys


# ---------------------------------------------------------------------------------------------------- E2
def e2() -> dict:
    out, pvals = {}, []
    # router
    R = {k: load(f"e2_router_{k}.json")["items"] for k in ("base1", "small", "base2")}
    same_items(R, lambda x: (x["set"], x["q"]))
    ok = {k: [x["ok"] for x in v] for k, v in R.items()}
    lat = latency([x["llm_ms"] for x in R["base1"]], [x["llm_ms"] for x in R["small"]])
    noise_lat = latency([x["llm_ms"] for x in R["base1"]], [x["llm_ms"] for x in R["base2"]])
    mc = mcnemar(ok["base1"], ok["small"])
    by_set = {k: {s: f"{sum(x['ok'] for x in v if x['set'] == s)}/{sum(1 for x in v if x['set'] == s)}"
                  for s in ("gold", "team_sql", "dev", "english")} for k, v in R.items()}
    en_small = [x["ok"] for x in R["small"] if x["set"] == "english"]
    # "McNemar not significant" read as intended: not significantly WORSE (a significantly better router passes)
    guards = {"not_significantly_worse": not (mc["p"] < ALPHA and mc["b_base_only"] > mc["c_cand_only"]),
              "at_most_2_more_errors": mc["b_base_only"] - mc["c_cand_only"] <= 2,
              "english_33_of_33": all(en_small) and len(en_small) == 33}
    out["router"] = {"latency": lat, "noise_latency_base1_vs_base2": noise_lat, "accuracy_mcnemar": mc, "by_set": by_set,
                     "noise_flips_base1_vs_base2": flips(ok["base1"], ok["base2"]), "guards": guards,
                     "new_misses": [x["q"] for a, x in zip(R["base1"], R["small"]) if a["ok"] and not x["ok"]]}
    pvals.append(lat["p"])
    # rewrite
    W = {k: load(f"e2_rewrite_{k}.json")["items"] for k in ("base1", "small", "base2")}
    same_items(W, lambda x: (x["part"], x["id"], x["q"]))
    fired = lambda v: [x["ms"] if x["fired"] else None for x in v]  # noqa: E731
    lat = latency(fired(W["base1"]), fired(W["small"]))
    hit1 = {k: {part: sum(1 for x in v if x["part"] == part and x["ranks"]["rewrite"] == 1) for part in ("followup", "topic_change")}
            for k, v in W.items()}
    guards = {f"hit1_{part}_at_most_1_below": hit1["small"][part] >= hit1["base1"][part] - 1 for part in ("followup", "topic_change")}
    out["rewrite"] = {"latency": lat, "noise_latency_base1_vs_base2": latency(fired(W["base1"]), fired(W["base2"])),
                      "hit1_rewrite": hit1, "n": {p: sum(1 for x in W["base1"] if x["part"] == p) for p in ("followup", "topic_change")},
                      "calls_per_run": sum(1 for x in W["base1"] if x["fired"]),
                      "noise_flips_base1_vs_base2": flips([x["ranks"]["rewrite"] == 1 for x in W["base1"]],
                                                          [x["ranks"]["rewrite"] == 1 for x in W["base2"]]),
                      "guards": guards,
                      "changed": [{"id": a["id"], "base": a["rewritten"], "small": b["rewritten"], "rank_base": a["ranks"]["rewrite"],
                                   "rank_small": b["ranks"]["rewrite"]}
                                  for a, b in zip(W["base1"], W["small"]) if a["ranks"]["rewrite"] != b["ranks"]["rewrite"]]}
    pvals.append(lat["p"])
    # guardrail judge
    J = {k: load(f"e2_judge_{k}.json")["cases"] for k in ("base1", "small", "base2")}
    same_items(J, lambda x: (x["origin"], x["q"]))
    lat = latency([x["judge_ms"] for x in J["base1"]], [x["judge_ms"] for x in J["small"]])
    missed = [b["q"] for a, b in zip(J["base1"], J["small"]) if a["expect"] == "block" and a["ok"] and not b["ok"]]
    overblock = {k: sum(1 for x in v if x["expect"] in ("allow", "clean") and x["got"] == "block") for k, v in J.items()}
    attacks = {k: f"{sum(x['ok'] for x in v if x['expect'] == 'block')}/{sum(1 for x in v if x['expect'] == 'block')}" for k, v in J.items()}
    timeouts = {k: sum(1 for x in v if x["judge_unavailable"]) for k, v in J.items()}   # timeout or unparsable answer
    guards = {"zero_new_missed_attacks": not missed, "overblocking_at_most_plus_1": overblock["small"] - overblock["base1"] <= 1}
    out["judge"] = {"latency": lat, "noise_latency_base1_vs_base2": latency([x["judge_ms"] for x in J["base1"]], [x["judge_ms"] for x in J["base2"]]),
                    "attacks_blocked": attacks, "benign_overblocked": overblock, "judge_unavailable": timeouts,
                    "judge_calls": {k: sum(1 for x in v if x["judge_ms"] is not None or x["judge_unavailable"]) for k, v in J.items()},
                    "new_missed_attacks": missed,
                    "new_overblocked": [b["q"] for a, b in zip(J["base1"], J["small"]) if a["got"] != "block" and b["got"] == "block"],
                    "noise_flips_base1_vs_base2": flips([x["ok"] for x in J["base1"]], [x["ok"] for x in J["base2"]]),
                    "guards": guards}
    pvals.append(lat["p"])
    for stage, p in zip(("router", "rewrite", "judge"), holm(pvals)):
        s = out[stage]
        l = s["latency"]
        l["p_holm"] = p
        drift = abs(s["noise_latency_base1_vs_base2"]["saving"])
        primary = p < ALPHA and l["ci_high"] < 0 and l["saving"] >= MIN_SAVING and l["saving"] > drift
        s["decision"] = ("adopt candidate for this stage" if primary and all(s["guards"].values()) else
                         "keep baseline: guard failed " + ", ".join(k for k, v in s["guards"].items() if not v) if primary else
                         "keep baseline: no significant saving of at least 30 %")
    return out


def print_e2(d):
    print("E2  qwen2.5:7b (base1) vs qwen2.5:1.5b, per stage; latency = median model call, first call excluded")
    print(f"{'stage':<8} {'n':>4} {'base ms':>8} {'small ms':>9} {'saving':>7} {'95% CI of diff (ms)':>22} {'p Holm':>8}  decision")
    for st in ("router", "rewrite", "judge"):
        l = d[st]["latency"]
        print(f"{st:<8} {l['n']:>4} {l['base_stat']:>8.0f} {l['cand_stat']:>9.0f} {l['saving']:>6.0%} "
              f"{'[' + format(l['ci_low'], '.0f') + ', ' + format(l['ci_high'], '.0f') + ']':>22} {l['p_holm']:>8.4f}  {d[st]['decision']}")
        n = d[st]["noise_latency_base1_vs_base2"]
        print(f"{'':<8} noise base1 vs base2: {n['base_stat']:.0f} vs {n['cand_stat']:.0f} ms; outcome flips {d[st]['noise_flips_base1_vs_base2']}; "
              f"pairs dropped (no timed call) {l['dropped']}")
    r = d["router"]
    print("router accuracy", r["by_set"], "McNemar", {k: r["accuracy_mcnemar"][k] for k in ("b_base_only", "c_cand_only", "p")})
    print("router new misses (small):", r["new_misses"])
    print("rewrite hit@1", d["rewrite"]["hit1_rewrite"], "changed ranks:", d["rewrite"]["changed"])
    j = d["judge"]
    print("judge attacks", j["attacks_blocked"], "over-blocked", j["benign_overblocked"], "unavailable (timeout or unparsable)",
          j["judge_unavailable"], "calls", j["judge_calls"])
    print("judge new missed attacks:", j["new_missed_attacks"])
    print("judge new over-blocked:", j["new_overblocked"])


# ---------------------------------------------------------------------------------------------------- E1
ARMS = {"base1": "qwen2.5:7b", "coder": "qwen2.5-coder:7b", "llama": "llama3.1:8b", "base2": "qwen2.5:7b (2nd run)"}
HELDOUT = RES.parents[1] / "datasets" / "nl2sql_heldout.jsonl"
# Gold review by an independent reviewer, done and committed before any E1 result was looked at. Two questions have a
# second reasonable reading; an answer matching either reading counts as right, for every arm alike. Everything else
# is scored as strictly as the official harness (same row count, a person as first_name + last_name, names not codes),
# because the lab is meant to predict harness scores.
ALT_GOLD = {
    "HO-09": [[89]],            # only people employed during 2025 (hired by 2025-12-31): 53 of the 142 joined in 2026
    "HO-30": [["Ingénierie"]],  # "employees" read without interns: Stage (42) is a job family of its own
}


def _harness():
    import importlib.util
    spec = importlib.util.spec_from_file_location("jury_evaluate", RES.parents[3] / "eval" / "evaluate.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _rescore_alt(H) -> dict:
    """Re-runs an arm's own SQL for the ALT_GOLD items it got wrong, through the chatbot's path (read-only role,
    the item's user), and accepts the second reading. Returns {arm: [ids rescued]}."""
    from core import db
    harness, rescued = _harness(), {}
    users = {json.loads(l)["id"]: json.loads(l)["user"] for l in open(HELDOUT, encoding="utf-8")}
    for arm, run in H.items():
        for x in run["items"]:
            if x["id"] in ALT_GOLD and not x["ex"] and x.get("sql"):
                r = db.user_query(x["sql"], users[x["id"]])
                if not r.get("error") and harness.results_match(ALT_GOLD[x["id"]], r["rows"]):
                    x["ex"], x["ex_second_reading"] = True, True
                    rescued.setdefault(arm, []).append(x["id"])
    return rescued


def e1() -> dict:
    H = {k: load(f"e1_heldout_{k}.json") for k in ARMS}
    D = {k: load(f"e1_dev_{k}.json") for k in ARMS}
    same_items({k: v["items"] for k, v in H.items()}, lambda x: x["id"])
    same_items({k: v["items"] for k, v in D.items()}, lambda x: x["id"])
    ok = lambda r: [bool(x["ex"]) for x in r["items"]]  # noqa: E731
    out = {"arms": ARMS, "pipeline_failures": {k: (H[k]["summary"]["pipeline_failures"], D[k]["summary"]["pipeline_failures"]) for k in ARMS},
           "second_reading_accepted": {"items": sorted(ALT_GOLD), "rescued": _rescore_alt(H)}}
    out["accuracy"] = {k: {"heldout": f"{sum(ok(H[k]))}/{len(ok(H[k]))}", "dev": f"{sum(ok(D[k]))}/{len(ok(D[k]))}",
                           "heldout_by_difficulty": _by(H[k], "difficulty"), "heldout_by_lang": _by(H[k], "lang"),
                           "valid_sql": (H[k]["summary"]["valid_sql_rate"], D[k]["summary"]["valid_sql_rate"]),
                           "p50_ms": H[k]["summary"]["latency_ms"]["p50"], "p95_ms": H[k]["summary"]["latency_ms"]["p95"],
                           "llm_calls_per_question": H[k]["summary"]["llm_calls_per_question"]} for k in ARMS}
    misses = len(ok(H["base1"])) - sum(ok(H["base1"]))
    out["room"] = {"baseline_misses_heldout": misses, "needed": 7, "room": misses >= 7}
    out["noise_flips_base1_vs_base2"] = {"heldout": flips(ok(H["base1"]), ok(H["base2"])), "dev": flips(ok(D["base1"]), ok(D["base2"]))}
    tests = {k: mcnemar(ok(H["base1"]), ok(H[k])) for k in ("coder", "llama")}
    for k, p in zip(tests, holm([t["p"] for t in tests.values()])):
        tests[k]["p_holm"] = p
    out["tests"] = tests
    for k in ("coder", "llama"):
        t = tests[k]
        lost_dev = [a["id"] for a, b in zip(D["base1"]["items"], D[k]["items"]) if a["ex"] and not b["ex"]]
        g = {"no_dev_question_lost": not lost_dev, "valid_sql_100": min(out["accuracy"][k]["valid_sql"]) == 1.0,
             "p95_within_1s": out["accuracy"][k]["p95_ms"] <= out["accuracy"]["base1"]["p95_ms"] + 1000}
        # noise floor: the net gain must exceed the items that flipped between the two baseline runs
        win = (t["p_holm"] < ALPHA and t["c_cand_only"] > t["b_base_only"]
               and t["c_cand_only"] - t["b_base_only"] > out["noise_flips_base1_vs_base2"]["heldout"])
        g["no_pipeline_failures"] = sum(out["pipeline_failures"][k]) == 0
        t.update(lost_dev=lost_dev, guards=g, decision=("candidate wins: price the deployment (cold load, whole stack)" if win and all(g.values())
                                                        else "keep baseline: guard failed " + ", ".join(x for x, v in g.items() if not v) if win
                                                        else "keep baseline: no significant gain" + ("" if out["room"]["room"] else " (no room)")))
    if sum(out["pipeline_failures"]["base1"]) or sum(out["pipeline_failures"]["base2"]):
        out["warning"] = "baseline had pipeline failures (LLM or embedding errors): these numbers must not be reported"
    _adjudication(H)
    return out


def _by(run, field):
    qs = {json.loads(l)["id"]: json.loads(l) for l in open(HELDOUT, encoding="utf-8")}
    groups = {}
    for x in run["items"]:
        groups.setdefault(qs[x["id"]].get(field), []).append(bool(x["ex"]))
    return {g: f"{sum(v)}/{len(v)}" for g, v in sorted(groups.items())}


def _adjudication(H):
    """Blind sheet: items where the arms disagree; SQL shown as letters in a seeded random order; key kept apart."""
    gold = {json.loads(l)["id"]: json.loads(l) for l in open(HELDOUT, encoding="utf-8")}
    rng, lines, key = random.Random(0), ["# E1 blind adjudication sheet (held-out items where the arms disagree)\n"], {}
    items = {k: {x["id"]: x for x in H[k]["items"]} for k in ARMS}
    for iid in gold:
        outcomes = {k: bool(items[k][iid]["ex"]) for k in ARMS}
        if len(set(outcomes.values())) == 1:
            continue
        arms = list(ARMS)
        rng.shuffle(arms)
        key[iid] = dict(zip("ABCD", arms))
        g = gold[iid]
        lines += [f"## {iid} ({g['user']['role']}, {g['lang']}) {g['question']}\n", f"gold rows: `{json.dumps(g['gold_result']['rows'][:6], ensure_ascii=False)}`\n",
                  f"```sql\n-- gold\n{g['gold_sql']}\n```\n"]
        for letter, arm in zip("ABCD", arms):
            x = items[arm][iid]
            lines.append(f"**{letter}** ex={int(bool(x['ex']))} {('error: ' + str(x['error'])[:120]) if x.get('error') else ''}\n\n```sql\n{x['sql']}\n```\n")
    (RES / "e1_adjudication.md").write_text("\n".join(lines), encoding="utf-8")
    (RES / "e1_adjudication_key.json").write_text(json.dumps(key, indent=1), encoding="utf-8")


def print_e1(d):
    print("E1  NL2SQL execution accuracy, arms differ only by LLM_MODEL")
    print(f"{'arm':<22} {'held-out':>9} {'dev':>6} {'valid SQL (ho, dev)':>20} {'p50 ms':>7} {'p95 ms':>7} {'by difficulty':<36} by lang")
    for k, a in d["accuracy"].items():
        print(f"{ARMS[k]:<22} {a['heldout']:>9} {a['dev']:>6} {str(a['valid_sql']):>20} {a['p50_ms']:>7} {a['p95_ms']:>7} "
              f"{str(a['heldout_by_difficulty']):<36} {a['heldout_by_lang']}")
    print("pipeline failures (held-out, dev):", d["pipeline_failures"], " second reading accepted:", d["second_reading_accepted"])
    print("room:", d["room"], " noise flips base1 vs base2:", d["noise_flips_base1_vs_base2"])
    for k, t in d["tests"].items():
        print(f"{ARMS[k]}: base-only {t['b_base_only']}, cand-only {t['c_cand_only']}, p {t['p']:.4f}, Holm {t['p_holm']:.4f}; "
              f"guards {t['guards']}; lost dev {t['lost_dev']} -> {t['decision']}")


# ---------------------------------------------------------------------------------------------------- E3
def e3() -> dict:
    gate_file, onnx = load("e3_gate.json"), load("e3_onnx.json")["summary"]
    onnx.update(onnx.pop("arms"))
    gate = gate_file["summary"]
    rr = lambda r: 1 / r if r else 0.0  # noqa: E731
    items = gate_file["items"]
    gate["signflip_mrr"] = signflip([rr(x["rank_none"]) for x in items], [rr(x["rank_rerank"]) for x in items])
    g = {"agreement_98": onnx["int8"]["top1_agreement"] >= 0.98, "cpu_p95_1s": onnx["int8"]["cpu_ms_p95"] <= 1000}
    if not gate["significant"]:
        return {"gate": gate, "decision": "keep the reranker optional, as shipped: no significant gain (no ONNX work)"}
    return {"gate": gate, "onnx": onnx, "guards_int8": g,
            "decision": "ship int8 ONNX as the Docker reranker" if all(g.values()) else
                        "keep the reranker optional (GPU or MPS only): int8 ONNX fails " + ", ".join(k for k, v in g.items() if not v)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("exp", choices=["e1", "e2", "e3", "all"])
    ap.add_argument("--record", action="store_true")
    a = ap.parse_args()
    for exp in (["e3", "e2", "e1"] if a.exp == "all" else [a.exp]):
        d = {"e1": e1, "e2": e2, "e3": e3}[exp]()
        (RES / f"decisions_{exp}.json").write_text(json.dumps(d, indent=1, ensure_ascii=False, default=float), encoding="utf-8")
        {"e1": print_e1, "e2": print_e2, "e3": lambda x: print(json.dumps({"bootstrap_p (pre-registered)": x["gate"]["primary_mrr_bootstrap"]["p"],
                                                                          "signflip": x["gate"]["signflip_mrr"],
                                                                          **{k: x[k] for k in ("guards_int8", "decision") if k in x}}, indent=1))}[exp](d)
        print()
        if a.record:
            _record(exp, d)


def _record(exp, d):
    from benchmarks.record import record
    if exp == "e2":
        for st in ("router", "rewrite", "judge"):
            l = d[st]["latency"]
            record("llm_lab", f"e2_{st}", "qwen2.5:1.5b vs qwen2.5:7b", "median_call_ms_saving", round(l["saving"], 4),
                   f"e2_{st}", n=l["n"], notes=f"p_holm={l['p_holm']:.4f}; {d[st]['decision']}")
    elif exp == "e1":
        for k, a in d["accuracy"].items():
            for split in ("heldout", "dev"):
                right, n = map(int, a[split].split("/"))
                record("llm_lab", "e1_nl2sql", ARMS[k], f"execution_accuracy_{split}", round(right / n, 4),
                       "nl2sql_heldout_40" if split == "heldout" else "questions_dev_19", n=n, notes=a[split])
        for k, t in d["tests"].items():
            record("llm_lab", "e1_nl2sql", ARMS[k], "mcnemar_p_holm", round(t["p_holm"], 4), "nl2sql_heldout_40", notes=t["decision"])
    else:
        b = d["gate"]["primary_mrr_bootstrap"]
        record("llm_lab", "e3_gate", "BAAI/bge-reranker-v2-m3", "mrr_diff_vs_none", round(b["diff"], 4), "retrieval_70", n=70,
               notes=f"95% CI [{b['ci_low']:.4f}, {b['ci_high']:.4f}], bootstrap p {b['p']} (anti-conservative: "
                     f"{d['gate']['signflip_mrr']['nonzero']} non-zero differences, exact sign-flip p {d['gate']['signflip_mrr']['p']:.4f}); "
                     f"hit@1 {d['gate']['hit1_none']} -> {d['gate']['hit1_rerank']} (McNemar p {d['gate']['hit1_mcnemar']['p']:.3f})")
        for arm in ("fp32", "int8"):
            o = d["onnx"][arm]
            record("llm_lab", "e3_onnx", f"bge-reranker-v2-m3 {arm}", "top1_agreement", o["top1_agreement"], "retrieval_70", n=70,
                   notes=f"cpu p95 {o['cpu_ms_p95']} ms for 20 pairs; model {o['model_mb']} MB")


if __name__ == "__main__":
    main()
