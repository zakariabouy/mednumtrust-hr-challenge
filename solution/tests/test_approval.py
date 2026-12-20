"""Who may make an HR-taught rule company-wide (nl2sql/approval.can_approve_with). Hierarchy as in the HRIS:
CEO 1 heads DG; HR Director 5 heads RH and reports to 1; HR Business Partners 13 and 11 report to 5; department heads
24 (ENG) and 14 (FIN) report to 1; Tech Lead 25 reports to 24."""
from nl2sql.approval import can_approve_with

MANAGER_OF = {1: None, 5: 1, 13: 5, 11: 5, 24: 1, 14: 1, 25: 24}
HEADS = {1, 5, 24, 14}


def ok(approver, author):
    return can_approve_with(approver, author, MANAGER_OF, HEADS)


def test_line_above_approves():
    assert ok(5, 13) and ok(1, 13)


def test_department_head_needs_ceo_or_another_head():
    assert ok(1, 5) and ok(24, 5) and ok(14, 5)


def test_nobody_below_beside_or_self():
    assert not ok(13, 5)       # below
    assert not ok(11, 13)      # beside
    assert not ok(13, 13)      # self
    assert not ok(25, 13)      # someone else's team
    assert not ok(24, 13)      # a department head outside the author's line, author not a head
