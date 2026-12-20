"""Second witness for database answers, run in the background when the assistant is idle (nl2sql/witness.py).

After a turn answered from one SQL query, a job is queued. A single worker thread runs it only once no /chat or
/feedback request has been running for WITNESS_QUIET_S seconds (4 s), so a user's question never waits behind it (questions sent back to back,
as the harness does, leave no such gap; a person typing does). The verdict is written into the turn's logged trace
(`trace.verification`): `cross_checked` when both results agree. When they differ the answer stays "database, not
cross-checked", with `review: true` and the other result kept for HR review, but no alarm is shown: measured offline,
agreement is right 37 times in 39, while a disagreement comes from the second query's own mistake in 6 of 8 dev cases
(it has no worked example to copy; benchmarks/witness_eval.py, build journal step 22). The API response is never
changed or delayed.

WITNESS_MODE=idle (default) or off.
"""
import os
import queue
import threading
import time

from psycopg.types.json import Jsonb

from core import db
from nl2sql import witness

MODE = os.getenv("WITNESS_MODE", "idle")
QUIET_S = float(os.getenv("WITNESS_QUIET_S", "4"))
MAX_QUEUE = 200

_jobs: queue.Queue = queue.Queue(maxsize=MAX_QUEUE)
_lock = threading.Lock()
_state = {"in_flight": 0, "last": 0.0, "started": False}


def enabled() -> bool:
    return MODE == "idle"


def request_started() -> None:
    with _lock:
        _state["in_flight"] += 1
        _state["last"] = time.monotonic()


def request_finished() -> None:
    with _lock:
        _state["in_flight"] -= 1
        _state["last"] = time.monotonic()


def _idle() -> bool:
    with _lock:
        return _state["in_flight"] == 0 and time.monotonic() - _state["last"] >= QUIET_S


def wanted(nl2sql_trace: dict | None) -> bool:
    return enabled() and witness.applies(nl2sql_trace)


def submit(message_id: str, question: str, user: dict, nl2sql_trace: dict, rows: list) -> bool:
    """Queue the second derivation of one answer. False when the queue is full (the badge then stays unchecked)."""
    try:
        _jobs.put_nowait({"message_id": message_id, "question": question, "user": dict(user), "trace": nl2sql_trace,
                          "rows": rows})
        return True
    except queue.Full:
        return False


def _verdict(job: dict) -> dict:
    t0 = time.perf_counter()
    sec = witness.second(job["question"], job["user"], job["trace"])
    ms = round((time.perf_counter() - t0) * 1000)
    if sec.get("error"):
        return {"level": "database", "cross_checked": "failed", "second_error": str(sec["error"])[:200], "second_ms": ms}
    rules = {"rules_applied": sec.get("rules_applied") or [], "rules_named": sec.get("rules_named") or []}
    if witness.agree(job["rows"], sec["rows"]):
        return {"level": "cross_checked", "second_sql": sec["sql"], "second_ms": ms, **rules}
    return {"level": "database", "cross_checked": False, "review": True, "second_sql": sec["sql"],
            "second_columns": sec["columns"], "second_rows": sec["rows"][:20], "second_row_count": len(sec["rows"]),
            "second_ms": ms, **rules}


def _write(message_id: str, verdict: dict) -> None:
    db.app_execute("UPDATE app.interactions SET trace = jsonb_set(COALESCE(trace, '{}'::jsonb), '{verification}', %s) "
                   "WHERE message_id = %s", (Jsonb(verdict), message_id))


def _loop() -> None:
    while True:
        job = _jobs.get()
        while not _idle():
            time.sleep(0.2)
        try:
            verdict = _verdict(job)
        except Exception as e:  # noqa: BLE001 - a failed check leaves the answer as "not cross-checked"
            verdict = {"level": "database", "cross_checked": "failed", "second_error": f"{type(e).__name__}: {e}"[:200]}
        try:
            _write(job["message_id"], verdict)
        except Exception:  # noqa: BLE001
            pass


def start() -> None:
    if enabled() and not _state["started"]:
        _state["started"] = True
        threading.Thread(target=_loop, daemon=True, name="witness").start()
