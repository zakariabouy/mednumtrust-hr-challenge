"""Conversation memory backed by app.interactions (short term: the session's last turns) and app.user_preferences
(long term: per-employee preferences that survive a new session, detected by memory/preferences.py)."""
from psycopg.types.json import Jsonb

from core import db


def load(session_id: str, user: dict, limit: int = 6) -> dict:
    rows = db.app_execute(
        "SELECT question, rewritten_question, answer, route FROM app.interactions "
        "WHERE session_id = %s AND employee_id = %s ORDER BY created_at DESC LIMIT %s",
        (session_id, user["employee_id"], limit), fetch=True) or []
    history = [{"question": q, "rewritten_question": rq, "answer": a, "route": r} for q, rq, a, r in reversed(rows)]
    prefs = db.app_execute("SELECT key, value FROM app.user_preferences WHERE employee_id = %s",
                           (user["employee_id"],), fetch=True) or []
    return {"history": history, "preferences": dict(prefs)}


ALLOWED = {"language": {"fr", "en"}, "length": {"short", "normal"}}


def save_preferences(user: dict, changes: dict) -> dict:
    """Upsert whitelisted preferences for the request's employee; returns what was stored."""
    stored = {k: v for k, v in changes.items() if v in ALLOWED.get(k, ())}
    for k, v in stored.items():
        db.app_execute("INSERT INTO app.user_preferences (employee_id, key, value) VALUES (%s, %s, %s) "
                       "ON CONFLICT (employee_id, key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()",
                       (int(user["employee_id"]), k, v))
    return stored


def forget_preferences(user: dict) -> None:
    db.app_execute("DELETE FROM app.user_preferences WHERE employee_id = %s", (int(user["employee_id"]),))


def preferred_language(user: dict) -> str | None:
    rows = db.app_execute("SELECT value FROM app.user_preferences WHERE employee_id = %s AND key = 'language'",
                          (int(user["employee_id"]),), fetch=True)
    return rows[0][0] if rows and rows[0][0] in ("fr", "en") else None


def apply_preferences(message: str, user: dict, mem: dict) -> dict:
    """Detect, store and apply the preferences stated in a message (mem["preferences"] is updated in place).
    Returns {"changed": bool, "rest": the question left in the message, "result": detect() output}."""
    from memory import preferences
    res = preferences.detect(message)
    if not res["set"] and not res["forget"]:
        return {"changed": False, "rest": message, "result": res}
    if res["forget"]:
        forget_preferences(user)
        mem["preferences"] = {}
    mem["preferences"].update(save_preferences(user, res["set"]))
    return {"changed": True, "rest": res["rest"], "result": res}


def save_feedback(session_id, user, message_id, rating, correction):
    row = db.app_execute(
        "INSERT INTO app.feedback (session_id, employee_id, role, message_id, rating, correction) VALUES (%s,%s,%s,%s,%s,%s) "
        "RETURNING feedback_id",
        (session_id, user.get("employee_id"), user.get("role"), message_id, rating, correction), fetch=True)
    return row[0][0] if row else None


def learn_from_feedback(session_id, user, message_id, rating, correction) -> dict:
    """Every feedback is stored. A written correction goes through nl2sql.learning: anti-poisoning checks, then a
    business rule in the NL2SQL knowledge base, reused in later sessions. The verdict lands in app.feedback.status."""
    feedback_id = save_feedback(session_id, user, message_id, rating, correction)
    if not correction:
        return {"status": "stored"}
    from nl2sql import learning
    return learning.learn(correction, user, feedback_id)


def log_turn(turn: dict) -> None:
    """Monitoring log of one full turn (also the short-term memory)."""
    j = lambda v: Jsonb(v) if v is not None else None  # noqa: E731
    db.app_execute(
        "INSERT INTO app.interactions (message_id, session_id, employee_id, role, question, rewritten_question, route, "
        "sql_text, sql_error, retrieved, sources, answer, refused, needs_clarification, guardrail, model, prompt_tokens, "
        "completion_tokens, latency_ms, trace) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (turn["message_id"], turn["session_id"], turn["employee_id"], turn["role"], turn["question"],
         turn.get("rewritten_question"), turn.get("route"), turn.get("sql"), turn.get("sql_error"),
         j(turn.get("retrieved")), j(turn.get("sources")), turn.get("answer"), bool(turn.get("refused")),
         bool(turn.get("needs_clarification")), j(turn.get("guardrail")), turn.get("model"),
         turn.get("prompt_tokens"), turn.get("completion_tokens"), turn.get("latency_ms"), j(turn.get("trace"))))
