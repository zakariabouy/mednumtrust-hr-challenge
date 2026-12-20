"""Policy calculator (rag/policy_rules.py): boundaries of each rule, topic selection, pinning. No database.

    cd solution && python -m pytest tests -q
"""
import pytest

from rag import policy_rules as pr


def facts(**kw) -> dict:
    row = {"date_embauche": "2020-03-01", "anciennete_annees_revolues": 6, "date_du_jour": "2026-12-01",
           "type_contrat": "CDI", "temps_de_travail_fte": 1, "mode_de_travail_actuel": "hybrid", "poste": "x",
           "famille_metier": "Ingénierie", "grade": "G4", "statut": "non-cadre", "poste_de_manager": "non",
           "departement": "Ingénierie Logicielle", "site": "Siège Paris", "ville": "Paris", "pays": "FR"}
    row.update(kw)
    return row


def run(rule, **kw):
    return pr.RULES[rule](facts(**kw))


ALL_PINS = {k: {"chunk_id": src, "source_id": src, "locator": "p.1", "text": ex}
            for k, (src, ex) in pr.EXCERPTS.items()}


# --------------------------------------------------------------------------- topic selection
@pytest.mark.parametrize("question,expected", [
    ("Ai-je droit à des jours de congés supplémentaires d'ancienneté cette année ?", "seniority_days"),   # HYB-001
    ("À combien de jours supplémentaires d'ancienneté ai-je droit en 2026 ?", "seniority_days"),          # H-HYB-01
    ("How many extra seniority leave days am I entitled to this year?", "seniority_days"),
    ("Ai-je droit à des RTT, et combien de jours par an ?", "rtt"),                                       # H-HYB-02
    ("Combien de jours de RTT ai-je par an ?", "rtt"),
    ("Do I get RTT days, and how many per year?", "rtt"),
    ("Combien de jours de télétravail par semaine ai-je le droit de faire ?", "remote_days"),             # HYB-002
    ("Combien de jours de télétravail par semaine mon poste m'autorise-t-il ?", "remote_days"),           # H-HYB-04
    ("How many days a week can I work from home?", "remote_days"),
    ("Après combien de temps dans mon poste puis-je postuler à une mobilité interne ?", "mobility"),       # DOC-008
    ("Vu mon grade, après combien de mois dans mon poste puis-je postuler à une mobilité interne ?", "mobility"),
    ("How long do I need to stay in my current role before applying for an internal position?", "mobility"),
    ("Quelle est la durée de ma période d'essai ?", "trial_period"),
    ("How long is my probation period?", "trial_period"),
    # balances, other years, other subjects: not taken
    ("Combien de jours de RTT me reste-t-il pour 2026 ?", None),                                           # H-SQL-09
    ("Combien de jours de RTT validés ont été pris en 2026 ?", None),                                      # H-SQL-03
    ("Combien de jours de RTT ai-je cette année ?", None),          # balance or entitlement: left to the router
    ("Puis-je télétravailler depuis l'étranger, et combien de jours par an ?", None),                      # H-DOC-06
    ("Quelle est l'indemnité de télétravail par jour ?", None),
    ("Combien de jours d'ancienneté aurai-je en 2027 ?", None),
    ("Quelle est mon ancienneté ?", None),
    ("Puis-je télétravailler pendant ma période d'essai ?", None),  # two rules: left to the model
])
def test_topic(question, expected):
    assert pr.topic(question) == expected


# --------------------------------------------------------------------------- seniority days
def test_seniority_counted_on_1_january():
    assert run("seniority_days", date_embauche="2021-01-02")["value"] == 0   # 4 y 364 d on 1 January
    assert run("seniority_days", date_embauche="2021-01-01")["value"] == 1   # 5 y exactly


def test_seniority_years_reached_during_the_year_do_not_count():
    d = run("seniority_days", date_embauche="2021-01-20")                     # FC-01: 5 years on 20/01/2026
    assert d["value"] == 0 and "ne comptent pas pour 2026" in d["fr"] and "20/01/2026" in d["fr"]


@pytest.mark.parametrize("hire,value", [("2016-01-01", 2), ("2016-01-02", 1), ("2016-12-31", 1), ("2011-01-01", 3), ("2001-06-01", 3), ("2026-03-01", 0)])
def test_seniority_brackets(hire, value):
    assert run("seniority_days", date_embauche=hire)["value"] == value


def test_seniority_tunis_one_day_per_five_years():
    assert run("seniority_days", date_embauche="2015-01-18", ville="Tunis", site="Centre Tunis")["value"] == 2
    d = run("seniority_days", date_embauche="2005-06-01", ville="Tunis", site="Centre Tunis")
    assert d["value"] == 4 and d["used"][0] == "tunis_days"                  # 20 years: no cap in the annex


def test_seniority_other_year_not_computed():
    assert run("seniority_days", date_du_jour="2027-02-01") is None


# --------------------------------------------------------------------------- RTT
def test_rtt_by_grade_and_site():
    assert run("rtt", grade="G4")["value"] == 0
    assert run("rtt", grade="G5")["value"] == 10
    assert run("rtt", grade="G8")["value"] == 10
    d = run("rtt", grade="G5", ville="Tunis", site="Centre Tunis")
    assert d["value"] == 0 and d["used"] == ["tunis_rtt"]


def test_rtt_prorata_stated_not_computed():
    d = run("rtt", grade="G6", date_embauche="2026-09-30")
    assert d["value"] == 10 and "prorata" in d["fr"] and "pro rata" in d["en"]
    assert "forfait jours" in d["fr"]


# --------------------------------------------------------------------------- remote days
def test_remote_by_family():
    assert run("remote_days", famille_metier="Ingénierie")["value"] == 3
    assert "mardi" in run("remote_days", famille_metier="Data")["fr"]
    assert run("remote_days", famille_metier="RH", grade="G5")["value"] == 2              # H-HYB-04
    assert run("remote_days", famille_metier="Support fonctions")["value"] == 2
    assert run("remote_days", famille_metier="Commercial")["value"] == 3
    assert run("remote_days", famille_metier="Inconnue") is None


def test_remote_during_trial_and_first_month():
    d = run("remote_days", grade="G6", date_embauche="2026-09-30")                         # FC-06: cadre, 4 months
    assert d["value"] == 0 and "30/01/2027" in d["fr"] and "trial" in d["en"]
    d = run("remote_days", type_contrat="CDD", date_embauche="2026-11-15")                 # CDD, first month
    assert d["value"] == 0 and "15/12/2026" in d["fr"]
    d = run("remote_days", grade="G4", date_embauche="2026-07-15")                         # 3 months over, renewal window
    assert d["value"] == 3 and "renouvelée" in d["fr"]


def test_remote_cites_the_trial_table_only_when_it_matters():
    assert pr.ONBOARDING not in {pr.EXCERPTS[k][0] for k in run("remote_days", date_embauche="2020-01-01")["used"]}
    assert "trial_g58" in run("remote_days", grade="G6", date_embauche="2026-09-30")["used"]
    assert "trial_g4" in run("remote_days", grade="G4", date_embauche="2026-07-15")["used"]


def test_one_source_per_document():
    d, _ = pr.compute("seniority_days", _profile(ville="Tunis", site="Centre Tunis", date_embauche="2015-01-18"),
                      pins={k: dict(v, chunk_id=k) for k, v in ALL_PINS.items()})     # two chunks of one document
    out = pr.render(d, "en")
    assert len(out["sources"]) == 1 and out["answer"].endswith("[1]")


def test_remote_interns():
    d = run("remote_days", type_contrat="Alternance", famille_metier="Alternance", grade="G1", date_embauche="2025-09-01")
    assert d["value"] == 1 and "tuteur" in d["fr"]
    d = run("remote_days", type_contrat="Stage", famille_metier="Stage", grade="G1", date_embauche="2026-11-20")
    assert d["value"] == 0


# --------------------------------------------------------------------------- mobility
def test_mobility_g3_g4_boundary():
    d3, d4 = run("mobility", grade="G3"), run("mobility", grade="G4")
    assert d3["value"] == 12 and d4["value"] == 18
    assert "12" in d4["fr"] and "18" in d3["fr"]        # the other row is stated too (DOC-008 asks for both)
    assert "plan d'amélioration" in d4["fr"]
    assert run("mobility", type_contrat="Stage", grade="G1") is None


# --------------------------------------------------------------------------- trial period
def test_trial_period():
    d = run("trial_period", grade="G4", date_embauche="2026-10-14")                       # FC-09
    assert d["value"] == "3 mois" and "14/01/2027" in d["fr"] and "14/04/2027" in d["fr"]
    d = run("trial_period", type_contrat="CDD", date_embauche="2026-02-23")               # FC-10
    assert "1 day per week" in d["en"] and "1 month" in d["en"] and "23 Mar 2026" in d["en"]
    assert run("trial_period", type_contrat="Stage", grade="G1") is None


# --------------------------------------------------------------------------- pinning and output
def _profile(**kw):
    row = facts(**kw)
    return {"matched": True, "error": None, "columns": list(row), "rows": [list(row.values())]}


def test_compute_and_render():
    d, trace = pr.compute("mobility", _profile(grade="G6"), pins=ALL_PINS)
    assert trace["status"] == "computed" and trace["value"] == 18
    out = pr.render(d, "fr")
    assert out["answer"].endswith("[1]") and out["sources"][0]["source_id"] == pr.MOBILITY
    assert "18 months" in out["sources"][0]["snippet"]


def test_changed_source_turns_the_rule_off():
    chunks = [{"chunk_id": k, "source_id": v["source_id"], "locator": "p.1", "text": v["text"]}
              for k, v in ALL_PINS.items()]
    chunks = [dict(c, text=c["text"].replace("| 5 ans à moins de 10 ans | 1 jour |", "| 5 ans à moins de 10 ans | 2 jours |"))
              for c in chunks]
    pins = pr.match_pins(chunks)
    assert "sen_1" not in pins
    d, trace = pr.compute("seniority_days", _profile(), pins=pins)
    assert d is None and trace["status"] == "source_changed" and trace["missing"] == ["sen_1"]
    d, trace = pr.compute("mobility", _profile(), pins=pins)                 # other rules keep working
    assert d is not None


def test_whitespace_does_not_break_pins():
    chunks = [{"chunk_id": "c", "source_id": pr.MOBILITY, "locator": "", "text":
               "Employees may apply to an internal position after 18 months\n in their current role (12 months for "
               "G1-G3 grades).  Employees under a performance improvement plan are not eligible."}]
    assert {"mob", "mob_pip"} <= set(pr.match_pins(chunks))


def test_no_facts():
    assert pr.compute("rtt", {"matched": False, "rows": []}, pins=ALL_PINS)[1]["status"] == "no_facts"
