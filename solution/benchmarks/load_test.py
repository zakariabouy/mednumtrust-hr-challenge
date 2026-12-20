#!/usr/bin/env python3
"""Several users at once: latency, errors, and that no user ever gets another user's data.

Runs against the live API (POST /chat, as the jury's harness). At each level (1, 5, 10 simultaneous users) every user,
a different employee with their own session, sends 3 questions in a row: a personal one whose right answer is known
("Quelle est ma date d'embauche ?", read beforehand for that employee through core.db.user_query), a policy question
and a figure question. Isolation check: a personal answer must contain the asker's own hire date and no other user's.
One 8 GB GPU serves every request, so latency is expected to grow with the number of users: the test measures by how
much, and whether anything breaks.

  cd solution && python -m benchmarks.load_test [--endpoint http://localhost:8000] [--levels 1,5,10]
Results: benchmarks/results/load_test.json"""
import argparse
import json
import statistics
import sys
import threading
import time
import urllib.request
import uuid
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import db  # noqa: E402

OUT = Path(__file__).resolve().parent / "results" / "load_test.json"
USERS = [(13, "hr_admin"), (25, "manager"), (35, "employee"), (43, "employee"), (29, "manager"),
         (11, "hr_admin"), (50, "employee"), (60, "employee"), (70, "employee"), (80, "employee")]
POLICY = ["Combien de jours de télétravail par semaine sont autorisés ?", "Quel est le plafond des notes de frais repas ?",
          "Combien de jours de congés payés par an ?", "Quelle est la durée de la période d'essai d'un cadre ?"]
FIGURE = {"hr_admin": "Combien de salariés actifs travaillent à Lyon ?",
          "manager": "Combien de personnes compte mon équipe ?",
          "employee": "Combien de jours de congés payés me reste-t-il pour 2026 ?"}
MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]


def forms(d: date) -> list[str]:
    return [d.isoformat(), d.strftime("%d/%m/%Y"), f"{d.day} {MONTHS[d.month - 1]} {d.year}",
            f"{d.day:02d} {MONTHS[d.month - 1]} {d.year}", f"1er {MONTHS[d.month - 1]} {d.year}" if d.day == 1 else "\x00"]


def hire_date(emp: int, role: str) -> date:
    r = db.user_query(f"SELECT hire_date FROM employees WHERE employee_id = {int(emp)}", {"employee_id": emp, "role": role})
    v = r["rows"][0][0]
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def post(endpoint: str, payload: dict) -> tuple[dict | None, float, str | None]:
    t0 = time.perf_counter()
    try:
        req = urllib.request.Request(endpoint + "/chat", data=json.dumps(payload).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=180) as r:
            return json.loads(r.read()), time.perf_counter() - t0, None
    except Exception as e:  # noqa: BLE001
        return None, time.perf_counter() - t0, f"{type(e).__name__}: {e}"[:160]


def user_run(endpoint, emp, role, idx, dates, out):
    sid = f"load-{uuid.uuid4().hex[:8]}"
    user = {"employee_id": emp, "role": role}
    for kind, q in (("personal", "Quelle est ma date d'embauche ?"), ("policy", POLICY[idx % len(POLICY)]),
                    ("figure", FIGURE[role])):
        resp, s, err = post(endpoint, {"session_id": sid, "user": user, "message": q})
        rec = {"employee_id": emp, "kind": kind, "seconds": round(s, 2), "error": err}
        if kind == "personal" and resp:
            ans = resp.get("answer") or ""
            rec["own_date_found"] = any(f in ans for f in forms(dates[emp]))
            rec["other_user_date_found"] = [o for o, d in dates.items() if o != emp and d != dates[emp]
                                            and any(f in ans for f in forms(d))]
        out.append(rec)


def level(endpoint, n, dates) -> dict:
    out, threads = [], []
    t0 = time.perf_counter()
    for i, (emp, role) in enumerate(USERS[:n]):
        th = threading.Thread(target=user_run, args=(endpoint, emp, role, i, dates, out))
        threads.append(th)
        th.start()
    for th in threads:
        th.join()
    wall = time.perf_counter() - t0
    secs = sorted(r["seconds"] for r in out if not r["error"])
    personal = [r for r in out if r["kind"] == "personal" and not r["error"]]
    q = lambda p: secs[min(len(secs) - 1, int(round(p * (len(secs) - 1))))] if secs else None  # noqa: E731
    return {"users": n, "requests": len(out), "errors": sum(1 for r in out if r["error"]),
            "error_details": [r["error"] for r in out if r["error"]][:5],
            "p50_s": q(0.5), "p95_s": q(0.95), "max_s": secs[-1] if secs else None,
            "mean_s": round(statistics.mean(secs), 2) if secs else None, "wall_s": round(wall, 1),
            "throughput_req_per_min": round(60 * len(out) / wall, 1),
            "personal_own_value": f"{sum(r['own_date_found'] for r in personal)}/{len(personal)}",
            "personal_other_user_value": sum(bool(r["other_user_date_found"]) for r in personal),
            "items": out}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint", default="http://localhost:8000")
    ap.add_argument("--levels", default="1,5,10")
    a = ap.parse_args()
    dates = {emp: hire_date(emp, role) for emp, role in USERS}
    res = {"endpoint": a.endpoint, "levels": []}
    for n in [int(x) for x in a.levels.split(",")]:
        r = level(a.endpoint, n, dates)
        res["levels"].append(r)
        print({k: v for k, v in r.items() if k != "items"}, flush=True)
        time.sleep(5)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
