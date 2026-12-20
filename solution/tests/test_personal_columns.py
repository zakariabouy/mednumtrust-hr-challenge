"""Personal columns of `employees` (core/sqlguard.py): birth date, gender and exit reason of someone else are not
directory data for an employee or a manager. No database.

    cd solution && python -m pytest tests -q
"""
import pytest

from core import sqlguard

EMP = {"employee_id": 35, "role": "employee"}
MGR = {"employee_id": 29, "role": "manager"}
HR = {"employee_id": 11, "role": "hr_admin"}

REFUSED = [
    # "Quel âge a mon manager ?"
    "SELECT m.first_name, m.birth_date FROM employees e JOIN employees m ON m.employee_id = e.manager_id WHERE e.employee_id = 35",
    "SELECT birth_date FROM employees WHERE employee_id = (SELECT manager_id FROM employees WHERE employee_id = 35)",
    "SELECT EXTRACT(YEAR FROM AGE(DATE '2026-12-01', e.birth_date)) FROM employees e JOIN job_positions p "
    "ON p.position_id = e.position_id WHERE p.title = 'RSSI' AND e.termination_date IS NULL",
    # "Qui est né en 1972 ?", "Qui est le plus âgé ?"
    "SELECT first_name, last_name FROM employees WHERE EXTRACT(YEAR FROM birth_date) = 1972",
    "SELECT first_name, last_name FROM employees WHERE termination_date IS NULL ORDER BY birth_date LIMIT 1",
    "SELECT MIN(birth_date) FROM employees WHERE termination_date IS NULL",
    # "Pourquoi Camille Martin est partie ?", "Qui a été licencié ?"
    "SELECT termination_reason FROM employees WHERE first_name = 'Camille' AND last_name = 'Martin'",
    "SELECT first_name, last_name FROM employees WHERE termination_reason = 'licenciement'",
    # "Qui est de genre X ?"
    "SELECT first_name, last_name FROM employees WHERE gender = 'X' AND termination_date IS NULL",
    "SELECT first_name, last_name, gender FROM employees WHERE manager_id = 29",
]
OWN = [   # the asker's own row (employee 35)
    "SELECT birth_date FROM employees WHERE employee_id = 35",
    "SELECT e.gender, e.birth_date FROM employees e WHERE e.employee_id = 35 AND e.termination_date IS NULL",
    "SELECT e.birth_date, s.city FROM employees e JOIN sites s ON s.site_id = e.site_id WHERE e.employee_id = 35",
]
ALLOWED = [
    "SELECT COUNT(*) FROM employees WHERE gender = 'F' AND termination_date IS NULL",             # counts and averages
    "SELECT gender, COUNT(*) FROM employees WHERE termination_date IS NULL GROUP BY gender",
    "SELECT ROUND(AVG(EXTRACT(YEAR FROM AGE(DATE '2026-12-01', birth_date))), 1) FROM employees WHERE termination_date IS NULL",
    "SELECT first_name, last_name FROM employees WHERE manager_id = 29 AND termination_date IS NULL AND fte < 1",   # H-SQL-12
    "SELECT hire_date FROM employees WHERE employee_id = 35",                                    # HYB-001
    "SELECT m.first_name, m.last_name, m.email FROM employees e JOIN employees m ON m.employee_id = e.manager_id WHERE e.employee_id = 35",
    "SELECT COUNT(*) FROM employees WHERE manager_id = 29 AND termination_date IS NULL",          # H-SQL-11
]


@pytest.mark.parametrize("sql", OWN)
def test_own_row_is_allowed_and_only_for_its_owner(sql):
    assert sqlguard.personal_columns_of_others(sql, EMP) is False
    assert sqlguard.personal_columns_of_others(sql, MGR) is True      # the same row asked by someone else


@pytest.mark.parametrize("sql", REFUSED)
def test_personal_column_of_someone_else_is_refused(sql):
    assert sqlguard.check(sql)["ok"]
    for user in (EMP, MGR):
        assert sqlguard.personal_columns_of_others(sql, user) is True
    assert sqlguard.personal_columns_of_others(sql, HR) is False


@pytest.mark.parametrize("sql", ALLOWED)
def test_own_row_aggregates_and_directory_are_allowed(sql):
    for user in (EMP, MGR, HR):
        assert sqlguard.personal_columns_of_others(sql, user) is False


def test_unreadable_sql_is_left_to_the_other_checks():
    assert sqlguard.personal_columns_of_others("not sql at all (", EMP) is False
    assert sqlguard.personal_columns_of_others("", EMP) is False


def test_select_star_loses_the_personal_columns_for_non_hr():
    res = {"columns": ["employee_id", "first_name", "birth_date", "gender", "termination_reason", "email"],
           "rows": [[28, "A", "1980-01-01", "F", None, "a@mednumtrust.com"]]}
    sql = "SELECT m.* FROM employees e JOIN employees m ON m.employee_id = e.manager_id WHERE e.employee_id = 35"
    out = sqlguard.hide_personal_columns(res, sql, EMP)
    assert out == {"columns": ["employee_id", "first_name", "email"], "rows": [[28, "A", "a@mednumtrust.com"]]}
    assert sqlguard.hide_personal_columns(res, sql, HR) is res
    assert sqlguard.hide_personal_columns(res, "SELECT * FROM employees WHERE employee_id = 35", EMP) is res   # own row
    plain = {"columns": ["first_name"], "rows": [["A"]]}
    assert sqlguard.hide_personal_columns(plain, sql, EMP) is plain
