"""Router: which source answers the question. One short LLM call (JSON), falls back to "hybrid" on any failure
(both sources are tried, so a routing failure never loses an answer).

  sql      facts about people or counts in the HRIS: headcounts, lists, salaries, leave balances and requests,
           trainings followed, reviews, job postings, applications, managers, the asker's own record
  docs     company rules, policies, amounts, procedures, benefits, organisation chart, committees, news
  hybrid   a rule applied to the asker's own situation ("ai-je droit…", "combien de jours de télétravail puis-je…"):
           needs the asker's HRIS record AND a policy
  clarify  too vague to answer without a guess ("combien gagne l'équipe ?": which team, which figure?)

The examples in the prompt are ours, not taken from the dev set.
"""
from core import llm

ROUTES = ("sql", "docs", "hybrid", "clarify")

SYSTEM = """Tu routes les questions posées au chatbot RH de MedNumTrust vers la bonne source.

- "sql" : la base SIRH, des données sur des personnes. Compter, lister, calculer une moyenne, retrouver une personne, son manager, son e-mail, ou une donnée personnelle de l'utilisateur stockée dans le SIRH (« mon solde de congés », « mes formations suivies », « mon salaire actuel »).
- "docs" : les documents RH. Toute question sur une règle, un droit, un montant, un plafond, une procédure, un avantage, une fourchette de grade, l'organigramme, un comité, une actualité, ou sur ce qui est permis avec un outil ou des données (logiciel, IA, cloud, messagerie, matériel : la charte informatique répond). C'est le cas même si la question dit « je », « mon », « puis-je » quand la règle est la même pour tous (« combien de jours pour mon mariage ? » -> docs).
- "hybrid" : seulement si la réponse dépend du profil SIRH de l'utilisateur (son ancienneté, son grade, sa famille de métier, son site) et qu'il ne le donne pas : « ai-je droit à des jours d'ancienneté cette année ? », « combien de jours de télétravail ai-je le droit de faire ? ».
- "clarify" : seulement si on ne peut pas savoir de quel sujet il s'agit (« combien ça coûte ? », « et lui ? »). Une question courte mais claire n'est pas à clarifier. Une question qui nomme un outil ou un service externe (« Puis-je utiliser tel outil ? ») est claire : docs.
La langue ne change pas la route : une question en anglais suit exactement les mêmes règles qu'en français.

Exemples :
« Combien de salariés à Lyon ? » -> sql
« Liste des formations que j'ai suivies » -> sql
« Quel est mon solde de congés payés ? » -> sql
« Qui est le manager de Paul Martin ? » -> sql
« Salaire moyen des cadres par département » -> sql
« Combien de jours de congé pour un déménagement ? » -> docs
« Puis-je poser 3 jours la semaine prochaine, quel délai ? » -> docs
« Mon salaire est-il maintenu si je suis en arrêt ? » -> docs
« Quel est le plafond d'un repas à Paris ? » -> docs
« Quelle est la fourchette de salaire du grade G3 ? » -> docs
« Qui dirige le département Finance ? » -> docs
« C'est quoi l'intéressement ? » -> docs
« How long is the probation period for a G2 employee? » -> docs
« Can I forward work e-mails to my personal mailbox? » -> docs
« Do I get RTT days? » -> hybrid
« Ai-je droit à des RTT ? » -> hybrid
« Combien de jours de télétravail puis-je faire par semaine ? » -> hybrid
« Quel est le montant ? » -> clarify
« Combien gagne le service ? » -> clarify
« And what about that one? » -> clarify

Réponds uniquement en JSON : {"route": "sql" | "docs" | "hybrid" | "clarify"}"""


def route(question: str) -> dict:
    obj, info = llm.chat_json([{"role": "system", "content": SYSTEM}, {"role": "user", "content": question}],
                              max_tokens=20, temperature=0)
    r = (obj or {}).get("route")
    if r not in ROUTES:
        return {"route": "hybrid", "reason": f"router fallback ({info.get('error') or 'unparsed'})", "latency_ms": info.get("latency_ms")}
    return {"route": r, "reason": "llm", "latency_ms": info.get("latency_ms")}
