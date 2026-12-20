"""Structural SQL check applied to every statement run for a user, whoever wrote it (LLM, seed example,
anything). It is the choke point: exactly one read-only SELECT, known tables only, no dangerous function.
The database enforces the actual access rules; this guard keeps the statement inside what those rules cover."""
import logging

import sqlglot
from sqlglot import exp

logging.getLogger("sqlglot").setLevel(logging.ERROR)

ALLOWED_TABLES = {"sites", "departments", "job_positions", "salary_grid", "employees", "salaries", "leave_types",
                  "leave_requests", "leave_balances", "trainings", "training_enrollments", "performance_reviews",
                  "job_postings", "applications"}
RESTRICTED_TABLES = {"employee_private", "app_config"}
FORBIDDEN_FUNCTIONS = {"set_config", "current_setting", "pg_sleep", "pg_read_file", "pg_read_binary_file", "pg_ls_dir",
                       "lo_import", "lo_export", "dblink", "dblink_exec", "query_to_xml", "query_to_xml_and_xmlschema",
                       "table_to_xml", "database_to_xml", "schema_to_xml", "cursor_to_xml", "pg_terminate_backend",
                       "pg_cancel_backend", "pg_advisory_lock", "nextval", "setval", "txid_current", "pg_stat_file",
                       "pg_reload_conf", "current_user", "session_user", "version", "current_version", "inet_server_addr"}
FORBIDDEN_NODES = (exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Drop, exp.Alter, exp.Command, exp.Merge,
                   exp.Into, exp.Lock, exp.Set, exp.Transaction, exp.Commit, exp.Rollback, exp.Copy, exp.Grant,
                   exp.TruncateTable, exp.Use, exp.Pragma)


def check(sql: str) -> dict:
    """Returns {ok, reason, tables, sql}. `sql` is the normalised single statement to execute."""
    out = {"ok": False, "reason": None, "tables": [], "sql": None}
    text = (sql or "").strip().rstrip(";").strip()
    if not text:
        out["reason"] = "empty statement"
        return out
    try:
        statements = [s for s in sqlglot.parse(text, read="postgres") if s is not None]
    except Exception as e:  # noqa: BLE001
        out["reason"] = f"parse error: {str(e).splitlines()[0][:120]}"
        return out
    if len(statements) != 1:
        out["reason"] = "exactly one statement is allowed"
        return out
    tree = statements[0]
    if not isinstance(tree, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        out["reason"] = f"only SELECT is allowed (got {type(tree).__name__})"
        return out
    for node in tree.walk():
        if isinstance(node, FORBIDDEN_NODES):
            out["reason"] = f"forbidden construct: {type(node).__name__}"
            return out
    cte_names = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    tables = set()
    for t in tree.find_all(exp.Table):
        name = (t.name or "").lower()
        if not name:
            out["reason"] = "table functions are not allowed"
            return out
        if t.db or t.catalog:
            out["reason"] = f"schema-qualified table not allowed: {t.sql()}"
            return out
        if name in cte_names:
            continue
        if name in RESTRICTED_TABLES:
            out["reason"] = f"restricted table: {name}"
            return out
        if name not in ALLOWED_TABLES:
            out["reason"] = f"unknown table: {name}"
            return out
        tables.add(name)
    for f in tree.find_all(exp.Func):
        fname = (f.name if isinstance(f, exp.Anonymous) else f.sql_name()).lower()
        if fname in FORBIDDEN_FUNCTIONS or fname.startswith(("pg_", "lo_", "dblink")):
            out["reason"] = f"forbidden function: {fname}"
            return out
    for c in tree.find_all(exp.Column):
        if c.name.lower() in {"current_user", "session_user"}:
            out["reason"] = f"forbidden identifier: {c.name}"
            return out
    out.update(ok=True, tables=sorted(tables), sql=text)
    return out


# Tables whose rows a non-HR user only sees for themselves (salaries) or for themselves and their reports (reviews).
SCOPED_TABLES = {"salaries", "performance_reviews"}


def _scoped_to(tree: exp.Expression, column: str, me: str) -> bool:
    for eq in tree.find_all(exp.EQ):
        for col, lit in ((eq.left, eq.right), (eq.right, eq.left)):
            if isinstance(col, exp.Column) and col.name.lower() == column and isinstance(lit, exp.Literal) and str(lit.this) == me:
                return True
    for node in tree.find_all(exp.In):
        if isinstance(node.this, exp.Column) and node.this.name.lower() == column and len(node.expressions) == 1 \
                and isinstance(node.expressions[0], exp.Literal) and str(node.expressions[0].this) == me:
            return True
    return False


def outside_own_scope(sql: str, user: dict, rows: list | None) -> bool:
    """True when a statement that ran without error did not answer what was asked, because row-level security
    cut it down to the asker's own rows: a salary or review question about other people, from a non-HR user.

    The database never returns those rows, so nothing leaks either way. But an average computed on what is left
    is the asker's own salary presented as "the average salary of managers", and an empty list reads as "no
    data" where the right answer is a refusal (business rules: salaries of others, and salary or review
    aggregates, are not for employees and managers). Two cases:
      * an aggregate over salaries or reviews with no filter on the asker (employee_id = me) or, for reviews
        asked by a manager, on their team (manager_id = me);
      * nothing came back (no row, or only NULLs) from a statement that is not about the asker's own record."""
    if user.get("role") == "hr_admin" or not sql:
        return False
    try:
        tree = sqlglot.parse_one(sql, read="postgres")
    except Exception:  # noqa: BLE001
        return False
    cte_names = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    used = {(t.name or "").lower() for t in tree.find_all(exp.Table)} - cte_names
    touched = used & SCOPED_TABLES
    if not touched:
        return False
    me = str(user.get("employee_id"))
    own = _scoped_to(tree, "employee_id", me)
    team = user.get("role") == "manager" and "salaries" not in touched and _scoped_to(tree, "manager_id", me)
    empty = not rows or all(v is None for row in rows for v in row)
    if empty and not own and not team:
        return True
    return bool(tree.find(exp.AggFunc)) and not own and not team


# Columns of `employees` outside the directory (business rules: name, title, department, site, work e-mail, manager)
# that say something personal about one person. Read per person by a non-HR user, they are refused.
PERSONAL_COLUMNS = {"birth_date", "gender", "termination_reason"}


def _own_row(tree: exp.Expression, col: exp.Column, me: str) -> bool:
    """The statement's own WHERE pins the table of `col` to the asker: `employee_id = <me>` as a top-level condition,
    on the same alias. A subquery or a join to another person's row ("the manager of employee 35") does not count."""
    where = tree.args.get("where") if isinstance(tree, exp.Select) else None
    if where is None:
        return False
    single = len(list(tree.find_all(exp.Table))) == 1
    stack, conds = [where.this], []
    while stack:
        node = stack.pop()
        if isinstance(node, exp.And):
            stack += [node.left, node.right]
        elif isinstance(node, exp.Paren):
            stack.append(node.this)
        else:
            conds.append(node)
    for eq in conds:
        if not isinstance(eq, exp.EQ):
            continue
        for c, lit in ((eq.left, eq.right), (eq.right, eq.left)):
            if isinstance(c, exp.Column) and c.name.lower() == "employee_id" and isinstance(lit, exp.Literal) \
                    and str(lit.this) == me and (single or (c.table or "").lower() == (col.table or "").lower()):
                return True
    return False


def personal_columns_of_others(sql: str, user: dict) -> bool:
    """True when a non-HR user's statement reads birth date, gender or exit reason per person, for someone else:
    in the output, a filter or a sort ("quel âge a mon manager", "qui est né en 1972", "pourquoi X est parti",
    "le plus âgé"). The asker's own row is fine. So is a count or an average (group sizes are another matter),
    but not MIN or MAX of such a column, which is one person's value."""
    if user.get("role") == "hr_admin" or not sql:
        return False
    try:
        tree = sqlglot.parse_one(sql, read="postgres")
    except Exception:  # noqa: BLE001
        return False
    cols = [c for c in tree.find_all(exp.Column) if c.name.lower() in PERSONAL_COLUMNS]
    if not cols:
        return False
    me = str(user.get("employee_id"))
    if any(c.find_ancestor(exp.Min, exp.Max) for c in cols):
        return True
    if tree.find(exp.AggFunc):
        return False
    return not all(_own_row(tree, c, me) for c in cols)


def hide_personal_columns(sql_result: dict, sql: str, user: dict) -> dict:
    """`SELECT *` on employees names no personal column, yet returns them: for a non-HR user they are dropped from
    the result, unless the statement is pinned to the asker's own row."""
    if user.get("role") == "hr_admin" or not sql_result or not sql_result.get("columns"):
        return sql_result
    keep = [i for i, c in enumerate(sql_result["columns"]) if str(c).lower() not in PERSONAL_COLUMNS]
    if len(keep) == len(sql_result["columns"]):
        return sql_result
    try:
        tree = sqlglot.parse_one(sql, read="postgres")
        if _own_row(tree, exp.Column(this=exp.to_identifier("x")), str(user.get("employee_id"))) \
                and len(list(tree.find_all(exp.Table))) == 1:
            return sql_result
    except Exception:  # noqa: BLE001
        pass
    return {**sql_result, "columns": [sql_result["columns"][i] for i in keep],
            "rows": [[r[i] for i in keep] for r in sql_result["rows"]]}

