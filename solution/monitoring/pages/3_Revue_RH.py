"""HR review page: what the assistant could not verify, sent to HR rather than presented as certain.

Reads the turns' verification level (trace.verification, api/orchestrator.py and api/witness_worker.py) and the
feedback table, with the app role, like the other pages. It changes nothing in the assistant. In production this page
is for the HR team only (company login); here it opens with the dashboard.

- Answers kept for review: a database figure whose second, documentation-only query gave another result. No alarm was
  shown to the asker (the badge stayed "non recoupé"); HR compares the two queries here.
- Answers not verified: neither computed, nor from the database, nor citing a source.
- Answers rated down by their asker (POST /feedback, rating -1), and the corrections received with their verdict.
- Corrections taught by HR, waiting to become company-wide: the logged-in person (login on the Chat page) approves or
  rejects those they are allowed to, i.e. those whose author they are above (nl2sql/approval.py, via the API).
"""
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pandas as pd
import psycopg
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import config  # noqa: E402
from monitoring import theme  # noqa: E402

API = os.environ.get("CHAT_API_URL", "http://api:8000").rstrip("/")
st.set_page_config(page_title="MedNumTrust HR assistant — revue RH", layout="wide")
theme.apply()

LEVELS = {"computed": "calculé par le code", "cross_checked": "recoupé (deux requêtes)", "cited": "sources citées",
          "database": "base RH, non recoupé", "not_verified": "non vérifié", "abstained": "pas de réponse inventée",
          "refused": "refus", "blocked": "bloqué", "clarify": "à préciser", "preference": "préférence", "error": "erreur"}


@st.cache_data(ttl=15)
def query(sql: str, params: tuple = ()) -> pd.DataFrame:
    try:
        with psycopg.connect(config.DB_APP_URL, connect_timeout=5) as con:
            cur = con.execute(sql, params)
            return pd.DataFrame(cur.fetchall(), columns=[d.name for d in cur.description])
    except Exception as e:  # noqa: BLE001
        st.error(f"Base de suivi illisible ({type(e).__name__}).")
        return pd.DataFrame()


theme.kicker("MNT-RH Assistant · revue RH")
st.title("Revue RH")
st.caption("Ce que l'assistant n'a pas pu vérifier lui-même est envoyé ici, plutôt que présenté comme certain.")
days = st.sidebar.slider("Période (jours)", 1, 30, 7)
ui_only = st.sidebar.checkbox("Conversations de la page Chat seulement", value=False,
                              help="Écarte les tours des bancs d'essai (harness, tests).")
where = "created_at > now() - make_interval(days => %s)" + (" AND session_id LIKE 'ui-%%'" if ui_only else "")

levels = query(f"SELECT trace->'verification'->>'level' AS niveau, "
               f"COALESCE((trace->'verification'->>'review')::bool, false) AS a_revoir, count(*) AS tours "
               f"FROM app.interactions WHERE {where} AND trace ? 'verification' GROUP BY 1, 2", (days,))
if not levels.empty:
    total = int(levels["tours"].sum())
    by = levels.groupby("niveau")["tours"].sum()
    review = int(levels.loc[levels["a_revoir"], "tours"].sum())
    c = st.columns(5)
    c[0].metric("Tours", total)
    c[1].metric("Calculés par le code", int(by.get("computed", 0)))
    c[2].metric("Recoupés", int(by.get("cross_checked", 0)))
    c[3].metric("Sources citées", int(by.get("cited", 0)))
    c[4].metric("À revoir", review + int(by.get("not_verified", 0)))
    with st.expander("Répartition par niveau de vérification"):
        t = by.rename(index=LEVELS).rename("tours").reset_index().rename(columns={"niveau": "niveau de vérification"})
        st.dataframe(t, hide_index=True)

def api(method: str, path: str, payload: dict | None = None) -> dict:
    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + st.session_state["auth"]["token"]}
    req = urllib.request.Request(API + path, data=json.dumps(payload).encode() if payload is not None else None,
                                 method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode() or "{}")


st.subheader("Corrections RH en attente de validation")
st.caption("Une correction envoyée par un compte RH s'applique tout de suite à son auteur. Elle ne vaut pour toute "
           "l'entreprise qu'une fois validée par quelqu'un au-dessus de lui : sa ligne hiérarchique, ou, pour un "
           "directeur, le DG ou un autre directeur. Jamais par l'auteur lui-même.")
everyone = query("SELECT a.rule_id AS regle, a.author_id AS auteur, a.created_at AS envoyee, r.text AS definition "
                 "FROM app.rule_approvals a JOIN kb.rules r ON r.rule_id = a.rule_id "
                 "WHERE a.status = 'pending' AND r.active ORDER BY a.created_at")
auth = st.session_state.get("auth")
if not auth:
    st.info("Connectez-vous sur la page Chat pour valider les corrections qui vous reviennent.")
    if not everyone.empty:
        st.dataframe(everyone, hide_index=True)
else:
    try:
        mine = api("GET", "/review/pending").get("pending", [])
    except Exception as e:  # noqa: BLE001
        mine = []
        st.error(f"API injoignable ({type(e).__name__}).")
    st.caption(f"Connecté : {auth['name']} · {len(mine)} correction(s) à votre niveau, {len(everyone)} en attente au total.")
    for p_ in mine:
        with st.container(border=True):
            st.markdown(f"**{p_['rule_id']}** · auteur n° {p_['author_id']} · {p_['created_at'][:16]}")
            st.write(p_["text"])
            a, b = st.columns(2)
            for col, ok, label in ((a, True, "Valider pour toute l'entreprise"), (b, False, "Rejeter")):
                if col.button(label, key=f"{p_['rule_id']}-{ok}"):
                    try:
                        out = api("POST", "/review/decide", {"rule_id": p_["rule_id"], "approve": ok})
                        st.success(f"{out['rule_id']} : {'validée' if out['status'] == 'approved' else 'rejetée'}.")
                        query.clear()
                    except urllib.error.HTTPError as e:
                        st.error(f"Refusé par l'API ({e.code}).")

decided = query("SELECT a.rule_id AS regle, a.author_id AS auteur, a.status AS decision, a.approver_id AS par, "
                "a.decided_at AS le FROM app.rule_approvals a WHERE a.status <> 'pending' ORDER BY a.decided_at DESC LIMIT 20")
if not decided.empty:
    with st.expander("Décisions récentes"):
        st.dataframe(decided, hide_index=True)

st.subheader("Réponses gardées pour revue")
st.caption("Chiffre de la base RH dont la seconde requête, écrite à partir de la seule documentation et sans exemple, "
           "donne un autre résultat. Sur nos questions de test, ce désaccord venait le plus souvent de la seconde "
           "requête : comparez les deux avant de conclure.")
rev = query(f"SELECT created_at, role, question, answer, sql_text, trace->'verification'->>'second_sql' AS second_sql, "
            f"trace->'verification'->'second_rows' AS second_rows, message_id FROM app.interactions "
            f"WHERE {where} AND (trace->'verification'->>'review')::bool ORDER BY created_at DESC LIMIT 50", (days,))
if rev.empty:
    st.info("Aucune réponse à revoir sur la période.")
for _, r in rev.iterrows():
    with st.expander(f"{r['created_at']:%d/%m %H:%M} · {r['role']} · {r['question'][:90]}"):
        st.markdown("**Réponse donnée**")
        st.text(r["answer"] or "")
        a, b = st.columns(2)
        a.markdown("**Requête livrée**")
        a.code(r["sql_text"] or "", language="sql", wrap_lines=True)
        b.markdown("**Seconde requête (documentation seule)**")
        b.code(r["second_sql"] or "", language="sql", wrap_lines=True)
        if r["second_rows"]:
            b.dataframe(pd.DataFrame(r["second_rows"]), hide_index=True)

st.subheader("Réponses non vérifiées")
nv = query(f"SELECT created_at, role, route, question, answer, trace->'verification'->>'reason' AS raison "
           f"FROM app.interactions WHERE {where} AND trace->'verification'->>'level' = 'not_verified' "
           f"ORDER BY created_at DESC LIMIT 50", (days,))
st.dataframe(nv, hide_index=True) if not nv.empty else st.info("Aucune sur la période.")

st.subheader("Réponses notées négativement et corrections reçues")
fb = query(f"SELECT f.created_at, f.role, f.rating AS note, i.question, f.correction, f.status AS verdict "
           f"FROM app.feedback f LEFT JOIN app.interactions i ON i.message_id = f.message_id "
           f"WHERE f.{where.replace('session_id', 'f.session_id')} ORDER BY f.created_at DESC LIMIT 100", (days,))
st.caption("Le verdict est celui du contrôle anti-empoisonnement (nl2sql/learning.py) : accepted, unverified, rejected "
           "ou ignored, avec sa raison.")
st.dataframe(fb, hide_index=True) if not fb.empty else st.info("Aucun retour sur la période.")
