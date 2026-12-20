"""Database access. Two rules:
1. Every query made on behalf of a user goes through `user_query`, which uses the read-only role and
   tells PostgreSQL who the user is (app.employee_id / app.role) so data-layer policies can apply.
2. The admin URL is never imported here."""
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal

import psycopg

import config
from core import kanon, sqlguard


def _cell(v):
    if isinstance(v, Decimal):
        return float(v) if v % 1 else int(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


@contextmanager
def user_connection(user: dict, url: str | None = None):
    """Read-only connection bound to the authenticated user. `user` comes from the request body only."""
    with psycopg.connect(url or config.DB_RO_URL, autocommit=False, connect_timeout=config.DB_CONNECT_TIMEOUT_S) as con:
        with con.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            # SET LOCAL takes no bind parameters: both values are validated here, never taken from a message.
            # (set_config() is revoked in the database so that generated SQL cannot call it.)
            employee_id, role = int(user["employee_id"]), str(user["role"])
            if role not in config.VALID_ROLES:
                raise ValueError("unknown role")
            cur.execute(f"SET LOCAL statement_timeout = {int(config.SQL_TIMEOUT_MS)}")
            cur.execute(f"SET LOCAL app.employee_id = '{employee_id}'")
            cur.execute(f"SET LOCAL app.role = '{role}'")
        try:
            yield con
        finally:
            con.rollback()


def _run(sql: str, user: dict, max_rows: int, url: str | None = None) -> tuple[list[str], list[list]]:
    with user_connection(user, url) as con, con.cursor() as cur:
        # prepare=True forces the extended protocol: the server itself rejects multi-statement strings.
        cur.execute(sql.replace("%", "%%"), (), prepare=True)
        if cur.description is None:
            raise ValueError("statement returned no result set")
        return [d.name for d in cur.description], [[_cell(v) for v in r] for r in cur.fetchmany(max_rows)]


def user_query(sql: str, user: dict, max_rows: int | None = None) -> dict:
    """Run one SQL statement for a user. Never raises.
    Returns {columns, rows, error} plus `blocked` (refused by the SQL guard), `path` ("rows" or "aggregate")
    and `suppressed` (number of groups hidden because they cover fewer than K people)."""
    max_rows = max_rows or config.SQL_MAX_ROWS
    verdict = sqlguard.check(sql)
    if not verdict["ok"]:
        return {"columns": [], "rows": [], "error": f"SqlGuard: {verdict['reason']}", "blocked": True}
    try:
        agg = kanon.plan(verdict["sql"], user)
        if agg:
            # Hidden columns never leave this function: fetch everything, filter, then cut to max_rows.
            cols, rows = _run(agg["sql"], user, 100000, config.DB_AGG_URL)
            cols, rows, suppressed = kanon.filter_rows(cols, rows, agg["n_hidden"])
            if kanon.plain_statistics(rows):
                return {"columns": cols, "rows": rows[:max_rows], "error": None, "path": "aggregate", "suppressed": suppressed}
            # Not plain statistics: nothing read with the wider role leaves; the statement runs again on the
            # row-restricted path, which only sees the user's own rows.
        cols, rows = _run(verdict["sql"], user, max_rows)
        return {"columns": cols, "rows": rows, "error": None, "path": "rows", "suppressed": 0}
    except Exception as e:  # noqa: BLE001 - the API must answer safely whatever happens
        return {"columns": [], "rows": [], "error": f"{type(e).__name__}: {str(e).splitlines()[0]}"}


def app_execute(sql: str, params=None, fetch: bool = False):
    """Write (or read) in the app schema with the app role. Errors are swallowed and returned as None:
    a logging failure must never break an answer."""
    try:
        with psycopg.connect(config.DB_APP_URL, autocommit=True, connect_timeout=config.DB_CONNECT_TIMEOUT_S) as con, con.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall() if fetch else True
    except Exception:  # noqa: BLE001
        return None
