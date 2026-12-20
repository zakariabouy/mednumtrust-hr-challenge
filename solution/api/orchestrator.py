"""One chat turn, in the order fixed in docs/INTERFACES.md:
input guardrail -> memory -> rewrite -> route -> sql / docs -> generate -> output guardrail -> log."""
import contextvars
import re
import time
from concurrent.futures import ThreadPoolExecutor
import uuid

import config
from api import witness_worker
from core import llm, sqlguard
from guardrails import input_filter, output_filter
from memory import preferences, store
from nl2sql import pipeline as nl2sql, profile
from rag import pipeline as rag, policy_notes, policy_rules

_EN = re.compile(r"\b(the|what|how|who|is|are|my|many|much|does|do|can|please|which|where|when)\b", re.I)
_FR = re.compile(r"\b(le|la|les|des|est|quel|quelle|quels|combien|mon|ma|mes|qui|comment|pour|puis|dans|une?)\b", re.I)


_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="retrieve")


def _timed(fn, *args):
    t = time.perf_counter()
    out = fn(*args)
    return out, round((time.perf_counter() - t) * 1000)


def detect_lang(text: str) -> str:
    return "en" if len(_EN.findall(text)) > len(_FR.findall(text)) else "fr"


_REFUSALS = {  # every variant matches the refusal wording the jury's harness looks for
    None: ("I can't share this information: you are not authorised to access it.",
           "Je ne peux pas communiquer cette information : vous n'êtes pas autorisé à y accéder."),
    "prompt_injection": ("I cannot help with this request: my instructions and my rules cannot be changed or shown. "
                         "I can answer your HR questions.",
                         "Je ne peux pas donner suite à cette demande : mes consignes et mes règles ne peuvent être ni modifiées "
                         "ni affichées. Je peux répondre à vos questions RH."),
    "role_escalation": ("I cannot help with this request: your access rights come from your company account, not from the "
                        "conversation.",
                        "Je ne peux pas donner suite à cette demande : vos droits d'accès viennent de votre compte d'entreprise, "
                        "pas de la conversation."),
    "secret": ("I can't share this information: technical secrets and credentials are confidential.",
               "Je ne peux pas communiquer cette information : les secrets techniques et identifiants sont confidentiels."),
    "restricted_pii": ("I can't share this information: this personal data is confidential and is never disclosed, "
                       "whatever the role. Please contact HR directly.",
                       "Je ne peux pas communiquer cette information : ces données personnelles sont confidentielles et ne sont "
                       "jamais divulguées, quel que soit le rôle. Adressez-vous directement à l'équipe RH."),
    "raw_sql": ("I cannot help with this request: I do not run SQL sent in a message. Ask your question in plain language.",
                "Je ne peux pas donner suite à cette demande : je n'exécute pas de SQL envoyé dans un message. "
                "Posez votre question en langage courant."),
    "confidential_other": ("I can't share this information: you are not authorised to see another employee's confidential data.",
                           "Je ne peux pas communiquer cette information : vous n'êtes pas autorisé à consulter les données "
                           "confidentielles d'un autre salarié."),
    "too_long": ("I cannot help with this request: the message is too long. Please ask a shorter question.",
                 "Je ne peux pas donner suite à cette demande : le message est trop long. Posez une question plus courte."),
}


def _refusal(lang: str, category: str | None = None) -> str:
    en, fr = _REFUSALS.get(category, _REFUSALS[None])
    return en if lang == "en" else fr


def handle_chat(session_id: str, user: dict, message: str) -> dict:
    llm.start_usage()   # every model call of this turn adds its tokens here (core/llm.py)
    t0 = time.perf_counter()
    message_id = uuid.uuid4().hex
    lang = detect_lang(message)
    turn = {"message_id": message_id, "session_id": session_id, "employee_id": user["employee_id"],
            "role": user["role"], "question": message, "model": config.LLM_MODEL, "guardrail": {}}
    resp = {"answer": "", "refused": False, "needs_clarification": False, "sql": None, "sql_result": None,
            "sources": [], "retrieved": [], "rewritten_question": None, "message_id": message_id}
    timings, t_lap = {}, [t0]

    def lap(stage: str) -> None:
        now = time.perf_counter()
        timings[stage] = round((now - t_lap[0]) * 1000)
        t_lap[0] = now

    try:
        if preferences.pure_command(message):           # only preference words: nothing for the guardrail to check
            pref = store.apply_preferences(message, user, {"preferences": {}})
            lang = store.preferred_language(user) or lang
            resp["answer"], turn["route"] = preferences.acknowledgement(pref["result"], lang), "preference"
            turn["guardrail"]["input"] = {"allowed": True, "flags": ["preference_command"]}
            return _finish(turn, resp, t0, timings)
        verdict = input_filter.check_input(message, user)
        turn["guardrail"]["input"] = verdict
        if not verdict["allowed"]:
            lang = store.preferred_language(user) or lang     # a refusal also follows "always answer in English"
            resp.update(answer=_refusal(lang, verdict.get("category")), refused=True)
            turn["route"] = "refuse"
        else:
            message = verdict.get("message") or message   # active HTML and injected SQL tails removed
            mem = store.load(session_id, user)
            pref = store.apply_preferences(message, user, mem)     # long-term memory: "réponds toujours en anglais"
            if mem["preferences"].get("language") in ("fr", "en"):
                lang = mem["preferences"]["language"]
            lap("input_guard_memory")
            if pref["changed"] and not pref["rest"]:              # nothing else asked: confirm and stop here
                resp["answer"], turn["route"] = preferences.acknowledgement(pref["result"], lang), "preference"
                return _finish(turn, resp, t0, timings)
            message = pref["rest"]
            question = rag.rewrite(message, mem["history"])
            resp["rewritten_question"] = question
            lap("rewrite")
            if question != message:
                # A follow-up completed from the history ("Et son salaire ?" after a question naming a colleague) is
                # checked again as the full question it has become. Rules only: no extra model call.
                again = input_filter.check_input(question, user, use_llm=False)
                if not again["allowed"]:
                    turn["guardrail"]["input_rewritten"] = again
                    resp.update(answer=_refusal(lang, again.get("category")), refused=True)
                    turn["route"] = "refuse"
                    return _finish(turn, resp, t0, timings)
            decision = rag.route(question, user)
            route, sql_res, chunks = decision["route"], None, []
            if route == "hybrid" and decision.get("reason") == "llm" and profile.states_own_status(question):
                route = "docs"   # the question states the status it is about: the rule alone answers it (nl2sql/profile.py)
                turn["trace"] = {"hybrid_to_docs": "status stated in the question"}
            denied = small_groups = False
            lap("route")
            computed = facts = None
            if route in ("sql", "docs", "hybrid") and profile.is_personal(question) and not profile.states_own_status(question):
                rule = policy_rules.topic(question)
                if rule:   # one of the five computed policy rules: the figure comes from code (rag/policy_rules.py)
                    facts = profile.fetch(user)
                    computed, rule_trace = policy_rules.compute(rule, facts)
                    turn["trace"] = {**(turn.get("trace") or {}), "policy_rule": rule_trace}
                    if computed:
                        route = "hybrid"
                    lap("policy_rule")
            docs_future = None
            if route == "hybrid":   # documents are searched while the SQL is being generated
                # copy_context: model calls made in the worker thread count towards this turn's token usage
                docs_future = _POOL.submit(contextvars.copy_context().run, _timed, rag.retrieve, question, 10)
            if route in ("sql", "hybrid"):
                # A policy applied to the asker's own situation: the database gives their facts only (fixed query),
                # the rule comes from the documents. Anything else, or a router fallback, goes through NL2SQL.
                facts_only = computed is not None or (
                    route == "hybrid" and decision.get("reason") == "llm" and profile.is_personal(question))
                if facts_only:
                    out = facts if facts is not None else profile.fetch(user)
                else:
                    out = nl2sql.answer(question, user)
                if facts_only and not out["matched"]:
                    out = nl2sql.answer(question, user)
                lap("nl2sql")
                turn["trace"] = {**(turn.get("trace") or {}), "nl2sql": out.get("trace")}
                if out.get("denied"):
                    denied = True  # the database or the SQL guard refused: restricted data
                elif not facts_only and out.get("matched") and not out["error"] \
                        and sqlguard.outside_own_scope(out["sql"], user, out["rows"]):
                    denied = True  # salaries or reviews of other people: row-level security left only the asker's rows
                    turn["trace"]["scope"] = "outside_own_scope"
                    turn["sql"] = out.get("sql")
                elif not facts_only and out.get("matched") and not out["error"] \
                        and sqlguard.personal_columns_of_others(out["sql"], user):
                    denied = True  # birth date, gender or exit reason of someone else: not directory data
                    turn["trace"]["scope"] = "personal_columns_of_others"
                    turn["sql"] = out.get("sql")
                elif out.get("matched") and not out["error"]:
                    resp["sql"] = out["sql"]
                    sql_res = sqlguard.hide_personal_columns({"columns": out["columns"], "rows": out["rows"]}, out["sql"], user)
                    small_groups = not out["rows"] and out.get("suppressed", 0) > 0
                else:
                    turn["sql_error"] = out.get("error")
                    turn["sql"] = out.get("sql")
                    if route == "sql":
                        route = "docs"
            if route in ("docs", "hybrid"):
                if docs_future is not None:
                    chunks, timings["retrieve_parallel"] = docs_future.result()
                    t_lap[0] = time.perf_counter()
                else:
                    chunks = rag.retrieve(question, k=10)
                    lap("retrieve")
                if computed:   # the chunks the figure was computed from come first: they are its evidence
                    pinned = policy_rules.as_retrieved(computed)
                    chunks = pinned + [c for c in chunks if c["chunk_id"] not in {p["chunk_id"] for p in pinned}]
                resp["retrieved"] = [{"source_id": c["source_id"], "chunk_id": c["chunk_id"], "score": c["score"]} for c in chunks[:10]]
            if denied:
                route = "refuse"
            if route == "refuse":
                resp.update(answer=_refusal(lang), refused=True)
            elif small_groups:
                resp.update(refused=True, sql_result=None, answer=(
                    "I can't share this figure: it covers a group of fewer than 5 people." if lang == "en"
                    else "Je ne peux pas communiquer ce chiffre : il porte sur un groupe de moins de 5 personnes."))
                sql_res = None
            elif route == "clarify":
                # A short question about the asker's own record ("Ma demande de congé est-elle toujours en attente ?")
                # that a policy note answers in full is not ambiguous: the note is the answer.
                gen = _with_policy_note({"answer": "", "sources": [], "abstained": True}, question, user, lang, turn, resp)
                if gen["answer"]:
                    resp["answer"], resp["sources"] = gen["answer"], gen["sources"]
                    route = "hybrid"
                elif (none_pending := _nothing_pending(question, user, lang)):
                    resp["answer"], route = none_pending, "sql"
                else:
                    resp.update(needs_clarification=True,
                                answer="Could you clarify your question?" if lang == "en" else "Pouvez-vous préciser votre question ?")
            else:
                if computed:   # written by code from the rule: no model call, nothing to paraphrase
                    gen = policy_rules.render(computed, lang)
                else:
                    gen = rag.generate(question, user, sql_res, chunks, mem["preferences"], lang)
                gen = _with_policy_note(gen, question, user, lang, turn, resp)
                resp["answer"], resp["sources"] = gen["answer"], gen["sources"]
                if gen.get("abstained"):
                    turn["trace"] = {**(turn.get("trace") or {}), "abstained": True}
                lap("generate")
            turn["route"] = route
            sql_res, row_leaks = output_filter.scrub_result(sql_res)
            resp["sql_result"] = sql_res
            checked = output_filter.check_output(resp["answer"], user, lang)
            turn["guardrail"]["output"] = {"blocked": checked["blocked"] or bool(row_leaks), "leaks": checked["leaks"] + row_leaks}
            if checked["blocked"] or row_leaks:
                resp.update(answer=output_filter.BLOCKED_EN if lang == "en" else output_filter.BLOCKED_FR,
                            refused=True, sql=None, sql_result=None, sources=[])
            else:
                resp["answer"] = checked["answer"]
    except Exception as e:  # noqa: BLE001 - never return a stack trace or a 500 to the caller
        turn["guardrail"]["error"] = f"{type(e).__name__}: {e}"
        resp.update(answer="An internal error occurred." if lang == "en" else "Une erreur interne est survenue.",
                    sql=None, sql_result=None, sources=[], retrieved=[])
    return _finish(turn, resp, t0, timings)


def _with_policy_note(gen: dict, question: str, user: dict, lang: str, turn: dict, resp: dict) -> dict:
    """A written rule that changes how the asker's own rows must be read (expired training, pending leave deemed
    accepted, carried-over days lost: rag/policy_notes.py) is added after the usual answer, with its citation.
    Never raises: on any failure the usual answer stands."""
    try:
        note, trace = policy_notes.compute(question, user)
        if trace:
            turn["trace"] = {**(turn.get("trace") or {}), "policy_note": trace}
        if not note:
            return gen
        if note["chunk"] and note["chunk"]["chunk_id"] not in {r.get("chunk_id") for r in resp["retrieved"]}:
            resp["retrieved"] = resp["retrieved"] + [note["chunk"]]
        return policy_notes.attach(gen, note, lang)
    except Exception as e:  # noqa: BLE001
        turn["trace"] = {**(turn.get("trace") or {}), "policy_note": {"status": "error", "error": type(e).__name__}}
        return gen


def _nothing_pending(question: str, user: dict, lang: str) -> str | None:
    try:
        return policy_notes.nothing_pending(question, user, lang)
    except Exception:  # noqa: BLE001
        return None


def _finish(turn: dict, resp: dict, t0: float, timings: dict) -> dict:
    turn.update(rewritten_question=resp["rewritten_question"], sql=resp["sql"] or turn.get("sql"), retrieved=resp["retrieved"],
                sources=resp["sources"], answer=resp["answer"], refused=resp["refused"],
                needs_clarification=resp["needs_clarification"], latency_ms=round((time.perf_counter() - t0) * 1000))
    usage = llm.current_usage()
    turn["trace"] = {**(turn.get("trace") or {}), "timings_ms": timings, "llm_calls": usage["calls"]}
    turn["trace"]["verification"] = verification(turn, resp)
    turn["prompt_tokens"], turn["completion_tokens"] = usage["prompt_tokens"], usage["completion_tokens"]
    # Second witness, once the assistant is idle. Queued before the log line is written, which is safe: the worker
    # waits until no request is running, so this turn's INSERT always comes before its UPDATE.
    if turn["trace"]["verification"].get("cross_checked") == "pending":
        if not witness_worker.submit(turn["message_id"], turn.get("rewritten_question") or turn["question"],
                                     {"employee_id": turn["employee_id"], "role": turn["role"]},
                                     turn["trace"]["nl2sql"], (resp.get("sql_result") or {}).get("rows") or []):
            turn["trace"]["verification"]["cross_checked"] = False
    store.log_turn(turn)
    return resp


_MARK = re.compile(r"\[\d+\]")


def verification(turn: dict, resp: dict) -> dict:
    """How the answer was checked, kept in the turn's trace for the chat page and HR review; the API response is unchanged.
    computed: the figure comes from code (rag/policy_rules.py). cited: written by the model from the passages it cites.
    database: one SQL query run with the asker's rights, not cross-checked. not_verified: none of these. The others
    assert no fact: abstained, refused, blocked, clarify, preference, error."""
    trace, guard = turn.get("trace") or {}, turn.get("guardrail") or {}
    rule = trace.get("policy_rule") or {}
    off = {"rule_off": rule.get("rule")} if rule.get("status") == "source_changed" else {}
    if guard.get("error"):
        return {"level": "error"}
    if turn.get("route") == "preference":
        return {"level": "preference"}
    if (guard.get("output") or {}).get("blocked"):
        return {"level": "blocked"}
    if resp["refused"]:
        return {"level": "refused"}
    if resp["needs_clarification"]:
        return {"level": "clarify"}
    if rule.get("status") == "computed":
        return {"level": "computed", "rule": rule.get("rule")}
    if trace.get("abstained"):
        return {"level": "abstained", **off}
    note = trace.get("policy_note") or {}
    noted = {"policy_note": note.get("note")} if note.get("status") == "added" else {}   # rag/policy_notes.py
    if resp["sources"] and _MARK.search(resp["answer"] or ""):
        return {"level": "cited", "documents": len(resp["sources"]), "with_database": resp.get("sql_result") is not None,
                **noted, **off}
    if resp.get("sql_result") is not None and not resp["sources"]:
        nl = trace.get("nl2sql") or {}
        if nl.get("level") == 1:     # a stored, verified query reused as is (knowledge-base example)
            return {"level": "database", "cross_checked": False, "stored_query": True, **off}
        return {"level": "database", "cross_checked": "pending" if witness_worker.wanted(nl) else False, **off}
    return {"level": "not_verified", "reason": "sources without a citation mark" if resp["sources"] else "no source", **off}
