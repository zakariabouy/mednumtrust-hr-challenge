"""Policy notes: a written rule that changes how the asker's own HRIS rows must be read, added to the answer by code.

This is the one place for "rule on data" traps (docs/research/data-traps.md, X1 to X5): cases where the database
alone, or the policy alone, gives a misleading answer. A new case is one entry: a keyword topic, fixed queries, the
sentence of the policy it relies on, and a pure function of the rows.

- training_renewal: a mandatory training shows `completed`, but the onboarding guide asks for a renewal every 2 years.
- pending_leave: a paid-leave request shows `pending`, but the leave policy deems it accepted after 7 calendar days
  without an answer from the manager.
- leave_balance: the remaining paid leave (rule R9: accrued + carried over - taken) still counts days carried over
  from the previous year, which the leave policy says are lost when not taken before 31 March; and it does not hold
  the extra seniority days the same policy grants.
- mobility_date: the policy counts 18 (or 12) months "in the current role"; the HRIS keeps no role history, only the
  date of the last promotion in the salary history.
- title_holders: "qui est le DPO ?" when several active people hold that title (two DPOs in the HRIS, one "DPO" on
  the org chart). The only note that is not about the asker: it reads directory data (name, department, site), has no
  policy sentence behind it, and is left out when the usual answer already names everyone.

How it works, and what it never does:
- The usual answer is not changed: same route, same SQL, same `sql_result`. The note is one more paragraph after it,
  with its own citation. When the usual path found nothing to say, the note is the answer.
- A note is a pure function of rows read with fixed queries on the asker's own record (core.db.user_query, row-level
  security, `employee_id` taken from the request). No model call.
- Pinning, as in rag/policy_rules.py: the sentence a note relies on must be found, whitespace aside, in the current
  version of its source. If it is not, the policy changed and the note is off (trace "source_changed").
- Topic selection is by keywords. Only questions about the asker's own trainings, request or balance are taken: a
  question about a team, another year or another leave type gets no note.
- The leave policy covers the sites in France; Tunis follows its annex, which states none of the leave rules used
  here. No leave note there.
"""
import re
import time
from datetime import date, timedelta

import config
from core import db
from nl2sql import profile
from rag import policy_rules
from rag.policy_rules import LEAVE, ONBOARDING, STRATEGY, YEAR, _add_months, _d, _en, _fr, _plain, _ws

RENEWAL_MONTHS = 24      # "à renouveler tous les 2 ans"
FIRST_DAYS = 30          # "obligatoires dans les 30 premiers jours"
ANSWER_DAYS = 7          # "Le manager répond sous 7 jours calendaires"
CARRY_DEADLINE = date(YEAR, 3, 31)

EXCERPTS = {
    "training_renewal": (ONBOARDING, "Elles sont ensuite à renouveler tous les 2 ans."),
    "pending_leave": (LEAVE, "Le manager répond sous 7 jours calendaires ; sans réponse, la demande est réputée acceptée."),
    "leave_balance": (LEAVE, "au maximum 5 jours de CP non pris peuvent être reportés sur l'année suivante ; ils doivent "
                          "être posés avant le 31 mars, faute de quoi ils sont perdus, sauf impossibilité liée à un "
                             "arrêt maladie ou un congé maternité."),
    "seniority": policy_rules.EXCERPTS["sen_date"],
    "mobility_date": policy_rules.EXCERPTS["mob"],
}
NOTE_PINS = {"training_renewal": ["training_renewal"], "pending_leave": ["pending_leave"],
             "leave_balance": ["leave_balance"], "mobility_date": ["mobility_date"],   # "seniority" is optional
             "title_holders": []}                                                       # database only

SQL = {
    "training_renewal": ["SELECT t.title AS formation, te.session_date AS date_session, te.status AS statut "
                         "FROM trainings t LEFT JOIN training_enrollments te "
                         "ON te.training_id = t.training_id AND te.employee_id = {me} "
                         "WHERE t.mandatory = 1 ORDER BY t.training_id, te.session_date"],
    "pending_leave": ["SELECT request_id AS demande, start_date AS debut, end_date AS fin, working_days AS jours, "
                      "created_at AS deposee_le FROM leave_requests "
                      "WHERE employee_id = {me} AND status = 'pending' AND leave_type_code = 'CP' ORDER BY created_at"],
    "leave_balance": ["SELECT accrued_days AS acquis, carried_over_days AS reportes, taken_days AS pris FROM leave_balances "
                   f"WHERE employee_id = {{me}} AND year = {YEAR} AND leave_type_code = 'CP'",
                   "SELECT leave_type_code AS type, start_date AS debut, working_days AS jours FROM leave_requests "
                   "WHERE employee_id = {me} AND status = 'approved' AND leave_type_code IN ('CP', 'MAL', 'MAT') "
                   f"AND start_date <= '{CARRY_DEADLINE.isoformat()}' AND end_date >= '{YEAR}-01-01' ORDER BY start_date"],
    "mobility_date": ["SELECT effective_date AS date_effet FROM salaries WHERE employee_id = {me} "
                      "AND change_reason = 'promotion' ORDER BY effective_date DESC"],
}

TITLES_SQL = "SELECT title FROM job_positions ORDER BY title"
HOLDERS_SQL = ("SELECT e.first_name AS prenom, e.last_name AS nom, d.name AS departement, s.city AS ville "
               "FROM employees e JOIN job_positions p ON p.position_id = e.position_id "
               "JOIN departments d ON d.department_id = e.department_id JOIN sites s ON s.site_id = e.site_id "
               "WHERE e.termination_date IS NULL AND p.title = '{title}' ORDER BY e.last_name, e.first_name")
MAX_HOLDERS = 5          # beyond that the question is a list ("qui sont les développeurs ?"), not an ambiguity

# ----------------------------------------------------------------------------------------------- topic selection
_OTHERS = re.compile(r"equipe|\bteam|collaborat|subordonn|direct reports?|\bn-1\b|salaries|employes|employees|"
                     r"tout le monde|everyone|entreprise|company|\bservice\b|departement|department|"
                     # requests the asker has to answer as a manager, not their own
                     r"\b(a|dois-je|faut-il|to|must i|should i|need to) (valider|approuver|traiter|approve|review)")
_TRAINING = re.compile(r"formations? obligatoires?|formations? reglementaires?|(mandatory|compulsory|required) "
                       r"(training|course)s?|(formation|sensibilisation|training|course)s? (\w+ ){0,3}(rgpd|gdpr|"
                       r"cybersecurite|cybersecurity|phishing|harcelement|harassment)")
_PENDING = re.compile(r"en attente|pending|sans reponse|pas (encore |toujours )?(de reponse|repondu|valide|approuve|"
                      r"accepte)|toujours pas|no (answer|reply|response)|not (yet |been )*(approved|answered|accepted)|"
                      r"(has|hasn't|did|didn't|a-t-il|n'a pas) .{0,20}(repond|answer|replied)|still waiting|"
                      r"(est-elle|a-t-elle ete|ete|is it|been|was it) (bien )?(accepte|valide|approuve|accepted|approved)|"
                      r"\b(statut|status)\b")
_OWN_REQUEST = re.compile(r"\b(ma|mes|my) (\w+ ){0,2}(demandes?|requests?|conges?|leaves?|vacances|vacation|holidays?)\b|"
                          r"(j'ai|i|i've|i have) (\w+ ){0,2}(pose|depose|demande|fait|soumis|submitted|requested|"
                          r"asked|applied|booked)")
_LEAVE_WORD = re.compile(r"conges?|\bcp\b|paid leave|\bleaves?\b|vacances|vacation|holidays?|annual leave|\bpto\b")
_REMAINING = re.compile(r"\breste|restant|\bsolde|remaining|\bleft\b|balance")
# "reporté", "reporter", "report de/des/sur": never the English "report" ("how do I report a sick leave?")
_CARRIED = re.compile(r"\breporte(s|r)?\b|\breport (de|des|du|sur)\b|carr(y|ied)[- ]?over|carried forward")
_MOBILITY = re.compile(r"mobilite interne|internal mobility|poste interne|postuler .{0,40}\b(interne|internes)\b|"
                       r"apply .{0,40}\binternal|internal (position|job|role|move|opening|vacanc|transfer)")
_OTHER_YEAR = re.compile(r"annee (prochaine|derniere)|l'an (prochain|dernier)|(next|last) year")


_WHO = re.compile(r"\b(qui est|qui sont|c'est qui|qui occupe|who is|who are|who's|who holds|comment s'appelle|"
                  r"(quel est le |le |)nom (du|de la|de l'|des)|name of (the|our)|(contacter|joindre|contact|reach) (le|la|l'|the|our))")


def title_in(question: str, titles: list[str]) -> str | None:
    """The job title a question names: its acronym in brackets ("(DPO)") as a word, or the title itself.
    The longest match wins; None when no title is named."""
    q, best = _plain(question), None
    for title in titles:
        t = _plain(title)
        acronym = re.search(r"\(([a-z]{2,6})\)\s*$", t)
        base = re.sub(r"\s+", " ", t[:acronym.start()] if acronym else t).strip()
        # "delegue(e)" reads "delegue" or "deleguee"; other marks ("(se)", "(trice)") are dropped: masculine form only
        words = re.escape(re.sub(r"\((?!e\))[^)]*\)", "", base)).replace(r"\(e\)", "e?")
        hit = (acronym and re.search(rf"\b{re.escape(acronym.group(1))}\b", q)) or \
            (len(base) >= 4 and re.search(rf"\b{words}s?\b", q))
        if hit and (best is None or len(title) > len(best)):
            best = title
    return best


def topic(question: str) -> str | None:
    """The note a question may need, or None. All but `title_holders` are about the asker's own record."""
    if not profile.is_personal(question):
        return "title_holders" if _WHO.search(_plain(question)) else None
    q = _plain(question)
    # days carried over come "from last year", "de 2025": for them the previous year is not another subject
    carried = bool(_CARRIED.search(q))
    years = {str(YEAR), str(YEAR - 1)} if carried else {str(YEAR)}
    if _OTHERS.search(q) or (_OTHER_YEAR.search(q) and not carried) or \
            any(y not in years for y in re.findall(r"\b(20\d\d)\b", q)):
        return None
    if _TRAINING.search(q):
        return "training_renewal"
    leave = bool(_LEAVE_WORD.search(q))
    if leave and ((_PENDING.search(q) and _OWN_REQUEST.search(q))
                  or (re.search(r"en attente|pending", q) and re.search(r"demandes?|requests?", q))):
        return "pending_leave"
    if (leave and (_REMAINING.search(q) or _CARRIED.search(q))) or \
            (_CARRIED.search(q) and re.search(r"\bjours?\b|\bdays?\b", q)):
        only_rtt = re.search(r"\brtt\b", q) and not re.search(r"conges? payes?|\bcp\b|paid leave", q)
        return None if only_rtt else "leave_balance"
    if _MOBILITY.search(q):
        return "mobility_date"
    return None

# ----------------------------------------------------------------------------------------------- the three notes
def _num(v) -> str:
    f = float(v)
    return str(int(f)) if f == int(f) else f"{f:.1f}".replace(".", ",")


def _guil(title: str) -> str:
    return f"« {title} »"


def training_renewal(facts: dict, rows: list[dict], today: date) -> dict | None:
    """rows: one per (mandatory training, enrolment of the asker), enrolment columns empty when there is none."""
    by_title: dict = {}
    for r in rows:
        by_title.setdefault(r["formation"], []).append(r)
    if not by_title:
        return None
    hire = _d(facts["date_embauche"]) if facts.get("date_embauche") else None
    fr, en, late = [], [], 0
    for title, rs in by_title.items():
        done = sorted(_d(r["date_session"]) for r in rs if r.get("statut") == "completed" and r.get("date_session"))
        if done:
            due = _add_months(done[-1], RENEWAL_MONTHS)
            if due <= today:
                late += 1
                fr.append(f"{_guil(title)} : terminée le {_fr(done[-1])}, à renouveler depuis le {_fr(due)}")
                en.append(f"\"{title}\": completed on {_en(done[-1])}, renewal due since {_en(due)}")
            else:
                fr.append(f"{_guil(title)} : terminée le {_fr(done[-1])}, valable jusqu'au {_fr(due)}")
                en.append(f"\"{title}\": completed on {_en(done[-1])}, valid until {_en(due)}")
            continue
        last = max((r for r in rs if r.get("date_session")), key=lambda r: _d(r["date_session"]), default=None)
        if hire and today < hire + timedelta(days=FIRST_DAYS):      # still inside the first 30 days: not late yet
            fr.append(f"{_guil(title)} : à suivre avant le {_fr(hire + timedelta(days=FIRST_DAYS))}")
            en.append(f"\"{title}\": to be completed by {_en(hire + timedelta(days=FIRST_DAYS))}")
        elif last is None:
            late += 1
            fr.append(f"{_guil(title)} : aucune inscription enregistrée")
            en.append(f"\"{title}\": no enrolment on record")
        else:
            late += 1
            d = _d(last["date_session"])
            what_fr = {"no_show": "absence à la session", "cancelled": "inscription annulée, session",
                       "enrolled": "inscription à la session"}.get(last["statut"], "session")
            what_en = {"no_show": "no-show at the session", "cancelled": "enrolment cancelled, session",
                       "enrolled": "enrolled in the session"}.get(last["statut"], "session")
            fr.append(f"{_guil(title)} : aucune session terminée ({what_fr} du {_fr(d)})")
            en.append(f"\"{title}\": no completed session ({what_en} of {_en(d)})")
    n = len(by_title)
    if late:
        end_fr = f"Vous n'êtes donc pas à jour : {late} formation{'s' if late > 1 else ''} sur {n} à suivre ou à renouveler."
        end_en = f"So you are not up to date: {late} of {n} training{'s' if n != 1 else ''} to take or renew."
    else:
        end_fr, end_en = "Vous êtes donc à jour.", "So you are up to date."
    return {"note": "training_renewal", "value": late, "inputs": {"trainings": n, "late": late},
            "fr": "Le guide d'intégration demande de renouveler les formations obligatoires tous les 2 ans. "
                  f"D'après votre dossier au {_fr(today)} : " + " ; ".join(fr) + f". {end_fr}",
            "en": "The onboarding guide requires mandatory trainings to be renewed every 2 years. "
                  f"From your record as of {_en(today)}: " + "; ".join(en) + f". {end_en}"}


def pending_leave(facts: dict, rows: list[dict], today: date) -> dict | None:
    """rows: the asker's own paid-leave requests still `pending`."""
    if facts.get("pays") != "FR" or not rows:
        return None
    fr, en, deemed = [], [], 0
    for r in rows:
        start, end, created = _d(r["debut"]), _d(r["fin"]), _d(r["deposee_le"])
        waited = (today - created).days
        when_fr = _fr(start) if start == end else f"du {_fr(start)} au {_fr(end)}"
        when_en = _en(start) if start == end else f"{_en(start)} to {_en(end)}"
        head_fr = f"demande n° {r['demande']} ({when_fr}, {_jours_dec(r['jours'])}), déposée le {_fr(created)}"
        head_en = f"request no. {r['demande']} ({when_en}, {_days_dec(r['jours'])}), submitted on {_en(created)}"
        if waited > ANSWER_DAYS:
            deemed += 1
            fr.append(f"{head_fr}, sans réponse depuis {waited} jours : réputée acceptée selon cette règle")
            en.append(f"{head_en}, unanswered for {waited} days: deemed accepted under this rule")
        else:
            limit = created + timedelta(days=ANSWER_DAYS)
            fr.append(f"{head_fr} : le manager a jusqu'au {_fr(limit)} pour répondre")
            en.append(f"{head_en}: the manager has until {_en(limit)} to answer")
    return {"note": "pending_leave", "value": deemed, "inputs": {"pending": len(rows), "deemed_accepted": deemed},
            "fr": "La politique congés prévoit que le manager répond sous 7 jours calendaires et que, sans réponse, la "
                  "demande est réputée acceptée. Dans le SIRH, au " + _fr(today) + ", le statut reste « en attente » "
                  "(pending) pour : " + " ; ".join(fr) + ".",
            "en": "The leave policy states that the manager answers within 7 calendar days and that, without an answer, "
                  "the request is deemed accepted. In the HR system, as of " + _en(today) + ", the status is still "
                  "\"pending\" for: " + "; ".join(en) + "."}


def _jours_dec(v) -> str:
    return f"{_num(v)} jour{'s' if float(v) > 1 else ''}"


def _days_dec(v) -> str:
    return f"{_num(v)} day{'s' if float(v) != 1 else ''}"


def leave_balance(facts: dict, rows: list[dict], today: date, seniority: bool = True) -> dict | None:
    """rows: the asker's paid-leave balance for the year, then the approved requests starting on or before 31 March.
    Two independent parts: carried-over days lost on 31 March, and seniority days missing from the stored counter."""
    if facts.get("pays") != "FR":
        return None
    bal = next((r for r in rows if "reportes" in r), None)
    if not bal:
        return None
    accrued, carried, taken = float(bal["acquis"]), float(bal["reportes"] or 0), float(bal["pris"])
    stored = accrued + carried - taken
    reqs = [r for r in rows if "type" in r]
    used = sum(float(r["jours"]) for r in reqs if r["type"] == "CP" and _d(r["debut"]).year == YEAR)
    lost = max(carried - used, 0.0) if today > CARRY_DEADLINE else 0.0
    fr, en, inputs = [], [], {"stored_balance": stored}
    if lost > 0:
        left = max(stored - lost, 0.0)
        many = lost > 1
        took_fr = "ne montrent aucun jour de congé payé" if not used else f"montrent {_jours_dec(used)} de congé payé"
        took_en = "no paid leave" if not used else _days_dec(used) + " of paid leave"
        if any(r["type"] in ("MAL", "MAT") for r in reqs):
            end_fr = (f"Un arrêt maladie ou un congé maternité figure sur cette période : l'exception peut s'appliquer, à "
                      f"vérifier avec les RH. Sans elle, {_jours_dec(lost)} {'seraient perdus' if many else 'serait perdu'}"
                      f", soit {_jours_dec(left)} restant{'s' if left > 1 else ''} au lieu de {_num(stored)}.")
            end_en = (f"A sick leave or maternity leave falls in that period: the exception may apply, to be checked "
                      f"with HR. Without it, {_days_dec(lost)} would be lost, leaving {_days_dec(left)} instead of "
                      f"{_num(stored)}.")
        else:
            end_fr = (f"Selon cette règle, {_jours_dec(lost)} {'reportés sont donc perdus' if many else 'reporté est donc perdu'}"
                      f" : il vous resterait {_jours_dec(left)} au lieu de {_num(stored)}.")
            end_en = (f"Under this rule, {_days_dec(lost)} carried over {'are' if many else 'is'} therefore lost: you "
                      f"would have {_days_dec(left)} left instead of {_num(stored)}.")
        fr.append(f"Le solde du SIRH ({_jours_dec(stored)} : acquis + reportés − pris) inclut {_jours_dec(carried)} "
                  f"reporté{'s' if carried > 1 else ''} de {YEAR - 1}. La politique congés prévoit que les jours reportés "
                  f"doivent être posés avant le 31 mars, faute de quoi ils sont perdus (sauf impossibilité liée à un "
                  f"arrêt maladie ou un congé maternité). Vos demandes approuvées {took_fr} pris entre le "
                  f"1er janvier et le 31 mars {YEAR}. {end_fr}")
        en.append(f"The HR system balance ({_days_dec(stored)}: accrued + carried over − taken) includes "
                  f"{_days_dec(carried)} carried over from {YEAR - 1}. The leave policy states that carried-over days "
                  f"must be taken before 31 March, otherwise they are lost (unless a sick leave or maternity leave made "
                  f"it impossible). Your approved requests show {took_en} taken between 1 January and 31 March {YEAR}. "
                  f"{end_en}")
        inputs.update(carried_over=carried, taken_by_31_march=used, lost=lost)
    # Seniority days: the stored counter is the monthly accrual alone (2.08 days a month, the same for everyone).
    extra = (policy_rules.seniority_days(facts) or {}).get("value", 0) if seniority else 0
    if extra and accrued <= round(2.08 * max(today.month - 1, 1)):
        fr.append(f"{'Par ailleurs, la' if fr else 'La'} politique congés vous accorde {_jours_dec(extra)} "
                  f"supplémentaire{'s' if extra > 1 else ''} d'ancienneté en {YEAR} (ancienneté au 1er janvier) : le "
                  f"compteur du SIRH ({_jours_dec(accrued)} acquis, soit l'acquisition mensuelle seule) ne "
                  f"{'les' if extra > 1 else 'le'} comprend pas.")
        en.append(f"{'In addition, the' if en else 'The'} leave policy grants you {_days_dec(extra)} of extra seniority "
                  f"leave in {YEAR} (seniority on 1 January): the HR system counter ({_days_dec(accrued)} accrued, the "
                  f"monthly accrual alone) does not include {'them' if extra > 1 else 'it'}.")
        inputs.update(seniority_days=extra)
    if not fr:
        return None
    return {"note": "leave_balance", "value": max(stored - lost, 0.0), "inputs": inputs, "fr": " ".join(fr), "en": " ".join(en),
            "pin": "leave_balance" if lost > 0 else "seniority"}


def mobility_date(facts: dict, rows: list[dict], today: date) -> dict | None:
    """rows: the asker's promotions in the salary history, latest first. The delay itself is rule `mobility`."""
    rule = policy_rules.mobility(facts)
    if not rule or not facts.get("date_embauche"):
        return None
    months, hire = rule["value"], _d(facts["date_embauche"])
    since_hire = _add_months(hire, months)
    promo = _d(rows[0]["date_effet"]) if rows else None
    if promo and promo > hire:
        end = _add_months(promo, months)
        state_fr = "s'achèvent le" if end > today else "sont écoulés depuis le"
        state_en = "end on" if end > today else "have been completed since"
        return {"note": "mobility_date", "value": end.isoformat(),
                "inputs": {"months": months, "last_promotion": promo.isoformat(), "hire_date": hire.isoformat()},
                "fr": f"Le SIRH ne conserve pas l'historique des postes. Votre dernière promotion y est datée du "
                      f"{_fr(promo)} : si elle marque votre arrivée dans votre poste actuel, les {months} mois {state_fr} "
                      f"{_fr(end)}. Si votre poste n'a pas changé à cette date, le délai court depuis votre embauche "
                      f"({_fr(hire)}).",
                "en": f"The HR system keeps no history of roles. Your last promotion there is dated {_en(promo)}: if it "
                      f"is when you took your current role, the {months} months {state_en} {_en(end)}. If your role "
                      f"did not change on that date, the period runs from your hire date ({_en(hire)})."}
    state_fr = "s'achèvent le" if since_hire > today else "sont écoulés depuis le"
    state_en = "end on" if since_hire > today else "have been completed since"
    return {"note": "mobility_date", "value": since_hire.isoformat(),
            "inputs": {"months": months, "last_promotion": None, "hire_date": hire.isoformat()},
            "fr": f"Le SIRH ne conserve pas l'historique des postes et n'enregistre aucune promotion depuis votre "
                  f"embauche le {_fr(hire)} : comptés depuis cette date, les {months} mois {state_fr} {_fr(since_hire)}.",
            "en": f"The HR system keeps no history of roles and records no promotion since you were hired on "
                  f"{_en(hire)}: counted from that date, the {months} months {state_en} {_en(since_hire)}."}


def title_holders(facts: dict, rows: list[dict], today: date) -> dict | None:
    """rows: the active holders of the title named in the question (facts: {"poste": that title})."""
    if not 2 <= len(rows) <= MAX_HOLDERS:
        return None
    people = [f"{r['prenom']} {r['nom']} ({r['departement']}, {r['ville']})" for r in rows]
    return {"note": "title_holders", "value": len(rows), "inputs": {"title": facts["poste"], "holders": len(rows)},
            "names": [r["nom"] for r in rows],
            "fr": f"Dans le SIRH, {len(rows)} personnes actives occupent le poste « {facts['poste']} » : "
                  + ", ".join(people[:-1]) + f" et {people[-1]}.",
            "en": f"In the HR system, {len(rows)} active people hold the position \"{facts['poste']}\": "
                  + ", ".join(people[:-1]) + f" and {people[-1]}."}


NOTES = {"training_renewal": training_renewal, "pending_leave": pending_leave, "leave_balance": leave_balance,
         "mobility_date": mobility_date, "title_holders": title_holders}

# ----------------------------------------------------------------------------------------------- pinning
_PIN_TTL = 300.0
_pins_cache: dict = {"at": -1e9, "found": {}}


def match_pins(chunks: list[dict]) -> dict:
    """{note: chunk} for every excerpt found, whitespace aside, in a chunk of its own source."""
    found = {}
    for key, (src, excerpt) in EXCERPTS.items():
        hit = next((c for c in chunks if c["source_id"] == src and _ws(excerpt) in _ws(c["text"])), None)
        if hit:
            found[key] = hit
    return found


def _pins() -> dict:
    if time.monotonic() - _pins_cache["at"] < _PIN_TTL:
        return _pins_cache["found"]
    rows = db.app_execute("SELECT chunk_id, source_id, locator, text FROM docs.current_chunks "
                          "WHERE source_id = ANY(%s) AND strategy = %s ORDER BY source_id, seq",
                          (sorted({s for s, _ in EXCERPTS.values()}), STRATEGY), fetch=True)
    found = match_pins([{"chunk_id": r[0], "source_id": r[1], "locator": r[2], "text": r[3]} for r in rows or []])
    _pins_cache.update(at=time.monotonic(), found=found)
    return found

# ----------------------------------------------------------------------------------------------- entry points
def _holders(question: str, user: dict) -> tuple[dict, list[dict]] | None:
    res = db.user_query(TITLES_SQL, user, max_rows=500)
    if res.get("error"):
        return None
    title = title_in(question, [r[0] for r in res["rows"]])
    if not title:
        return {"poste": None}, []
    # the title comes from the job_positions table, never from the message; quotes doubled all the same
    res = db.user_query(HOLDERS_SQL.format(title=title.replace("'", "''")), user, max_rows=MAX_HOLDERS + 1)
    if res.get("error"):
        return None
    return {"poste": title}, [dict(zip(res["columns"], r)) for r in res["rows"]]


def fetch(name: str, user: dict, question: str = "") -> tuple[dict, list[dict]] | None:
    """(profile row, rows of the note's fixed queries) read with the asker's own rights, or None on any error."""
    if name == "title_holders":
        return _holders(question, user)
    facts = profile.fetch(user)
    if not facts.get("matched"):
        return None
    rows = []
    for sql in SQL[name]:
        res = db.user_query(sql.format(me=int(user["employee_id"])), user, max_rows=200)
        if res.get("error"):
            return None
        rows += [dict(zip(res["columns"], r)) for r in res["rows"]]
    return dict(zip(facts["columns"], facts["rows"][0])), rows


def compute(question: str, user: dict, pins: dict | None = None, data: tuple | None = None) -> tuple[dict | None, dict | None]:
    """(note or None, trace or None). `pins` and `data` are given by the tests; in production both are read here."""
    name = topic(question)
    if not name:
        return None, None
    trace = {"note": name}
    pins = _pins() if pins is None else pins
    missing = [k for k in NOTE_PINS[name] if k not in pins]
    if missing:
        return None, {**trace, "status": "source_changed", "missing": missing}
    data = fetch(name, user, question) if data is None else data
    if data is None:
        return None, {**trace, "status": "no_facts"}
    facts, rows = data
    today = _d(facts.get("date_du_jour") or config.REFERENCE_DATE)
    try:
        if name == "leave_balance":
            d = leave_balance(facts, rows, today, seniority="seniority" in pins)
        else:
            d = NOTES[name](facts, rows, today)
    except (KeyError, ValueError, TypeError) as e:     # a record the note cannot read: the usual answer stands
        return None, {**trace, "status": "error", "error": f"{type(e).__name__}: {e}"}
    if d is None:
        return None, {**trace, "status": "not_applicable"}
    key = d.get("pin", name)
    if key not in EXCERPTS:            # a note from the database alone: nothing to cite
        return {**d, "source": None, "chunk": None}, {**trace, "status": "added", "value": d["value"], "inputs": d["inputs"]}
    c = pins[key]
    d = {**d, "source": {"source_id": c["source_id"], "locator": c["locator"], "snippet": EXCERPTS[key][1]},
         "chunk": {"source_id": c["source_id"], "chunk_id": c["chunk_id"], "score": 1.0}}
    return d, {**trace, "status": "added", "value": d["value"], "inputs": d["inputs"], "chunk_id": c["chunk_id"]}


def nothing_pending(question: str, user: dict, lang: str) -> str | None:
    """For a question about the asker's own pending leave request when there is none: a plain sentence, so the
    orchestrator does not ask to clarify a question that has an answer. None for any other question or on error."""
    if topic(question) != "pending_leave":
        return None
    res = db.user_query(SQL["pending_leave"][0].format(me=int(user["employee_id"])), user, max_rows=1)
    if res.get("error") or res.get("rows"):
        return None
    return ("You have no paid-leave request pending in the HR system." if lang == "en"
            else "Vous n'avez aucune demande de congés payés en attente dans le SIRH.")


def attach(gen: dict, note: dict, lang: str) -> dict:
    """The usual answer followed by the note and its citation; the note alone when the usual path abstained.
    A note without a source (database only) carries no citation mark."""
    text = note["en"] if lang == "en" else note["fr"]
    answer = (gen.get("answer") or "").strip()
    if note.get("names") and answer and all(_plain(n) in _plain(answer) for n in note["names"]):
        return gen                     # the usual answer already names every holder
    src = note.get("source")
    if gen.get("abstained") or not answer:
        return {**gen, "answer": f"{text} [1]" if src else text, "sources": [src] if src else [], "abstained": False}
    if not src:
        return {**gen, "answer": f"{answer}\n\n{text}"}
    sources = list(gen.get("sources") or [])
    marks = [int(n) for n in re.findall(r"\[(\d+)\]", answer)]
    n = max(marks + [len(sources)]) + 1
    if src["source_id"] not in {s.get("source_id") for s in sources}:
        sources.append(src)
    return {**gen, "answer": f"{answer}\n\n{text} [{n}]", "sources": sources}
