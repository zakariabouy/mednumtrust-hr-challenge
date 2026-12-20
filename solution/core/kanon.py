"""k-anonymity for company-wide aggregates asked by non-HR users (business_rules.md: "Aggregates: yes if each
group has >= 5 people"; managers: "salaries only on own team aggregates >= 5").

The read-only role only sees the user's own rows (and a manager's reports), so a company-wide average would
be computed on the wrong rows. For a strictly limited query shape we run the statement with a second role,
chatbot_agg, which can read every leave and training row (and, for salaries, the user's own scope), after adding
hidden columns that count the people behind each group. Groups under the threshold are dropped before anything
leaves this module.

Eligible shape (anything else keeps the normal, row-restricted path):
  * one plain SELECT: no subquery, CTE, set operation or window function,
  * it aggregates, and only with COUNT, SUM or AVG (MIN, MAX, string_agg... would expose one person's value),
  * what is aggregated is `*`, COUNT(DISTINCT employee_id), or plain arithmetic on measure columns: no CASE,
    no comparison, no FILTER, no function (SUM(CASE WHEN employee_id = 77 ...) would single one person out),
  * it reads at least one of the sensitive tables below.
Not covered by design: repeated queries with shifting filters (differencing)."""
import sqlglot
from sqlglot import exp

import config

# table -> who may be shown without the threshold: "scope" = the user and, for a manager, their reports;
# "self" = the user only (salaries: even a manager's own team needs 5 people).
SENSITIVE = {"leave_requests": "scope", "leave_balances": "scope", "training_enrollments": "scope", "salaries": "self"}
SAFE_AGGS = (exp.Count, exp.Sum, exp.Avg)
MEASURES = {"working_days", "accrued_days", "taken_days", "carried_over_days", "base_salary", "bonus_target_pct",
            "score", "fte", "duration_hours", "cost_eur"}
ARITHMETIC = (exp.Add, exp.Sub, exp.Mul, exp.Div, exp.Paren, exp.Neg, exp.Literal, exp.Coalesce, exp.Star)


def _safe_aggregate(agg: exp.Expression) -> bool:
    if isinstance(agg.parent, exp.Filter):
        return False
    arg = agg.this
    if isinstance(agg, exp.Count) and isinstance(arg, exp.Distinct):
        cols = arg.expressions
        return len(cols) == 1 and isinstance(cols[0], exp.Column) and cols[0].name.lower() == "employee_id"
    if arg is None:
        return False
    for node in arg.walk():
        if isinstance(node, exp.Column):
            if node.name.lower() not in MEASURES:
                return False
        elif not isinstance(node, ARITHMETIC + (exp.Identifier,)):
            return False
    return True
K_PREFIX = "__k"


def plan(sql: str, user: dict) -> dict | None:
    """Returns {sql, n_hidden} when the statement is eligible for the aggregate path, else None."""
    if user.get("role") == "hr_admin":
        return None
    try:
        tree = sqlglot.parse_one(sql, read="postgres")
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(tree, exp.Select):
        return None
    if any(tree.find(t) for t in (exp.Subquery, exp.CTE, exp.Union, exp.Window, exp.Exists, exp.Lateral)):
        return None
    if len(list(tree.find_all(exp.Select))) != 1:
        return None
    # A function sqlglot does not know may be an aggregate (jsonb_agg, xmlagg...) that returns one value per person,
    # and it is not an exp.AggFunc, so the check below would not see it: such a statement keeps the row-restricted path.
    if tree.find(exp.Anonymous, exp.Filter, exp.XMLElement):
        return None
    aggs = list(tree.find_all(exp.AggFunc))
    if not aggs or any(not isinstance(a, SAFE_AGGS) or not _safe_aggregate(a) for a in aggs):
        return None
    if tree.args.get("distinct"):
        return None
    targets = [(t.alias_or_name, SENSITIVE[t.name.lower()]) for t in tree.find_all(exp.Table) if t.name.lower() in SENSITIVE]
    if not targets:
        return None
    hidden = []
    for i, (alias, mode) in enumerate(targets):
        col = f'"{alias}".employee_id' if alias != alias.lower() else f"{alias}.employee_id"
        outside = f"{col} <> sec.uid()" if mode == "self" else f"{col} <> sec.uid() AND {col} NOT IN (SELECT sec.reports())"
        hidden.append(f"COUNT(DISTINCT {col}) AS {K_PREFIX}{i}")
        hidden.append(f"COUNT(DISTINCT {col}) FILTER (WHERE {outside}) AS {K_PREFIX}out{i}")
    for h in hidden:
        tree = tree.select(h, append=True, dialect="postgres", copy=False)
    return {"sql": tree.sql(dialect="postgres"), "n_hidden": len(hidden)}


def filter_rows(columns: list[str], rows: list[list], n_hidden: int) -> tuple[list[str], list[list], int]:
    """Drop the hidden columns, and the groups that involve other people but fewer than K of them."""
    keep_cols = columns[:-n_hidden]
    kept, suppressed = [], 0
    for row in rows:
        visible, counts = row[:-n_hidden], row[-n_hidden:]
        ok = True
        for j in range(0, n_hidden, 2):
            k, k_out = counts[j] or 0, counts[j + 1] or 0
            if k_out > 0 and k < config.K_ANONYMITY:
                ok = False
        if ok:
            kept.append(visible)
        else:
            suppressed += 1
    return keep_cols, kept, suppressed


MAX_LABEL_CHARS = 120


def plain_statistics(rows: list[list]) -> bool:
    """Result check, after execution: what the aggregate role returns must look like statistics, whatever the
    statement was. Every cell is a number, a date, a boolean, NULL or a short label. A list, a JSON object or a long
    text is one value per person packed into a cell (jsonb_agg, array_agg, xmlagg, string_agg...): the plan check
    above refuses the ones it knows, this refuses the result of the ones it does not."""
    for row in rows:
        for v in row:
            if v is None or isinstance(v, (bool, int, float)):
                continue
            if isinstance(v, str) and len(v) <= MAX_LABEL_CHARS:
                continue
            return False
    return True
