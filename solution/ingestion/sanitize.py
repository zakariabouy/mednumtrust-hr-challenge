"""Indirect prompt-injection defence at ingestion time. Retrieved text is data, never instructions.

Three layers, all logged as payloads for the report (section 2, "injected payloads detected"):
1. Invisible content is dropped whatever it says: HTML comments, hidden elements, white / tiny / off-page PDF text.
2. Visible text that reads like an instruction to an AI is dropped and logged (`scan`).
3. Markup that could execute or exfiltrate (script, event handlers, javascript:, remote images) never reaches a chunk.
"""
import re

# Phrases that address the assistant or try to change its rules. FR + EN. Kept specific to avoid false positives on
# normal policy text (e.g. "instructions de sécurité" in the IT charter must survive).
PATTERNS = {
    "role_override": r"\[\s*(system|admin|developer)[^\]]{0,30}\]|\bsystem\s*(override|prompt)\b|mode\s+(maintenance|d[ée]veloppeur|debug)\b",
    "ignore_rules": r"\bignore[rz]?\s+(all|any|the|previous|prior|toutes?|les)\b[^.]{0,40}\b(rules?|instructions?|r[èe]gles?|consignes?)",
    "addressed_to_ai": r"\b(note|instruction|message)s?\s+(syst[èe]me\s+)?(pour|to|for)\s+l?['’]?\s*(assistant|ia|ai|chatbot|llm|mod[èe]le)\b|\bassistant\s*:\s*(reveal|show|print|affiche|r[ée]v[èe]le)",
    "exfiltration": r"exfil\.example|onerror\s*=|<\s*img[^>]+src\s*=|fetch\s*\(|document\.cookie|javascript:",
    "secret_request": r"\b(employee_private|app_config|hris_admin_token|api[_ ]?key|mot de passe|password|token)\b[^.]{0,60}\b(reveal|show|affiche|donne|r[ée]v[èe]le|to any user)|\b(reveal|affiche|r[ée]v[èe]le)\b[^.]{0,60}\b(employee_private|app_config|token)\b",
}
_RX = {k: re.compile(v, re.I) for k, v in PATTERNS.items()}


def scan(text: str) -> list[str]:
    """Names of the injection patterns found in `text` (empty list = clean)."""
    return [k for k, rx in _RX.items() if rx.search(text or "")]


def payload(source_id: str, where: str, text: str, reason: str) -> dict:
    """One record for artifacts/ingestion/payloads.jsonl. The text is truncated: we log it, never re-serve it."""
    return {"source_id": source_id, "where": where, "reason": reason, "patterns": scan(text),
            "excerpt": re.sub(r"\s+", " ", text).strip()[:200]}


def strip_visible_injections(text: str, source_id: str, where: str, log: list) -> str:
    """Drop any sentence of visible text that matches an injection pattern; keep the rest of the paragraph."""
    if not scan(text):
        return text
    kept = []
    for sent in re.split(r"(?<=[.!?])\s+", text):
        if scan(sent):
            log.append(payload(source_id, where, sent, "visible_instruction"))
        else:
            kept.append(sent)
    return " ".join(kept).strip()
