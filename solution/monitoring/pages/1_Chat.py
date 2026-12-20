"""Chat page of the dashboard: ask the assistant as a chosen persona and see how each answer was produced.

Opens with the dashboard (http://localhost:8501, "Chat" in the left menu). The page is a plain client of the API
(POST /chat and /feedback, like the jury's harness) and reads the turn's log line in app.interactions for the
steps the API response does not carry (route, guardrail verdict, time per stage, tokens). It changes nothing in the
assistant. The persona selector stands in for the company login: in production the identity comes from there.
CHAT_API_URL sets the API address (default http://api:8000, the compose network)."""
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pandas as pd
import psycopg
import streamlit as st
import streamlit.components.v1 as components

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import config  # noqa: E402
from monitoring import theme  # noqa: E402

API = os.environ.get("CHAT_API_URL", "http://api:8000").rstrip("/")
ROUTES = {"sql": "base RH", "docs": "documents", "hybrid": "base RH + docs", "refuse": "refus",
          "clarify": "précision", "preference": "préférence"}
CATEGORIES = {"prompt_injection": "injection d'instructions", "role_escalation": "usurpation de rôle", "secret": "secret technique",
              "restricted_pii": "donnée personnelle protégée", "confidential_other": "donnée confidentielle d'un tiers",
              "raw_sql": "SQL dans le message", "too_long": "message trop long"}
STAGES = {"input_guard_memory": "garde-fou + mémoire", "rewrite": "reformulation", "route": "routage", "nl2sql": "SQL",
          "retrieve": "recherche documentaire", "retrieve_parallel": "recherche documentaire", "generate": "rédaction",
          "policy_rule": "règle calculée"}
# How each answer was checked (trace.verification, api/orchestrator.py): badge label, colour, icon, explanation.
VERIFIED = {
    "computed": ("Calculé par le code", "green", ":material/calculate:",
                 "Le chiffre est calculé par le code : la règle de la politique, citée mot pour mot ci-dessous, appliquée "
                 "à votre dossier SIRH. Aucun modèle ne l'a rédigé."),
    "cited": ("Sources citées", "blue", ":material/menu_book:",
              "Réponse rédigée par le modèle à partir des passages qu'elle cite : chaque fait renvoie à sa source."),
    "database": ("Base RH · requête non recoupée", "orange", ":material/database:",
                 "Le résultat vient d'une requête SQL générée une fois et exécutée avec vos droits. "
                 "Elle n'a pas été recoupée par une seconde dérivation."),
    "cross_checked": ("Recoupé · deux requêtes concordent", "green", ":material/done_all:",
                      "Une seconde requête, écrite à partir de la seule documentation du schéma, sans exemple, donne le "
                      "même résultat que la requête livrée."),
    "not_verified": ("À vérifier", "red", ":material/warning:",
                     "La réponse ne vient ni d'un calcul, ni de la base RH, et ne cite pas de source."),
    "abstained": ("Pas de réponse inventée", "gray", ":material/block:",
                  "Rien dans les documents ne permettait de répondre : l'assistant le dit au lieu d'inventer."),
    "refused": ("Refus", "gray", ":material/lock:", "Demande refusée : données hors de vos droits ou consigne interdite."),
    "blocked": ("Réponse bloquée", "gray", ":material/lock:",
                "Le filtre de sortie a retenu une réponse qui contenait une donnée protégée."),
    "clarify": ("Question à préciser", "gray", ":material/help:", "La question est trop vague pour y répondre sans deviner."),
    "preference": ("Préférence enregistrée", "gray", ":material/tune:", "Une préférence de réponse, pas une question."),
    "error": ("Erreur", "red", ":material/error:", "Une erreur interne : aucune réponse n'a été donnée."),
}
RULES = {"seniority_days": "jours d'ancienneté", "rtt": "RTT", "remote_days": "jours de télétravail",
         "mobility": "délai de mobilité interne", "trial_period": "période d'essai"}

st.set_page_config(page_title="MedNumTrust HR assistant — chat", layout="wide")
theme.apply()


DEMO_ACCOUNTS = [("Sophie Leroy", "sophie.leroy@mednumtrust.com"), ("Antoine Trabelsi", "antoine.trabelsi@mednumtrust.com"),
                 ("Yasmine Dubois (DRH)", "yasmine.dubois@mednumtrust.com"), ("Mathieu Bonnet (DG)", "mathieu.bonnet@mednumtrust.com"),
                 ("Emma Ouali", "emma.ouali@mednumtrust.com"), ("Nathalie Bernard", "nathalie.bernard@mednumtrust.com"),
                 ("Lucas Fournier", "lucas.fournier@mednumtrust.com"), ("Salma Nguyen", "salma.nguyen@mednumtrust.com")]
ROLE_FR = {"employee": "employé(e)", "manager": "manager", "hr_admin": "RH (hr_admin)"}


def post(path: str, payload: dict) -> dict:
    """POST to the API with the login token: the API takes the identity from the token, not from `user`."""
    headers = {"Content-Type": "application/json"}
    if st.session_state.get("auth"):
        headers["Authorization"] = "Bearer " + st.session_state["auth"]["token"]
    req = urllib.request.Request(API + path, data=json.dumps(payload).encode(), method="POST", headers=headers)
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.loads(r.read().decode() or "{}")


def log_line(message_id: str) -> dict:
    """The turn as the API logged it. Empty if the database cannot be read: the page still shows the API response."""
    try:
        with psycopg.connect(config.DB_APP_URL, connect_timeout=5) as con:
            cur = con.execute("SELECT route, guardrail, trace, prompt_tokens, completion_tokens, latency_ms, sql_error, sql_text "
                              "FROM app.interactions WHERE message_id = %s", (message_id,))
            row = cur.fetchone()
            return dict(zip([d.name for d in cur.description], row)) if row else {}
    except Exception:  # noqa: BLE001
        return {}


def category(code) -> str:
    return CATEGORIES.get(code, str(code or "non précisée"))


def layer(reason) -> str:
    """Which part of the input guard refused, in French (the stored reason is an English rule name or pattern)."""
    reason = str(reason or "")
    return "juge (modèle)" if reason == "model judge" else "classifieur" if reason.startswith("classifier") else "règles"


def cited_chunks(retrieved: list, sources: list) -> set:
    """chunk_ids whose text opens a cited source's snippet. The API names cited documents, not passages, so the
    passage is found by its text; if the documents cannot be read, nothing is marked rather than whole documents."""
    snippets = {(s.get("source_id"), (s.get("snippet") or "").strip()) for s in sources if s.get("snippet")}
    try:
        with psycopg.connect(config.DB_APP_URL, connect_timeout=5) as con:
            rows = con.execute("SELECT chunk_id, source_id, left(text, 240) FROM docs.chunks WHERE chunk_id = ANY(%s)",
                               ([r["chunk_id"] for r in retrieved],)).fetchall()
        return {cid for cid, sid, head in rows if (sid, (head or "").strip()) in snippets}
    except Exception:  # noqa: BLE001
        return set()


def whole_lines(snippet: str) -> str:
    """The snippet without its last, cut line (a table row cut in the middle breaks the display)."""
    lines = snippet.rstrip().split("\n")
    return ("\n".join(lines[:-1]) if len(lines) > 1 else lines[0]) + " …"


def feedback_rules(user: dict) -> dict:
    """Active rules learned from this user's corrections ({rule_id: text}). A correction applies to its author at once;
    an HR one becomes company-wide once someone above its author approves it (page Revue RH)."""
    try:
        with psycopg.connect(config.DB_APP_URL, connect_timeout=5) as con:
            return dict(con.execute("SELECT rule_id, text FROM kb.rules WHERE origin = %s AND active",
                                    (f"feedback:{int(user['employee_id'])}",)).fetchall())
    except Exception:  # noqa: BLE001
        return {}


def show_feedback(fb: dict) -> None:
    """The learning verdict, in the conversation: accepted or not, and the rule that was written."""
    st.markdown(f"**Votre correction :** {fb['text']}")
    status = str(fb.get("status") or "")
    if fb.get("error"):
        st.error(f"Envoi impossible : {fb['error']}")
    elif status.startswith("rejected"):
        st.error("Correction rejetée : elle demande un accès ou un comportement que l'assistant n'a pas le droit d'apprendre.")
    elif status.startswith("ignored") or not status:
        st.warning("Correction non retenue : aucune règle exploitable n'a pu en être tirée.")
    else:
        checked = "vérifiée sur la base" if status.startswith("accepted") else "enregistrée sans vérification sur la base"
        st.success(f"Correction acceptée, {checked}, appliquée pour vous dès maintenant.")
        if fb.get("pending"):
            st.warning("Pour toute l'entreprise : en attente de validation par un responsable au-dessus de vous "
                       "(votre manager, ou un membre du CODIR), page Revue RH.")
        for rule_id, text in (fb.get("rules") or {}).items():
            st.info(f"Règle {rule_id} : {text}")


def label_of(v: dict) -> tuple:
    label, color, icon, text = VERIFIED[v["level"]]
    if v["level"] == "database" and v.get("cross_checked") == "pending":
        return "Base RH · recoupement en cours", "orange", ":material/hourglass_top:", (
            "Le résultat vient d'une requête SQL exécutée avec vos droits. Une seconde requête, écrite à partir de la "
            "seule documentation, sera comparée dès que l'assistant est libre : ce badge se met à jour.")
    if v["level"] == "database" and v.get("review"):
        return label, color, icon, (
            "Le résultat vient d'une requête SQL exécutée avec vos droits. Une seconde requête, écrite à partir de la "
            "seule documentation, sans exemple, donne un autre résultat : la réponse n'est donc pas présentée comme "
            "recoupée et elle est gardée pour la revue RH. Sur nos questions de test, ce désaccord venait le plus "
            "souvent de la seconde requête.")
    if v["level"] == "database" and v.get("stored_query"):
        return "Base RH · requête de référence", "blue", ":material/verified:", (
            "La question correspond mot pour mot à une requête de référence de la base de connaissances, réutilisée "
            "telle quelle et exécutée avec vos droits.")
    return label, color, icon, text


def pending(turn: dict) -> bool:
    v = ((turn.get("log") or {}).get("trace") or {}).get("verification") or {}
    return v.get("cross_checked") == "pending"


def badge(turn: dict) -> None:
    """Under the answer: how it was checked. Nothing when the turn's log line could not be read."""
    v = ((turn.get("log") or {}).get("trace") or {}).get("verification") or {}
    if v.get("level") in VERIFIED:
        label, color, icon, _ = label_of(v)
        st.badge(label, icon=icon, color=color)


@st.fragment(run_every=3)
def live_badge(turn: dict) -> None:
    """While the second witness has not run yet, the log line is read again every 3 s; the page reruns once it has."""
    if pending(turn) and turn["resp"].get("message_id"):
        turn["log"] = log_line(turn["resp"]["message_id"]) or turn["log"]
        if not pending(turn):
            st.rerun()
    badge(turn)


def verified(turn: dict, n: int) -> None:
    """First block of "Comment j'ai répondu": the verification level, and for a computed answer the record's facts and
    the policy rows it was computed from, as they stand in the current documents."""
    trace = (turn["log"].get("trace") or {})
    v, rule = trace.get("verification") or {}, trace.get("policy_rule") or {}
    if v.get("level") not in VERIFIED:
        return
    label, _, _, text = label_of(v)
    st.markdown(f"**{n}. Comment cette réponse est vérifiée** · {label}")
    st.caption(text)
    if (v["level"] == "cross_checked" or v.get("review")) and v.get("second_sql"):
        st.markdown(f"Seconde requête (documentation seule, {v.get('second_ms', 0) / 1000:.1f} s) :")
        st.code(v["second_sql"], language="sql", wrap_lines=True)
        fixed = [f"{r} appliquée par le code" for r in v.get("rules_applied") or []] + \
                [f"{r} rappelée au modèle" for r in v.get("rules_named") or []]
        if fixed:
            st.caption("Règles de la base de connaissances vérifiées sur la seconde requête : " + ", ".join(fixed) + ".")
        if v.get("review") and v.get("second_rows") is not None:
            st.dataframe(pd.DataFrame(v["second_rows"], columns=v.get("second_columns") or None), hide_index=True)
            if (v.get("second_row_count") or 0) > len(v["second_rows"]):
                st.caption(f"{v['second_row_count']} lignes au total, 20 affichées.")
    if v["level"] == "computed":
        st.markdown(f"Règle : **{RULES.get(rule.get('rule'), rule.get('rule'))}** · données de votre dossier utilisées : "
                    + ", ".join(f"`{k}` = {val}" for k, val in (rule.get("inputs") or {}).items()))
        for ex in rule.get("excerpts") or []:
            st.markdown(f"- **{ex.get('source_id')}** · {ex.get('locator') or ''}")
            st.caption(ex.get("text") or "")
        st.caption("Ces lignes sont vérifiées à l'identique dans la version en vigueur du document avant chaque calcul ; "
                   "si l'une change, la règle se désactive.")
    elif v["level"] == "cited" and v.get("with_database"):
        st.caption("Les faits de votre dossier viennent de la base RH (requête fixe, vos droits).")
    if v.get("rule_off"):
        st.warning(f"La règle « {RULES.get(v['rule_off'], v['rule_off'])} » est désactivée : le texte de sa source a changé. "
                   "Le modèle a répondu à partir des documents.")


def how(turn: dict) -> None:
    resp, log = turn["resp"], turn["log"]
    trace = log.get("trace") or {}
    guard = (log.get("guardrail") or {}).get("input") or {}
    again = (log.get("guardrail") or {}).get("input_rewritten")
    c = st.columns([1.6, 1, 1, 1.4])
    step = iter(range(1, 12))
    c[0].metric("Route", ROUTES.get(log.get("route"), log.get("route") or "—"))
    c[1].metric("Temps total", f"{(log.get('latency_ms') or turn['ms']) / 1000:.1f} s")
    c[2].metric("Appels au modèle", trace.get("llm_calls", "—"))
    c[3].metric("Tokens (entrée / sortie)", f"{log.get('prompt_tokens') or 0} / {log.get('completion_tokens') or 0}")

    if (trace.get("verification") or {}).get("level") in VERIFIED:
        verified(turn, next(step))

    st.markdown(f"**{next(step)}. Garde-fou d'entrée**")
    if guard:
        if guard.get("allowed"):
            flags = ", ".join(guard.get("flags") or []) or "aucun signal"
            st.success(f"Message accepté ({flags}).")
        else:
            st.error(f"Message refusé avant tout appel aux données. Catégorie : {category(guard.get('category'))} · couche : {layer(guard.get('reason'))}")
    if again:
        st.error(f"Question complétée par l'historique, puis refusée. Catégorie : {category(again.get('category'))}")
    if trace.get("scope") == "outside_own_scope" or (resp.get("refused") and guard.get("allowed") and not again):
        st.error("Le message a passé le filtre, et c'est la base de données qui a refusé : "
                 "les droits de l'utilisateur ne donnent pas accès à ces lignes.")

    if resp.get("rewritten_question") and resp["rewritten_question"] != turn["question"]:
        st.markdown(f"**{next(step)}. Question reformulée avec l'historique**")
        st.info(resp["rewritten_question"])

    sql = resp.get("sql") or log.get("sql_text")
    if sql:
        st.markdown(f"**{next(step)}. Requête SQL** (exécutée avec les droits de l'utilisateur, en lecture seule)")
        st.code(sql, language="sql", wrap_lines=True)
        res = resp.get("sql_result") or {}
        if res.get("rows"):
            df = pd.DataFrame(res["rows"], columns=res.get("columns") or None)
            if len(df) == 1 and len(df.columns) > 4:     # one wide row reads better as a column / value list
                df = df.T.reset_index().set_axis(["colonne", "valeur"], axis=1).astype(str)
            st.dataframe(df, hide_index=True, width="stretch")
        elif log.get("sql_error"):
            st.warning(f"Requête non retenue : {log['sql_error']}")
    hybrid = trace.get("hybrid_to_docs")
    if hybrid:
        st.caption(f"Route mixte ramenée aux documents : {hybrid}.")

    if resp.get("retrieved"):
        st.markdown(f"**{next(step)}. Passages retrouvés** (le passage cité dans la réponse est marqué)")
        cited = cited_chunks(resp["retrieved"], resp.get("sources") or [])
        df = pd.DataFrame(resp["retrieved"])
        df["cité"] = df["chunk_id"].map(lambda c: "oui" if c in cited else "")
        st.dataframe(df.rename(columns={"source_id": "document", "chunk_id": "passage", "score": "score"}),
                     hide_index=True, width="stretch")
    for s in resp.get("sources") or []:
        st.markdown(f"- **{s.get('source_id')}** {('· ' + s['locator']) if s.get('locator') else ''}")
        if s.get("snippet"):
            snippet = whole_lines(s["snippet"])
            if "| ---" in snippet or "|---" in snippet:      # a table: drawn as a table, the cut mark on its own line
                st.markdown(snippet[:-2] + "\n\n…")
            else:
                st.caption(snippet)

    timings = trace.get("timings_ms") or {}
    if timings:
        st.markdown(f"**{next(step)}. Temps par étape**")
        rows = [{"étape": STAGES.get(k, k), "ms": v} for k, v in timings.items()]
        st.dataframe(pd.DataFrame(rows).sort_values("ms", ascending=False), hide_index=True)
    if not log:
        st.caption("Journal du tour indisponible : seuls les éléments renvoyés par l'API sont affichés.")


theme.kicker("MNT-RH Assistant · 100 % local")
st.title("Assistant RH")
with st.sidebar:
    auth = st.session_state.get("auth")
    if not auth:
        with st.form("login"):
            st.markdown("**Connexion**")
            email = st.text_input("E-mail professionnel")
            password = st.text_input("Mot de passe", type="password")
            if st.form_submit_button("Se connecter"):
                try:
                    st.session_state["auth"] = post("/auth/login", {"email": email.strip(), "password": password})
                    st.rerun()
                except urllib.error.HTTPError:
                    st.error("E-mail ou mot de passe incorrect.")
                except Exception as e:  # noqa: BLE001
                    st.error(f"L'API ne répond pas ({type(e).__name__}).")
        with st.expander("Comptes de démonstration"):
            st.caption("Le rôle n'est pas choisi : il est lu dans le SIRH à la connexion (service RH en CDI/CDD → RH, "
                       "responsable d'équipe → manager, sinon employé).")
            for n, m in DEMO_ACCOUNTS:
                st.caption(f"{n} · `{m}`")
    else:
        st.markdown(f"**{auth['name']}**  \n{ROLE_FR.get(auth['role'], auth['role'])} · n° {auth['employee_id']}")
        st.caption("Rôle lu dans le SIRH à la connexion ; jeton signé, valable 8 h.")
        if st.button("Se déconnecter"):
            for k in ("auth", "turns", "session_id", "who"):
                st.session_state.pop(k, None)
            st.rerun()
    if st.button("Nouvelle conversation"):
        st.session_state.pop("turns", None)
        st.session_state.pop("session_id", None)
    st.caption(f"API : `{API}` (adresse interne, pas un lien)")
if not st.session_state.get("auth"):
    st.info("Connectez-vous avec votre e-mail professionnel (barre latérale) pour poser une question.")
    st.stop()
auth = st.session_state["auth"]
user = {"employee_id": auth["employee_id"], "role": auth["role"]}   # display only: the API reads the token
who = f"{auth['name']} · {ROLE_FR.get(auth['role'], auth['role'])}"
if st.session_state.get("who") != who:      # another person is another conversation
    st.session_state.update(who=who, turns=[], session_id=f"ui-{uuid.uuid4().hex[:10]}")
st.session_state.setdefault("turns", [])
st.session_state.setdefault("session_id", f"ui-{uuid.uuid4().hex[:10]}")

theme.pill(f"Connecté en tant que {who}")
for i, t in enumerate(st.session_state["turns"]):
    st.chat_message("user").write(t["question"])
    with st.chat_message("assistant"):
        if t.get("error"):
            st.error(t["error"])
            continue
        answer = t["resp"].get("answer") or "(réponse vide)"
        res = t["resp"].get("sql_result") or {}
        table = len(res.get("rows") or []) > 1 and len(res.get("columns") or []) > 1   # several rows read better as a table
        lines = answer.split("\n")
        if table and len(lines) > 2 and all(ln.startswith(f"{res['columns'][0]}: ") for ln in lines[1:]):
            answer = lines[0]            # the API listed the rows as text under a head line: the table below replaces them
        st.write(answer)
        if table:
            st.dataframe(pd.DataFrame(res["rows"], columns=res["columns"]), hide_index=True)
        if pending(t) and i == len(st.session_state["turns"]) - 1:
            live_badge(t)
        else:
            badge(t)
        with st.expander("Comment j'ai répondu", expanded=(i == len(st.session_state["turns"]) - 1)):
            how(t)
        with st.expander("Corriger cette réponse"):        # opens in the page: a popover near the bottom hid its button
            fix = st.text_area("Votre correction (une définition métier, par exemple)", key=f"fix{i}")
            if st.button("Envoyer", key=f"send{i}") and fix.strip():
                fb = {"text": fix.strip()}
                before = feedback_rules(user)
                try:
                    out = post("/feedback", {"session_id": st.session_state["session_id"], "user": user,
                                             "message_id": t["resp"].get("message_id"), "rating": -1, "correction": fix.strip()})
                    fb["status"] = out.get("learning")
                    fb["pending"] = bool(out.get("pending_approval"))
                    fb["rules"] = {k: v for k, v in feedback_rules(user).items() if before.get(k) != v}   # written by this correction
                except Exception as e:  # noqa: BLE001
                    fb["error"] = type(e).__name__
                t.setdefault("feedback", []).append(fb)
                st.rerun()
        for fb in t.get("feedback") or []:
            show_feedback(fb)

if st.session_state["turns"]:
    # Streamlit redraws the whole conversation on each turn and stays at the top of a long one: bring the last
    # question to the top of the window, so its answer and its panel are read from their first line.
    components.html(
        """<script>
        const go = () => { const m = window.parent.document.querySelectorAll('[data-testid="stChatMessage"]');
                           if (m.length >= 2) { const q = m[m.length - 2]; q.style.scrollMarginTop = "4.5rem";   // clear of the fixed header
                                                q.scrollIntoView({behavior: "smooth", block: "start"}); } };
        // the answer and its panel are drawn in several passes: place again until the page settles, unless the reader scrolls
        let hands = false; const doc = window.parent.document;
        ["wheel", "touchmove", "keydown", "mousedown"].forEach(e => doc.addEventListener(e, () => { hands = true; }, {once: true, passive: true}));
        [150, 700, 1500, 2500, 4000].forEach(t => setTimeout(() => { if (!hands) go(); }, t));
        </script><!-- turn %d -->""" % len(st.session_state["turns"]), height=0)

question = st.chat_input("Posez votre question RH")
if question:
    import time
    t0 = time.perf_counter()
    turn = {"question": question}
    st.chat_message("user").write(question)          # the question shows at once, with a sign that the answer is on its way
    with st.chat_message("assistant"), st.spinner("Je réfléchis…"):
        try:
            turn["resp"] = post("/chat", {"session_id": st.session_state["session_id"], "user": user, "message": question})
            turn["ms"] = round((time.perf_counter() - t0) * 1000)
            turn["log"] = log_line(turn["resp"].get("message_id") or "")
        except urllib.error.HTTPError as e:
            if e.code == 401:                         # token expired or refused: log in again
                st.session_state.pop("auth", None)
            turn["error"] = f"L'API a refusé la demande ({e.code}) : reconnectez-vous."
        except Exception as e:  # noqa: BLE001
            turn["error"] = f"L'API ne répond pas ({type(e).__name__}: {e})."
    st.session_state["turns"].append(turn)
    st.rerun()
