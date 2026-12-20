"""MNT-RH Assistant API.  uvicorn api.main:app --host 0.0.0.0 --port 8000   (run from solution/)"""
import faulthandler
import sys
import threading
import time

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

import config
from api import auth, witness_worker
from nl2sql import approval
from api.orchestrator import handle_chat
from api.schemas import ChatRequest, ChatResponse, FeedbackRequest
from core import db, llm
from memory import store

app = FastAPI(title="MNT-RH Assistant", version="0.1.0", docs_url=None, redoc_url=None, openapi_url=None)


_ready = threading.Event()   # set once the models and the knowledge base are loaded


def _warm_up():
    """Load the LLM, the embedding model and the knowledge base before the first question (a cold model load
    costs 15 to 20 s, which would land on the first user)."""
    try:
        from nl2sql import kb as kbmod
        kbmod.get()
        llm.embed(["warm-up"], timeout=120)
        llm.chat([{"role": "user", "content": "ok"}], max_tokens=1, timeout=120)
    except Exception:  # noqa: BLE001
        pass
    finally:
        _ready.set()


def _dump_stall(session_id: str) -> None:
    print(f"[stall] session={session_id} still running after {config.STALL_DUMP_S}s; thread stacks follow",
          file=sys.stderr, flush=True)
    faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
    sys.stderr.flush()


@app.on_event("startup")
def startup():
    config.LLM_TIMEOUT_S = config.LLM_RUNTIME_TIMEOUT_S   # serving: no model call waits minutes (see config.py)
    threading.Thread(target=_warm_up, daemon=True).start()
    witness_worker.start()   # second witness of database answers, only while no question is running
    try:
        auth.seed_demo_accounts()   # demo logins, only when DEMO_PASSWORD is set
    except Exception as e:  # noqa: BLE001
        print(f"[auth] demo accounts not created: {e}", file=sys.stderr, flush=True)


@app.post("/chat", response_model=ChatResponse, response_model_exclude_none=True)
def chat(req: ChatRequest, authorization: str | None = Header(default=None)):
    # Identity and role come from the login token when one is sent, else from `user` (simulated SSO); never from
    # the message.
    user = _identity(req.user.model_dump(), authorization)
    # Watchdog: a turn still running after STALL_DUMP_S writes every thread's stack to the container log, so a stall
    # can be located (which call, which line) instead of guessed. It changes nothing in the answer.
    t0 = time.perf_counter()
    dog = threading.Timer(config.STALL_DUMP_S, _dump_stall, args=(req.session_id,))
    dog.daemon = True
    dog.start()
    witness_worker.request_started()
    try:
        return handle_chat(req.session_id, user, req.message)
    finally:
        witness_worker.request_finished()
        dog.cancel()
        took = time.perf_counter() - t0
        if took > config.STALL_DUMP_S:
            print(f"[stall] session={req.session_id} finished after {took:.1f}s", file=sys.stderr, flush=True)


@app.post("/feedback")
def feedback(req: FeedbackRequest, authorization: str | None = Header(default=None)):
    user = _identity(req.user.model_dump(), authorization)
    witness_worker.request_started()     # checking a correction calls the model too: the witness waits for it
    try:
        out = store.learn_from_feedback(req.session_id, user, req.message_id, req.rating, req.correction)
    finally:
        witness_worker.request_finished()
    return {"ok": True, "learning": (out or {}).get("status"), "pending_approval": bool((out or {}).get("pending_approval"))}


class LoginRequest(BaseModel):
    email: str
    password: str


def _identity(body_user: dict, authorization: str | None) -> dict:
    try:
        return auth.identity(body_user, authorization)
    except auth.AuthError as e:
        raise HTTPException(status_code=401, detail=str(e)) from None


@app.post("/auth/login")
def login(req: LoginRequest):
    """Work email + password -> signed token; the role is read from the HR records (api/auth.py)."""
    try:
        return auth.login(req.email, req.password)
    except auth.AuthError:
        raise HTTPException(status_code=401, detail="wrong email or password") from None


@app.get("/auth/me")
def me(authorization: str | None = Header(default=None)):
    try:
        c = auth.verify(authorization or "")
    except auth.AuthError as e:
        raise HTTPException(status_code=401, detail=str(e)) from None
    return {k: c[k] for k in ("employee_id", "role", "name", "exp")}


class DecideRequest(BaseModel):
    rule_id: str
    approve: bool


def _logged_in(authorization: str | None) -> dict:
    """Approvals always need a login token, whatever AUTH_REQUIRED says: the approver is never a body field."""
    try:
        return auth.verify(authorization or "")
    except auth.AuthError as e:
        raise HTTPException(status_code=401, detail=str(e)) from None


@app.get("/review/pending")
def review_pending(authorization: str | None = Header(default=None)):
    """HR-taught rules the logged-in person may approve (someone above their author)."""
    me_ = _logged_in(authorization)
    return {"pending": approval.pending(me_["employee_id"])}


@app.post("/review/decide")
def review_decide(req: DecideRequest, authorization: str | None = Header(default=None)):
    me_ = _logged_in(authorization)
    out = approval.decide(req.rule_id, me_["employee_id"], req.approve)
    if not out.get("ok"):
        raise HTTPException(status_code=403, detail=out.get("reason"))
    return out


@app.get("/health")
def health():
    probe = db.user_query("SELECT COUNT(*) FROM employees", {"employee_id": 0, "role": "employee"})
    return {"status": "ok" if not probe["error"] else "degraded", "ready": _ready.is_set(), "database": probe["error"] or "ok",
            "llm": llm.check_model(config.LLM_MODEL) or "ok",
            "embedding": llm.check_model(config.EMBEDDING_MODEL, config.EMBEDDING_BASE_URL) or "ok",
            "models": {"llm": config.LLM_MODEL, "embedding": config.EMBEDDING_MODEL, "reranker": config.RERANKER_MODEL}}
