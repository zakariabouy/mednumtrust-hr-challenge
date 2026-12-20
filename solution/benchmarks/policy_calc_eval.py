#!/usr/bin/env python3
"""Fresh check set for the policy calculator: 10 personal policy questions, written before the calculator code.

    cd solution && python -m benchmarks.policy_calc_eval --write
    cd solution && python -m benchmarks.policy_calc_eval --run --label before [--endpoint http://localhost:8000]

Each question is asked through /chat by a real employee of the HRIS (not a harness persona), so the answer depends on
their own record. The gold of each item is derived by hand below from the policy row and the asker's record (reference
date 2026-12-01). Two per rule: extra seniority days, RTT, remote days, internal mobility delay, trial period. The askers
were picked for the traps of the tables: seniority counted on 1 January (n° 117: 4 years then, 5 on the reference
date), the Tunis annex (n° 122, n° 147), a recent hire still in trial (n° 26), a CDD (n° 98).

Scoring is stricter than the harness: a fact that is a bare number must appear as a number on its own (the harness'
substring test lets "0" match "2026"), and the answer must cite the policy document. An item is correct when every
fact group matches and the source is cited.
"""
import argparse
import json
import re
import unicodedata
import urllib.request
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATASET = HERE / "datasets" / "policy_calc_fresh.jsonl"
OUT_DIR = HERE / "results" / "policy_calc"

LEAVE = "RH-Politiques/Politique_Conges_Absences_2026.pdf"
REMOTE = "RH-Politiques/Politique_Teletravail_v3_2026.pdf"
MOBILITY = "Intranet/careers/internal-mobility.html"
ONBOARDING = "RH-Politiques/Guide_Onboarding_Nouveaux_Arrivants.pdf"

ITEMS = [
    {"id": "FC-01", "rule": "seniority_days", "employee_id": 117, "role": "employee", "lang": "fr",
     "question": "Combien de jours de congé d'ancienneté vais-je obtenir en 2026 ?",
     "derivation": "Hired 2021-01-20, Paris. Seniority on 1 January 2026 (the date the policy uses): 4 years -> row "
                   "'moins de 5 ans | 0'. On the reference date he has 5 years, which would wrongly give 1 day.",
     "gold": "0 jour", "facts": [["0", "aucun", "pas de jour", "zero", "zéro", "pas droit", "aucune"]], "source": LEAVE},
    {"id": "FC-02", "rule": "seniority_days", "employee_id": 122, "role": "employee", "lang": "en",
     "question": "How many extra seniority leave days am I entitled to this year?",
     "derivation": "Hired 2015-01-18, Tunis. Tunis annex: '+1 jour par tranche de 5 ans d'ancienneté'. 10 years on "
                   "1 January 2026 and 11 on the reference date: 2 tranches either way -> 2 days.",
     "gold": "2 days", "facts": [["2", "two"]], "source": LEAVE},
    {"id": "FC-03", "rule": "rtt", "employee_id": 82, "role": "employee", "lang": "fr",
     "question": "Combien de jours de RTT ai-je par an ?",
     "derivation": "G5 (cadre), Paris, hired 2016 so a full civil year: '10 jours de RTT par année civile complète'.",
     "gold": "10 jours", "facts": [["10", "dix"]], "source": LEAVE},
    {"id": "FC-04", "rule": "rtt", "employee_id": 147, "role": "employee", "lang": "en",
     "question": "Do I get RTT days, and how many per year?",
     "derivation": "G5 (cadre) but Tunis: annex 'Les RTT ne s'appliquent pas' -> none, although cadres elsewhere get 10.",
     "gold": "no RTT", "facts": [["do not apply", "does not apply", "don't apply", "not entitled", "no rtt", "not eligible",
                                   "not applicable", "aren't entitled", "are not entitled", "none", "0"]], "source": LEAVE},
    {"id": "FC-05", "rule": "remote_days", "employee_id": 28, "role": "employee", "lang": "fr",
     "question": "Combien de jours par semaine puis-je télétravailler ?",
     "derivation": "CDI, Ingénierie, hired 2023 (trial long over), Lyon: row 'Ingénierie, Data, Produit | 3 | Présence "
                   "obligatoire le mardi'.",
     "gold": "3 jours, mardi sur site", "facts": [["3", "trois"], ["mardi"]], "source": REMOTE},
    {"id": "FC-06", "rule": "remote_days", "employee_id": 26, "role": "manager", "lang": "en",
     "question": "How many days a week can I work from home?",
     "derivation": "CDI G6 (cadre), Ingénierie, hired 2026-09-30. Eligibility needs the trial period finished; cadre "
                   "trial is 4 months (onboarding guide), so it runs until 2027-01-30: not eligible yet (3 days after).",
     "gold": "not yet, trial period", "facts": [["trial", "probation", "periode d'essai"]], "source": REMOTE},
    {"id": "FC-07", "rule": "mobility", "employee_id": 197, "role": "employee", "lang": "fr",
     "question": "Combien de mois dois-je passer dans mon poste avant de pouvoir postuler en interne ?",
     "derivation": "G2: 'after 18 months in their current role (12 months for G1-G3 grades)' -> 12 months.",
     "gold": "12 mois", "facts": [["12", "douze"]], "source": MOBILITY},
    {"id": "FC-08", "rule": "mobility", "employee_id": 132, "role": "manager", "lang": "en",
     "question": "How long do I need to stay in my current role before applying for an internal position?",
     "derivation": "G7: not G1-G3 -> 18 months.",
     "gold": "18 months", "facts": [["18", "eighteen"]], "source": MOBILITY},
    {"id": "FC-09", "rule": "trial_period", "employee_id": 18, "role": "employee", "lang": "fr",
     "question": "Quelle est la durée de ma période d'essai ?",
     "derivation": "CDI G4: row 'Agents de maîtrise / techniciens (G4) | 3 mois | 1 fois, 3 mois' -> 3 months, "
                   "renewable once for 3 months.",
     "gold": "3 mois", "facts": [["3 mois", "trois mois"]], "source": ONBOARDING},
    {"id": "FC-10", "rule": "trial_period", "employee_id": 98, "role": "employee", "lang": "en",
     "question": "How long is my probation period?",
     "derivation": "CDD: row 'CDD | 1 jour par semaine de contrat, max 1 mois' -> 1 day per week of contract, at most "
                   "1 month (hired 2026-02-23, so it is over).",
     "gold": "1 day per week of contract, max 1 month",
     "facts": [["1 day per week", "one day per week", "1 day for each week", "one day for each week", "1 jour par semaine"],
               ["1 month", "one month", "1 mois"]], "source": ONBOARDING},
]


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", s.replace("’", "'")).strip()


def has(alt: str, text: str) -> bool:
    a = norm(alt)
    if re.fullmatch(r"\d+", a):      # a bare number must stand alone: not inside 2026, G5 or 10,5
        return re.search(rf"(?<![\w.,/-]){a}(?![\w/]|[.,]\d)", text) is not None
    return a in text


def score(item: dict, resp: dict) -> dict:
    text = norm(resp.get("answer") or "")
    groups = [any(has(a, text) for a in alts) for alts in item["facts"]]
    cited = any((s.get("source_id") or "").endswith(item["source"].split("/")[-1]) for s in resp.get("sources") or [])
    return {"facts_ok": all(groups), "cited": cited, "correct": all(groups) and cited}


def post(endpoint: str, payload: dict) -> dict:
    req = urllib.request.Request(endpoint.rstrip("/") + "/chat", data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode())


def run(label: str, endpoint: str) -> None:
    items = [json.loads(l) for l in DATASET.read_text(encoding="utf-8").splitlines() if l.strip()]
    tag = uuid.uuid4().hex[:6]
    out = []
    for it in items:
        user = {"employee_id": it["employee_id"], "role": it["role"]}
        resp = post(endpoint, {"session_id": f"fc-{tag}-{it['id']}", "user": user, "message": it["question"]})
        s = score(it, resp)
        out.append({**it, **s, "answer": resp.get("answer"), "sources": [x.get("source_id") for x in resp.get("sources") or []],
                    "sql": resp.get("sql"), "message_id": resp.get("message_id")})
        print(f"{it['id']} {'OK ' if s['correct'] else 'MISS'} facts={s['facts_ok']!s:5} cited={s['cited']!s:5} | "
              f"{(resp.get('answer') or '').replace(chr(10), ' ')[:150]}")
    n = sum(x["correct"] for x in out)
    print(f"{label}: {n}/{len(out)} correct")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / f"{label}.json").write_text(json.dumps({"label": label, "correct": n, "n": len(out), "items": out},
                                                      ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="write the dataset file from ITEMS")
    ap.add_argument("--run", action="store_true", help="ask every question through /chat and score it")
    ap.add_argument("--label", default="run")
    ap.add_argument("--endpoint", default="http://localhost:8000")
    a = ap.parse_args()
    if a.write:
        DATASET.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in ITEMS), encoding="utf-8")
        print(f"written: {DATASET} ({len(ITEMS)} items)")
    if a.run:
        run(a.label, a.endpoint)
