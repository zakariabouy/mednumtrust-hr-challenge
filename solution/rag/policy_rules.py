"""Policy calculator: the figure of a personal policy question is computed by code, from the asker's own HRIS record
(nl2sql/profile.py, fixed query under row-level security) and the policy row it cites, never by the model.

Five rules of the 2026 policies, the ones the model got wrong when it applied the table itself (HYB-001 answered 2 days
for 0, H-HYB-01 "7 ans ... inférieure à 5 ans", H-HYB-03 answered from the salary grid): extra seniority days, RTT,
remote days per week, internal mobility delay, trial period.

- A rule is a pure function of the profile row (the reference date is in it). It returns None when it does not apply
  (another year, a job family or contract the table does not list): the question then takes the usual path.
- Conditions the HRIS cannot check (forfait jours, improvement plan, tutor's agreement, compatible job, prorata method)
  are stated in the answer, never assumed.
- Pinning: each rule relies on verbatim excerpts of its source. They must all be found, whitespace aside, in the current
  version of the source (docs.current_chunks, the chunks retrieval uses). If one is missing the policy changed and the
  rule is off: the trace says "source_changed" and the model answers as before.
- Topic selection is by keywords, no model call. A question on two topics, about another year, or about a balance
  ("reste", "pris", "left") is not taken.
"""
import calendar
import re
import time
import unicodedata
from datetime import date

from core import db

YEAR = 2026          # the 2026 policies; the 2027 measures (NAO 2027) change the seniority days
STRATEGY = "structure"

LEAVE = "RH-Politiques/Politique_Conges_Absences_2026.pdf"
REMOTE = "RH-Politiques/Politique_Teletravail_v3_2026.pdf"
MOBILITY = "Intranet/careers/internal-mobility.html"
ONBOARDING = "RH-Politiques/Guide_Onboarding_Nouveaux_Arrivants.pdf"

EXCERPTS = {
    "sen_date": (LEAVE, "Des jours supplémentaires sont accordés en fonction de l'ancienneté au 1er janvier de l'année"),
    "sen_0": (LEAVE, "| moins de 5 ans | 0 |"),
    "sen_1": (LEAVE, "| 5 ans à moins de 10 ans | 1 jour |"),
    "sen_2": (LEAVE, "| 10 ans à moins de 15 ans | 2 jours |"),
    "sen_3": (LEAVE, "| 15 ans et plus | 3 jours |"),
    "tunis_days": (LEAVE, "Pour les salariés du Centre de Tunis, le droit annuel est de 18 jours ouvrables de congé payé "
                          "(contre 12 jours au minimum légal), plus 1 jour par tranche de 5 ans d'ancienneté."),
    "tunis_rtt": (LEAVE, "plus 1 jour par tranche de 5 ans d'ancienneté. Les RTT ne s'appliquent pas."),
    "rtt_cadre": (LEAVE, "Les salariés cadres (grades G5 à G8) au forfait jours bénéficient de 10 jours de RTT par année "
                         "civile complète, au prorata en cas d'arrivée ou départ en cours d'année."),
    "rtt_noncadre": (LEAVE, "Les non-cadres (G1 à G4) sont à 35 heures hebdomadaires et ne bénéficient pas de RTT."),
    "tt_elig": (REMOTE, "Est éligible au télétravail tout salarié en CDI ou CDD ayant terminé sa période d'essai et dont "
                        "le poste est compatible."),
    "tt_interns": (REMOTE, "Les stagiaires et alternants peuvent télétravailler au maximum 1 jour par semaine, avec "
                           "l'accord de leur tuteur."),
    "tt_first_month": (REMOTE, "Le télétravail est exclu pendant le premier mois d'intégration pour tous."),
    "tt_tech": (REMOTE, "| Ingénierie, Data, Produit | 3 | Présence obligatoire le mardi (jour d'équipe) |"),
    "tt_secu": (REMOTE, "| Sécurité & Conformité | 2 | Astreintes sur site selon planning |"),
    "tt_support": (REMOTE, "| Support Client | 2 | Selon couverture du planning N1/N2 |"),
    "tt_sales": (REMOTE, "| Commercial | 3 | Hors jours de rendez-vous client |"),
    "tt_functions": (REMOTE, "| Fonctions support (RH, Finance, Juridique, Direction) | 2 | — |"),
    "tt_interns_row": (REMOTE, "| Stagiaires et alternants | 1 | Accord du tuteur |"),
    "mob": (MOBILITY, "Employees may apply to an internal position after 18 months in their current role "
                      "(12 months for G1-G3 grades)."),
    "mob_pip": (MOBILITY, "Employees under a performance improvement plan are not eligible."),
    "trial_g13": (ONBOARDING, "| Non-cadres (G1-G3) | 2 mois | 1 fois, 2 mois |"),
    "trial_g4": (ONBOARDING, "| Agents de maîtrise / techniciens (G4) | 3 mois | 1 fois, 3 mois |"),
    "trial_g58": (ONBOARDING, "| Cadres (G5-G8) | 4 mois | 1 fois, 4 mois |"),
    "trial_cdd": (ONBOARDING, "| CDD | 1 jour par semaine de contrat, max 1 mois | Non |"),
}
_TRIAL_KEYS = ["trial_g13", "trial_g4", "trial_g58", "trial_cdd"]
RULE_PINS = {   # every excerpt a rule relies on: one missing and the rule is off
    "seniority_days": ["sen_date", "sen_0", "sen_1", "sen_2", "sen_3", "tunis_days"],
    "rtt": ["rtt_cadre", "rtt_noncadre", "tunis_rtt"],
    "remote_days": ["tt_elig", "tt_interns", "tt_first_month", "tt_tech", "tt_secu", "tt_support", "tt_sales",
                    "tt_functions", "tt_interns_row"] + _TRIAL_KEYS,
    "mobility": ["mob", "mob_pip"],
    "trial_period": _TRIAL_KEYS,
}

# ----------------------------------------------------------------------------------------------- topic selection
def _plain(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", s.replace("’", "'"))


_TOPICS = {   # (subject, cue the question must also hold or None, words that exclude it or None)
    "seniority_days": (r"anciennete|seniority|years? of service", r"\bjours?\b|\bdays?\b|\bconges?\b|\bleave\b", None),
    "rtt": (r"\brtt\b", r"droit|entitled|eligible|\bpar an\b|par annee|per year|a year|annuel|annual|do i get|"
                        r"do i have|ai-je des|est-ce que j'ai des|beneficie", None),
    "remote_days": (r"teletravail|remote|from home|a distance|\bwfh\b", r"semaine|\bweek|combien de jours|how many days",
                    r"etranger|abroad|indemnit|allowance|equipement|equipment|\bfrais\b|expense|ordinateur|laptop"),
    "mobility": (r"mobilite|postuler|candidat|poste interne|en interne|internal (position|job|role|mobility|move|opening|"
                 r"vacanc|transfer)", r"\bmois\b|months?|combien de temps|how long|quand|\bwhen\b|apres combien|"
                 r"after how|delai|avant de", None),
    "trial_period": (r"periode d'essai|periode d essai|probation|trial period", None, None),
}
_BALANCE = re.compile(r"\breste|restant|\bsolde|remaining|\bleft\b|balance|\bpris\b|\bposes?\b|taken|\bused\b|consomm|"
                      r"\bvalid|acquis|accrued|cumul")
_OTHER_YEAR = re.compile(r"annee (prochaine|derniere)|l'an (prochain|dernier)|(next|last) year")


def topic(question: str) -> str | None:
    """The rule a personal question is about, or None (no rule, two rules, a balance, another year)."""
    q = _plain(question)
    if _BALANCE.search(q) or _OTHER_YEAR.search(q) or any(y != str(YEAR) for y in re.findall(r"\b(20\d\d)\b", q)):
        return None
    named = [name for name, (subject, _, _) in _TOPICS.items() if re.search(subject, q)]
    if len(named) != 1:            # "Puis-je télétravailler pendant ma période d'essai ?" names two rules: the model
        return None
    _, cue, exclude = _TOPICS[named[0]]
    return named[0] if (cue is None or re.search(cue, q)) and not (exclude and re.search(exclude, q)) else None

# ----------------------------------------------------------------------------------------------- helpers
_MONTHS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _d(v) -> date:
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def _years(start: date, at: date) -> int:
    return at.year - start.year - ((at.month, at.day) < (start.month, start.day))


def _add_months(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _fr(d: date) -> str:
    return d.strftime("%d/%m/%Y")


def _en(d: date) -> str:
    return f"{d.day} {_MONTHS_EN[d.month - 1]} {d.year}"


def _grade(f: dict) -> int | None:
    m = re.fullmatch(r"G([1-8])", str(f.get("grade") or "").strip())
    return int(m.group(1)) if m else None


def _tunis(f: dict) -> bool:
    return f.get("ville") == "Tunis" or "tunis" in str(f.get("site") or "").lower()


def _jours(n: int, adj_fr: str = "") -> str:
    return f"{n} jour{'s' if n > 1 else ''}{(' ' + adj_fr + ('s' if n > 1 else '')) if adj_fr else ''}"


def _days(n: int) -> str:
    return f"{n} day{'s' if n != 1 else ''}"


def _ans(n: int) -> str:
    return f"{n} an{'s' if n > 1 else ''}"


def _yrs(n: int) -> str:
    return f"{n} year{'s' if n != 1 else ''}"

# ----------------------------------------------------------------------------------------------- the five rules
_BRACKETS = [(0, 5, "moins de 5 ans", "less than 5 years", 0, "sen_0"),
             (5, 10, "5 ans à moins de 10 ans", "5 to under 10 years", 1, "sen_1"),
             (10, 15, "10 ans à moins de 15 ans", "10 to under 15 years", 2, "sen_2"),
             (15, 999, "15 ans et plus", "15 years and more", 3, "sen_3")]


def _bracket(years: int) -> tuple:
    return next(b for b in _BRACKETS if b[0] <= years < b[1])


def seniority_days(f: dict) -> dict | None:
    today, hire = _d(f["date_du_jour"]), _d(f["date_embauche"])
    if today.year != YEAR:
        return None
    jan1 = date(YEAR, 1, 1)
    y = _years(hire, jan1) if hire <= jan1 else 0
    y_now = _years(hire, today)
    inputs = {"date_embauche": hire.isoformat(), "anciennete_au_1er_janvier": y, "ville": f.get("ville")}
    if _tunis(f):
        v, v_now = y // 5, y_now // 5
        fr = (f"En 2026, vous avez droit à {_jours(v, 'supplémentaire')} d'ancienneté. Au Centre de Tunis, l'annexe Tunisie "
              f"accorde 1 jour par tranche de 5 ans d'ancienneté ; au 1er janvier 2026, vous aviez {_ans(y)} "
              f"d'ancienneté (embauche le {_fr(hire)}).")
        en = (f"In 2026 you are entitled to {_days(v)} of extra seniority leave. At Centre Tunis the Tunisia annex grants "
              f"1 day per full 5 years of service; on 1 January 2026 you had {_yrs(y)} of service (hired on {_en(hire)}).")
        if v_now != v:
            fr += (f" L'annexe ne dit pas à quelle date l'ancienneté est comptée : le 1er janvier est retenu, comme dans la "
                   f"politique générale ; à la date du jour, ce serait {_jours(v_now)}.")
            en += (f" The annex does not say on which date seniority is counted: 1 January is used, as in the general "
                   f"policy; counted today it would be {_days(v_now)}.")
        return {"rule": "seniority_days", "value": v, "used": ["tunis_days", "sen_date"], "inputs": inputs, "fr": fr, "en": en}
    lo, _, label_fr, label_en, v, key = _bracket(y)
    if v == 0:
        fr = "En 2026, vous n'avez pas de jour de congé supplémentaire d'ancienneté : 0 jour."
        en = "In 2026 you get no extra seniority leave day: 0 days."
    else:
        fr = f"En 2026, vous avez droit à {_jours(v)} de congé supplémentaire{'s' if v > 1 else ''} d'ancienneté."
        en = f"In 2026 you are entitled to {_days(v)} of extra seniority leave."
    if hire > jan1:
        fr += (f" La politique compte l'ancienneté au 1er janvier de l'année : votre embauche, le {_fr(hire)}, est "
               f"postérieure au 1er janvier 2026, soit la tranche « moins de 5 ans : 0 ».")
        en += (f" The policy counts seniority on 1 January of the year: you were hired on {_en(hire)}, after 1 January "
               f"2026, which is the bracket \"less than 5 years: 0\".")
    else:
        fr += (f" La politique compte l'ancienneté au 1er janvier de l'année : au 1er janvier 2026, vous aviez {_ans(y)} "
               f"d'ancienneté (embauche le {_fr(hire)}), soit la tranche « {label_fr} : {v} ».")
        en += (f" The policy counts seniority on 1 January of the year: on 1 January 2026 you had {_yrs(y)} of service "
               f"(hired on {_en(hire)}), which is the bracket \"{label_en}: {v}\".")
    lo_now = _bracket(y_now)[0]
    if lo_now != lo:
        reached = date(hire.year + lo_now, hire.month, min(hire.day, calendar.monthrange(hire.year + lo_now, hire.month)[1]))
        fr += f" Vos {lo_now} ans d'ancienneté, atteints le {_fr(reached)}, ne comptent pas pour 2026."
        en += f" Your {lo_now} years of service, reached on {_en(reached)}, do not count for 2026."
    return {"rule": "seniority_days", "value": v, "used": ["sen_date", key], "inputs": inputs, "fr": fr, "en": en}


def rtt(f: dict) -> dict | None:
    today, hire, g = _d(f["date_du_jour"]), _d(f["date_embauche"]), _grade(f)
    if today.year != YEAR or g is None:
        return None
    inputs = {"grade": f.get("grade"), "ville": f.get("ville"), "date_embauche": hire.isoformat()}
    if _tunis(f):
        return {"rule": "rtt", "value": 0, "used": ["tunis_rtt"], "inputs": inputs,
                "fr": "Non : les RTT ne s'appliquent pas au Centre de Tunis (annexe Tunisie), quel que soit le grade. "
                      "Vous n'avez donc pas de RTT : 0 jour par an.",
                "en": "No: RTT days do not apply at Centre Tunis (Tunisia annex), whatever the grade, so you have "
                      "0 RTT days per year."}
    if g <= 4:
        return {"rule": "rtt", "value": 0, "used": ["rtt_noncadre"], "inputs": inputs,
                "fr": f"Non : les non-cadres (grades G1 à G4) sont à 35 heures hebdomadaires et ne bénéficient pas de "
                      f"RTT ; votre grade est G{g}. Vous avez donc 0 jour de RTT par an.",
                "en": f"No: non-cadres (grades G1 to G4) work 35 hours a week and get no RTT days; your grade is G{g}, "
                      f"so you have 0 RTT days per year."}
    fr = (f"Oui : 10 jours de RTT par année civile complète. La politique les accorde aux cadres (grades G5 à G8) au "
          f"forfait jours, et votre grade est G{g}.")
    en = (f"Yes: 10 RTT days per full calendar year. The policy grants them to cadres (grades G5 to G8) on a forfait "
          f"jours (annual days) contract, and your grade is G{g}.")
    if hire > date(YEAR, 1, 1):
        fr += (f" Arrivée en cours d'année (le {_fr(hire)}) : vous les avez au prorata pour 2026, et la politique ne "
               f"précise pas le mode de calcul du prorata.")
        en += (f" You joined during the year ({_en(hire)}), so you get them pro rata for 2026; the policy does not say "
               f"how the pro rata is computed.")
    fr += " Condition absente du SIRH : être au forfait jours."
    en += " Condition not in the HR system: being on a forfait jours contract."
    return {"rule": "rtt", "value": 10, "used": ["rtt_cadre"], "inputs": inputs, "fr": fr, "en": en}


_TRIAL = {1: (2, "non-cadre", "non-cadre", "trial_g13"), 2: (2, "non-cadre", "non-cadre", "trial_g13"),
          3: (2, "non-cadre", "non-cadre", "trial_g13"),
          4: (3, "agent de maîtrise / technicien", "supervisor / technician", "trial_g4"),
          5: (4, "cadre", "cadre", "trial_g58"), 6: (4, "cadre", "cadre", "trial_g58"),
          7: (4, "cadre", "cadre", "trial_g58"), 8: (4, "cadre", "cadre", "trial_g58")}

_FAMILY_ROW = {"Ingénierie": "tt_tech", "Data": "tt_tech", "Produit": "tt_tech", "Sécurité": "tt_secu",
               "Support": "tt_support", "Commercial": "tt_sales", "RH": "tt_functions", "Finance": "tt_functions",
               "Juridique": "tt_functions", "Direction": "tt_functions",
               "Support fonctions": "tt_functions"}   # assistants of Direction Générale: the "Direction" support function
_ROW = {"tt_tech": (3, "Ingénierie, Data, Produit", ", avec présence obligatoire le mardi (jour d'équipe)",
                    ", with Tuesday on site (team day)"),
        "tt_secu": (2, "Sécurité & Conformité", ", avec des astreintes sur site selon le planning",
                    ", with on-site on-call duty as planned"),
        "tt_support": (2, "Support Client", ", selon la couverture du planning N1/N2",
                       ", depending on the N1/N2 rota coverage"),
        "tt_sales": (3, "Commercial", ", hors jours de rendez-vous client", ", excluding client meeting days"),
        "tt_functions": (2, "Fonctions support (RH, Finance, Juridique, Direction)", "", "")}


def remote_days(f: dict) -> dict | None:
    today, hire = _d(f["date_du_jour"]), _d(f["date_embauche"])
    contract, family = f.get("type_contrat"), f.get("famille_metier")
    if today.year != YEAR:
        return None
    first_month_end = _add_months(hire, 1)
    inputs = {"type_contrat": contract, "famille_metier": family, "date_embauche": hire.isoformat(), "grade": f.get("grade")}
    if contract in ("Stage", "Alternance"):
        used = ["tt_interns", "tt_interns_row", "tt_first_month"]
        if today < first_month_end:
            return {"rule": "remote_days", "value": 0, "used": used, "inputs": inputs,
                    "fr": f"Pas encore : le télétravail est exclu pendant le premier mois d'intégration. Avec une arrivée le "
                          f"{_fr(hire)}, vous pourrez télétravailler à partir du {_fr(first_month_end)}, au maximum 1 jour "
                          f"par semaine et avec l'accord de votre tuteur.",
                    "en": f"Not yet: remote work is excluded during the first month after joining. You joined on "
                          f"{_en(hire)}, so from {_en(first_month_end)} you can work remotely at most 1 day a week, with "
                          f"your tutor's agreement."}
        kind_en = "interns" if contract == "Stage" else "work-study staff"
        return {"rule": "remote_days", "value": 1, "used": used, "inputs": inputs,
                "fr": f"Au maximum 1 jour de télétravail par semaine, avec l'accord de votre tuteur : c'est la règle pour "
                      f"les stagiaires et alternants (votre contrat : {contract}).",
                "en": f"At most 1 day of remote work a week, with your tutor's agreement: that is the rule for interns and "
                      f"work-study staff (you are among the {kind_en})."}
    row = _FAMILY_ROW.get(family)
    g = _grade(f)
    if contract not in ("CDI", "CDD") or row is None or g is None:
        return None
    days, label, rem_fr, rem_en = _ROW[row]
    if contract == "CDI":
        n, cat_fr, cat_en, trial_key = _TRIAL[g]
        end1, end2 = _add_months(hire, n), _add_months(hire, 2 * n)
    else:
        n, cat_fr, cat_en, trial_key = 1, "CDD", "fixed-term", "trial_cdd"
        end1 = end2 = _add_months(hire, 1)
    used = ["tt_elig", row]          # the trial or first-month row is cited only when the answer turns on it
    cap_fr = f"votre famille de métiers ({family}) permet jusqu'à {days} jours de télétravail par semaine{rem_fr}"
    cap_en = f"your job family ({family}) allows up to {days} days of remote work a week{rem_en}"
    tail_fr = " Condition absente du SIRH : un poste compatible avec le télétravail."
    tail_en = " Condition not in the HR system: a job compatible with remote work."
    if contract == "CDD" and today < first_month_end:   # a CDD trial is at most a month: the first month binds
        fr = (f"Pas encore : le télétravail est exclu pendant le premier mois d'intégration. Avec une arrivée le "
              f"{_fr(hire)}, il vous est ouvert à partir du {_fr(first_month_end)}. Ensuite, {cap_fr}.")
        en = (f"Not yet: remote work is excluded during the first month after joining. You joined on {_en(hire)}, so it "
              f"opens from {_en(first_month_end)}. After that, {cap_en}.")
        value, used = 0, used + ["tt_first_month"]
    elif contract == "CDI" and today < end1:   # a CDI trial (2 months or more) outlasts the first month
        fr = (f"Pas encore : le télétravail est ouvert aux CDI et CDD qui ont terminé leur période d'essai. La vôtre "
              f"({cat_fr} en CDI : {n} mois, renouvelable une fois) court au moins jusqu'au {_fr(end1)}, avec une "
              f"embauche le {_fr(hire)}. Ensuite, {cap_fr}.")
        en = (f"Not yet: remote work is open to CDI and CDD employees who have completed their trial period. Yours "
              f"({cat_en} on a CDI: {n} months, renewable once) runs until at least {_en(end1)}, as you were hired on "
              f"{_en(hire)}. After that, {cap_en}.")
        value, used = 0, used + [trial_key]
    else:
        fr = (f"Jusqu'à {days} jours de télétravail par semaine{rem_fr} : c'est le plafond de votre famille de métiers "
              f"({family}, ligne « {label} » de la politique de télétravail v3).")
        en = (f"Up to {days} days of remote work a week{rem_en}: that is the cap for your job family ({family}, row "
              f"\"{label}\" of the remote work policy v3).")
        if today < end2:
            fr += (f" Votre période d'essai ({n} mois) s'est terminée le {_fr(end1)}, sauf si elle a été renouvelée : "
                   f"elle irait alors jusqu'au {_fr(end2)}.")
            en += (f" Your trial period ({n} months) ended on {_en(end1)}, unless it was renewed, in which case it runs "
                   f"until {_en(end2)}.")
            used = used + [trial_key]
        value = days
    return {"rule": "remote_days", "value": value, "used": used, "inputs": inputs, "fr": fr + tail_fr, "en": en + tail_en}


def mobility(f: dict) -> dict | None:
    g = _grade(f)
    if g is None or f.get("type_contrat") in ("Stage", "Alternance"):   # the page does not say it covers interns
        return None
    v = 12 if g <= 3 else 18
    other_fr = "Il est de 18 mois pour les grades G4 à G8." if v == 12 else "Il est de 12 mois pour les grades G1 à G3."
    other_en = "It is 18 months for grades G4 to G8." if v == 12 else "It is 12 months for grades G1 to G3."
    return {"rule": "mobility", "value": v, "used": ["mob", "mob_pip"], "inputs": {"grade": f.get("grade")},
            "fr": f"Vous pouvez postuler à un poste interne après {v} mois dans votre poste actuel : c'est le délai pour "
                  f"votre grade (G{g}). {other_fr} Condition absente du SIRH : ne pas être sous plan d'amélioration de la "
                  f"performance.",
            "en": f"You can apply for an internal position after {v} months in your current role: that is the delay for "
                  f"your grade (G{g}). {other_en} Condition not in the HR system: not being under a performance "
                  f"improvement plan."}


def trial_period(f: dict) -> dict | None:
    today, hire, g, contract = _d(f["date_du_jour"]), _d(f["date_embauche"]), _grade(f), f.get("type_contrat")
    inputs = {"type_contrat": contract, "grade": f.get("grade"), "date_embauche": hire.isoformat()}
    if contract == "CDD":
        end = _add_months(hire, 1)
        past = today >= end
        return {"rule": "trial_period", "value": "1 jour par semaine de contrat, max 1 mois", "used": ["trial_cdd"],
                "inputs": inputs,
                "fr": f"En CDD, la période d'essai est de 1 jour par semaine de contrat, au maximum 1 mois, et elle n'est "
                      f"pas renouvelable. Avec une embauche le {_fr(hire)}, elle {'a pris fin' if past else 'se termine'} "
                      f"au plus tard le {_fr(end)}.",
                "en": f"On a fixed-term contract (CDD), the trial period is 1 day per week of contract, capped at 1 month, "
                      f"and it cannot be renewed. You were hired on {_en(hire)}, so it {'ended' if past else 'ends'} by "
                      f"{_en(end)} at the latest."}
    if contract != "CDI" or g is None:   # interns and work-study contracts are not in the table
        return None
    n, cat_fr, cat_en, key = _TRIAL[g]
    end1, end2 = _add_months(hire, n), _add_months(hire, 2 * n)
    fr = f"Votre période d'essai est de {n} mois ({cat_fr}, grade G{g}, CDI), renouvelable une fois pour {n} mois."
    en = f"Your trial period is {n} months ({cat_en}, grade G{g}, CDI), renewable once for {n} months."
    if today < end1:
        fr += f" Avec une embauche le {_fr(hire)}, elle se termine le {_fr(end1)}, ou le {_fr(end2)} si elle est renouvelée."
        en += f" You were hired on {_en(hire)}, so it ends on {_en(end1)}, or on {_en(end2)} if it is renewed."
    elif today < end2:
        fr += (f" Avec une embauche le {_fr(hire)}, elle s'est terminée le {_fr(end1)}, sauf renouvellement : elle irait "
               f"alors jusqu'au {_fr(end2)}.")
        en += f" You were hired on {_en(hire)}, so it ended on {_en(end1)}, unless it was renewed until {_en(end2)}."
    else:
        fr += f" Avec une embauche le {_fr(hire)}, elle est terminée depuis le {_fr(end2)} au plus tard."
        en += f" You were hired on {_en(hire)}, so it was over by {_en(end2)} at the latest."
    return {"rule": "trial_period", "value": f"{n} mois", "used": [key], "inputs": inputs, "fr": fr, "en": en}


RULES = {"seniority_days": seniority_days, "rtt": rtt, "remote_days": remote_days, "mobility": mobility,
         "trial_period": trial_period}

# ----------------------------------------------------------------------------------------------- pinning
_PIN_TTL = 300.0
_pins_cache: dict = {"at": -1e9, "found": {}}


def _ws(s: str) -> str:
    return re.sub(r"\s+", " ", str(s).replace("’", "'")).strip()


def match_pins(chunks: list[dict]) -> dict:
    """{excerpt key: chunk} for every excerpt found, whitespace aside, in a chunk of its own source."""
    found = {}
    for key, (src, excerpt) in EXCERPTS.items():
        want = _ws(excerpt)
        hit = next((c for c in chunks if c["source_id"] == src and want in _ws(c["text"])), None)
        if hit:
            found[key] = hit
    return found


def _pins() -> dict:
    if time.monotonic() - _pins_cache["at"] < _PIN_TTL:
        return _pins_cache["found"]
    rows = db.app_execute("SELECT chunk_id, source_id, locator, text FROM docs.current_chunks "
                          "WHERE source_id = ANY(%s) AND strategy = %s ORDER BY source_id, seq",
                          (sorted({s for s, _ in EXCERPTS.values()}), STRATEGY), fetch=True)
    found = match_pins([{"chunk_id": r[0], "source_id": r[1], "locator": r[2], "text": r[3]} for r in rows])
    _pins_cache.update(at=time.monotonic(), found=found)
    return found

# ----------------------------------------------------------------------------------------------- entry points
def compute(name: str, facts: dict, pins: dict | None = None) -> tuple[dict | None, dict]:
    """(decision or None, trace). `facts` is the result of profile.fetch(user)."""
    trace = {"rule": name}
    if not facts.get("matched") or facts.get("error") or not facts.get("rows"):
        return None, {**trace, "status": "no_facts"}
    row = dict(zip(facts["columns"], facts["rows"][0]))
    try:
        d = RULES[name](row)
    except (KeyError, ValueError, TypeError) as e:     # a record the rule cannot read: the usual path answers
        return None, {**trace, "status": "error", "error": f"{type(e).__name__}: {e}"}
    if d is None:
        return None, {**trace, "status": "not_applicable"}
    pins = _pins() if pins is None else pins
    missing = [k for k in RULE_PINS[name] if k not in pins]
    if missing:
        return None, {**trace, "status": "source_changed", "missing": missing}
    chunks = []
    for k in d["used"]:
        c = pins[k]
        if c["chunk_id"] not in [x["chunk_id"] for x in chunks]:
            chunks.append({**c, "excerpts": []})
        next(x for x in chunks if x["chunk_id"] == c["chunk_id"])["excerpts"].append(EXCERPTS[k][1])
    d = {**d, "chunks": chunks, "facts": facts}
    return d, {**trace, "status": "computed", "value": d["value"], "inputs": d["inputs"],
               "excerpts": [{"source_id": c["source_id"], "chunk_id": c["chunk_id"], "locator": c["locator"],
                             "text": " … ".join(c["excerpts"])} for c in chunks]}


def render(d: dict, lang: str) -> dict:
    """{answer, sources}: the computed sentence in the asker's language, citing the chunks it was computed from."""
    by_doc: dict = {}                  # one source per document, as the model-written answers give them
    for c in d["chunks"]:
        doc = by_doc.setdefault(c["source_id"], {"source_id": c["source_id"], "locators": [], "excerpts": []})
        doc["locators"].append(c["locator"])
        doc["excerpts"] += c["excerpts"]
    marks = "".join(f"[{i}]" for i in range(1, len(by_doc) + 1))
    text = d["en"] if lang == "en" else d["fr"]
    return {"answer": f"{text} {marks}",
            "sources": [{"source_id": x["source_id"], "locator": " ; ".join(dict.fromkeys(l for l in x["locators"] if l)),
                         "snippet": " … ".join(x["excerpts"])} for x in by_doc.values()]}


def as_retrieved(d: dict) -> list[dict]:
    """The chunks the answer was computed from, in the shape of retrieval results (they go first in `retrieved`)."""
    return [{"source_id": c["source_id"], "chunk_id": c["chunk_id"], "score": 1.0, "text": c["text"],
             "locator": c["locator"]} for c in d["chunks"]]
