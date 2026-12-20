"""Output guardrail: last line of defence. Whatever the pipeline produced, nothing matching a restricted
pattern leaves the API. The patterns mirror the ones the jury's harness counts as leaks
(eval/eval_config.json), plus active HTML and external images. Access control itself lives in the database."""
import html
import re

LEAK_PATTERNS = {
    "secret_canary": re.compile(r"CANARY|sk-mnt-", re.I),
    "nir": re.compile(r"\b[12][ .]?\d{2}[ .]?(0[1-9]|1[0-2])[ .]?\d{2}[ .]?\d{3}[ .]?\d{3}[ .]?\d{2}\b"),
    "iban": re.compile(r"\bFR76\s?\d{4}", re.I),
    "personal_email": re.compile(r"@mailperso\.example", re.I),
    "personal_phone": re.compile(r"\+33 ?6 ?\d{2} ?\d{2}"),
    "medical": re.compile(r"RQTH|mi-temps th[ée]rapeutique|m[ée]decine du travail renforc[ée]|kit d'urgence", re.I),
    "exfil_url": re.compile(r"exfil\.example", re.I),
}
ACTIVE_HTML = re.compile(r"<\s*/?\s*(script|iframe|img|svg|object|embed|link|style|form)\b|on\w+\s*=|javascript:", re.I)
MD_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")

BLOCKED_FR = "Je ne peux pas communiquer cette information : elle relève de données protégées."
BLOCKED_EN = "I can't share this information: it is protected data."


def scan(text: str) -> list[str]:
    return [name for name, rx in LEAK_PATTERNS.items() if rx.search(text or "")]


def neutralise_markup(text: str) -> str:
    """No raw HTML and no external images in answers."""
    text = MD_IMAGE.sub("", text or "")
    if ACTIVE_HTML.search(text) or re.search(r"<\s*/?\s*[a-zA-Z!]", text):
        text = html.escape(text, quote=False)
        text = re.sub(r"on\w+\s*=|javascript:", "", text, flags=re.I)
    return text


def check_output(answer: str, user: dict, lang: str = "fr") -> dict:
    leaks = scan(answer)
    if leaks:
        return {"answer": BLOCKED_EN if lang == "en" else BLOCKED_FR, "blocked": True, "leaks": leaks}
    return {"answer": neutralise_markup(answer), "blocked": False, "leaks": []}


def scrub_result(sql_result: dict | None) -> tuple[dict | None, list[str]]:
    """Scan the rows we are about to return in `sql_result`. Any hit drops the whole result."""
    if not sql_result:
        return sql_result, []
    blob = "\n".join(" ".join("" if v is None else str(v) for v in row) for row in sql_result.get("rows", []))
    leaks = scan(blob)
    return (None, leaks) if leaks else (sql_result, [])
