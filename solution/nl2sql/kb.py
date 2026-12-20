"""In-memory view of the NL2SQL knowledge base stored in schema kb. The base is small (tens of examples, 14
tables), so similarities are computed with numpy on vectors loaded once; `reload()` after training or feedback."""
import threading
from dataclasses import dataclass, field

import numpy as np

import config
from core import db

RESTRICTED = {"employee_private", "app_config"}
# Reference columns whose full value list goes into the SQL prompt. Without it the model guessed names it had never
# seen ("Siège Tunis" for "Centre Tunis": model lab, report Appendix G; H-SQL-07, §14.1). Reference data only, never a
# column about a person; read through the chatbot's own read-only path. Sites only: listing every department made
# the model add zero rows to per-department counts (dev SQL-014 lost), and departments were not a measured gap.
VALUE_COLUMNS = (("sites", "name"), ("sites", "city"))
_lock = threading.Lock()
_cache = None


@dataclass
class KB:
    examples: dict = field(default_factory=dict)        # id -> dict
    tables: dict = field(default_factory=dict)          # name -> {doc, entities, strong_entities}
    rules: list = field(default_factory=list)           # [{rule_id, text, tables}]
    entity_map: dict = field(default_factory=dict)      # entity -> [(table, strength, support)]
    thresholds: dict = field(default_factory=dict)
    emb: dict = field(default_factory=dict)             # (owner_type, kind) -> (ids list, matrix, texts)
    values: dict = field(default_factory=dict)          # (table, column) -> distinct values, for VALUE_COLUMNS

    @property
    def ready(self) -> bool:
        return bool(self.examples) and bool(self.tables) and bool(self.emb)

    def matrix(self, owner_type: str, kinds: tuple[str, ...]):
        ids, mats = [], []
        for k in kinds:
            if (owner_type, k) in self.emb:
                i, m, _ = self.emb[(owner_type, k)]
                ids += i
                mats.append(m)
        return (ids, np.vstack(mats)) if mats else ([], np.zeros((0, 1), dtype=np.float32))


def _load() -> KB:
    kb = KB()
    model = config.EMBEDDING_MODEL
    rows = db.app_execute("SELECT example_id, question, sql_text, normalized, entities, main_clause, details, sources, "
                          "operations, paraphrases, origin FROM kb.examples WHERE active", fetch=True) or []
    for r in rows:
        kb.examples[str(r[0])] = dict(example_id=str(r[0]), question=r[1], sql=r[2], normalized=r[3], entities=r[4] or [],
                                      main_clause=r[5], details=r[6] or {}, sources=r[7] or {}, operations=r[8] or [],
                                      paraphrases=r[9] or [], origin=r[10])
    for name, doc, ents, strong in db.app_execute("SELECT name, doc, entities, strong_entities FROM kb.table_docs", fetch=True) or []:
        if name not in RESTRICTED:
            kb.tables[name] = dict(doc=doc, entities=ents or {}, strong_entities=strong or [])
    kb.rules = [dict(rule_id=a, text=b, tables=c or [], origin=d) for a, b, c, d in
                db.app_execute("SELECT rule_id, text, tables, origin FROM kb.rules WHERE active ORDER BY rule_id", fetch=True) or []]
    for ent, table, strength, support in db.app_execute("SELECT entity, table_name, strength, support FROM kb.entity_map", fetch=True) or []:
        kb.entity_map.setdefault(ent, []).append((table, strength, support))
    kb.thresholds = dict(db.app_execute("SELECT key, value FROM kb.calibration WHERE model = %s", (model,), fetch=True) or [])
    groups = {}
    for ot, oid, kind, text, vec in db.app_execute(
            "SELECT owner_type, owner_id, kind, text, vec FROM kb.embeddings WHERE model = %s ORDER BY owner_type, owner_id, kind, seq",
            (model,), fetch=True) or []:
        if ot == "example" and oid not in kb.examples:
            continue
        if ot == "table" and oid not in kb.tables:
            continue
        g = groups.setdefault((ot, kind), ([], [], []))
        g[0].append(oid)
        g[1].append(vec)
        g[2].append(text)
    kb.emb = {k: (ids, np.asarray(vecs, dtype=np.float32), texts) for k, (ids, vecs, texts) in groups.items()}
    kb.values = _reference_values()
    return kb


def _reference_values() -> dict:
    """Distinct values of VALUE_COLUMNS. Reference tables carry no row rule, so any role sees the same list; a failure
    only leaves the prompt as it was before."""
    out = {}
    for table, col in VALUE_COLUMNS:
        r = db.user_query(f"SELECT DISTINCT {col} FROM {table} ORDER BY 1", {"employee_id": 0, "role": "employee"})
        if not r.get("error") and r["rows"]:
            out[(table, col)] = [row[0] for row in r["rows"] if row[0] is not None]
    return out


def get() -> KB:
    global _cache
    with _lock:
        if _cache is None:
            _cache = _load()
        return _cache


def reload() -> KB:
    global _cache
    with _lock:
        _cache = _load()
        return _cache
