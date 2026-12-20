"""Two witnesses for a database figure.

The shipped SQL is the first derivation: written with the closest stored examples and the knowledge-base rules. The
second is written from the documentation alone: the same tables and rules, no example, so it does not inherit an
example's mistake. Both run with the asker's rights (db.user_query, row-level security). If their results agree the
figure is cross-checked; if not, it is flagged "to check" with the other result, for HR review.

A level-1 answer (a stored, verified query reused as is) is not re-derived. Measured offline before shipping, with a go
rule written first (benchmarks/witness_eval.py).

Rule check (20 Dec, second attempt). Without examples the 7B model skips written definitions: "actif" written
`status = 'active'` (drops the 5 staff on leave; R1 is `termination_date IS NULL`), every salary row instead of the
current one (R4). So the second query is checked against the knowledge-base rules its question invokes, by code:
  - R1 and R4 are applied exactly: `status = 'active'` becomes `termination_date IS NULL`, and the salaries table
    becomes the current-salary row per employee;
  - for R5, R6, R8, R10, R13, if the rule's condition is missing the query is written once more with the rule's own
    text named. Still no example, so the second query stays independent of the first.
"""
import re
import unicodedata

import config
from core import db
from nl2sql import generation, kb as kbmod


def _norm(s) -> str:
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", s).strip()


def _cell(v) -> str:                     # the harness' normalisation (eval/evaluate.py `cell`)
    if v is None:
        return "null"
    if isinstance(v, bool):
        return str(int(v))
    if isinstance(v, (int, float)):
        return f"{float(v):.2f}"
    try:
        return f"{float(str(v).replace(',', '.')):.2f}"
    except ValueError:
        return _norm(v)


def _isnum(x: str) -> bool:
    try:
        float(x)
        return True
    except ValueError:
        return False


def _num_match(a: float, b: float) -> bool:
    return abs(a - b) <= max(0.051, 0.006 * abs(b))


def contained(small: list, big: list) -> bool:
    """Same number of rows, and every row of `small` has its values in a distinct row of `big` (extra columns and
    column order tolerated): the harness' execution match."""
    if small is None or big is None or len(small) != len(big):
        return False
    g = [sorted(_cell(c) for c in r) for r in small]
    t = [[_cell(c) for c in r] for r in big]
    used = set()
    for gr in g:
        hit = False
        for j, tr in enumerate(t):
            if j in used:
                continue
            pool, ok = list(tr), True
            for c in gr:
                m = next((k for k, x in enumerate(pool)
                          if x == c or (_isnum(x) and _isnum(c) and _num_match(float(x), float(c)))), None)
                if m is None:
                    ok = False
                    break
                pool.pop(m)
            if ok:
                used.add(j)
                hit = True
                break
        if not hit:
            return False
    return True


def agree(a_rows: list, b_rows: list) -> bool:
    """The two results say the same thing: one contained in the other (a narrower SELECT is not a disagreement)."""
    return contained(a_rows, b_rows) or contained(b_rows, a_rows)


def applies(trace: dict | None) -> bool:
    return bool(trace) and trace.get("mode") in ("example", "documentation") and trace.get("level") != 1 \
        and bool(trace.get("tables"))


_ACTIVE = re.compile(r"\b(\w+\.)?status\s*=\s*'active'", re.I)
_SAL_TABLE = re.compile(r"\b(FROM|JOIN)\s+salaries\b(?:\s+(?:AS\s+)?(?!(?:ON|WHERE|JOIN|LEFT|RIGHT|INNER|FULL|CROSS|GROUP|"
                        r"ORDER|USING|LIMIT|HAVING)\b)(\w+))?", re.I)
_SAL_Q = re.compile(r"salair|salary|salaries|paye|paid|remuner")
_SAL_HISTORY = re.compile(r"revision|augmentation|raise|increase|histor|evolution|anterieur|previous|precedent")
_SAL_CURRENT_SQL = re.compile(r"distinct\s+on|row_number|max\s*\(\s*\w*\.?effective_date|effective_date\s*=\s*\(", re.I)
# rule id -> (question pattern on the normalised question, condition the SQL must contain)
CHECKS = {
    "R5": (r"salair|salary|paye|paid", r"(moyen|average|mean|median|ecart|gap|somme|sum|total|bande|band)",
           r"contract_type\s+in\s*\(\s*'cd[id]'\s*,\s*'cd[id]'\s*\)"),
    "R6": (r"\bcadres?\b", None, r"status_label|grade\s+(not\s+)?in|grade\s+between|grade\s*[<>]"),
    "R8": (r"turnover|rotation du personnel|taux de depart", None, r"termination_date\s+is\s+null\s+or|termination_date\s*>"),
    "R10": (r"maladie|sick", None, r"'mal'.*'approved'|'approved'.*'mal'"),
    "R13": (r"delai (moyen )?de recrutement|time to fill|time-to-fill|delai pour pourvoir", None,
            r"close_date\s*-\s*\w*\.?open_date"),
}


def _current_salaries(sql: str) -> str:
    ref = config.REFERENCE_DATE.isoformat()
    sub = (f"(SELECT DISTINCT ON (employee_id) * FROM salaries WHERE effective_date <= '{ref}' "
           f"ORDER BY employee_id, effective_date DESC)")
    return _SAL_TABLE.sub(lambda m: f"{m.group(1)} {sub} {m.group(2) or 'salaries'}", sql)


def exact_rules(question: str, sql: str | None) -> tuple[str | None, list[str]]:
    """R1 and R4 applied by code. Returns (sql, ids of the rules applied)."""
    if not sql:
        return sql, []
    q, done = _norm(question), []
    if _ACTIVE.search(sql):
        sql = _ACTIVE.sub(lambda m: f"{m.group(1) or ''}termination_date IS NULL", sql)
        done.append("R1")
    if _SAL_TABLE.search(sql) and _SAL_Q.search(q) and not _SAL_HISTORY.search(q) and not _SAL_CURRENT_SQL.search(sql):
        sql = _current_salaries(sql)
        done.append("R4")
    return sql, done


def missing_rules(question: str, sql: str | None) -> list[str]:
    q, low = _norm(question), (sql or "").lower()
    out = []
    for rid, (subject, also, cond) in CHECKS.items():
        if re.search(subject, q) and (also is None or re.search(also, q)) and not re.search(cond, low, re.S):
            out.append(rid)
    return out


def _with_rules(question: str, sql_res: dict, user: dict) -> dict:
    fixed, done = exact_rules(question, sql_res.get("sql"))
    if done and fixed != sql_res.get("sql"):
        r = db.user_query(fixed, user)
        if not r["error"]:
            sql_res = {**sql_res, "sql": fixed, "columns": r["columns"], "rows": r["rows"], "error": None}
        else:
            done = []
    return {**sql_res, "rules_applied": done}


def second(question: str, user: dict, trace: dict) -> dict:
    """The documentation-only derivation, with the first run's tables and rules, then the rule check.
    {sql, columns, rows, error, rules_applied, rules_named, ...}."""
    kb, tables, rules = kbmod.get(), trace["tables"], trace.get("rules") or []
    res = _with_rules(question, generation.generate_and_run(kb, question, user, tables, [], 0, rules), user)
    named = [] if res.get("error") else missing_rules(question, res.get("sql"))
    if named:
        texts = [r["text"] for r in kb.rules if r["rule_id"] in named]
        again = generation.generate_and_run(kb, question + "\n\nRègles obligatoires : " + " ".join(texts), user, tables, [],
                                            0, sorted(set(rules) | set(named)))
        again = _with_rules(question, again, user)
        if not again.get("error") and len(missing_rules(question, again.get("sql"))) < len(named):
            res = again
    res["rules_named"] = named
    return res
