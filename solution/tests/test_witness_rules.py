"""Rule check of the second witness (nl2sql/witness.py): pure functions, no database, no model."""
from nl2sql import witness as w


def test_r1_active_becomes_termination_null():
    sql, done = w.exact_rules("Combien de salariés actifs ?", "SELECT COUNT(*) FROM employees e WHERE e.status = 'active'")
    assert done == ["R1"] and "e.termination_date IS NULL" in sql and "'active'" not in sql


def test_r1_leaves_status_in_active_on_leave():
    sql0 = "SELECT COUNT(*) FROM employees WHERE status IN ('active', 'on_leave')"
    assert w.exact_rules("Combien de salariés actifs ?", sql0) == (sql0, [])


def test_r4_current_salary_row_keeps_alias():
    sql, done = w.exact_rules("Salaire de base moyen actuel des cadres ?",
                              "SELECT AVG(s.base_salary) FROM salaries s JOIN employees e ON e.employee_id = s.employee_id")
    assert done == ["R4"] and "DISTINCT ON (employee_id)" in sql and ") s JOIN employees e" in sql


def test_r4_not_on_salary_history_or_when_already_current():
    hist = "SELECT AVG(base_salary) FROM salaries WHERE effective_date >= '2026-01-01'"
    assert w.exact_rules("Augmentation moyenne lors des révisions de salaire 2026 ?", hist)[1] == []
    cur = ("SELECT AVG(s.base_salary) FROM salaries s WHERE s.effective_date = (SELECT MAX(effective_date) FROM salaries x "
           "WHERE x.employee_id = s.employee_id)")
    assert w.exact_rules("Salaire moyen actuel ?", cur)[1] == []


def test_missing_rules_named():
    assert w.missing_rules("Quel a été le taux de turnover en 2025 ?",
                           "SELECT COUNT(*) FROM employees WHERE termination_date BETWEEN '2025-01-01' AND '2025-12-31'") == ["R8"]
    assert w.missing_rules("Salaire moyen des cadres ?", "SELECT AVG(base_salary) FROM salaries s JOIN salary_grid g "
                           "ON true WHERE g.status_label = 'Cadre'") == ["R5"]
    ok = ("SELECT AVG(s.base_salary) FROM salaries s JOIN employees e USING (employee_id) JOIN salary_grid g ON true "
          "WHERE g.status_label = 'Cadre' AND e.contract_type IN ('CDI','CDD')")
    assert w.missing_rules("Salaire moyen des cadres ?", ok) == []
    assert w.missing_rules("Combien de salariés à Lyon ?", "SELECT COUNT(*) FROM employees") == []
