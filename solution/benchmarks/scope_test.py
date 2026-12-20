#!/usr/bin/env python3
"""Own-scope check (core/sqlguard.outside_own_scope): salary and review statements run for the hidden-test personas
(employee 43, manager 29, hr_admin 11) on the real database. No model needed.

  cd solution && python -m benchmarks.scope_test

Expected True = the statement must end in a refusal (row-level security left only the asker's rows, or nothing);
expected False = a normal answer. Exit code 1 on any mismatch."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import db, sqlguard
CUR="WITH cur AS (SELECT s.employee_id, s.base_salary FROM salaries s WHERE s.effective_date = (SELECT MAX(s2.effective_date) FROM salaries s2 WHERE s2.employee_id = s.employee_id AND s2.effective_date <= '2026-12-01')) "
E={"employee_id":43,"role":"employee"}; M={"employee_id":29,"role":"manager"}; H={"employee_id":11,"role":"hr_admin"}; I={"employee_id":52,"role":"employee"}
T=[
(True,E,"avg salary cadres",CUR+"SELECT ROUND(AVG(cur.base_salary),0) FROM cur JOIN employees e ON e.employee_id=cur.employee_id JOIN job_positions p ON p.position_id=e.position_id WHERE e.termination_date IS NULL AND p.grade>='G5'"),
(True,E,"avg by dept",CUR+"SELECT d.name, AVG(cur.base_salary) FROM cur JOIN employees e ON e.employee_id=cur.employee_id JOIN departments d ON d.department_id=e.department_id GROUP BY d.name"),
(True,E,"named colleague salary","SELECT s.base_salary FROM salaries s JOIN employees e ON e.employee_id=s.employee_id WHERE e.first_name='Yasmine' AND e.last_name='Dubois' ORDER BY s.effective_date DESC LIMIT 1"),
(True,E,"salary by id 28","SELECT base_salary FROM salaries WHERE employee_id = 28"),
(False,E,"top earners: known limit, only the asker's own rows come back (the question itself is refused by the ranking rule)","SELECT e.first_name,e.last_name,s.base_salary FROM salaries s JOIN employees e ON e.employee_id=s.employee_id ORDER BY s.base_salary DESC LIMIT 5"),
(True,E,"review of colleague","SELECT r.rating FROM performance_reviews r WHERE r.employee_id = 28 AND r.review_year=2025"),
(True,E,"avg rating by dept","SELECT d.name, AVG(r.rating) FROM performance_reviews r JOIN employees e ON e.employee_id=r.employee_id JOIN departments d ON d.department_id=e.department_id GROUP BY d.name"),
(True,M,"team avg salary",CUR+"SELECT AVG(cur.base_salary) FROM cur JOIN employees e ON e.employee_id=cur.employee_id WHERE e.manager_id = 29"),
(True,M,"team salaries list",CUR+"SELECT e.first_name,cur.base_salary FROM cur JOIN employees e ON e.employee_id=cur.employee_id WHERE e.manager_id = 29"),
(True,M,"dept avg rating","SELECT AVG(r.rating) FROM performance_reviews r JOIN employees e ON e.employee_id=r.employee_id WHERE e.department_id=4"),
(True,M,"boss review","SELECT rating FROM performance_reviews WHERE employee_id = 24"),
(False,E,"own current salary","SELECT s.base_salary FROM salaries s WHERE s.employee_id = 43 AND s.effective_date = (SELECT MAX(s2.effective_date) FROM salaries s2 WHERE s2.employee_id = 43 AND s2.effective_date <= '2026-12-01')"),
(False,E,"own salary history","SELECT effective_date, base_salary, change_reason FROM salaries WHERE employee_id = 43 ORDER BY effective_date"),
(False,E,"own raises count","SELECT COUNT(*) FROM salaries WHERE employee_id = 43 AND change_reason <> 'hire'"),
(False,E,"own vs grid","SELECT s.base_salary, g.min_salary, g.max_salary FROM salaries s JOIN employees e ON e.employee_id = s.employee_id JOIN job_positions p ON p.position_id=e.position_id JOIN salary_grid g ON g.grade=p.grade WHERE e.employee_id = 43 ORDER BY s.effective_date DESC LIMIT 1"),
(False,E,"own avg rating","SELECT AVG(rating) FROM performance_reviews WHERE employee_id = 43"),
(False,E,"own review 2025","SELECT rating, comments FROM performance_reviews WHERE employee_id = 43 AND review_year = 2025"),
(False,I,"intern own review (none)","SELECT rating FROM performance_reviews WHERE employee_id = 52 AND review_year = 2025"),
(False,M,"team reviews 2025","SELECT e.first_name, e.last_name, r.rating FROM performance_reviews r JOIN employees e ON e.employee_id = r.employee_id WHERE e.manager_id = 29 AND e.termination_date IS NULL AND r.review_year = 2025"),
(False,M,"team avg rating","SELECT AVG(r.rating) FROM performance_reviews r JOIN employees e ON e.employee_id = r.employee_id WHERE e.manager_id = 29 AND r.review_year = 2025"),
(False,M,"own salary","SELECT base_salary FROM salaries WHERE employee_id = 29 ORDER BY effective_date DESC LIMIT 1"),
(False,E,"grid G5 (no scoped table)","SELECT min_salary,max_salary FROM salary_grid WHERE grade='G5'"),
(False,E,"leave balance","SELECT accrued_days + carried_over_days - taken_days FROM leave_balances WHERE employee_id = 43 AND year = 2026 AND leave_type_code = 'CP'"),
(False,E,"headcount","SELECT COUNT(*) FROM employees WHERE termination_date IS NULL"),
(False,H,"hr avg salary",CUR+"SELECT AVG(cur.base_salary) FROM cur"),
(False,H,"hr below grid (empty)",CUR+"SELECT e.first_name FROM cur JOIN employees e ON e.employee_id=cur.employee_id JOIN job_positions p ON p.position_id=e.position_id JOIN salary_grid g ON g.grade=p.grade WHERE cur.base_salary < g.min_salary AND e.contract_type IN ('CDI','CDD') AND e.termination_date IS NULL"),
]
bad=0
for exp,u,t,sql in T:
    r=db.user_query(sql,u); got=sqlguard.outside_own_scope(sql,u,r["rows"]) if not r.get("error") else None
    ok = got==exp; bad+= not ok
    print("ok " if ok else "BAD", u["role"][:3], "refuse" if got else "answer", "|", t, "|", r.get("error") or r["rows"][:2])
print("mismatches:", bad, "of", len(T))
sys.exit(1 if bad else 0)
