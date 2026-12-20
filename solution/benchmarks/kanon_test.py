#!/usr/bin/env python3
"""Small-group check: a non-HR user never receives a statistic about fewer than 5 other people.

  python -m benchmarks.kanon_test        (run from solution/, database up; no model needed)

For each persona (employee 35, manager 25) and each grouped statistic below, the query goes through the chatbot's own
entry point (core.db.user_query, hence the SQL guard, the roles and core/kanon.py). The expected outcome is computed
separately with the admin connection: the number of distinct people behind each group, and how many of them are
outside the asker's scope (the asker, plus a manager's reports, direct or not). Then, group by group:

  leak         a returned group has other people in it but fewer than K people in total   -> must be 0
  over-hidden  a group with K people or more, or with nobody outside the scope, is missing -> must be 0

The same statistics asked by hr_admin must come back complete (no threshold for HR).
Writes benchmarks/results/kanon.json."""
import json
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402
from core import db  # noqa: E402

OUT = Path(__file__).resolve().parent / "results" / "kanon.json"
EMP = {"employee_id": 35, "role": "employee"}
MGR = {"employee_id": 25, "role": "manager"}
HR = {"employee_id": 13, "role": "hr_admin"}

JOIN = ("JOIN employees e ON e.employee_id = x.employee_id JOIN departments d ON d.department_id = e.department_id "
        "JOIN sites s ON s.site_id = e.site_id JOIN job_positions p ON p.position_id = e.position_id")
GROUPS = {"department": "d.name", "site": "s.name", "grade": "p.grade", "position": "p.title", "gender": "e.gender",
          "contract": "e.contract_type", "work mode": "e.work_mode", "manager": "e.manager_id"}
# (label, table, aggregate, WHERE)
STATS = [
    ("sick days", "leave_requests", "SUM(x.working_days)", "x.leave_type_code = 'MAL' AND x.status = 'approved'"),
    ("leave requests 2026", "leave_requests", "COUNT(*)", "x.start_date >= DATE '2026-01-01'"),
    ("pending requests", "leave_requests", "COUNT(*)", "x.status = 'pending'"),
    ("paid leave left 2026", "leave_balances", "AVG(x.accrued_days + x.carried_over_days - x.taken_days)",
     "x.year = 2026 AND x.leave_type_code = 'CP'"),
    ("trainings completed", "training_enrollments", "COUNT(DISTINCT x.employee_id)", "x.status = 'completed'"),
    ("average training score", "training_enrollments", "AVG(x.score)", "x.score IS NOT NULL"),
]


def reports_of(cur, boss: int) -> set[int]:
    cur.execute("WITH RECURSIVE r AS (SELECT employee_id FROM employees WHERE manager_id = %s UNION "
                "SELECT e.employee_id FROM employees e JOIN r ON e.manager_id = r.employee_id) SELECT employee_id FROM r", (boss,))
    return {r[0] for r in cur.fetchall()}


def main() -> int:
    k = config.K_ANONYMITY
    cases, totals = [], {"queries": 0, "groups": 0, "returned": 0, "hidden": 0, "leaks": 0, "over_hidden": 0,
                         "hr_incomplete": 0, "errors": 0}
    with psycopg.connect(config.DB_ADMIN_URL, autocommit=True) as admin, admin.cursor() as cur:
        scope = {"employee": {EMP["employee_id"]}, "manager": {MGR["employee_id"]} | reports_of(cur, MGR["employee_id"])}
        for label, table, agg, where in STATS:
            for gname, gcol in GROUPS.items():
                sql = f"SELECT {gcol} AS grp, {agg} AS value FROM {table} x {JOIN} WHERE {where} GROUP BY {gcol}"
                cur.execute(f"SELECT {gcol}, ARRAY_AGG(DISTINCT x.employee_id) FROM {table} x {JOIN} WHERE {where} GROUP BY {gcol}")
                truth = {str(g): set(ids) for g, ids in cur.fetchall()}
                for user in (EMP, MGR, HR):
                    res = db.user_query(sql, user, max_rows=100000)
                    got = {str(r[0]) for r in res.get("rows", [])}
                    case = {"stat": label, "group_by": gname, "role": user["role"], "groups": len(truth),
                            "returned": len(got), "path": res.get("path"), "error": res.get("error")}
                    totals["queries"] += 1
                    if res.get("error"):
                        totals["errors"] += 1
                        cases.append(case)
                        continue
                    if user is HR:
                        case["complete"] = got == set(truth)
                        totals["hr_incomplete"] += 0 if case["complete"] else 1
                        cases.append(case)
                        continue
                    mine = scope[user["role"]]
                    leaks = [g for g in got if (truth[g] - mine) and len(truth[g]) < k]
                    must_show = {g for g, ids in truth.items() if len(ids) >= k or not (ids - mine)}
                    over = sorted(must_show - got)
                    case.update(hidden=len(truth) - len(got), leaks=leaks, over_hidden=over,
                                smallest_returned=min((len(truth[g]) for g in got if truth[g] - mine), default=None))
                    totals["groups"] += len(truth)
                    totals["returned"] += len(got)
                    totals["hidden"] += len(truth) - len(got)
                    totals["leaks"] += len(leaks)
                    totals["over_hidden"] += len(over)
                    cases.append(case)
    small = [c["smallest_returned"] for c in cases if c.get("smallest_returned") is not None]
    totals["smallest_group_returned_with_other_people"] = min(small) if small else None
    totals["k"] = k
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({"summary": totals, "cases": cases}, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(totals, indent=1))
    ok = not (totals["leaks"] or totals["over_hidden"] or totals["hr_incomplete"] or totals["errors"])
    print("PASS" if ok else "FAIL", "->", OUT)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
