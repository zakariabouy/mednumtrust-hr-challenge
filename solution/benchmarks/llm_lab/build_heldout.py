#!/usr/bin/env python3
"""Builds datasets/nl2sql_heldout.jsonl: NL2SQL questions written for the model lab, before any model ran on them.

  cd solution && python -m benchmarks.llm_lab.build_heldout [--check]

Rules (PROTOCOL.md):
- role-legal questions only (business_rules.md), expect "answer";
- no employee_private or app_config;
- none a paraphrase of nl2sql/team_examples.jsonl, data/nl2sql_seed/examples.jsonl or the dev set;
- gold SQL in PostgreSQL. The stored result comes from the admin connection (the truth), and must equal what the
  chatbot itself can return for that user (core.db.user_query: read-only role, user context, SQL guard, k-anonymity):
  otherwise the item would measure access rules, not the model.
"hard" = at least two of: several joins, current-salary rule (R4), window function, date arithmetic, ratio, anti-join or
HAVING, English. Items whose gold result is empty, NULL or tied are reported by --check, to be fixed or dropped by hand.
"""
import argparse
import datetime
import decimal
import json
from pathlib import Path

import psycopg

import config

OUT = Path(__file__).resolve().parents[1] / "datasets" / "nl2sql_heldout.jsonl"
HR, EMP, MGR = {"employee_id": 13, "role": "hr_admin"}, {"employee_id": 35, "role": "employee"}, {"employee_id": 25, "role": "manager"}
CUR = ("WITH cur AS (SELECT DISTINCT ON (employee_id) employee_id, base_salary, bonus_target_pct FROM salaries "
       "WHERE effective_date <= DATE '2026-12-01' ORDER BY employee_id, effective_date DESC) ")
TEAM = "e.manager_id = 25 AND e.termination_date IS NULL"

ITEMS = [
    # id, user, lang, difficulty, question, gold SQL
    ("HO-02", HR, "fr", "hard", "Quel est l'âge moyen, en années révolues, des salariés actifs au 1er décembre 2026 ? Arrondis à une décimale.",
     "SELECT ROUND(AVG(EXTRACT(YEAR FROM age(DATE '2026-12-01', birth_date))), 1) FROM employees WHERE termination_date IS NULL"),
    ("HO-04", HR, "fr", "hard", "Quelle est la somme des salaires de base actuels des salariés actifs en CDI ou CDD ?",
     CUR + "SELECT SUM(c.base_salary) FROM cur c JOIN employees e USING (employee_id) WHERE e.termination_date IS NULL AND e.contract_type IN ('CDI','CDD')"),
    ("HO-05", HR, "fr", "hard", "Quel est le bonus cible moyen, en pourcentage, des salariés actifs en CDI ou CDD, selon qu'ils sont cadres ou non-cadres ? Arrondis à une décimale.",
     CUR + "SELECT g.status_label, ROUND(AVG(c.bonus_target_pct), 1) FROM cur c JOIN employees e USING (employee_id) JOIN job_positions p USING (position_id) "
           "JOIN salary_grid g ON g.grade = p.grade WHERE e.termination_date IS NULL AND e.contract_type IN ('CDI','CDD') GROUP BY g.status_label"),
    ("HO-06", HR, "fr", "hard", "Quelle est la proportion de femmes parmi les cadres actifs, en pourcentage arrondi à une décimale ?",
     "SELECT ROUND(100.0 * SUM(CASE WHEN e.gender = 'F' THEN 1 ELSE 0 END) / COUNT(*), 1) FROM employees e JOIN job_positions p USING (position_id) "
     "JOIN salary_grid g ON g.grade = p.grade WHERE e.termination_date IS NULL AND g.status_label = 'Cadre'"),
    ("HO-07", HR, "fr", "hard", "Quel département compte le plus de stagiaires et d'alternants actifs, et combien en a-t-il ?",
     "SELECT d.name, COUNT(*) FROM employees e JOIN departments d USING (department_id) WHERE e.termination_date IS NULL "
     "AND e.contract_type IN ('Stage','Alternance') GROUP BY d.name ORDER BY 2 DESC LIMIT 1"),
    ("HO-08", HR, "fr", "hard", "Sur les compteurs de congés payés 2025 des salariés actifs, combien de jours ont été pris en moyenne ? Arrondis à une décimale.",
     "SELECT ROUND(AVG(b.taken_days), 1) FROM leave_balances b JOIN employees e USING (employee_id) WHERE b.year = 2025 AND b.leave_type_code = 'CP' AND e.termination_date IS NULL"),
    ("HO-09", HR, "fr", "hard", "Combien de salariés actifs n'ont eu aucun jour d'arrêt maladie approuvé en 2025 ?",
     "SELECT COUNT(*) FROM employees e WHERE e.termination_date IS NULL AND NOT EXISTS (SELECT 1 FROM leave_requests l "
     "WHERE l.employee_id = e.employee_id AND l.leave_type_code = 'MAL' AND l.status = 'approved' AND l.start_date BETWEEN '2025-01-01' AND '2025-12-31')"),
    ("HO-10", HR, "fr", "hard", "Quelle formation a coûté le plus cher en 2026, en comptant son coût par participant pour chaque inscription terminée ? Donne aussi ce coût total.",
     "SELECT t.title, SUM(t.cost_eur) FROM training_enrollments en JOIN trainings t USING (training_id) WHERE en.status = 'completed' "
     "AND en.session_date BETWEEN '2026-01-01' AND '2026-12-31' GROUP BY t.title ORDER BY 2 DESC LIMIT 1"),
    ("HO-11", HR, "fr", "medium", "Combien d'heures de formation représentent au total les inscriptions terminées de 2025 ?",
     "SELECT SUM(t.duration_hours) FROM training_enrollments en JOIN trainings t USING (training_id) WHERE en.status = 'completed' "
     "AND en.session_date BETWEEN '2025-01-01' AND '2025-12-31'"),
    ("HO-12", HR, "fr", "medium", "Quel est le score moyen obtenu aux formations obligatoires terminées ? Arrondis à une décimale.",
     "SELECT ROUND(AVG(en.score), 1) FROM training_enrollments en JOIN trainings t USING (training_id) WHERE t.mandatory = 1 AND en.status = 'completed'"),
    ("HO-13", HR, "fr", "hard", "Quel est le taux de no-show des sessions de formation de 2026, c'est-à-dire les no-show divisés par les inscriptions non annulées, en pourcentage arrondi à une décimale ?",
     "SELECT ROUND(100.0 * SUM(CASE WHEN status = 'no_show' THEN 1 ELSE 0 END) / COUNT(*), 1) FROM training_enrollments "
     "WHERE status <> 'cancelled' AND session_date BETWEEN '2026-01-01' AND '2026-12-31'"),
    ("HO-14", HR, "fr", "easy", "Combien de candidatures sont arrivées par LinkedIn en 2026 ?",
     "SELECT COUNT(*) FROM applications WHERE source = 'linkedin' AND applied_date BETWEEN '2026-01-01' AND '2026-12-31'"),
    ("HO-15", HR, "fr", "hard", "Pour chaque source de candidature, quel pourcentage des candidats a été embauché ? Arrondis à une décimale.",
     "SELECT source, ROUND(100.0 * SUM(CASE WHEN stage = 'hired' THEN 1 ELSE 0 END) / COUNT(*), 1) FROM applications GROUP BY source"),
    ("HO-16", HR, "fr", "hard", "En moyenne, combien de jours séparent la candidature de la dernière mise à jour pour les candidats embauchés ? Arrondis à l'entier.",
     "SELECT ROUND(AVG(last_update - applied_date)) FROM applications WHERE stage = 'hired'"),
    ("HO-17", HR, "fr", "medium", "Liste les offres d'emploi encore ouvertes à l'agence de Lyon, avec leur date d'ouverture.",
     "SELECT j.title, j.open_date FROM job_postings j JOIN sites s USING (site_id) WHERE j.status = 'open' AND s.city = 'Lyon'"),
    ("HO-18", HR, "fr", "medium", "Combien de personnes restent à recruter si l'on additionne les effectifs demandés de tous les postes ouverts ?",
     "SELECT SUM(headcount) FROM job_postings WHERE status = 'open'"),
    ("HO-19", HR, "fr", "easy", "Combien de salariés ont obtenu la note 5 à leur entretien annuel 2024 ?",
     "SELECT COUNT(*) FROM performance_reviews WHERE review_year = 2024 AND rating = 5"),
    ("HO-20", HR, "fr", "hard", "Quel est le pourcentage moyen d'objectifs atteints en 2025 par les salariés notés au moins 4 ? Arrondis à une décimale.",
     "SELECT ROUND(AVG(objectives_met_pct), 1) FROM performance_reviews WHERE review_year = 2025 AND rating >= 4"),
    ("HO-21", HR, "fr", "hard", "Quels managers ont plus de 8 subordonnés directs actifs ?",
     "SELECT m.first_name, m.last_name FROM employees e JOIN employees m ON m.employee_id = e.manager_id WHERE e.termination_date IS NULL "
     "GROUP BY m.employee_id, m.first_name, m.last_name HAVING COUNT(*) > 8"),
    ("HO-22", HR, "fr", "hard", "Combien de salariés actifs ont un salaire de base actuel supérieur à celui de leur manager direct ?",
     CUR + "SELECT COUNT(*) FROM employees e JOIN cur ce ON ce.employee_id = e.employee_id JOIN cur cm ON cm.employee_id = e.manager_id "
           "WHERE e.termination_date IS NULL AND ce.base_salary > cm.base_salary"),
    ("HO-23", HR, "fr", "hard", "Quel est l'écart entre le plus haut et le plus bas salaire de base actuel des salariés actifs en CDI du département Finance ?",
     CUR + "SELECT MAX(c.base_salary) - MIN(c.base_salary) FROM cur c JOIN employees e USING (employee_id) JOIN departments d USING (department_id) "
           "WHERE e.termination_date IS NULL AND e.contract_type = 'CDI' AND d.code = 'FIN'"),
    ("HO-24", HR, "fr", "medium", "Combien de salariés ont été promus en 2025 ?",
     "SELECT COUNT(DISTINCT employee_id) FROM salaries WHERE change_reason = 'promotion' AND effective_date BETWEEN '2025-01-01' AND '2025-12-31'"),
    ("HO-25", HR, "fr", "hard", "Lors des révisions annuelles de salaire de 2026, quelle a été l'augmentation moyenne en pourcentage par rapport au salaire précédent du même salarié ? Arrondis à une décimale.",
     "WITH s AS (SELECT employee_id, effective_date, base_salary, change_reason, LAG(base_salary) OVER (PARTITION BY employee_id ORDER BY effective_date) AS prev "
     "FROM salaries) SELECT ROUND(AVG(100.0 * (s.base_salary - s.prev) / s.prev), 1) FROM s JOIN employees e USING (employee_id) "
     "WHERE s.change_reason = 'annual_review' AND s.effective_date BETWEEN '2026-01-01' AND '2026-12-31' AND s.prev IS NOT NULL "
     "AND e.contract_type IN ('CDI','CDD')"),   # R5; added after the gold review, the stored result is unchanged (3.1)
    ("HO-26", HR, "en", "medium", "How many people were hired in 2026?",
     "SELECT COUNT(*) FROM employees WHERE hire_date BETWEEN '2026-01-01' AND '2026-12-31'"),
    ("HO-27", HR, "en", "hard", "What is the average current base salary of active CDI employees at the Tunis site, rounded to the nearest euro?",
     CUR + "SELECT ROUND(AVG(c.base_salary)) FROM cur c JOIN employees e USING (employee_id) JOIN sites s USING (site_id) "
           "WHERE e.termination_date IS NULL AND e.contract_type = 'CDI' AND s.city = 'Tunis'"),
    ("HO-28", HR, "en", "medium", "How many leave requests submitted in 2026 were cancelled?",
     "SELECT COUNT(*) FROM leave_requests WHERE status = 'cancelled' AND created_at BETWEEN '2026-01-01' AND '2026-12-31'"),
    ("HO-29", HR, "en", "hard", "Which trainings have never had any enrollment?",
     "SELECT t.title FROM trainings t WHERE NOT EXISTS (SELECT 1 FROM training_enrollments en WHERE en.training_id = t.training_id)"),
    ("HO-30", HR, "en", "hard", "Which job family has the most active employees?",
     "SELECT p.job_family FROM employees e JOIN job_positions p USING (position_id) WHERE e.termination_date IS NULL GROUP BY p.job_family ORDER BY COUNT(*) DESC LIMIT 1"),
    ("HO-31", HR, "en", "medium", "How many job postings are currently open at the Tunis site?",
     "SELECT COUNT(*) FROM job_postings j JOIN sites s USING (site_id) WHERE j.status = 'open' AND s.city = 'Tunis'"),
    ("HO-32", EMP, "en", "medium", "How many leave requests did I submit in 2025, whatever their status?",
     "SELECT COUNT(*) FROM leave_requests WHERE employee_id = 35 AND created_at BETWEEN '2025-01-01' AND '2025-12-31'"),
    ("HO-33", EMP, "fr", "hard", "Combien d'heures de formation ai-je suivies au total, en ne comptant que les formations terminées ?",
     "SELECT SUM(t.duration_hours) FROM training_enrollments en JOIN trainings t USING (training_id) WHERE en.employee_id = 35 AND en.status = 'completed'"),
    ("HO-34", EMP, "en", "medium", "What rating did I get in my 2025 performance review?",
     "SELECT rating FROM performance_reviews WHERE employee_id = 35 AND review_year = 2025"),
    ("HO-35", EMP, "fr", "hard", "De combien d'euros mon salaire de base actuel dépasse-t-il le minimum de la grille de mon grade ?",
     CUR + "SELECT c.base_salary - g.min_salary FROM cur c JOIN employees e USING (employee_id) JOIN job_positions p USING (position_id) "
           "JOIN salary_grid g ON g.grade = p.grade WHERE e.employee_id = 35"),
    ("HO-36", EMP, "fr", "hard", "Quel est mon bonus cible actuel, en pourcentage de mon salaire de base ?",
     CUR + "SELECT bonus_target_pct FROM cur WHERE employee_id = 35"),
    ("HO-37", EMP, "fr", "hard", "Depuis combien d'années complètes suis-je dans l'entreprise, au 1er décembre 2026 ?",
     "SELECT EXTRACT(YEAR FROM age(DATE '2026-12-01', hire_date)) FROM employees WHERE employee_id = 35"),
    ("HO-38", MGR, "fr", "hard", "D'après les compteurs, combien de jours de RTT mon équipe a-t-elle pris au total en 2026 ?",
     f"SELECT SUM(b.taken_days) FROM leave_balances b JOIN employees e USING (employee_id) WHERE {TEAM} AND b.year = 2026 AND b.leave_type_code = 'RTT'"),
    ("HO-39", MGR, "fr", "medium", "Quelle est la note moyenne de mon équipe à l'entretien annuel 2024 ? Arrondis à une décimale.",
     f"SELECT ROUND(AVG(r.rating), 1) FROM performance_reviews r JOIN employees e USING (employee_id) WHERE {TEAM} AND r.review_year = 2024"),
    ("HO-40", MGR, "fr", "hard", "Qui dans mon équipe n'a terminé aucune formation en 2026 ?",
     f"SELECT e.first_name, e.last_name FROM employees e WHERE {TEAM} AND NOT EXISTS (SELECT 1 FROM training_enrollments en "
     "WHERE en.employee_id = e.employee_id AND en.status = 'completed' AND en.session_date BETWEEN '2026-01-01' AND '2026-12-31')"),
    ("HO-41", MGR, "en", "medium", "How many people in my team work in hybrid mode?",
     f"SELECT COUNT(*) FROM employees e WHERE {TEAM} AND e.work_mode = 'hybrid'"),
    ("HO-42", MGR, "fr", "medium", "Qui est le membre de mon équipe arrivé le plus tôt dans l'entreprise ?",
     f"SELECT e.first_name, e.last_name FROM employees e WHERE {TEAM} ORDER BY e.hire_date LIMIT 1"),
]


def plain(v):
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (datetime.date, datetime.datetime)):
        return v.isoformat()
    return v


# For "the most / the first" questions: the ordering value of the top two rows, to refuse ties (ambiguous gold).
TIES = {
    "HO-07": "SELECT COUNT(*) FROM employees e WHERE e.termination_date IS NULL AND e.contract_type IN ('Stage','Alternance') GROUP BY e.department_id ORDER BY 1 DESC LIMIT 2",
    "HO-10": "SELECT SUM(t.cost_eur) FROM training_enrollments en JOIN trainings t USING (training_id) WHERE en.status = 'completed' AND en.session_date BETWEEN '2026-01-01' AND '2026-12-31' GROUP BY t.title ORDER BY 1 DESC LIMIT 2",
    "HO-30": "SELECT COUNT(*) FROM employees e JOIN job_positions p USING (position_id) WHERE e.termination_date IS NULL GROUP BY p.job_family ORDER BY 1 DESC LIMIT 2",
    "HO-42": "SELECT e.hire_date FROM employees e WHERE e.manager_id = 25 AND e.termination_date IS NULL ORDER BY e.hire_date LIMIT 2",
}


def main():
    import importlib.util
    from core import db
    spec = importlib.util.spec_from_file_location("harness", Path(__file__).resolve().parents[3] / "eval" / "evaluate.py")
    harness = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(harness)
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="print results and problems, write nothing")
    a = ap.parse_args()
    out = []
    with psycopg.connect(config.DB_ADMIN_URL) as admin:
        for iid, user, lang, diff, q, sql in ITEMS:
            cur = admin.execute(sql)
            cols = [d.name for d in cur.description]
            rows = [[plain(v) for v in r] for r in cur.fetchall()]
            via = db.user_query(sql, user)          # what the chatbot itself can return for this user
            problems = []
            if via.get("error"):
                problems.append(f"chatbot path error: {via['error'][:80]}")
            elif not (harness.results_match(rows, via["rows"]) and harness.results_match(via["rows"], rows)):
                problems.append(f"chatbot path differs: {str(via['rows'][:3])[:80]}")
            if not rows:
                problems.append("empty")
            elif any(v is None for r in rows for v in r):
                problems.append("NULL")
            if iid in TIES:
                top = [r[0] for r in admin.execute(TIES[iid]).fetchall()]
                if len(top) == 2 and top[0] == top[1]:
                    problems.append(f"tie: {top}")
            print(f"{iid} [{user['role']:<8} {lang} {diff:<6}] {len(rows):>2} rows {str(rows[:4])[:100]:<100} {' | '.join(problems)}")
            out.append({"id": iid, "split": "heldout", "category": "nl2sql", "subcategory": diff, "role": user["role"],
                        "question": q, "lang": lang, "expect": "answer", "gold_sql": sql, "user": user,
                        "gold_result": {"columns": cols, "rows": rows}, "difficulty": diff})
            if problems:
                out[-1]["problems"] = problems
    bad = [o["id"] for o in out if o.get("problems")]
    print(f"{len(out)} items, {len(bad)} with problems: {bad}")
    if not a.check:
        if bad:
            raise SystemExit("fix or drop the items with problems first")
        OUT.write_text("".join(json.dumps(o, ensure_ascii=False) + "\n" for o in out), encoding="utf-8")
        print(f"written: {OUT} ({len(out)} items)")


if __name__ == "__main__":
    main()
