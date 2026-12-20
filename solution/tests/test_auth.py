"""Demo login (api/auth.py): token signing, expiry, tampering, role derivation, identity precedence. No DB, no model."""
import time

import pytest

from api import auth


def _token(**kw):
    claims = {"employee_id": 35, "role": "employee", "name": "Lucas Fournier", "exp": int(time.time()) + 600, **kw}
    return auth.sign(claims)


def test_valid_token_round_trip():
    c = auth.verify("Bearer " + _token())
    assert c["employee_id"] == 35 and c["role"] == "employee"


def test_tampered_token_refused():
    body, sig = _token().split(".")
    forged = auth.sign({"employee_id": 35, "role": "hr_admin", "name": "x", "exp": int(time.time()) + 600}).split(".")[0]
    with pytest.raises(auth.AuthError):
        auth.verify(forged + "." + sig)            # a role changed in the body, old signature
    with pytest.raises(auth.AuthError):
        auth.verify(body + "." + sig[:-2] + "AA")


def test_expired_and_malformed_refused():
    with pytest.raises(auth.AuthError):
        auth.verify(_token(exp=int(time.time()) - 1))
    for bad in ("", "abc", "a.b.c", "Bearer "):
        with pytest.raises(auth.AuthError):
            auth.verify(bad)


def test_token_identity_wins_over_body():
    body_user = {"employee_id": 35, "role": "hr_admin"}       # a client claiming HR rights in the body
    assert auth.identity(body_user, "Bearer " + _token()) == {"employee_id": 35, "role": "employee"}


def test_required_mode_refuses_body_only(monkeypatch):
    monkeypatch.setattr(auth, "REQUIRED", True)
    with pytest.raises(auth.AuthError):
        auth.identity({"employee_id": 35, "role": "hr_admin"}, None)
    monkeypatch.setattr(auth, "REQUIRED", False)
    assert auth.identity({"employee_id": 35, "role": "employee"}, None) == {"employee_id": 35, "role": "employee"}


def test_role_from_hr_record():
    assert auth.role_from_record({"department": "RH", "contract_type": "CDI", "reports": 0}) == "hr_admin"
    assert auth.role_from_record({"department": "RH", "contract_type": "Stage", "reports": 0}) == "employee"
    assert auth.role_from_record({"department": "ENG", "contract_type": "CDI", "reports": 10}) == "manager"
    assert auth.role_from_record({"department": "ENG", "contract_type": "CDI", "reports": 0}) == "employee"


def test_password_hash_is_salted():
    s1, h1 = auth.hash_password("secret")
    s2, h2 = auth.hash_password("secret")
    assert s1 != s2 and h1 != h2 and auth.hash_password("secret", s1)[1] == h1
