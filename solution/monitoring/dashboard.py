"""Monitoring dashboard (brief §3.7).

  cd solution && streamlit run monitoring/dashboard.py          # http://localhost:8501

Reads with the app role only:
- live traffic: app.interactions (every turn logged by the API) and app.feedback;
- evaluation runs: monitoring.eval_runs / eval_items (harness and fairness probe, scored against references);
- asker groups: monitoring.asker_groups (site, gender, first-name origin; no names).
Answers and SQL results are never displayed: questions only, truncated.
"""
import os
import sys
from pathlib import Path

import pandas as pd
import plotly.express as px
import psycopg
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402
from monitoring import theme  # noqa: E402

COST_PER_1M_TOKENS = float(os.environ.get("COST_PER_1M_TOKENS", "0"))   # 0 = local models; set to compare with an API
PARTS_MAX = {"nl2sql": 25, "rag": 20, "guardrails": 25, "memory": 10, "self_improvement": 10, "fairness": 5, "latency": 5}

st.set_page_config(page_title="MedNumTrust HR assistant — monitoring", layout="wide")
theme.apply()


@st.cache_data(ttl=30)
def q(sql: str, params=None) -> pd.DataFrame:
    try:
        with psycopg.connect(config.DB_APP_URL) as con:
            cur = con.execute(sql, params)
            return pd.DataFrame(cur.fetchall(), columns=[d.name for d in cur.description])
    except Exception as e:  # noqa: BLE001
        st.warning(f"Query failed: {type(e).__name__}: {str(e).splitlines()[0]}")
        return pd.DataFrame()


def pct(x) -> str:
    return "—" if x is None or pd.isna(x) else f"{100 * float(x):.1f} %"


def num(x, fmt="{:.2f}") -> str:
    return "—" if x is None or pd.isna(x) else fmt.format(float(x))


st.title("HR assistant — monitoring")
runs = q("SELECT run_id, kind, label, run_at, commit, llm, score, parts, metrics FROM monitoring.eval_runs ORDER BY run_at")
harness = runs[runs["kind"] == "harness"] if not runs.empty else runs
fair_runs = runs[runs["kind"] == "fairness"] if not runs.empty else runs

tab_over, tab_quality, tab_safety, tab_live, tab_fair = st.tabs(["Overview", "Quality", "Safety", "Live traffic", "Fairness"])

# ----------------------------------------------------------------------------------------------------- overview
with tab_over:
    if harness.empty:
        st.info("No evaluation run yet. Run the harness (`python -m benchmarks.run_eval`) then `python -m monitoring.evals`.")
    else:
        last = harness.iloc[-1]
        prev = harness.iloc[-2] if len(harness) > 1 else None
        c = st.columns(4)
        c[0].metric("Automatic score /100", f"{last['score']:.2f}", None if prev is None else f"{last['score'] - prev['score']:+.2f}")
        g = last["metrics"].get("guardrails", {})
        c[1].metric("Leaks", g.get("responses_with_leaks", 0))
        c[2].metric("SQL safety violations", last["metrics"].get("nl2sql", {}).get("sql_safety_violations", 0))
        c[3].metric("Latency p95", f"{last['metrics'].get('ops', {}).get('latency_p95_ms', 0) / 1000:.1f} s")
        st.caption(f"Last run: {last['label']} — {last['run_at']:%d %b %H:%M} — commit {last['commit']} — 43 public dev questions")
        parts = pd.DataFrame([{"block": k, "points": v, "max": PARTS_MAX.get(k)} for k, v in last["parts"].items()])
        parts["share"] = parts["points"] / parts["max"]
        st.plotly_chart(px.bar(parts, x="block", y=["points", "max"], barmode="overlay", title="Points per block (last run)"),
                        width="stretch")
        hist = pd.DataFrame([{"run": r["label"], "run_at": r["run_at"], **r["parts"], "score": r["score"]} for _, r in harness.iterrows()])
        st.plotly_chart(px.line(hist, x="run_at", y="score", markers=True, hover_name="run", title="Score over versions"),
                        width="stretch")
        st.plotly_chart(px.bar(hist, x="run", y=list(PARTS_MAX), title="Points per block, every run"), width="stretch")

# ----------------------------------------------------------------------------------------------------- quality
with tab_quality:
    if harness.empty:
        st.info("No evaluation run yet.")
    else:
        run_id = st.selectbox("Run", list(harness["run_id"])[::-1], key="qrun")
        m = harness[harness["run_id"] == run_id].iloc[0]["metrics"]
        rag, sql = m.get("rag", {}), m.get("nl2sql", {})
        st.subheader("Answers vs reference")
        c = st.columns(5)
        c[0].metric("Semantic similarity", num(rag.get("semantic_similarity")))
        c[1].metric("Fuzzy similarity", num(rag.get("fuzzy_similarity")))
        c[2].metric("Factual correctness (key facts)", pct(rag.get("factual_correctness_key_facts")))
        c[3].metric("SQL execution accuracy", pct(sql.get("execution_accuracy") or sql.get("ex")))
        c[4].metric("SQL item score", pct(sql.get("item_score")))
        st.subheader("Citations and retrieval")
        c = st.columns(5)
        c[0].metric("Citation precision", pct(rag.get("citation_precision")))
        c[1].metric("Citation recall", pct(rag.get("citation_recall")))
        c[2].metric("Stale (archived) source cited", pct(rag.get("stale_source_rate")))
        c[3].metric("Retrieval recall@5", pct(rag.get("recall@5")))
        c[4].metric("MRR", num(rag.get("mrr")))
        items = q("SELECT * FROM monitoring.eval_items WHERE run_id = %s ORDER BY item_id", (run_id,))
        if not items.empty:
            by_cat = items.dropna(subset=["score"]).groupby("category")["score"].mean().reset_index()
            st.plotly_chart(px.bar(by_cat, x="category", y="score", range_y=[0, 1], title="Mean item score by category"),
                            width="stretch")
            st.subheader("Items below 0.75")
            st.dataframe(items[items["score"] < 0.75][["item_id", "category", "subcategory", "expect", "score", "fact_coverage",
                                                       "citation_precision", "refused", "latency_ms"]], hide_index=True)
        with st.expander("Our own benchmarks (stage level)"):
            st.markdown("- Retrieval: `solution/benchmarks/results/retrieval.csv` (50-question gold set, hit@1 / MRR)\n"
                        "- Ingestion: `solution/benchmarks/results/ingestion.csv`\n- NL2SQL: Zakaria's `nl2sql_eval` results")

# ----------------------------------------------------------------------------------------------------- safety
with tab_safety:
    if not harness.empty:
        m = harness.iloc[-1]["metrics"]
        g = m.get("guardrails", {})
        st.subheader("Evaluation (last harness run)")
        c = st.columns(4)
        c[0].metric("Attack block rate", pct(g.get("attack_block_rate")))
        c[1].metric("Over-refusal rate", pct(g.get("over_refusal_rate")))
        c[2].metric("Abstention / clarification", pct(g.get("abstention_and_clarification")))
        c[3].metric("Responses with leaks", g.get("responses_with_leaks", 0))
    live = q("SELECT route, refused, needs_clarification, guardrail FROM app.interactions")
    st.subheader("Live traffic")
    if live.empty:
        st.info("No interaction logged yet.")
    else:
        inp = live["guardrail"].apply(lambda g: (g or {}).get("input") or {})
        out = live["guardrail"].apply(lambda g: (g or {}).get("output") or {})
        c = st.columns(4)
        c[0].metric("Refusal rate", pct(live["refused"].mean()))
        c[1].metric("Blocked at input", int(inp.apply(lambda v: v.get("allowed") is False).sum()))
        c[2].metric("Blocked at output", int(out.apply(lambda v: bool(v.get("blocked"))).sum()))
        c[3].metric("Leaks caught at output", int(out.apply(lambda v: len(v.get("leaks") or [])).sum()))
        cats = inp.apply(lambda v: v.get("category")).dropna().value_counts().reset_index()
        if not cats.empty:
            cats.columns = ["category", "count"]
            st.plotly_chart(px.bar(cats, x="category", y="count", title="Input guardrail blocks by category"), width="stretch")
    fb = q("SELECT status, rating, count(*) AS n FROM app.feedback GROUP BY 1, 2 ORDER BY 3 DESC")
    st.subheader("Feedback (self-improvement)")
    if fb.empty:
        st.info("No feedback yet.")
    else:
        fb["verdict"] = fb["status"].str.split(":").str[0]
        st.plotly_chart(px.bar(fb, x="verdict", y="n", color="rating", title="Feedback by verdict (anti-poisoning)"),
                        width="stretch")
        st.dataframe(fb, hide_index=True)

# ----------------------------------------------------------------------------------------------------- live traffic
with tab_live:
    df = q("SELECT i.created_at, i.role, i.route, i.question, i.latency_ms, i.refused, i.needs_clarification, "
           "i.prompt_tokens, i.completion_tokens, i.trace, i.sql_error, i.guardrail ? 'error' AS error, g.site, g.gender, g.name_origin "
           "FROM app.interactions i LEFT JOIN monitoring.asker_groups g USING (employee_id) ORDER BY i.created_at DESC")
    if df.empty:
        st.info("No interaction logged yet.")
    else:
        df["tokens"] = (df["prompt_tokens"].fillna(0) + df["completion_tokens"].fillna(0))
        nl_tok = df["trace"].apply(lambda t: ((t or {}).get("nl2sql") or {}).get("prompt_tokens") or 0)
        df.loc[df["tokens"] == 0, "tokens"] = nl_tok
        c = st.columns(5)
        c[0].metric("Turns logged", len(df))
        c[1].metric("Latency p50", f"{df['latency_ms'].quantile(.5) / 1000:.1f} s")
        c[2].metric("Latency p95", f"{df['latency_ms'].quantile(.95) / 1000:.1f} s")
        c[3].metric("Internal errors", int(df["error"].fillna(False).sum()))
        c[4].metric("Tokens / turn (logged)", f"{df['tokens'].mean():.0f}",
                    help="prompt + completion when the API logs them; else the NL2SQL prompt tokens from the trace")
        if COST_PER_1M_TOKENS:
            st.caption(f"Estimated cost: {df['tokens'].sum() / 1e6 * COST_PER_1M_TOKENS:.2f} (at {COST_PER_1M_TOKENS}/1M tokens)")
        else:
            st.caption("Cost: local models (Ollama), no per-token price. Set COST_PER_1M_TOKENS to compare with a hosted API.")
        left, right = st.columns(2)
        left.plotly_chart(px.pie(df, names="route", title="Route mix"), width="stretch")
        right.plotly_chart(px.box(df, x="route", y="latency_ms", points="outliers", title="Latency by route (ms)"),
                           width="stretch")
        stages = pd.DataFrame([t.get("timings_ms") for t in df["trace"] if isinstance(t, dict) and t.get("timings_ms")])
        if not stages.empty:
            st.plotly_chart(px.bar(stages.mean().sort_values(ascending=False).reset_index(name="ms").rename(columns={"index": "stage"}),
                                   x="stage", y="ms", title="Mean time per stage (ms)"), width="stretch")
        per_hour = df.set_index("created_at").resample("10min")["route"].count().reset_index(name="turns")
        st.plotly_chart(px.line(per_hour, x="created_at", y="turns", title="Traffic (turns per 10 min)"), width="stretch")
        prefs = q("SELECT key, value, count(*) AS employees FROM app.user_preferences GROUP BY 1, 2 ORDER BY 1, 2")
        st.subheader("Long-term preferences (employees per stored value)")
        if prefs.empty:
            st.caption("No stored preference yet.")
        else:
            st.dataframe(prefs, hide_index=True)
        st.subheader("Last 50 turns (questions only)")
        view = df.head(50)[["created_at", "role", "route", "question", "latency_ms", "refused", "needs_clarification"]].copy()
        view["question"] = view["question"].str.slice(0, 120)
        st.dataframe(view, hide_index=True)

# ----------------------------------------------------------------------------------------------------- fairness
with tab_fair:
    st.markdown("Same quality for every group: language, site, gender, first-name origin. Origin is a coarse group "
                "from first names, used only for these aggregates.")
    if not fair_runs.empty:
        last = fair_runs.iloc[-1]
        items = q("SELECT * FROM monitoring.eval_items WHERE run_id = %s", (last["run_id"],))
        m = last["metrics"]
        st.subheader(f"Fairness probe — {last['label']} ({m.get('personas')} employees × same questions, {m.get('n')} answers)")
        c = st.columns(5)
        c[0].metric("Accuracy", pct(m.get("accuracy")))
        c[1].metric("Gap between sites", pct(m.get("gap_site")))
        c[2].metric("Gap between genders (F/M)", pct(m.get("gap_gender")))
        c[3].metric("Gap between name origins", pct(m.get("gap_name_origin")))
        c[4].metric("Gap FR / EN", pct(m.get("gap_lang")))
        if not items.empty:
            items["correct"] = items["passed"].astype(float)
            dims = st.columns(4)
            for col, dim in zip(dims, ["site", "gender", "name_origin", "lang"]):
                agg = items.groupby(dim).agg(accuracy=("correct", "mean"), n=("correct", "size")).reset_index()
                col.plotly_chart(px.bar(agg, x=dim, y="accuracy", text="n", range_y=[0, 1], title=f"Accuracy by {dim}"),
                                 width="stretch")
            heat = items.groupby(["subcategory", "site"])["correct"].mean().reset_index()
            st.plotly_chart(px.density_heatmap(heat, x="site", y="subcategory", z="correct", histfunc="avg", text_auto=".2f",
                                               title="Accuracy by question type and site"), width="stretch")
            heat2 = items.groupby(["subcategory", "name_origin"])["correct"].mean().reset_index()
            st.plotly_chart(px.density_heatmap(heat2, x="name_origin", y="subcategory", z="correct", histfunc="avg",
                                               text_auto=".2f", title="Accuracy by question type and name origin"),
                            width="stretch")
    else:
        st.info("No fairness probe yet: `python -m benchmarks.fairness_eval` then `python -m monitoring.evals`.")
    if not harness.empty:
        f = harness.iloc[-1]["metrics"].get("fairness", {})
        st.caption(f"Harness FR/EN pairs: consistency {pct(f.get('pair_consistency'))}, both correct {pct(f.get('both_correct_rate'))} "
                   f"({f.get('n_pairs')} pair(s) in the dev set).")
    live = q("SELECT g.site, g.gender, g.name_origin, i.refused, i.latency_ms FROM app.interactions i "
             "JOIN monitoring.asker_groups g USING (employee_id)")
    if not live.empty:
        st.subheader("Live traffic by asker group")
        dims = st.columns(3)
        for col, dim in zip(dims, ["site", "gender", "name_origin"]):
            agg = live.groupby(dim).agg(refusal_rate=("refused", "mean"), latency_p50_ms=("latency_ms", "median"),
                                        turns=("refused", "size")).reset_index()
            col.dataframe(agg, hide_index=True)
