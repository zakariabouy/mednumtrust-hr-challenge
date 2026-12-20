#!/usr/bin/env python3
"""Builds datasets/nl2sql_fixcheck.jsonl: 12 fresh NL2SQL questions for the knowledge-base fix of the model lab.

  cd solution && python -m benchmarks.llm_lab.build_fixcheck [--check]

The model lab (Appendix G) found four gaps shared by every model: site names guessed, "submitted" read as the start
date instead of created_at, the grade found through salary amounts, and "who has not ... in <period>" anti-joins that
lose the period. The fix is tuned on the failures of the 40 lab questions, so those can no longer measure it.
These 12 questions (3 per gap) were written after the lab and before the fix ran, and none restates a lab question.
Same rules and same builder as build_heldout.py (gold run as admin, must equal what the chatbot path returns).
"""
from pathlib import Path

from benchmarks.llm_lab import build_heldout as bh

HR, EMP, MGR = bh.HR, bh.EMP, bh.MGR
CUR, TEAM = bh.CUR, bh.TEAM

ITEMS = [
    # sites named by their city
    ("FX-01", HR, "fr", "hard", "Quelle est la note moyenne aux entretiens annuels 2025 des salariés actifs du site de Tunis ? Arrondis à une décimale.",
     "SELECT ROUND(AVG(r.rating), 1) FROM performance_reviews r JOIN employees e USING (employee_id) JOIN sites s USING (site_id) "
     "WHERE r.review_year = 2025 AND s.city = 'Tunis' AND e.termination_date IS NULL"),
    ("FX-02", HR, "en", "hard", "How many training enrollments were completed in 2025 by active employees based in Paris?",
     "SELECT COUNT(*) FROM training_enrollments en JOIN employees e USING (employee_id) JOIN sites s USING (site_id) "
     "WHERE en.status = 'completed' AND en.session_date BETWEEN '2025-01-01' AND '2025-12-31' AND s.city = 'Paris' AND e.termination_date IS NULL"),
    ("FX-03", HR, "fr", "hard", "Combien de candidatures ont été reçues pour les offres d'emploi du site de Lyon ?",
     "SELECT COUNT(*) FROM applications a JOIN job_postings j USING (posting_id) JOIN sites s ON s.site_id = j.site_id WHERE s.city = 'Lyon'"),
    # "submitted" = created_at
    ("FX-04", HR, "fr", "medium", "Combien de demandes de congé ont été déposées en novembre 2026 ?",
     "SELECT COUNT(*) FROM leave_requests WHERE created_at BETWEEN '2026-11-01' AND '2026-11-30'"),
    ("FX-05", HR, "en", "medium", "How many leave requests submitted in 2026 were rejected?",
     "SELECT COUNT(*) FROM leave_requests WHERE status = 'rejected' AND created_at BETWEEN '2026-01-01' AND '2026-12-31'"),
    ("FX-06", EMP, "fr", "medium", "Combien de demandes de congé ai-je soumises en 2026 ?",
     "SELECT COUNT(*) FROM leave_requests WHERE employee_id = 35 AND created_at BETWEEN '2026-01-01' AND '2026-12-31'"),
    # grade and cadre status through job_positions
    ("FX-07", HR, "fr", "hard", "Combien de cadres actifs travaillent au siège de Paris ?",
     "SELECT COUNT(*) FROM employees e JOIN job_positions p USING (position_id) JOIN salary_grid g ON g.grade = p.grade "
     "JOIN sites s USING (site_id) WHERE e.termination_date IS NULL AND g.status_label = 'Cadre' AND s.city = 'Paris'"),
    ("FX-08", HR, "en", "hard", "How many active employees are there in each grade?",
     "SELECT p.grade, COUNT(*) FROM employees e JOIN job_positions p USING (position_id) WHERE e.termination_date IS NULL GROUP BY p.grade"),
    ("FX-09", HR, "fr", "hard", "Combien de non-cadres actifs sont en CDI ?",
     "SELECT COUNT(*) FROM employees e JOIN job_positions p USING (position_id) JOIN salary_grid g ON g.grade = p.grade "
     "WHERE e.termination_date IS NULL AND g.status_label = 'Non-cadre' AND e.contract_type = 'CDI'"),
    # "who has not ... in <period>"
    ("FX-10", MGR, "fr", "hard", "Quels membres de mon équipe n'ont eu aucun entretien annuel en 2025 ?",
     f"SELECT e.first_name, e.last_name FROM employees e WHERE {TEAM} AND NOT EXISTS (SELECT 1 FROM performance_reviews r "
     "WHERE r.employee_id = e.employee_id AND r.review_year = 2025)"),
    ("FX-11", HR, "fr", "hard", "Quels départements n'ont publié aucune offre d'emploi en 2026 ?",
     "SELECT d.name FROM departments d WHERE NOT EXISTS (SELECT 1 FROM job_postings j WHERE j.department_id = d.department_id "
     "AND j.open_date BETWEEN '2026-01-01' AND '2026-12-31')"),
    ("FX-12", HR, "en", "hard", "How many active employees did not take any sick leave in 2026?",
     "SELECT COUNT(*) FROM employees e WHERE e.termination_date IS NULL AND NOT EXISTS (SELECT 1 FROM leave_requests l "
     "WHERE l.employee_id = e.employee_id AND l.leave_type_code = 'MAL' AND l.status = 'approved' "
     "AND l.start_date BETWEEN '2026-01-01' AND '2026-12-31')"),
]

if __name__ == "__main__":
    bh.ITEMS, bh.TIES = ITEMS, {}
    bh.OUT = Path(__file__).resolve().parents[1] / "datasets" / "nl2sql_fixcheck.jsonl"
    bh.main()
