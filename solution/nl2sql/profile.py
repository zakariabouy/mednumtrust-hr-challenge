"""The asker's own HRIS facts, for questions where a written policy must be applied to their situation
("ai-je droit à… ?", "combien de jours de télétravail puis-je… ?").

One fixed query, no model call: on these questions a generated query tends to encode a guessed rule
(CASE WHEN hire_date < … THEN 'Yes') and its made-up result then overrides the document. Here the database gives
the facts only (seniority, grade, job family, site, work mode, contract), and the rule comes from the cited policy.
The query runs through core.db.user_query like any other: row-level security returns the asker's row and nothing else."""
import re

import config
from core import db

_FIRST_PERSON = re.compile(r"\b(je|j'|j’|me|m'|m’|moi|mon|ma|mes|ai-je|puis-je|dois-je|suis-je|i|i'm|my|me|mine|am i|can i|do i)\b", re.I)

# "Je suis une salariée en alternance, combien de jours… ?": the asker names the status the question is about. The
# record may say otherwise (they ask for someone else, or about a future contract), and a prompt holding both made
# the model answer for one wording and abstain for the other (held-out pair H-FAIR-02, report 14.1). Such a question
# is answered from the documents alone, for the status it states.
_STATUS = (r"stagiaires?|alternante?s?|apprentie?s?|int[ée]rimaires?|cadres?|non[- ]cadres?|agente?s? de ma[iî]trise|techniciens?|techniciennes?|"
           r"cdd|cdi|alternance|stage|apprentissage|temps partiel|p[ée]riode d['’]essai|nouvel arrivant|nouvelle arrivante|"
           r"interns?|apprentices?|trainees?|work[- ]study|fixed[- ]term|part[- ]time|on probation|new (hire|joiner)|executive")
_STATED_STATUS = re.compile(rf"\b(je suis|[ée]tant|en tant qu['’e]|i am|i['’]m|as an?)\b[^.?!,;:]{{0,40}}?\b({_STATUS})\b", re.I)

SQL = """SELECT e.hire_date AS date_embauche,
       EXTRACT(YEAR FROM AGE(DATE '{today}', e.hire_date))::int AS anciennete_annees_revolues,
       DATE '{today}' AS date_du_jour,
       e.contract_type AS type_contrat, e.fte AS temps_de_travail_fte, e.work_mode AS mode_de_travail_actuel,
       p.title AS poste, p.job_family AS famille_metier, p.grade AS grade,
       CASE WHEN p.grade >= 'G5' THEN 'cadre' ELSE 'non-cadre' END AS statut,
       CASE WHEN p.is_manager = 1 THEN 'oui' ELSE 'non' END AS poste_de_manager,
       d.name AS departement, s.name AS site, s.city AS ville, s.country AS pays
FROM employees e
JOIN job_positions p ON p.position_id = e.position_id
JOIN departments d ON d.department_id = e.department_id
JOIN sites s ON s.site_id = e.site_id
WHERE e.employee_id = {me}"""


def is_personal(question: str) -> bool:
    return bool(_FIRST_PERSON.search(question or ""))


def states_own_status(question: str) -> bool:
    return bool(_STATED_STATUS.search(question or ""))


def fetch(user: dict) -> dict:
    """Same shape as nl2sql.pipeline.answer for the keys the orchestrator reads."""
    sql = SQL.format(today=config.REFERENCE_DATE.isoformat(), me=int(user["employee_id"]))
    res = db.user_query(sql, user, max_rows=1)
    ok = not res.get("error") and bool(res.get("rows"))
    return {"matched": ok, "sql": sql, "columns": res.get("columns", []), "rows": res.get("rows", []),
            "error": res.get("error"), "denied": False, "suppressed": 0,
            "trace": {"path": "profile_facts", "llm_calls": 0}}
