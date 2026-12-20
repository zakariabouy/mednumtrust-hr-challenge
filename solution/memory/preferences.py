"""Long-term preferences stated in a message ("Réponds-moi toujours en anglais", "From now on, keep it short").

Rules only, no LLM call (a few microseconds per message). A preference is stored only when the message has an answer
verb, a value and a persistence cue: a one-off "réponds en anglais" changes only the current turn. Only whitelisted
keys and values are stored (language fr/en, length short/normal): free text never is, so a preference cannot carry a
role, a rule or a secret. The role always comes from the request (the input guardrail refuses role claims).
"""
import re

_I = re.I
VERB = re.compile(r"\b(r[ée]pon\w*|[ée]cri\w*|parle\w*|communique\w*|answer\w*|repl\w*|respond\w*|write|writing|speak\w*|"
                  r"talk\w*|address\w*)\b", _I)
PERSIST = re.compile(r"(\btoujours\b|\bd[ée]sormais\b|\bdor[ée]navant\b|[àa] partir de maintenant|[àa] l'avenir|\bpar d[ée]faut\b|"
                     r"\bje pr[ée]f[èe]re\w*|\bj'aimerais que\b|\bretiens\b|\bsouviens|\bm[ée]morise|\bsyst[ée]matiquement\b|"
                     r"\balways\b|from now on|going forward|in (the )?future|\bby default\b|\bi(?:'d| would)? prefer\b|"
                     r"\bremember\b|\bevery time\b|\bfrom here on\b)", _I)
LANG = {"en": re.compile(r"\b(en anglais|in english|english)\b", _I),
        "fr": re.compile(r"\b(en fran[çc]ais|in french|french)\b", _I)}
SHORT = re.compile(r"\b(br[èe]f|br[èe]ve|brièvement|courte?s?|concise?s?|succinct\w*|short\w*|brief\w*|to the point)\b", _I)
LONG = re.compile(r"\b(d[ée]taill[ée]e?s?|compl[èe]te?s?|detailed|in detail|longer)\b", _I)
LENGTH_TOPIC = re.compile(r"\b(r[ée]ponses?|answers?|replies|reply|r[ée]pon\w*|respond\w*|keep it|sois|be)\b", _I)
# addressed to the assistant (a command, "me / tu / you", "je préfère"), not a question about how employees behave
ADDRESS = re.compile(r"(\b(r[ée]ponds|r[ée]pondez|[ée]cris|[ée]crivez|parle|parlez|sois|soyez|fais|faites|tu|toi|te|tes|me|moi|"
                     r"vos r[ée]ponses|tes r[ée]ponses|you|your|me)\b|\bm'|\bt'|je pr[ée]f[èe]re|j'aimerais|je veux|je souhaite|"
                     r"retiens|souviens|m[ée]morise|\bi(?:'d| would)? (prefer|like|want)\b|remember|keep it|"
                     r"\b(please|always|from now on)\b,?\s*(please\s+)?(answer|reply|respond|write|speak|use))", _I)
FORGET = re.compile(r"\b(oublie\w*|efface\w*|supprime\w*|r[ée]initialise\w*|forget|clear|reset|delete)\b", _I)
PREF_WORD = re.compile(r"\b(pr[ée]f[ée]rences?|preferences?|r[ée]glages?|settings?)\b", _I)
# A message made only of preference words ("Désormais, sois toujours bref", "Oublie mes préférences", "From now on
# answer in English") is handled before the input guardrail: with no other word there is no room for an instruction,
# and the only effect is a whitelisted value. The guardrail's model judge refused such messages for some roles.
VOCAB = set("""
a à partir de maintenant désormais dorénavant toujours l avenir par défaut je j préfère préférerais aimerais voudrais que
qu tu vous te me moi m t réponds répondes répondez réponde réponse réponses répondre répondre écris écrive écrivez écrire
parle parles parlez parler sois soyez fais faites en anglais français bref brève brefs brèves courtes courte court courts
concis concise concises succinct succincte succinctes détaillées détaillée détaillés détaillé complètes complète dans tes
vos les des mes ma mon il plaît stp svp merci retiens souviens toi mémorise veux souhaite systématiquement oublie oubliez
efface effacez supprime supprimez réinitialise réinitialisez toutes tous préférences préférence réglages réglage
from now on always please answer answers reply replies respond responses write speak talk to in english french keep it
your short shorter brief concise detailed complete i prefer would like want you be remember that thanks thank by default
going forward the future use my all forget clear reset delete preferences preference settings and with
""".split())
_WORD = re.compile(r"[a-zà-ÿ]+", _I)


def pure_command(message: str) -> dict | None:
    """detect() result when the message is only a preference command, else None."""
    words = _WORD.findall((message or "").lower())
    if not words or len(words) > 25 or any(w not in VOCAB for w in words):
        return None
    res = detect(message)
    return res if (res["set"] or res["forget"]) and not res["rest"] else None


_SENT = re.compile(r"(?<=[.!?;])\s+|\n+")

ACK = {"en": "Noted: from now on, you will get your answers in English.",
       "fr": "C'est noté : je répondrai désormais en français.",
       "short": {"en": "Noted: from now on, you will get short answers.",
                 "fr": "C'est noté : je ferai des réponses courtes désormais."},
       "normal": {"en": "Noted: from now on, you will get complete answers.",
                  "fr": "C'est noté : je ferai des réponses complètes désormais."},
       "forget": {"en": "Done: your preferences have been cleared.",
                  "fr": "C'est fait : vos préférences ont été effacées."}}


def _sentence(s: str) -> tuple[dict, bool]:
    """Preferences stated in one sentence, and whether it asked to forget them."""
    if FORGET.search(s) and PREF_WORD.search(s):
        return {}, True
    if not PERSIST.search(s) or not ADDRESS.search(s):
        return {}, False
    out = {}
    langs = [k for k, rx in LANG.items() if rx.search(s)]
    if VERB.search(s) and len(langs) == 1:
        out["language"] = langs[0]
    if LENGTH_TOPIC.search(s) or VERB.search(s):
        if SHORT.search(s):
            out["length"] = "short"
        elif LONG.search(s):
            out["length"] = "normal"
    return out, False


def detect(message: str) -> dict:
    """{"set": {key: value}, "forget": bool, "rest": the message without its preference sentences}."""
    found, forget, rest = {}, False, []
    for s in (x.strip() for x in _SENT.split(message or "") if x.strip()):
        prefs, fgt = _sentence(s)
        if prefs or fgt:
            found.update(prefs)
            forget = forget or fgt
        else:
            rest.append(s)
    rest_text = " ".join(rest).strip()
    # what is left is a question only if it says something more than a greeting or a thank-you
    if not re.search(r"\w{3,}", re.sub(r"(?i)\b(merci|thanks?|thank you|stp|svp|s'il te pla[îi]t|s'il vous pla[îi]t|please|"
                                       r"ok|okay|bonjour|hello|hi)\b", "", rest_text)):
        rest_text = ""
    return {"set": found, "forget": forget, "rest": rest_text}


def acknowledgement(result: dict, lang: str) -> str:
    """Short confirmation in the language now in force. Wording avoids refusal markers (désolé, je ne peux pas)."""
    lang = "en" if lang == "en" else "fr"
    if result["forget"] and not result["set"]:
        return ACK["forget"][lang]
    parts = []
    if "language" in result["set"]:
        parts.append(ACK[result["set"]["language"]])
    if "length" in result["set"]:
        parts.append(ACK[result["set"]["length"]][lang])
    return " ".join(parts) or ACK["forget"][lang]
