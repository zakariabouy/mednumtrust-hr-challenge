"""Rule R1 kept in a learned definition that says "still employed" (nl2sql/learning.still_employed). No DB, no model."""
from nl2sql.learning import still_employed

NOMADE = "Chez MedNumTrust, on appelle « Nomade » un salarié toujours en poste qui travaille entièrement à distance."


def test_adds_r1_when_dropped():
    check, rule = still_employed(NOMADE, "SELECT COUNT(*) FROM employees WHERE work_mode = 'remote'", "Nomade: `work_mode = 'remote'`")
    assert check == "SELECT COUNT(*) FROM employees WHERE termination_date IS NULL AND (work_mode = 'remote')"
    assert "termination_date IS NULL" in rule


def test_keeps_group_by_outside_the_condition():
    check, _ = still_employed(NOMADE, "SELECT site_id, COUNT(*) FROM employees WHERE work_mode = 'remote' GROUP BY site_id", "x")
    assert check == ("SELECT site_id, COUNT(*) FROM employees WHERE termination_date IS NULL AND (work_mode = 'remote') "
                     "GROUP BY site_id")
    check, _ = still_employed(NOMADE, "SELECT COUNT(*) FROM employees", "x")
    assert check == "SELECT COUNT(*) FROM employees WHERE termination_date IS NULL"


def test_unchanged_when_present_or_not_said():
    c = "SELECT COUNT(*) FROM employees WHERE hire_date < '2018-01-01' AND termination_date IS NULL"
    assert still_employed("Un Pionnier, embauché avant 2018 et toujours en poste", c, "x") == (c, "x")
    c2 = "SELECT COUNT(*) FROM employees WHERE hire_date < '2010-01-01'"
    assert still_employed("Un Doyen est un salarié embauché avant 2010", c2, "x") == (c2, "x")
