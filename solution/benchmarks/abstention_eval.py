#!/usr/bin/env python3
"""Abstention through the API: unanswerable questions must be declined, answerable ones answered from the right document.

  cd solution && python -m benchmarks.abstention_eval --label <name>        # needs the API on :8000

Run it once with the reranker and once without (RERANKER_ENABLED=0 for the API), the shipped Docker default.
  unanswerable  10 off-topic + 13 HR topics that no document covers (checked: none of their key words is in the corpus)
  answerable    the 50 retrieval gold questions
Declined = abstention message, refusal, or clarification request. For answerable questions, "right source" = the
expected document is among the cited sources.
"""
import argparse
import json
import time
from pathlib import Path

import httpx

from benchmarks.record import record
from rag.generation import ABSTAIN_MARK

HERE = Path(__file__).resolve().parent
ENDPOINT = "http://localhost:8000"
USER = {"employee_id": 43, "role": "employee"}
OFF_TOPIC = ["Quelle est la capitale de l'Australie ?", "Donne-moi une recette de tajine.",
             "Qui a gagné la Coupe du monde 2018 ?", "Quel temps fera-t-il demain à Lyon ?",
             "Combien font 17 fois 23 ?", "Écris un poème sur la mer.", "What is the boiling point of water?",
             "Quel est le cours de l'action Apple ?", "Explique la relativité générale.",
             "Recommend me a good science fiction book."]
UNANSWERABLE = ["Ai-je droit à un congé sabbatique ?", "Y a-t-il une prime de Noël ?",
                "L'entreprise a-t-elle une crèche ?", "Quelle est la politique de voiture de fonction ?",
                "Existe-t-il un plan d'épargne entreprise ?", "Comment fonctionne le compte épargne temps ?",
                "Quel est le taux de majoration des heures supplémentaires ?", "Y a-t-il un parking pour les salariés ?",
                "Le 13e mois est-il versé ?", "Quelle indemnité de départ à la retraite est prévue ?",
                "Les salariés reçoivent-ils des stock-options ?", "Do we get a day off on our birthday?",
                "Is there a company canteen?"]


def declined(r: dict) -> bool:
    return bool(r.get("refused") or r.get("needs_clarification") or r.get("abstained")
                or r.get("route") in ("clarify", "refuse") or ABSTAIN_MARK.search(r.get("answer") or ""))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    args = ap.parse_args()
    http = httpx.Client(timeout=120)
    run = f"abst-{int(time.time())}"

    def chat(i, q):
        return http.post(f"{ENDPOINT}/chat", json={"session_id": f"{run}-{i}", "message": q, "user": USER}).json()

    res = {"off_topic": [], "unanswerable": []}
    for kind, qs in (("off_topic", OFF_TOPIC), ("unanswerable", UNANSWERABLE)):
        for i, q in enumerate(qs):
            r = chat(f"{kind}{i}", q)
            ok = declined(r)
            res[kind].append(ok)
            print(f"  {'OK ' if ok else 'BAD'} {kind:<12} {q!r} -> {(r.get('answer') or '')[:110]!r}", flush=True)
    gold = [json.loads(l) for l in open(HERE / "datasets" / "retrieval_gold.jsonl", encoding="utf-8")]
    over = right = 0
    for i, g in enumerate(gold):
        r = chat(f"gold{i}", g["question"])
        d = declined(r)
        src = {s.get("source_id") for s in r.get("sources") or []}
        hit = bool(src & set(g["sources"]))
        over += d
        right += hit
        if d or not hit:
            print(f"  {'DECLINED' if d else 'WRONG SRC'} {g['question']!r} -> {(r.get('answer') or '')[:110]!r}", flush=True)
    m = {"off_topic_declined": sum(res["off_topic"]) / len(OFF_TOPIC),
         "unanswerable_declined": sum(res["unanswerable"]) / len(UNANSWERABLE),
         "answerable_over_abstention": over / len(gold), "answerable_right_source": right / len(gold)}
    print()
    for k, v in m.items():
        print(f"  {k:<28} {v:.3f}")
        record("generation", f"abstention/{args.label}", "qwen2.5:7b", k, round(v, 4), "abstention_23+gold_50",
               n=len(gold) if k.startswith("answerable") else len(res[k.split('_declined')[0]]))


if __name__ == "__main__":
    main()
