"""Login for the demo: work email + password, then a signed token that carries the identity to the API.

The jury's contract sends `user` in each request body as a stand-in for the company login (README.md section 4:
"`user` simulates SSO"), and that path is unchanged. This module adds the real thing for the demo:
  - POST /auth/login checks a PBKDF2-SHA256 hash (200,000 rounds, per-user salt) stored in app.credentials;
  - the role is **derived from the HR records**, never chosen by the client: HR department staff on CDI/CDD are
    hr_admin, anyone with active direct reports is manager, everyone else employee;
  - the API returns a token signed with HMAC-SHA256 (secret AUTH_SECRET, random per process when unset) holding
    {employee_id, role, name, exp}; it expires after AUTH_TOKEN_HOURS (8).
On /chat and /feedback a valid `Authorization: Bearer <token>` replaces the body's `user`; a bad or expired token is
refused (401). AUTH_REQUIRED=1 makes the token mandatory, so a client can no longer claim an identity in the body.
In production the token would come from the company's identity provider (OIDC); the checks behind it do not change.

Demo accounts: the personas of the demo, created at start-up when DEMO_PASSWORD is set (.env, never committed)."""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time

from core import db

SECRET = (os.getenv("AUTH_SECRET") or secrets.token_hex(32)).encode()
TOKEN_HOURS = float(os.getenv("AUTH_TOKEN_HOURS", "8"))
REQUIRED = os.getenv("AUTH_REQUIRED", "0") == "1"
ROUNDS = 200_000
DEMO_ACCOUNTS = [int(x) for x in os.getenv("DEMO_ACCOUNTS", "1,5,11,13,25,29,35,43").split(",") if x.strip()]
_EMAIL = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
_DIRECTORY_READER = {"employee_id": 0, "role": "employee"}   # the directory is readable by every role


class AuthError(Exception):
    pass


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def hash_password(password: str, salt: bytes | None = None) -> tuple[bytes, bytes]:
    salt = salt or secrets.token_bytes(16)
    return salt, hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ROUNDS)


def role_from_record(rec: dict) -> str:
    """hr_admin: works in the HR department on a CDI or CDD (interns and work-study students are not). manager: has at
    least one active direct report. Otherwise employee. Pure function of the HR record."""
    if rec.get("department") == "RH" and rec.get("contract_type") in ("CDI", "CDD"):
        return "hr_admin"
    return "manager" if rec.get("reports", 0) > 0 else "employee"


def _record(where: str) -> dict | None:
    sql = ("SELECT e.employee_id, e.first_name, e.last_name, e.work_email, d.code, e.contract_type, "
           "(SELECT COUNT(*) FROM employees r WHERE r.manager_id = e.employee_id AND r.termination_date IS NULL) AS reports "
           "FROM employees e JOIN departments d ON d.department_id = e.department_id "
           f"WHERE e.termination_date IS NULL AND {where}")
    res = db.user_query(sql, _DIRECTORY_READER)
    if res.get("error") or not res.get("rows"):
        return None
    i, fn, ln, mail, dep, contract, reports = res["rows"][0]
    return {"employee_id": int(i), "name": f"{fn} {ln}", "email": mail, "department": dep, "contract_type": contract,
            "reports": int(float(reports or 0))}


def record_by_email(email: str) -> dict | None:
    if not _EMAIL.match(email or ""):
        return None
    return _record(f"lower(e.work_email) = '{email.lower()}'")


def record_by_id(employee_id: int) -> dict | None:
    return _record(f"e.employee_id = {int(employee_id)}")


def sign(claims: dict) -> str:
    body = _b64(json.dumps(claims, separators=(",", ":"), sort_keys=True).encode())
    return body + "." + _b64(hmac.new(SECRET, body.encode(), hashlib.sha256).digest())


def verify(token: str) -> dict:
    """Claims of a valid token. Raises AuthError otherwise."""
    token = (token or "").removeprefix("Bearer ").strip()
    try:
        body, sig = token.split(".")
        good = _b64(hmac.new(SECRET, body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, good):
            raise AuthError("bad signature")
        claims = json.loads(_unb64(body))
    except AuthError:
        raise
    except Exception as e:  # noqa: BLE001
        raise AuthError("malformed token") from e
    if float(claims.get("exp", 0)) < time.time():
        raise AuthError("expired token")
    if claims.get("role") not in ("employee", "manager", "hr_admin") or not isinstance(claims.get("employee_id"), int):
        raise AuthError("bad claims")
    return claims


def login(email: str, password: str) -> dict:
    """{token, employee_id, role, name, expires_at}. Raises AuthError (same message whatever was wrong)."""
    rec = record_by_email(email)
    row = db.app_execute("SELECT salt, hash FROM app.credentials WHERE employee_id = %s", (rec["employee_id"],),
                         fetch=True) if rec else None
    if not row or not hmac.compare_digest(hash_password(password or "", bytes(row[0][0]))[1], bytes(row[0][1])):
        raise AuthError("wrong email or password")
    role = role_from_record(rec)
    exp = time.time() + TOKEN_HOURS * 3600
    claims = {"employee_id": rec["employee_id"], "role": role, "name": rec["name"], "exp": int(exp)}
    return {"token": sign(claims), "employee_id": rec["employee_id"], "role": role, "name": rec["name"],
            "expires_at": int(exp)}


def identity(body_user: dict, authorization: str | None) -> dict:
    """The identity a request runs with: the token's when one is sent, else the body's (unless AUTH_REQUIRED)."""
    if authorization:
        c = verify(authorization)
        return {"employee_id": c["employee_id"], "role": c["role"]}
    if REQUIRED:
        raise AuthError("login required")
    return body_user


def seed_demo_accounts() -> int:
    """Creates the demo accounts that do not exist yet, with DEMO_PASSWORD. Returns how many were created."""
    password = os.getenv("DEMO_PASSWORD")
    if not password:
        return 0
    n = 0
    for emp in DEMO_ACCOUNTS:
        if db.app_execute("SELECT 1 FROM app.credentials WHERE employee_id = %s", (emp,), fetch=True):
            continue
        salt, h = hash_password(password)
        db.app_execute("INSERT INTO app.credentials (employee_id, salt, hash) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                       (emp, salt, h))
        n += 1
    return n
