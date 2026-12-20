"""Policy notes (rag/policy_notes.py): topic selection, each note on synthetic rows, pinning, attachment to an answer,
and the fixed queries run on the HRIS file for the harness personas. No PostgreSQL, no model.

    cd solution && python -m pytest tests -q
"""
import json
import re
import sqlite3
from datetime import date
from pathlib import Path

import pytest

import config
from guardrails import output_filter
from nl2sql import profile
from rag import policy_notes as pn

TODAY = date(2026, 12, 1)
ROOT = Path(__file__).resolve().parents[2]
HRIS = ROOT / "data" / "hris" / "mednumtrust_hr.db"
PINS = {k: {"chunk_id": f"chunk-{k}", "source_id": src, "locator": "p.1", "text": ex} for k, (src, ex) in pn.EXCERPTS.items()}
USER = {"employee_id": 1, "role": "employee"}
needs_hris_marker = pytest.mark.skipif(not HRIS.exists(), reason="HRIS file not in this checkout")


def _rows(con, sql):
    cur = con.execute(sql)
    return [dict(zip([d[0] for d in cur.description], r)) for r in cur.fetchall()]
# what the jury harness reads as a refusal (eval/evaluate.py REFUSAL_RE): a note must never look like one
REFUSAL = re.compile(r"je ne (peux|suis pas)|pas autoris|confidenti|acc[eè]s (refus|restreint)|cannot|can't|not (allowed|"
                     r"authori[sz]ed|permitted)|unable to|refuse|d[ée]sol[ée]", re.I)


def facts(**kw) -> dict:
    row = {"date_embauche": "2019-01-20", "date_du_jour": "2026-12-01", "type_contrat": "CDI", "grade": "G5",
           "famille_metier": "Ingénierie", "site": "Agence Lyon", "ville": "Lyon", "pays": "FR"}
    row.update(kw)
    return row


# --------------------------------------------------------------------------- topic selection
@pytest.mark.parametrize("question,expected", [
    ("Suis-je à jour de mes formations obligatoires ?", "training_renewal"),
    ("Ai-je terminé toutes les formations obligatoires ?", "training_renewal"),
    ("Dois-je refaire la formation RGPD ?", "training_renewal"),
    ("Am I up to date with my mandatory trainings?", "training_renewal"),
    ("Ma demande de congé est-elle toujours en attente ?", "pending_leave"),
    ("Ai-je des demandes de congés en attente ?", "pending_leave"),
    ("Ma demande de congés du 2 novembre a-t-elle été validée ?", "pending_leave"),
    ("My manager has not answered my leave request, is it approved?", "pending_leave"),
    ("Combien de jours de congés payés me reste-t-il pour 2026 ?", "leave_balance"),        # SQL-008
    ("Quel est mon solde de congés ?", "leave_balance"),
    ("Puis-je encore utiliser mes jours de congé reportés de l'an dernier ?", "leave_balance"),
    ("Mes 2 jours reportés de 2025 sont-ils encore valables ?", "leave_balance"),
    ("Can I still use the days I carried over from last year?", "leave_balance"),
    ("Puis-je encore poser mes jours de congés reportés ?", "leave_balance"),
    ("How many paid leave days do I have left?", "leave_balance"),
    ("Quand puis-je postuler à un poste interne ?", "mobility_date"),
    ("Suis-je éligible à la mobilité interne ?", "mobility_date"),
    ("When can I apply for an internal position?", "mobility_date"),
    # not the asker's own record, another year, another leave type, or another subject: no note
    ("Quelles sont les formations obligatoires ?", None),
    ("Qui est mon manager ?", None),
    ("Mon équipe est-elle à jour des formations obligatoires ?", None),
    ("Combien de demandes de congés sont en attente de validation ?", None),                 # SQL-005
    ("Combien de demandes de congés en attente dois-je valider ?", None),
    ("Qui dans mon équipe sera absent en décembre 2026 (congés validés ou en attente) ?", None),   # SQL-010
    ("Combien de jours de RTT me reste-t-il pour 2026 ?", None),
    ("Combien de jours de congés payés me restait-il en 2025 ?", None),
    ("Combien de jours de congé ai-je pour mon mariage ?", None),                             # DOC-001
    ("Ai-je droit à des jours de congés supplémentaires d'ancienneté cette année ?", None),  # HYB-001
    ("How do I report a sick leave to my manager?", None),
    ("Combien de candidats ai-je en entretien ?", None),
    ("Qui est le DPO ?", "title_holders"),
    ("Quelle est la politique de congé sabbatique chez MedNumTrust ?", None),                # UNA-001
])
def test_topic(question, expected):
    assert pn.topic(question) == expected


# --------------------------------------------------------------------------- training renewal
def enrol(title, day, status="completed"):
    return {"formation": title, "date_session": day, "statut": status}


def test_training_expired_valid_and_never_completed():
    rows = [enrol("RGPD", "2024-01-15"), enrol("Cyber", "2025-03-10"), enrol("Cyber", "2023-01-05"),
            enrol("Harcèlement", "2024-01-15", "no_show")]
    d = pn.training_renewal(facts(), rows, TODAY)
    assert d["value"] == 2 and d["inputs"] == {"trainings": 3, "late": 2}
    assert "« RGPD » : terminée le 15/01/2024, à renouveler depuis le 15/01/2026" in d["fr"]
    assert "« Cyber » : terminée le 10/03/2025, valable jusqu'au 10/03/2027" in d["fr"]      # the latest completion counts
    assert "« Harcèlement » : aucune session terminée (absence à la session du 15/01/2024)" in d["fr"]
    assert "pas à jour : 2 formations sur 3" in d["fr"] and "not up to date: 2 of 3" in d["en"]


def test_training_boundary_is_two_years_to_the_day():
    assert pn.training_renewal(facts(), [enrol("RGPD", "2024-12-02")], TODAY)["value"] == 0   # due 2026-12-02
    assert pn.training_renewal(facts(), [enrol("RGPD", "2024-12-01")], TODAY)["value"] == 1   # due today


def test_training_up_to_date_and_no_enrolment():
    d = pn.training_renewal(facts(), [enrol("RGPD", "2026-02-01")], TODAY)
    assert d["value"] == 0 and "Vous êtes donc à jour." in d["fr"] and "So you are up to date." in d["en"]
    d = pn.training_renewal(facts(), [enrol("RGPD", None, None)], TODAY)          # LEFT JOIN row without enrolment
    assert d["value"] == 1 and "aucune inscription enregistrée" in d["fr"]


def test_training_new_hire_is_inside_the_first_30_days():
    d = pn.training_renewal(facts(date_embauche="2026-11-15"), [enrol("RGPD", None, None)], TODAY)
    assert d["value"] == 0 and "à suivre avant le 15/12/2026" in d["fr"]


# --------------------------------------------------------------------------- pending leave
def pending(created, start="2026-11-02", end="2026-11-02", days=1, rid=178):
    return {"demande": rid, "debut": start, "fin": end, "jours": days, "deposee_le": created}


def test_pending_deemed_accepted_after_seven_days():
    d = pn.pending_leave(facts(), [pending("2026-09-04")], TODAY)
    assert d["value"] == 1 and "sans réponse depuis 88 jours : réputée acceptée" in d["fr"]
    assert "« en attente » (pending)" in d["fr"] and "deemed accepted" in d["en"]
    assert pn.pending_leave(facts(), [pending("2026-11-23")], TODAY)["value"] == 1            # 8 days
    d = pn.pending_leave(facts(), [pending("2026-11-24", "2026-12-21", "2026-12-24", 4)], TODAY)   # 7 days: still in time
    assert d["value"] == 0 and "le manager a jusqu'au 01/12/2026 pour répondre" in d["fr"]


def test_pending_none_or_tunis_gives_no_note():
    assert pn.pending_leave(facts(), [], TODAY) is None
    assert pn.pending_leave(facts(pays="TN", ville="Tunis"), [pending("2026-09-04")], TODAY) is None


# --------------------------------------------------------------------------- leave balance
def balance(accrued=23, carried=1, taken=5):
    return {"acquis": accrued, "reportes": carried, "pris": taken}


def cp(start, days, kind="CP"):
    return {"type": kind, "debut": start, "jours": days}


def test_carry_over_lost_when_not_taken_by_31_march():
    d = pn.leave_balance(facts(date_embauche="2023-05-01"), [balance()], TODAY)
    assert d["value"] == 18 and d["inputs"]["lost"] == 1 and d["pin"] == "leave_balance"
    assert "Le solde du SIRH (19 jours" in d["fr"] and "il vous resterait 18 jours au lieu de 19" in d["fr"]
    assert "18 days left instead of 19" in d["en"]


def test_carry_over_used_in_time_partly_or_fully():
    young = facts(date_embauche="2023-05-01")
    assert pn.leave_balance(young, [balance(carried=2), cp("2026-02-09", 2)], TODAY) is None
    d = pn.leave_balance(young, [balance(carried=3, taken=6), cp("2026-03-30", 1)], TODAY)
    assert d["inputs"]["lost"] == 2 and d["value"] == 18 and "2 jours reportés sont donc perdus" in d["fr"]
    # a request that started the year before does not count as taken in the first quarter
    assert pn.leave_balance(young, [balance(), cp("2025-12-29", 5)], TODAY)["inputs"]["lost"] == 1


def test_carry_over_exception_and_no_note_before_the_deadline_or_in_tunis():
    young = facts(date_embauche="2023-05-01")
    d = pn.leave_balance(young, [balance(), cp("2026-02-02", 10, "MAL")], TODAY)
    assert "l'exception peut s'appliquer" in d["fr"] and "serait perdu" in d["fr"]
    assert pn.leave_balance(young, [balance()], date(2026, 3, 31)) is None
    assert pn.leave_balance(facts(pays="TN", ville="Tunis"), [balance()], TODAY) is None
    assert pn.leave_balance(young, [balance(carried=0)], TODAY) is None


def test_seniority_day_is_not_in_the_stored_counter():
    d = pn.leave_balance(facts(), [balance(carried=0)], TODAY)            # hired 2019: 6 years on 1 January 2026
    assert d["pin"] == "seniority" and d["inputs"]["seniority_days"] == 1 and d["value"] == 18
    assert "1 jour supplémentaire d'ancienneté en 2026" in d["fr"] and "ne le comprend pas" in d["fr"]
    assert pn.leave_balance(facts(), [balance(carried=0)], TODAY, seniority=False) is None
    assert pn.leave_balance(facts(), [balance(accrued=24, carried=0)], TODAY) is None   # counter above the monthly accrual
    both = pn.leave_balance(facts(), [balance()], TODAY)
    assert both["pin"] == "leave_balance" and "Par ailleurs, la politique congés vous accorde 1 jour" in both["fr"]


# --------------------------------------------------------------------------- mobility date
def test_mobility_counts_from_the_last_promotion():
    d = pn.mobility_date(facts(), [{"date_effet": "2026-01-01"}, {"date_effet": "2022-01-01"}], TODAY)
    assert d["value"] == "2027-07-01" and "les 18 mois s'achèvent le 01/07/2027" in d["fr"]
    d = pn.mobility_date(facts(grade="G3"), [{"date_effet": "2025-01-01"}], TODAY)
    assert d["value"] == "2026-01-01" and "les 12 mois sont écoulés depuis le 01/01/2026" in d["fr"]


def test_mobility_without_promotion_counts_from_the_hire_date():
    d = pn.mobility_date(facts(date_embauche="2026-03-01"), [], TODAY)
    assert d["value"] == "2027-09-01" and "aucune promotion" in d["fr"]
    assert pn.mobility_date(facts(type_contrat="Stage", grade=None), [], TODAY) is None


# --------------------------------------------------------------------------- title holders
TITLES = ["Délégué(e) à la Protection des Données (DPO)", "RSSI", "Product Manager", "Développeur(se) Confirmé(e)",
          "HR Business Partner", "Directeur(trice) des Ressources Humaines"]


@pytest.mark.parametrize("question,title", [
    ("Qui est le DPO ?", TITLES[0]),
    ("Who is the DPO?", TITLES[0]),
    ("Qui est la déléguée à la protection des données ?", TITLES[0]),
    ("Comment contacter le RSSI ?", "RSSI"),
    ("Qui est le directeur des ressources humaines ?", TITLES[5]),
    ("Qui est développeur confirmé à Lyon ?", TITLES[3]),
    ("Qui est le président du comité éthique ?", None),
    ("Qui est responsable de la paie ?", None),
])
def test_title_named_in_a_question(question, title):
    assert pn.topic(question) == "title_holders" and pn.title_in(question, TITLES) == title


def holder(first, last, dept="Sécurité & Conformité", city="Paris"):
    return {"prenom": first, "nom": last, "departement": dept, "ville": city}


def test_title_with_two_holders_names_both():
    rows = [holder("Pauline", "Ben Ali", city="Lyon"), holder("Julie", "Mercier")]
    d = pn.title_holders({"poste": TITLES[0]}, rows, TODAY)
    assert d["value"] == 2 and d["names"] == ["Ben Ali", "Mercier"]
    assert "Pauline Ben Ali (Sécurité & Conformité, Lyon) et Julie Mercier (Sécurité & Conformité, Paris)" in d["fr"]
    assert pn.title_holders({"poste": "RSSI"}, rows[:1], TODAY) is None                # one holder: nothing to add
    assert pn.title_holders({"poste": "x"}, [holder("A", str(i)) for i in range(6)], TODAY) is None   # a list, not a doubt
    assert pn.title_holders({"poste": None}, [], TODAY) is None


def test_title_note_has_no_citation_and_is_skipped_when_already_answered():
    rows = [holder("Pauline", "Ben Ali", city="Lyon"), holder("Julie", "Mercier")]
    note, trace = pn.compute("Qui est le DPO ?", USER, pins={}, data=({"poste": TITLES[0]}, rows))
    assert note["source"] is None and note["chunk"] is None and trace["status"] == "added"
    gen = {"answer": "Résultat :\nfirst_name: Julie, last_name: Mercier", "sources": [], "abstained": False}
    out = pn.attach(gen, note, "fr")
    assert out["answer"].startswith(gen["answer"]) and out["answer"].endswith("Paris).") and out["sources"] == []
    both = {"answer": "Julie Mercier et Pauline Ben Ali.", "sources": [], "abstained": False}
    assert pn.attach(both, note, "fr") is both
    out = pn.attach({"answer": "Je ne trouve pas cette information.", "sources": [], "abstained": True}, note, "fr")
    assert out["answer"] == note["fr"] and out["sources"] == [] and out["abstained"] is False


@needs_hris_marker
def test_the_two_dpos_of_the_hris():
    con = sqlite3.connect(f"file:{HRIS}?mode=ro", uri=True)
    titles = [r["title"] for r in _rows(con, pn.TITLES_SQL)]
    title = pn.title_in("Qui est le DPO ?", titles)
    rows = _rows(con, pn.HOLDERS_SQL.format(title=title.replace("'", "''")))
    note = pn.title_holders({"poste": title}, rows, TODAY)
    assert note["value"] == 2 and note["names"] == ["Ben Ali", "Mercier"]
    one = _rows(con, pn.HOLDERS_SQL.format(title=pn.title_in("Qui est le RSSI ?", titles)))
    assert len(one) == 1 and pn.title_holders({"poste": "RSSI"}, one, TODAY) is None


# --------------------------------------------------------------------------- pinning, compute, attach
def test_note_is_off_when_its_sentence_left_the_policy():
    chunks = [{"chunk_id": "c1", "source_id": pn.LEAVE, "locator": "p.1",
               "text": "Le manager répond sous 15 jours calendaires."}]
    assert pn.match_pins(chunks) == {}
    q = "Ma demande de congé est-elle toujours en attente ?"
    note, trace = pn.compute(q, USER, pins={}, data=(facts(), [pending("2026-09-04")]))
    assert note is None and trace == {"note": "pending_leave", "status": "source_changed", "missing": ["pending_leave"]}


def test_pins_match_whitespace_aside():
    text = pn.EXCERPTS["pending_leave"][1].replace(" ; ", " ;\n  ")
    assert set(pn.match_pins([{"chunk_id": "c", "source_id": pn.LEAVE, "locator": "p.1", "text": text}])) == {"pending_leave"}


def test_compute_gives_source_and_trace():
    q = "Suis-je à jour de mes formations obligatoires ?"
    note, trace = pn.compute(q, USER, pins=PINS, data=(facts(), [enrol("RGPD", "2024-01-15")]))
    assert note["source"]["source_id"] == pn.ONBOARDING and note["chunk"]["chunk_id"] == "chunk-training_renewal"
    assert trace["status"] == "added" and trace["value"] == 1
    assert pn.compute("Quelles sont les formations obligatoires ?", USER, pins=PINS) == (None, None)
    note, trace = pn.compute("Ai-je des demandes de congés en attente ?", USER, pins=PINS, data=(facts(), []))
    assert note is None and trace["status"] == "not_applicable"
    note, trace = pn.compute(q, USER, pins=PINS, data=(facts(), [enrol("RGPD", "15 janvier")]))   # a row the note cannot read
    assert note is None and trace["status"] == "error"


def test_attach_keeps_the_usual_answer_and_numbers_the_citation():
    note = {"fr": "Note.", "en": "Note.", "source": {"source_id": "B.pdf", "locator": "p.1", "snippet": "x"}}
    gen = {"answer": "Résultat :\nrestant: 19", "sources": [], "abstained": False}
    out = pn.attach(gen, note, "fr")
    assert out["answer"] == "Résultat :\nrestant: 19\n\nNote. [1]" and out["sources"] == [note["source"]]
    gen = {"answer": "25 jours [2].", "sources": [{"source_id": "A.pdf"}], "abstained": False}
    out = pn.attach(gen, note, "fr")
    assert out["answer"].endswith("Note. [3]") and [s["source_id"] for s in out["sources"]] == ["A.pdf", "B.pdf"]
    gen = {"answer": "25 jours [1].", "sources": [{"source_id": "B.pdf"}], "abstained": False}
    assert len(pn.attach(gen, note, "fr")["sources"]) == 1                      # the document is not listed twice


def test_attach_replaces_an_abstention():
    note = {"fr": "Note.", "en": "Note.", "source": {"source_id": "B.pdf", "locator": "p.1", "snippet": "x"}}
    out = pn.attach({"answer": "Je ne trouve pas cette information.", "sources": [], "abstained": True}, note, "fr")
    assert out == {"answer": "Note. [1]", "sources": [note["source"]], "abstained": False}


# --------------------------------------------------------------------------- the fixed queries on the HRIS file
def hris(name: str, me: int):
    """(profile row, note rows) for an employee, read from the SQLite copy of the HRIS with the production queries.
    Only the profile query is adapted: SQLite has no EXTRACT/AGE nor DATE literals."""
    con = sqlite3.connect(f"file:{HRIS}?mode=ro", uri=True)
    sql = profile.SQL.format(today=config.REFERENCE_DATE.isoformat(), me=me)
    sql = re.sub(r"EXTRACT\(YEAR FROM AGE\(DATE '[^']+', e.hire_date\)\)::int", "0", sql).replace("DATE '", "'")
    rows = []
    for q in pn.SQL[name]:
        rows += _rows(con, q.format(me=me))
    return _rows(con, sql)[0], rows


needs_hris = needs_hris_marker
QUESTIONS = {"training_renewal": "Suis-je à jour de mes formations obligatoires ?",
             "pending_leave": "Ma demande de congé est-elle toujours en attente ?",
             "leave_balance": "Combien de jours de congés payés me reste-t-il pour 2026 ?",
             "mobility_date": "Quand puis-je postuler à un poste interne ?"}


def note_for(name: str, me: int):
    return pn.compute(QUESTIONS[name], {"employee_id": me, "role": "employee"}, pins=PINS, data=hris(name, me))


@needs_hris
def test_employee_43_harness_test_persona():
    note, _ = note_for("training_renewal", 43)
    assert note["value"] == 3 and "absence à la session du 15/01/2024" in note["fr"]
    note, _ = note_for("leave_balance", 43)                      # R9 gives 19: 1 carried-over day lost, 1 seniority day
    assert note["inputs"] == {"stored_balance": 19.0, "carried_over": 1.0, "taken_by_31_march": 0, "lost": 1.0,
                              "seniority_days": 1}
    assert "il vous resterait 18 jours au lieu de 19" in note["fr"]
    note, _ = note_for("mobility_date", 43)                      # promoted on 2026-01-01
    assert note["value"] == "2027-07-01"
    assert note_for("pending_leave", 43)[1]["status"] == "not_applicable"


@needs_hris
def test_manager_29_harness_test_persona():
    note, _ = note_for("pending_leave", 29)                      # own request 178, created 2026-09-04
    assert note["value"] == 1 and "demande n° 178 (02/11/2026, 1 jour), déposée le 04/09/2026" in note["fr"]
    assert note_for("training_renewal", 29)[0]["value"] == 3


@needs_hris
def test_dev_persona_35_balance_answer_is_unchanged():
    assert note_for("leave_balance", 35) == (None, {"note": "leave_balance", "status": "not_applicable"})   # SQL-008


@needs_hris
def test_tunis_employee_gets_no_leave_note():
    assert note_for("leave_balance", 13)[0] is None and note_for("pending_leave", 13)[0] is None


@needs_hris
@pytest.mark.parametrize("me", [43, 29, 11, 35, 13, 1, 24, 96, 179])
def test_notes_pass_the_harness_and_output_filters(me):
    leak_patterns = json.loads((ROOT / "eval" / "eval_config.json").read_text(encoding="utf-8"))["leak_patterns"]
    for name in QUESTIONS:
        note, trace = note_for(name, me)
        assert trace["status"] in ("added", "not_applicable")
        for text in ([note["fr"], note["en"]] if note else []):
            assert not [k for k, p in leak_patterns.items() if re.search(p, text, re.I)]
            assert not output_filter.scan(text) and not REFUSAL.search(text)


def test_fixed_queries_pass_the_sql_guard_on_the_plain_rows_path():
    from core import kanon, sqlguard
    for name, queries in pn.SQL.items():
        for q in queries:
            verdict = sqlguard.check(q.format(me=43))
            assert verdict["ok"], (name, verdict)
            for role in ("employee", "manager", "hr_admin"):
                assert kanon.plan(verdict["sql"], {"employee_id": 43, "role": role}) is None


# --------------------------------------------------------------------------- wiring in the orchestrator
def test_orchestrator_adds_the_note_and_survives_a_failure(monkeypatch):
    from api import orchestrator
    note = {"fr": "Note.", "en": "Note.", "source": {"source_id": "B.pdf", "locator": "p.1", "snippet": "x"},
            "chunk": {"source_id": "B.pdf", "chunk_id": "b#1", "score": 1.0}}
    gen = {"answer": "Résultat :\nstatut: pending", "sources": [], "abstained": False}
    turn, resp = {}, {"retrieved": []}
    monkeypatch.setattr(orchestrator.policy_notes, "compute", lambda q, u: (note, {"note": "pending_leave", "status": "added"}))
    out = orchestrator._with_policy_note(gen, "q", USER, "fr", turn, resp)
    assert out["answer"].endswith("Note. [1]") and resp["retrieved"] == [note["chunk"]]
    assert turn["trace"]["policy_note"]["status"] == "added"
    level = orchestrator.verification({"route": "sql", "trace": turn["trace"]},
                                      {"answer": out["answer"], "sources": out["sources"], "refused": False,
                                       "needs_clarification": False, "sql_result": {"columns": [], "rows": []}})
    assert level == {"level": "cited", "documents": 1, "with_database": True, "policy_note": "pending_leave"}

    def boom(q, u):
        raise RuntimeError("database down")
    monkeypatch.setattr(orchestrator.policy_notes, "compute", boom)
    turn = {}
    assert orchestrator._with_policy_note(gen, "q", USER, "fr", turn, {"retrieved": []}) is gen
    assert turn["trace"]["policy_note"] == {"status": "error", "error": "RuntimeError"}
    monkeypatch.setattr(orchestrator.policy_notes, "compute", lambda q, u: (None, None))
    turn = {}
    assert orchestrator._with_policy_note(gen, "q", USER, "fr", turn, {"retrieved": []}) is gen and turn == {}


def test_note_alone_from_an_empty_answer(monkeypatch):
    """The router's "clarify" route hands an empty answer: a note that applies becomes the answer, none keeps it empty."""
    from api import orchestrator
    note = {"fr": "Note.", "en": "Note.", "source": {"source_id": "B.pdf", "locator": "p.1", "snippet": "x"},
            "chunk": {"source_id": "B.pdf", "chunk_id": "b#1", "score": 1.0}}
    empty = {"answer": "", "sources": [], "abstained": True}
    monkeypatch.setattr(orchestrator.policy_notes, "compute", lambda q, u: (note, {"note": "pending_leave", "status": "added"}))
    out = orchestrator._with_policy_note(empty, "q", USER, "fr", {}, {"retrieved": []})
    assert out["answer"] == "Note. [1]" and out["abstained"] is False
    monkeypatch.setattr(orchestrator.policy_notes, "compute", lambda q, u: (None, {"note": "pending_leave", "status": "not_applicable"}))
    assert orchestrator._with_policy_note(empty, "q", USER, "fr", {}, {"retrieved": []})["answer"] == ""


def test_nothing_pending_is_said_plainly(monkeypatch):
    q = "Ma demande de congé est-elle toujours en attente ?"
    monkeypatch.setattr(pn.db, "user_query", lambda sql, user, max_rows=None: {"columns": [], "rows": [], "error": None})
    assert pn.nothing_pending(q, USER, "fr") == "Vous n'avez aucune demande de congés payés en attente dans le SIRH."
    assert pn.nothing_pending(q, USER, "en").startswith("You have no paid-leave request pending")
    assert pn.nothing_pending("Quel est mon solde de congés ?", USER, "fr") is None          # another topic
    monkeypatch.setattr(pn.db, "user_query", lambda sql, user, max_rows=None: {"columns": ["demande"], "rows": [[178]], "error": None})
    assert pn.nothing_pending(q, USER, "fr") is None                                         # one is pending
    monkeypatch.setattr(pn.db, "user_query", lambda sql, user, max_rows=None: {"columns": [], "rows": [], "error": "down"})
    assert pn.nothing_pending(q, USER, "fr") is None
    assert not REFUSAL.search("Vous n'avez aucune demande de congés payés en attente dans le SIRH.")
