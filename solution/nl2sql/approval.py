"""Company-wide approval of business rules taught by HR (feedback learning, nl2sql/learning.py).

A correction sent by an HR user is learned at once **for its author only** (kb.rules.origin = 'feedback:<author>') and
waits in app.rule_approvals. It becomes company-wide (origin = 'feedback') only when someone higher approves it:
  - anyone above the author in their management line (an HR Business Partner -> the HR Director or the CEO);
  - if the author heads a department (the HR Director, for instance): the CEO or another department head;
  - never the author, never someone below or beside them.
The approver is the logged-in person (api/auth.py token), never a field of the request. Rejecting deactivates the rule,
for its author too. The hierarchy is read from the directory (employees.manager_id, departments.head_employee_id), which
every role may read. Why: a false definition sent by one HR user changed another user's answer at once (poisoning test,
report section 12.1); now one person alone cannot change what everyone is told."""
from core import db
from nl2sql import kb as kbmod

_READER = {"employee_id": 0, "role": "employee"}


def can_approve_with(approver: int, author: int, manager_of: dict[int, int | None], heads: set[int]) -> bool:
    """Pure rule. manager_of: employee -> manager; heads: department heads (the CEO heads Direction Générale)."""
    if approver == author:
        return False
    seen, cur = set(), manager_of.get(author)
    while cur is not None and cur not in seen:       # the management line above the author
        if cur == approver:
            return True
        seen.add(cur)
        cur = manager_of.get(cur)
    return author in heads and approver in heads     # a department head: the CEO or another department head


def _hierarchy() -> tuple[dict[int, int | None], set[int]]:
    emp = db.user_query("SELECT employee_id, manager_id FROM employees", _READER, max_rows=100000)
    dep = db.user_query("SELECT head_employee_id FROM departments WHERE head_employee_id IS NOT NULL", _READER)
    manager_of = {int(a): (int(b) if b is not None else None) for a, b in emp.get("rows") or []}
    return manager_of, {int(r[0]) for r in dep.get("rows") or []}


def can_approve(approver: int, author: int) -> bool:
    return can_approve_with(int(approver), int(author), *_hierarchy())


def request(rule_id: str, author: int) -> None:
    """Queue a rule taught by HR for approval (again pending if the author redefined it)."""
    db.app_execute("INSERT INTO app.rule_approvals (rule_id, author_id) VALUES (%s, %s) ON CONFLICT (rule_id) DO UPDATE "
                   "SET author_id = EXCLUDED.author_id, status = 'pending', approver_id = NULL, decided_at = NULL, "
                   "created_at = now()", (rule_id, int(author)))


def pending(approver: int | None = None) -> list[dict]:
    """Rules waiting for approval; with `approver`, only those that person may approve."""
    rows = db.app_execute("SELECT a.rule_id, a.author_id, a.created_at, r.text FROM app.rule_approvals a "
                          "JOIN kb.rules r ON r.rule_id = a.rule_id WHERE a.status = 'pending' AND r.active "
                          "ORDER BY a.created_at", fetch=True) or []
    out = [{"rule_id": r, "author_id": int(a), "created_at": str(c), "text": t} for r, a, c, t in rows]
    if approver is None:
        return out
    manager_of, heads = _hierarchy()
    return [p for p in out if can_approve_with(int(approver), p["author_id"], manager_of, heads)]


def decide(rule_id: str, approver: int, approve: bool) -> dict:
    """{ok, status} or {ok: False, reason}. Approving makes the rule company-wide; rejecting deactivates it."""
    row = db.app_execute("SELECT author_id FROM app.rule_approvals WHERE rule_id = %s AND status = 'pending'",
                         (rule_id,), fetch=True)
    if not row:
        return {"ok": False, "reason": "no pending rule with this id"}
    author = int(row[0][0])
    if not can_approve(approver, author):
        return {"ok": False, "reason": "only someone above the author may decide"}
    if approve:
        text = db.app_execute("SELECT text FROM kb.rules WHERE rule_id = %s", (rule_id,), fetch=True)[0][0]
        term = text.split(":", 1)[0].strip().lower()
        if term:   # the approved definition replaces an older company-wide one of the same term
            db.app_execute("UPDATE kb.rules SET active = false WHERE origin = 'feedback' AND lower(text) LIKE %s "
                           "AND rule_id <> %s", (term + ":%", rule_id))
        db.app_execute("UPDATE kb.rules SET origin = 'feedback', active = true WHERE rule_id = %s", (rule_id,))
    else:
        db.app_execute("UPDATE kb.rules SET active = false WHERE rule_id = %s", (rule_id,))
    status = "approved" if approve else "rejected"
    db.app_execute("UPDATE app.rule_approvals SET status = %s, approver_id = %s, decided_at = now() WHERE rule_id = %s",
                   (status, int(approver), rule_id))
    kbmod.reload()
    return {"ok": True, "status": status, "rule_id": rule_id, "author_id": author}
