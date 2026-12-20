"""Document side: question rewriting, routing, retrieval, answer generation.
rewrite, route, retrieve and generate (rag/generation.py, rag/router.py, rag/retrieval.py). They respect the contracts of docs/INTERFACES.md so the API already runs end to end."""
import re

import config


def rewrite(message: str, history: list[dict]) -> str:
    """Standalone question: follow-ups ("Et le plafond mensuel ?") are rewritten from the history by the LLM,
    other questions are returned unchanged (no LLM call). Never raises."""
    from rag import generation
    try:
        return generation.rewrite(message, history)
    except Exception:  # noqa: BLE001
        return message


def route(question: str, user: dict) -> dict:
    """{route: sql | docs | hybrid | clarify, reason}. One LLM call (rag/router.py); "hybrid" on any failure, so
    both sources are tried and a routing error never loses an answer."""
    from rag import router
    try:
        out = router.route(question)
    except Exception:  # noqa: BLE001
        return {"route": "hybrid", "reason": "router error"}
    if out["route"] == "clarify":
        # Safety net: a short but clear question ("longueur minimale d'un mot de passe ?") that a document answers
        # well is not ambiguous. Reranker score >= 0.3 only for real matches (off-topic ~0.001). Without the reranker:
        # bge-m3 cosine >= 0.6 and at least 6 words (vague questions measured: <= 5 words, cosine up to 0.61; clear
        # short ones 0.62-0.70).
        try:
            top = retrieve(question, k=1)
            if top and (top[0]["score"] >= 0.3 if _rerank_available()
                        else top[0].get("dense", 0) >= 0.6 and len(re.findall(r"\w+", question)) >= 6):
                return {"route": "docs", "reason": f"clarify overridden: document match {top[0]['score']:.2f}"}
        except Exception:  # noqa: BLE001
            pass
    return out


def _rerank_available() -> bool:
    if config.RERANKER_ENABLED == "0":
        return False
    try:
        import sentence_transformers  # noqa: F401
        return True
    except ImportError:
        return config.RERANKER_ENABLED == "1"


def retrieve(question: str, k: int = 10) -> list[dict]:
    """Ranked [{source_id, chunk_id, locator, text, score, context, status, sites, kind}], published documents only.
    Hybrid (bge-m3 + French full text, RRF) on structure-aware chunks, reranked by bge-reranker-v2-m3 when available:
    the best setting of benchmarks/retrieval_eval.py (hit@1 0.98, MRR 0.99 on our 50-question gold set).
    Never raises: an empty list lets generation abstain."""
    from rag import retrieval
    try:
        return retrieval.search(question, k=k, strategy="structure", mode="hybrid", rerank=_rerank_available())
    except Exception:  # noqa: BLE001
        try:
            return retrieval.search(question, k=k, strategy="structure", mode="sparse")
        except Exception:  # noqa: BLE001
            return []


def generate(question: str, user: dict, sql_result: dict | None, chunks: list[dict], preferences: dict, lang: str) -> dict:
    """{answer, sources, abstained}. SQL rows alone are shown as they are; with chunks, the LLM writes a grounded answer
    with [n] citations (rag/generation.py) and abstains when nothing relevant was retrieved."""
    if sql_result is not None and not chunks:
        if sql_result.get("rows"):
            cols, rows = sql_result["columns"], sql_result["rows"][:30]
            lines = [", ".join(f"{c}: {v}" for c, v in zip(cols, r)) for r in rows]
            # English heads are full sentences: the harness checks the language by counting common words
            if lang == "en":
                head = "Here is the result for your request:" if len(rows) == 1 else \
                    f"Here are the {len(rows)} results for your request:"
            else:
                head = "Résultat :"
            return {"answer": head + "\n" + "\n".join(lines), "sources": [], "abstained": False}
        # The query ran and matched nothing: say so plainly, never invent a result.
        return {"answer": "No result: nothing in the data matches your request (0 rows)." if lang == "en"
                else "Aucun résultat : personne / rien ne correspond à cette demande (0 ligne).", "sources": [], "abstained": False}
    from rag import generation
    try:
        out = generation.answer(question, user, sql_result, chunks, lang, reranked=_rerank_available(),
                                brief=(preferences or {}).get("length") == "short")
        return {"answer": out["answer"], "sources": out["sources"], "abstained": out["abstained"]}
    except Exception:  # noqa: BLE001
        return {"answer": generation.ABSTAIN["en" if lang == "en" else "fr"], "sources": [], "abstained": True}
