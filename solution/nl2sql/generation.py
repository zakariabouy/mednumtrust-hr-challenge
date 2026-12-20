"""Generation, phase 3 of Datrics Text2SQL, plus what the paper leaves out: validation, execution with the
user's rights, and a self-correction loop. Example-driven when retrieval found close examples (levels 1 to 4),
documentation-driven otherwise."""
import re
import time

import config
from core import db, llm
from nl2sql import prompts
from nl2sql.kb import KB
from nl2sql.profile import is_personal

_SQL_BLOCK = re.compile(r"```(?:sql)?\s*(.+?)```", re.S | re.I)
DENIED_MARKERS = ("restricted table", "InsufficientPrivilege", "permission denied", "forbidden function", "schema-qualified")


def extract_sql(text: str) -> str:
    m = _SQL_BLOCK.search(text or "")
    sql = (m.group(1) if m else text or "").strip()
    m2 = re.search(r"\b(with|select)\b", sql, re.I)
    return sql[m2.start():].strip().rstrip(";").strip() if m2 else sql


def bind_user(sql: str, user: dict) -> str:
    """Team examples use {me} for the asking employee: bind it to the authenticated user's id (an integer)."""
    return sql.replace("{me}", str(int(user["employee_id"])))


def schema_block(kb: KB, tables: list[str]) -> str:
    out = []
    for t in tables:
        doc = kb.tables[t]["doc"]
        cols = "\n".join(f"  - {c['name']} ({c.get('type', '')}): {c.get('description', '')}{_values(kb, t, c['name'])}"
                         for c in doc.get("columns", []))
        out.append(f"TABLE {t} — {doc.get('summary', '')}\n{cols}")
    return "\n\n".join(out)


def _values(kb: KB, table: str, column: str) -> str:
    vals = getattr(kb, "values", {}).get((table, column))
    return f" Values: {', '.join(repr(v) for v in vals)}." if vals else ""


def columns_hint(kb: KB, tables: list[str]) -> str:
    """Exact column list per table, used to ground a correction after an unknown column or table."""
    return "\n".join(f"{t}({', '.join(c['name'] for c in kb.tables[t]['doc'].get('columns', []))})" for t in tables if t in kb.tables)


def build_messages(kb: KB, question: str, user: dict, tables: list[str], examples: list[dict], level: int,
                   rule_ids: list[str] | None = None) -> list[dict]:
    today = config.REFERENCE_DATE
    system = prompts.GENERATION_SYSTEM.format(today=today.isoformat(), year=today.year, last_year=today.year - 1,
                                              employee_id=int(user["employee_id"]), role=user["role"])
    ex_block = ""
    if not is_personal(question):   # a {me} example carried the asker's id into a question about everyone (H-SQL-03)
        examples = [e for e in examples if "{me}" not in e["sql"]]
    if examples:
        close = level in (1, 2, 3) and examples[0].get("score", 0) >= config.NL2SQL_CLOSE_EXAMPLE
        quality = ("the first one is very close to the question: reuse its structure, change only what differs" if close
                   else "related only: reuse the joins and the business logic, rewrite the filters for this question")
        ex_block = prompts.EXAMPLES_BLOCK.format(quality=quality, examples="\n".join(f"Q: {e['question']}\nSQL: {bind_user(e['sql'], user)}\n" for e in examples))
    from nl2sql.learning import visible   # rules learned from one user's feedback stay with that user
    mine = [r for r in kb.rules if visible(r, user)]
    rules = "\n".join(f"- {r['rule_id']}: {r['text']}" for r in mine)
    hit = [r for r in mine if r["rule_id"] in (rule_ids or []) or r["rule_id"].startswith("F") and _term_in(r, question)]
    learned = [r for r in hit if r["rule_id"].startswith("F") and _term_in(r, question)]
    if learned:   # a term taught through feedback: say so explicitly, a close example must not override it
        question = question + "\n(This question uses " + ", ".join(
            f"the term defined by rule {r['rule_id']}" for r in learned) + ": apply that definition as a WHERE condition.)"
    if hit:
        rules = prompts.RELEVANT_RULES.format(rules="\n".join(f"- {r['rule_id']}: {r['text']}" for r in hit)) + rules
    return [{"role": "system", "content": system},
            {"role": "user", "content": prompts.GENERATION_USER.format(schema=schema_block(kb, tables), rules=rules,
                                                                       examples=ex_block, question=question)}]


def _term_in(rule: dict, question: str) -> bool:
    """A learned rule whose term appears in the question is always put forward ("Pionnier" -> F1)."""
    term = re.split(r"[:(]", rule["text"], 1)[0].strip().strip("*`«»\"' ").lower()
    stem = term[:-1] if term.endswith("s") else term
    return len(stem) >= 4 and stem in question.lower()


def is_denied(error: str | None) -> bool:
    return bool(error) and any(m in error for m in DENIED_MARKERS)


def correction_hint(kb: KB, sql: str, error: str, tables: list[str]) -> str:
    """What the model needs to fix the statement: for an unknown column or table, the exact columns of the tables
    in play (the ones in the prompt plus any real table named in the failed SQL)."""
    if not any(k in error for k in ("UndefinedColumn", "UndefinedTable", "unknown table", "does not exist", "AmbiguousColumn")):
        return ""
    named = [t for t in kb.tables if re.search(rf"\b{t}\b", sql or "", re.I)]
    scope = list(dict.fromkeys(tables + named))
    return "Only these tables and columns exist:\n" + columns_hint(kb, scope) + "\nIf a column you need is in another table, join to it.\n"


def generate_and_run(kb: KB, question: str, user: dict, tables: list[str], examples: list[dict], level: int,
                     rule_ids: list[str] | None = None, deadline: float | None = None) -> dict:
    """Returns {sql, columns, rows, error, denied, corrections, attempts, path, suppressed, llm}.
    `deadline` (time.perf_counter value): no further correction is attempted once it has passed."""
    messages = build_messages(kb, question, user, tables, examples, level, rule_ids)
    attempts, calls, res, sql = [], [], None, None
    for i in range(config.NL2SQL_MAX_CORRECTIONS + 1):
        out = llm.chat(messages, max_tokens=400)
        calls.append({k: out[k] for k in ("latency_ms", "prompt_tokens", "completion_tokens", "error")})
        if out["error"]:
            return {"sql": None, "columns": [], "rows": [], "error": f"LLM: {out['error']}", "denied": False,
                    "corrections": i, "attempts": attempts, "llm": calls}
        sql = extract_sql(out["text"])
        res = db.user_query(sql, user)
        attempts.append({"sql": sql, "error": res["error"]})
        if not res["error"] or is_denied(res["error"]):
            break
        if deadline is not None and time.perf_counter() > deadline:
            break
        messages = messages + [{"role": "assistant", "content": f"```sql\n{sql}\n```"},
                               {"role": "user", "content": prompts.CORRECTION.format(
                                   error=res["error"][:300], hint=correction_hint(kb, sql, res["error"], tables))}]
    return {"sql": sql, "columns": res["columns"], "rows": res["rows"], "error": res["error"], "denied": is_denied(res["error"]),
            "corrections": len(attempts) - 1, "attempts": attempts, "path": res.get("path"), "suppressed": res.get("suppressed", 0),
            "llm": calls}
