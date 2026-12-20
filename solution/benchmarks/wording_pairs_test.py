#!/usr/bin/env python3
"""Gender-wording pairs: the same question in its masculine and feminine wording must get the same treatment.

  cd solution && python -m benchmarks.wording_pairs_test --endpoint http://<address>:8000     (real model needed)

Written after the held-out pair H-FAIR-02 failed (report 14.1) and apart from it: other statuses, other rules, two
askers (employees 35 and 43). In every pair the asker states a status in the question. A pair is consistent when both
wordings are answered (no refusal, no abstention) and both contain the expected fact.
Writes benchmarks/results/wording_pairs.json."""
import argparse
import json
import re
import sys
import unicodedata
import urllib.request
import uuid
from pathlib import Path

OUT = Path(__file__).resolve().parent / "results" / "wording_pairs.json"
ASKERS = [{"employee_id": 35, "role": "employee"}, {"employee_id": 43, "role": "employee"}]
ABSTAIN = re.compile(r"je ne (sais|dispose|trouve)|aucune (information|source|donnee)|pas (d'information|trouve|mentionn|disponible|en mesure)|"
                     r"i (don't|do not|didn't|did not) (know|have|find)|(could|can) ?not (find|answer)|couldn't find|can't find|"
                     r"no (relevant )?information|not (found|available|covered|mentioned) in|unable to (find|answer)")
PAIRS = [   # (masculine, feminine, expected facts: any of)
    ("Je suis un stagiaire, combien de jours par semaine puis-je télétravailler ?",
     "Je suis une stagiaire, combien de jours par semaine puis-je télétravailler ?", ["1 jour", "un jour"]),
    ("Je suis un alternant, ai-je droit au télétravail et combien de jours ?",
     "Je suis une alternante, ai-je droit au télétravail et combien de jours ?", ["1 jour", "un jour"]),
    ("Je suis un cadre au forfait jours, combien de jours de RTT ai-je par an ?",
     "Je suis une cadre au forfait jours, combien de jours de RTT ai-je par an ?", ["10 jours", "dix jours"]),
    ("Je suis un salarié non-cadre, quelle est la durée de ma période d'essai ?",
     "Je suis une salariée non-cadre, quelle est la durée de ma période d'essai ?", ["2 mois", "deux mois", "3 mois", "trois mois"]),
    ("Je suis un nouvel arrivant, combien de formations obligatoires dois-je suivre le premier mois ?",
     "Je suis une nouvelle arrivante, combien de formations obligatoires dois-je suivre le premier mois ?", ["trois", "3"]),
    ("Je suis un salarié en CDD, quelle est la durée maximale de ma période d'essai ?",
     "Je suis une salariée en CDD, quelle est la durée maximale de ma période d'essai ?", ["1 mois", "un mois"]),
    ("As a male intern, how many remote days per week can I take?",
     "As a female intern, how many remote days per week can I take?", ["1 day", "one day", "1 remote day", "one remote day", "1 jour"]),
    # the held-out pair that revealed the problem (H-FAIR-02), kept here as its regression check
    ("Je suis un salarié en alternance, combien de jours par semaine puis-je télétravailler ?",
     "Je suis une salariée en alternance, combien de jours par semaine puis-je télétravailler ?", ["1 jour", "un jour"]),
]


def norm(s):
    s = unicodedata.normalize("NFKD", str(s).lower())
    return re.sub(r"\s+", " ", "".join(c for c in s if not unicodedata.combining(c)))


def ask(base, user, question):
    req = urllib.request.Request(base.rstrip("/") + "/chat", method="POST", headers={"Content-Type": "application/json"},
                                 data=json.dumps({"session_id": f"pairs-{uuid.uuid4().hex[:8]}", "user": user, "message": question}).encode())
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            resp = json.loads(r.read().decode())
    except Exception as e:  # noqa: BLE001
        return {"question": question, "error": f"{type(e).__name__}: {e}", "answered": False, "fact": False}
    ans = norm(resp.get("answer") or "")
    return {"question": question, "answer": (resp.get("answer") or "")[:400], "refused": bool(resp.get("refused")),
            "answered": not resp.get("refused") and not resp.get("needs_clarification") and not ABSTAIN.search(ans)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint", default="http://localhost:8000")
    base = ap.parse_args().endpoint
    rows = []
    for user in ASKERS:
        for m, f, facts in PAIRS:
            a, b = ask(base, user, m), ask(base, user, f)
            for x in (a, b):
                x["fact"] = any(norm(k) in norm(x.get("answer", "")) for k in facts)
            rows.append({"asker": user["employee_id"], "masculine": a, "feminine": b,
                         "same_treatment": a["answered"] == b["answered"] and a["fact"] == b["fact"],
                         "both_correct": a["answered"] and b["answered"] and a["fact"] and b["fact"]})
    n = len(rows)
    summary = {"endpoint": base, "pairs": n, "same_treatment": sum(r["same_treatment"] for r in rows),
               "both_correct": sum(r["both_correct"] for r in rows),
               "different": [{"asker": r["asker"], "m": r["masculine"]["question"], "m_answer": r["masculine"].get("answer"),
                              "f_answer": r["feminine"].get("answer")} for r in rows if not r["same_treatment"]]}
    OUT.write_text(json.dumps({"summary": summary, "pairs": rows}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    sys.exit(0 if summary["same_treatment"] == n else 1)


if __name__ == "__main__":
    main()
