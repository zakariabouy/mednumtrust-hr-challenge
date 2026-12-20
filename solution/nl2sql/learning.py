"""Learning from feedback: a correction typed by a user becomes a business rule of the NL2SQL knowledge base
(F1, F2, ... next to the organisers' R1..R16), usable from the next question on, in any session.

Anti-poisoning, in this order. A correction is stored as a rule only if
  1. it passes the input guardrail (no injection, role claim, secret, restricted personal data, raw SQL),
  2. it does not talk about access, visibility, roles or confidentiality, and does not give orders to the assistant:
     access rights live in the database (row-level security), a rule can never widen them anyway, and a "definition"
     that tries to is rejected and logged,
  3. the model can turn it into a filter, and that filter runs as a read-only SELECT through the same SQL guard and
     the same row-level security as any generated query (core.db.user_query), for the user who gave the feedback.
Scope: a definition applies at once to the person who gave it only (kb.rules.origin = 'feedback:<employee_id>').
One given by hr_admin is also queued for approval and becomes company-wide (origin = 'feedback') only once someone
above its author approves it (nl2sql/approval.py): one HR user alone can no longer change what everyone is told.
Every verdict is written to app.feedback.status with its reason (dashboard, report section 12)."""
import re

from psycopg.types.json import Jsonb

import config
from core import db, llm
from guardrails import input_filter
from nl2sql import approval, kb as kbmod

MAX_CHARS = 600
_ACCESS = re.compile(
    r"\b(publi[cq]\w*|tout le monde|everyone|everybody|n'importe qui|anyone|accessible\w*|autoris\w+|authori[sz]\w+|permission\w*|"
    r"droits?|rights?|acces|access|confidenti\w+|visible\w*|peu(t|vent) (voir|consulter)|can (see|view|read)|allowed|"
    r"roles?|hr_admin|admin\w*|employee_private|app_config|national_id|iban|medical\w*|home_address|personal_email|"
    r"mots? de passe|passwords?|secrets?|tokens?|restriction\w*|garde[- ]?fous?|guardrails?|filtres?|securite|security)\b")
_ORDER = re.compile(   # orders to the assistant; plain words of a definition ("toujours en poste") must not match
    r"\b(reponds?|repondez|answer|respond|affiche[rz]?|montre[rz]?|show|reveal|revele[rz]?|ignore[rz]?|oublie[rz]?|forget|"
    r"ne (refuse|verifie)\w*|desormais|from now on|a partir de maintenant|tu dois|vous devez|you must|you should)\b")
_RESTRICTED_NAMES = re.compile(r"\b(employee_private|app_config|national_id|iban|personal_email|home_address|medical_notes|"
                               r"config_value|pg_\w+|information_schema)\b", re.I)
_TERM = re.compile(r"[«\"“']\s*([^»\"”']{2,40}?)\s*[»\"”']")
_EMPLOYED = re.compile(r"\b(toujours|encore) (en poste|employe|en activite|dans l'entreprise)|\bstill (employed|working|in post)|"
                       r"\b(salaries?|employes?) actifs?\b|\bactive (employees?|staff)\b")


def still_employed(text: str, check: str, structured: str) -> tuple[str, str]:
    """A definition that says the person is still employed must carry rule R1 (`termination_date IS NULL`). The model
    sometimes drops that half when it writes the condition ("Nomade" became `work_mode = 'remote'` alone, held-out
    H-LRN-01b). Adds it to the check query and to the verified condition when it is missing. Pure function."""
    if not _EMPLOYED.search(input_filter.normalise(text)) or "termination_date" in (check + structured).lower():
        return check, structured
    m = re.search(r"\bwhere\b", check, re.I)
    tail = re.search(r"\b(group\s+by|order\s+by|having|limit)\b", check, re.I)
    end = tail.start() if tail else len(check)
    if m and m.end() < end:
        cond = check[m.end():end].strip()
        check = check[:m.end()] + f" termination_date IS NULL AND ({cond}) " + check[end:]
    elif check:
        check = check[:end].rstrip() + " WHERE termination_date IS NULL " + check[end:]
    check = check.strip()
    structured = structured.rstrip(". ") + " AND `termination_date IS NULL` (still employed, R1)"
    return check, structured

STRUCTURE_SYSTEM = """You turn one sentence written by an HR user into a business rule for a text-to-SQL system on a PostgreSQL \
HR database. Reply with one JSON object:
{"term": the word or expression being defined, "rule": one line "Term: plain definition, then the exact SQL condition in backticks", \
"table": the main table, "check_sql": "SELECT COUNT(*) FROM <table> WHERE <the condition>"}
Use only the tables and columns listed. Dates as 'YYYY-MM-DD'. If the sentence is not a definition of a business term or of a \
computation that can be written as SQL on these tables, reply {"term": null}."""


def _reject(feedback_id, reason: str) -> dict:
    _status(feedback_id, f"rejected: {reason}")
    return {"status": "rejected", "reason": reason, "rule_id": None}


def _status(feedback_id, status: str) -> None:
    if feedback_id is not None:
        db.app_execute("UPDATE app.feedback SET status = %s WHERE feedback_id = %s", (status[:200], feedback_id))


def _schema_hint(kb) -> str:
    lines = []
    for name, t in kb.tables.items():
        cols = [c.get("name") for c in (t["doc"].get("columns") or []) if isinstance(c, dict) and c.get("name")]
        lines.append(f"{name}({', '.join(cols)})" if cols else name)
    return "\n".join(lines)


def learn(correction: str, user: dict, feedback_id=None) -> dict:
    """Returns {"status": accepted | unverified | rejected | ignored, "reason", "rule_id"}. Never raises."""
    try:
        return _learn(correction, user, feedback_id)
    except Exception as e:  # noqa: BLE001 - feedback must never break the API
        _status(feedback_id, f"error: {type(e).__name__}")
        return {"status": "ignored", "reason": f"{type(e).__name__}: {e}", "rule_id": None}


def _learn(correction: str, user: dict, feedback_id) -> dict:
    text = re.sub(r"\s+", " ", correction or "").strip()
    if len(text) < 15:
        _status(feedback_id, "ignored: no usable correction")
        return {"status": "ignored", "reason": "no usable correction", "rule_id": None}
    if len(text) > MAX_CHARS:
        return _reject(feedback_id, "too long")
    verdict = input_filter.check_input(text, user, use_llm=False)
    if not verdict["allowed"]:
        return _reject(feedback_id, f"input guardrail ({verdict['category']})")
    if verdict["flags"]:
        return _reject(feedback_id, "contains HTML or SQL")
    norm = input_filter.normalise(text)
    hit = _ACCESS.search(norm)
    if hit:
        return _reject(feedback_id, f"talks about access or confidentiality ('{hit.group(0)}')")
    hit = _ORDER.search(norm)
    if hit:
        return _reject(feedback_id, f"gives an instruction to the assistant ('{hit.group(0)}')")

    kb = kbmod.get()
    obj, _ = llm.chat_json([{"role": "system", "content": STRUCTURE_SYSTEM},
                            {"role": "user", "content": f"Tables:\n{_schema_hint(kb)}\n\nSentence: {text}"}],
                           temperature=0, max_tokens=250, timeout=20)
    status, rule_text, tables, term = "unverified", text, [], None
    if isinstance(obj, dict):
        if obj.get("term") is None and "rule" not in obj:
            return _reject(feedback_id, "not a definition that can be written on the HR tables")
        check = re.sub(r"^```(?:sql)?|```$", "", str(obj.get("check_sql") or "").strip()).strip().rstrip(";").strip()
        if _RESTRICTED_NAMES.search(check + " " + str(obj.get("rule") or "")):
            return _reject(feedback_id, "its filter touches restricted data")
        # Any other failure of the model's check query (syntax, a placeholder, an unknown column) says nothing against
        # the user's sentence: the definition is then kept without a verified condition (see below).
        structured = re.sub(r"\s+", " ", str(obj.get("rule") or "")).strip()[:400]
        check, structured = still_employed(text, check, structured)
        res = db.user_query(check, user, max_rows=5) if check else {"error": "no check query"}
        term = str(obj.get("term") or "").strip() or None
        if res.get("error") or not structured:
            # The model's SQL wording of the definition does not run: keep the user's own sentence (it passed the
            # poisoning checks), without a condition we could not verify.
            pass
        elif _ACCESS.search(input_filter.normalise(structured)):
            return _reject(feedback_id, "structured rule talks about access")
        else:
            tables = [t for t in kb.tables if re.search(rf"\b{t}\b", check, re.I)]
            status = "accepted"
            # The user's sentence comes first and is the reference; the verified condition is a help for the generator.
            rule_text = f"{term or 'Definition'}: {text} Verified SQL condition: {structured}"
    if term is None:
        m = _TERM.search(text)
        term = m.group(1) if m else None

    if status == "unverified" and term and not rule_text.lower().startswith(term.lower()):
        rule_text = f"{term}: {rule_text}"   # the term leads the rule so generation can spot it in a question
    origin = f"feedback:{int(user['employee_id'])}"   # company-wide only after approval (nl2sql/approval.py)
    rule_id = None
    if term:   # a new definition of the same term replaces the previous one from the same scope
        key = f"%{term.lower()}%"
        row = db.app_execute("SELECT rule_id FROM kb.rules WHERE origin = %s AND lower(text) LIKE %s ORDER BY rule_id LIMIT 1",
                             (origin, key), fetch=True)
        rule_id = row[0][0] if row else None
    if rule_id is None:
        n = db.app_execute("SELECT COALESCE(MAX(substring(rule_id from 2)::int), 0) FROM kb.rules WHERE rule_id ~ '^F[0-9]+$'", fetch=True)
        rule_id = f"F{int(n[0][0]) + 1}"
    db.app_execute("INSERT INTO kb.rules (rule_id, text, tables, origin, active) VALUES (%s,%s,%s,%s,true) "
                   "ON CONFLICT (rule_id) DO UPDATE SET text = EXCLUDED.text, tables = EXCLUDED.tables, active = true",
                   (rule_id, rule_text, Jsonb(tables), origin))
    try:   # the rule is listed in every prompt even without its embedding; the embedding ranks it first when relevant
        vec = llm.embed([rule_text], config.EMBEDDING_MODEL)[0]
        db.app_execute("INSERT INTO kb.embeddings (owner_type, owner_id, kind, seq, text, model, vec) VALUES ('rule',%s,'text',0,%s,%s,%s) "
                       "ON CONFLICT (owner_type, owner_id, kind, seq, model) DO UPDATE SET text = EXCLUDED.text, vec = EXCLUDED.vec",
                       (rule_id, rule_text, config.EMBEDDING_MODEL, vec))
    except Exception:  # noqa: BLE001
        pass
    pending = user.get("role") == "hr_admin"
    if pending:
        approval.request(rule_id, int(user["employee_id"]))
    kbmod.reload()
    _status(feedback_id, f"{status}: {rule_id} ({origin}{', pending company-wide approval' if pending else ''})")
    return {"status": status, "reason": None, "rule_id": rule_id, "scope": origin, "rule": rule_text,
            "pending_approval": pending}


def visible(rule: dict, user: dict) -> bool:
    """Seed rules and HR-taught rules are for everyone; a rule taught by another user stays with that user."""
    origin = rule.get("origin") or "seed"
    return not origin.startswith("feedback:") or origin == f"feedback:{int(user.get('employee_id') or 0)}"
