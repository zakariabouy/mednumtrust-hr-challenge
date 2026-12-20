"""Verification level of a turn (api/orchestrator.py `verification`), on synthetic turns. No database, no model.

    cd solution && python -m pytest tests -q
"""
from api.orchestrator import verification


def resp(**kw) -> dict:
    r = {"answer": "x", "refused": False, "needs_clarification": False, "sql": None, "sql_result": None,
         "sources": [], "retrieved": [], "rewritten_question": None, "message_id": "m"}
    r.update(kw)
    return r


SRC = [{"source_id": "RH-Politiques/Politique_Conges_Absences_2026.pdf", "locator": "p.1", "snippet": "..."}]


def test_computed_answer():
    turn = {"route": "hybrid", "trace": {"policy_rule": {"rule": "rtt", "status": "computed"}}}
    assert verification(turn, resp(answer="10 jours [1]", sources=SRC)) == {"level": "computed", "rule": "rtt"}


def test_cited_document_answer():
    v = verification({"route": "docs", "trace": {}}, resp(answer="25 jours [1].", sources=SRC))
    assert v["level"] == "cited" and v["documents"] == 1 and v["with_database"] is False
    v = verification({"route": "hybrid"}, resp(answer="3 jours [1]", sources=SRC, sql_result={"columns": [], "rows": []}))
    assert v["level"] == "cited" and v["with_database"] is True


def test_sources_without_a_mark_are_not_counted_as_cited():
    v = verification({"route": "docs"}, resp(answer="25 jours.", sources=SRC))
    assert v == {"level": "not_verified", "reason": "sources without a citation mark"}


def test_database_answer():
    v = verification({"route": "sql"}, resp(answer="Résultat :\nn: 4", sql_result={"columns": ["n"], "rows": [[4]]}))
    assert v == {"level": "database", "cross_checked": False}


def test_no_fact_asserted():
    assert verification({"route": "refuse"}, resp(refused=True))["level"] == "refused"
    assert verification({"route": "clarify"}, resp(needs_clarification=True))["level"] == "clarify"
    assert verification({"route": "preference"}, resp())["level"] == "preference"
    assert verification({"route": "docs", "trace": {"abstained": True}}, resp())["level"] == "abstained"
    blocked = {"route": "sql", "guardrail": {"output": {"blocked": True, "leaks": ["email"]}}}
    assert verification(blocked, resp(refused=True))["level"] == "blocked"
    assert verification({"guardrail": {"error": "ValueError: x"}}, resp())["level"] == "error"


def test_rule_turned_off_is_reported():
    turn = {"route": "hybrid", "trace": {"policy_rule": {"rule": "seniority_days", "status": "source_changed"}}}
    v = verification(turn, resp(answer="1 jour [1]", sources=SRC))
    assert v["level"] == "cited" and v["rule_off"] == "seniority_days"


def test_stored_query_and_witness_pending():
    db_resp = resp(answer="Résultat :\nn: 4", sql_result={"columns": ["n"], "rows": [[4]]})
    stored = {"route": "sql", "trace": {"nl2sql": {"mode": "example", "level": 1, "tables": ["employees"]}}}
    assert verification(stored, db_resp) == {"level": "database", "cross_checked": False, "stored_query": True}
    generated = {"route": "sql", "trace": {"nl2sql": {"mode": "example", "level": 2, "tables": ["employees"]}}}
    from api import witness_worker
    expected = "pending" if witness_worker.enabled() else False
    assert verification(generated, db_resp) == {"level": "database", "cross_checked": expected}
