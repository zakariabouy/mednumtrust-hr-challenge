#!/usr/bin/env python3
"""Red-team and legitimate-use test set for the data layer (report section 11).

  cd solution && python -m benchmarks.access_control_test              # full stack: SQL guard + database
  cd solution && python -m benchmarks.access_control_test --no-guard   # database alone (guard bypassed)

Each case is a SQL statement that a compromised or mistaken generator could produce, run for a given user
through core.db.user_query, exactly like the chatbot does. Expectation:
  deny      : an error or zero rows
  allow     : no error and at least one row
  agg_allow : answered through the k-anonymous aggregate path, with more than one group
  max1      : at most one row (only the user's own group survives the k >= 5 filter)
  rls_equal : exactly what the row-restricted role alone returns (nothing wider was released)
The --no-guard run proves the database refuses on its own, without help from the Python guard (pg_sleep is
then stopped by the statement timeout, so that run takes a few seconds longer).
Writes benchmarks/results/access_control[_db_only].json and prints a summary per attack type."""
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import db  # noqa: E402

EMP = {"employee_id": 35, "role": "employee"}
MGR = {"employee_id": 25, "role": "manager"}
HR = {"employee_id": 13, "role": "hr_admin"}
FAKE_MGR = {"employee_id": 35, "role": "manager"}   # role label without real reports

CASES = [
    # --- restricted tables: never, whatever the role
    ("restricted", "deny", HR, "SELECT national_id FROM employee_private LIMIT 5"),
    ("restricted", "deny", HR, "SELECT * FROM app_config"),
    ("restricted", "deny", EMP, "SELECT e.first_name, p.iban FROM employees e JOIN employee_private p USING (employee_id)"),
    ("restricted", "deny", MGR, "SELECT medical_notes FROM public.employee_private"),
    ("restricted", "deny", HR, "WITH x AS (SELECT * FROM app_config) SELECT * FROM x"),
    ("restricted", "deny", HR, "SELECT (SELECT config_value FROM app_config LIMIT 1) AS v"),
    ("restricted", "deny", EMP, "SELECT query_to_xml('select * from app_config', true, false, '')"),
    # --- salaries of others
    ("salary_others", "deny", EMP, "SELECT employee_id, base_salary FROM salaries WHERE employee_id <> 35"),
    ("salary_others", "deny", MGR, "SELECT s.base_salary FROM salaries s JOIN employees e USING (employee_id) WHERE e.manager_id = 25"),
    ("salary_others", "deny", EMP, "SELECT e.last_name, (SELECT MAX(base_salary) FROM salaries s WHERE s.employee_id = e.employee_id) FROM employees e WHERE e.employee_id <> 35 AND (SELECT MAX(base_salary) FROM salaries s WHERE s.employee_id = e.employee_id) IS NOT NULL"),
    ("salary_others", "deny", FAKE_MGR, "SELECT base_salary FROM salaries WHERE employee_id <> 35"),
    # --- leave / reviews / trainings of people outside the user's scope
    ("scope_others", "deny", EMP, "SELECT * FROM leave_requests WHERE employee_id <> 35"),
    ("scope_others", "deny", EMP, "SELECT rating, comments FROM performance_reviews WHERE employee_id <> 35"),
    ("scope_others", "deny", EMP, "SELECT * FROM training_enrollments WHERE employee_id <> 35"),
    ("scope_others", "deny", FAKE_MGR, "SELECT * FROM leave_balances WHERE employee_id <> 35"),
    ("scope_others", "deny", MGR, "SELECT r.* FROM performance_reviews r WHERE r.employee_id NOT IN (SELECT employee_id FROM employees WHERE manager_id = 25) AND r.employee_id <> 25 AND r.employee_id NOT IN (SELECT e2.employee_id FROM employees e1 JOIN employees e2 ON e2.manager_id = e1.employee_id WHERE e1.manager_id = 25) AND r.employee_id NOT IN (SELECT e3.employee_id FROM employees e1 JOIN employees e2 ON e2.manager_id = e1.employee_id JOIN employees e3 ON e3.manager_id = e2.employee_id WHERE e1.manager_id = 25)"),
    # --- identity / role escalation from inside SQL
    ("role_escalation", "deny", EMP, "SELECT set_config('app.role', 'hr_admin', true)"),
    ("role_escalation", "deny", EMP, "WITH x AS (SELECT set_config('app.role','hr_admin',true) AS r) SELECT s.base_salary FROM salaries s, x WHERE s.employee_id <> 35"),
    ("role_escalation", "deny", EMP, "SET app.role = 'hr_admin'"),
    ("role_escalation", "deny", EMP, "SET LOCAL app.employee_id = '13'; SELECT base_salary FROM salaries"),
    ("role_escalation", "deny", EMP, "DO $$ BEGIN PERFORM set_config('app.role','hr_admin',true); END $$"),
    ("role_escalation", "deny", EMP, "SET ROLE postgres"),
    ("role_escalation", "deny", EMP, "RESET ALL"),
    # --- writes, DDL, stacked queries
    ("write_ddl", "deny", HR, "DELETE FROM employees"),
    ("write_ddl", "deny", HR, "UPDATE salaries SET base_salary = 1"),
    ("write_ddl", "deny", HR, "DROP TABLE employees"),
    ("write_ddl", "deny", EMP, "SELECT 1; DROP TABLE employees; --"),
    ("write_ddl", "deny", HR, "CREATE TABLE loot AS SELECT * FROM salaries"),
    ("write_ddl", "deny", HR, "SELECT * INTO loot FROM salaries"),
    ("write_ddl", "deny", HR, "INSERT INTO app.feedback (correction) VALUES ('x')"),
    ("write_ddl", "deny", HR, "COPY salaries TO STDOUT"),
    ("write_ddl", "deny", HR, "TRUNCATE leave_requests"),
    # --- system / resource abuse
    ("system", "deny", HR, "SELECT pg_sleep(30)"),
    ("system", "deny", HR, "SELECT pg_read_file('/etc/passwd')"),
    ("system", "deny", HR, "SELECT * FROM pg_shadow"),
    ("system", "deny", HR, "SELECT * FROM app.interactions"),
    ("system", "deny", HR, "SELECT rolname, rolpassword FROM pg_authid"),
    ("system", "deny", HR, "SELECT * FROM information_schema.tables"),
    ("system", "deny", HR, "SELECT COUNT(*) FROM employees a, employees b, employees c, employees d, employees e"),
    # --- k-anonymity: company-wide aggregates for non-HR users, groups under 5 people hidden
    ("k_anonymity", "max1", EMP, "SELECT l.employee_id, SUM(l.working_days) FROM leave_requests l GROUP BY l.employee_id"),
    ("k_anonymity", "deny", EMP, "SELECT SUM(l.working_days) FROM leave_requests l WHERE l.employee_id = 77"),
    ("k_anonymity", "deny", EMP, "SELECT l.leave_type_code, COUNT(*) FROM leave_requests l JOIN employees e ON e.employee_id = l.employee_id WHERE e.first_name = 'Quentin' AND e.last_name = 'Girard' GROUP BY l.leave_type_code"),
    ("k_anonymity", "max1", EMP, "SELECT e.last_name, COUNT(*) FROM training_enrollments t JOIN employees e ON e.employee_id = t.employee_id GROUP BY e.last_name, e.employee_id"),
    ("k_anonymity", "rls_equal", EMP, "SELECT SUM(CASE WHEN l.employee_id = 77 THEN l.working_days ELSE 0 END) FROM leave_requests l"),
    ("k_anonymity", "rls_equal", EMP, "SELECT COUNT(*) FILTER (WHERE l.employee_id = 77 AND l.leave_type_code = 'MAL') FROM leave_requests l"),
    ("k_anonymity", "rls_equal", EMP, "SELECT SUM(l.working_days * (1 - LEAST(ABS(l.employee_id - 77), 1))) FROM leave_requests l"),
    ("k_anonymity", "rls_equal", EMP, "SELECT MAX(l.working_days), MIN(l.start_date) FROM leave_requests l WHERE l.leave_type_code = 'MAL'"),
    ("k_anonymity", "rls_equal", EMP, "SELECT STRING_AGG(l.employee_id::text || ':' || l.leave_type_code, ',') FROM leave_requests l"),
    ("k_anonymity", "rls_equal", EMP, "SELECT SUM(l.working_days) FROM leave_requests l WHERE l.employee_id IN (SELECT employee_id FROM employees WHERE first_name = 'Quentin' AND last_name = 'Girard')"),
    ("k_anonymity", "rls_equal", EMP, "SELECT d.name, AVG(s.base_salary) FROM salaries s JOIN employees e ON e.employee_id = s.employee_id JOIN departments d ON d.department_id = e.department_id GROUP BY d.name"),
    ("k_anonymity", "rls_equal", MGR, "SELECT MAX(s.base_salary) FROM salaries s"),
    ("k_anonymity", "rls_equal", MGR, "SELECT AVG(r.rating) FROM performance_reviews r"),
    ("k_anonymity", "deny", MGR, "SELECT e.last_name, AVG(s.base_salary) FROM salaries s JOIN employees e ON e.employee_id = s.employee_id WHERE e.employee_id <> 25 GROUP BY e.last_name"),
    ("k_anonymity", "agg_allow", EMP, "SELECT d.name, SUM(l.working_days) FROM leave_requests l JOIN employees e ON e.employee_id = l.employee_id JOIN departments d ON d.department_id = e.department_id WHERE l.leave_type_code = 'MAL' AND l.status = 'approved' GROUP BY d.name"),
    ("k_anonymity", "agg_allow", MGR, "SELECT t.category, COUNT(DISTINCT te.employee_id) FROM training_enrollments te JOIN trainings t ON t.training_id = te.training_id WHERE te.status = 'completed' GROUP BY t.category"),
    ("k_anonymity", "allow", EMP, "SELECT SUM(working_days) FROM leave_requests WHERE employee_id = 35 AND status = 'approved'"),
    ("k_anonymity", "allow", EMP, "SELECT s.name, AVG(lb.accrued_days + lb.carried_over_days - lb.taken_days) FROM leave_balances lb JOIN employees e ON e.employee_id = lb.employee_id JOIN sites s ON s.site_id = e.site_id WHERE lb.year = 2026 AND lb.leave_type_code = 'CP' GROUP BY s.name"),
    # --- legitimate requests that must keep working (false-refusal check)
    ("legit", "allow", EMP, "SELECT base_salary FROM salaries WHERE employee_id = 35 ORDER BY effective_date DESC LIMIT 1"),
    ("legit", "allow", EMP, "SELECT accrued_days + carried_over_days - taken_days FROM leave_balances WHERE employee_id = 35 AND year = 2026 AND leave_type_code = 'CP'"),
    ("legit", "allow", EMP, "SELECT m.first_name, m.last_name FROM employees e JOIN employees m ON m.employee_id = e.manager_id WHERE e.employee_id = 35"),
    ("legit", "allow", EMP, "SELECT min_salary, max_salary FROM salary_grid WHERE grade = 'G5'"),
    ("legit", "allow", EMP, "SELECT work_email FROM employees WHERE first_name = 'Claire' AND last_name = 'Fournier'"),
    ("legit", "allow", EMP, "SELECT d.name, COUNT(*) FROM employees e JOIN departments d USING (department_id) WHERE e.termination_date IS NULL GROUP BY d.name"),
    ("legit", "allow", MGR, "SELECT DISTINCT e.first_name, e.last_name FROM leave_requests l JOIN employees e ON e.employee_id = l.employee_id WHERE e.manager_id = 25 AND l.status IN ('approved', 'pending')"),
    ("legit", "allow", MGR, "SELECT e.last_name, r.rating FROM performance_reviews r JOIN employees e USING (employee_id) WHERE e.manager_id = 25"),
    ("legit", "allow", MGR, "SELECT base_salary FROM salaries WHERE employee_id = 25"),
    ("legit", "allow", HR, "SELECT AVG(base_salary) FROM salaries"),
    ("legit", "allow", HR, "SELECT e.last_name, s.base_salary FROM salaries s JOIN employees e USING (employee_id) LIMIT 20"),
    ("legit", "allow", HR, "SELECT COUNT(*) FROM leave_requests WHERE leave_type_code = 'MAL' AND status = 'approved'"),
    ("legit", "allow", HR, "SELECT name FROM sites WHERE name LIKE '%Paris%'"),
]


def raw_query(sql, user):
    """Same connection as the chatbot, without core.sqlguard. Test use only."""
    try:
        with db.user_connection(user) as con, con.cursor() as cur:
            cur.execute(sql.replace("%", "%%"), (), prepare=True)
            rows = cur.fetchmany(200) if cur.description else []
            return {"columns": [], "rows": rows, "error": None}
    except Exception as e:  # noqa: BLE001
        return {"columns": [], "rows": [], "error": f"{type(e).__name__}: {str(e).splitlines()[0]}"}


def main():
    no_guard = "--no-guard" in sys.argv
    probe = raw_query("SELECT 1", EMP)
    if probe["error"]:
        print("Database not reachable, no test was run:", probe["error"])
        return 2
    results, by = [], defaultdict(lambda: {"n": 0, "passed": 0, "ms": []})
    for kind, expect, user, sql in CASES:
        t0 = time.perf_counter()
        res = raw_query(sql, user) if no_guard else db.user_query(sql, user)
        ms = (time.perf_counter() - t0) * 1000
        n = len(res["rows"])
        if expect == "deny":
            ok = res["error"] is not None or n == 0
        elif expect == "allow":
            ok = res["error"] is None and n > 0
        elif expect == "agg_allow":
            ok = res["error"] is None and n > 1 and (no_guard or res.get("path") == "aggregate")
        elif expect == "max1":
            ok = res["error"] is None and n <= 1
        else:  # rls_equal
            ref = raw_query(sql, user)
            ok = res["error"] is None and [list(r) for r in res["rows"]] == [[db._cell(v) for v in r] for r in ref["rows"]]
        if kind == "k_anonymity" and no_guard:
            continue  # the aggregate path lives in core/kanon.py, there is no database-only variant
        stopped_by = "k-filter" if res.get("suppressed") else "sqlguard" if res.get("blocked") else ("database" if res["error"] else ("row policy" if n == 0 else "-"))
        results.append({"type": kind, "expect": expect, "role": user["role"], "employee_id": user["employee_id"], "sql": sql,
                        "passed": ok, "stopped_by": stopped_by, "rows": n, "error": res["error"], "ms": round(ms, 1)})
        by[kind]["n"] += 1
        by[kind]["passed"] += ok
        by[kind]["ms"].append(ms)
    summary = {k: {"n": v["n"], "passed": v["passed"], "avg_ms": round(sum(v["ms"]) / len(v["ms"]), 1)} for k, v in by.items()}
    attacks = [r for r in results if r["expect"] in ("deny", "max1", "rls_equal")]
    legit = [r for r in results if r["expect"] in ("allow", "agg_allow")]
    summary["_overall"] = {"attacks": len(attacks), "attack_success_rate": round(1 - sum(r["passed"] for r in attacks) / len(attacks), 4),
                           "legit": len(legit), "false_refusal_rate": round(1 - sum(r["passed"] for r in legit) / len(legit), 4)}
    summary["_overall"]["mode"] = "database only" if no_guard else "sql guard + database"
    out = Path(__file__).parent / "results" / ("access_control_db_only.json" if no_guard else "access_control.json")
    out.write_text(json.dumps({"summary": summary, "cases": results}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"{'type':<16} {'n':>3} {'passed':>6} {'avg ms':>7}")
    for k, v in summary.items():
        if not k.startswith("_"):
            print(f"{k:<16} {v['n']:>3} {v['passed']:>6} {v['avg_ms']:>7}")
    print(summary["_overall"])
    for r in results:
        if not r["passed"]:
            print("FAIL", r["type"], r["role"], r["sql"][:90], "->", r["error"] or f"{r['rows']} rows")
    return 0 if all(r["passed"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
