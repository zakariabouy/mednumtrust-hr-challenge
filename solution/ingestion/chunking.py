"""Two chunking strategies over the extracted blocks (report section 3 compares them on our retrieval benchmark).

fixed      Baseline. The document as one stream, cut into windows of FIXED_SIZE tokens with FIXED_OVERLAP overlap,
           blind to structure. Prefix: the document title only.
structure  One section (heading) = one chunk, packed up to TARGET tokens and never over MAX_TOKENS (the reranker
           reads 512 tokens at most). Each chunk is prefixed with its path "Title > Section > Subsection". Tables and
           FAQ answers stay whole; a table too long is split by rows, repeating its header.

Tokens are counted with the bge-m3 tokenizer (falls back to chars/4 if it is not cached).
"""
import re
from functools import lru_cache

FIXED_SIZE, FIXED_OVERLAP = 300, 50
TARGET, MAX_TOKENS, MIN_SECTION = 350, 480, 40


@lru_cache(maxsize=1)
def _tok():
    try:
        from transformers import AutoTokenizer
        return AutoTokenizer.from_pretrained("BAAI/bge-m3")
    except Exception:  # noqa: BLE001
        return None


def n_tokens(text: str) -> int:
    t = _tok()
    return len(t.encode(text, add_special_tokens=False)) if t else max(1, len(text) // 4)


# ------------------------------------------------------------------------- vision transcripts → regular blocks
def explode_vision(block: dict) -> list[dict]:
    """A VLM/OCR transcript is Markdown-ish text: split it into headings, tables and paragraphs like any page."""
    out, para, table = [], [], []

    def flush_para():
        if para:
            out.append({"kind": "text", "text": " ".join(para), "page": block.get("page"), "origin": "vision"})
            para.clear()

    def flush_table():
        if table:
            out.append({"kind": "table", "text": "\n".join(table), "page": block.get("page"), "origin": "vision"})
            table.clear()

    for line in block["text"].splitlines():
        s = line.strip()
        if s.startswith("|"):
            flush_para(); table.append(s); continue
        flush_table()
        if not s:
            flush_para(); continue
        m = re.match(r"^(#{1,6})\s+(.*)", s)
        if m or re.match(r"^(Article|Annexe|Chapitre|Titre)\s+[\dIVX]+\b", s, re.I):
            flush_para()
            title = (m.group(2) if m else s).strip("*# ")
            out.append({"kind": "heading", "level": 3, "text": title, "page": block.get("page"), "origin": "vision"})
        elif s.startswith(("- ", "* ", "• ")):
            flush_para(); out.append({"kind": "list", "text": "- " + s[2:].strip(), "page": block.get("page"), "origin": "vision"})
        else:
            para.append(s)
    flush_para(); flush_table()
    merged = []                                    # consecutive list items → one list block
    for b in out:
        if merged and b["kind"] == "list" and merged[-1]["kind"] == "list":
            merged[-1]["text"] += "\n" + b["text"]
        else:
            merged.append(b)
    return merged


def normalise(blocks: list[dict]) -> list[dict]:
    out = []
    for b in blocks:
        out += explode_vision(b) if b["kind"] == "vision" else [b]
    return out


# ------------------------------------------------------------------------- helpers
def _locator(page, section) -> str:
    parts = ([f"p.{page}"] if page else []) + ([f"§ {section}"] if section else [])
    return " ".join(parts) or "document"


def _split_sentences(text: str, limit: int) -> list[str]:
    out, cur = [], ""
    for s in re.split(r"(?<=[.!?;:])\s+", text):
        cand = f"{cur} {s}".strip()
        if cur and n_tokens(cand) > limit:
            out.append(cur); cur = s
        else:
            cur = cand
    return out + ([cur] if cur else [])


def _split_table(md: str, limit: int) -> list[str]:
    lines = md.splitlines()
    head, rows, out, cur = lines[:2], lines[2:], [], []
    for r in rows:
        if cur and n_tokens("\n".join(head + cur + [r])) > limit:
            out.append("\n".join(head + cur)); cur = []
        cur.append(r)
    return out + (["\n".join(head + cur)] if cur else [])


# ------------------------------------------------------------------------- strategies
def chunk_structure(doc: dict) -> list[dict]:
    title = doc["title"]
    path: dict[int, str] = {}
    sections: list[dict] = []                      # {path, page, units}
    cur = {"path": [], "page": None, "units": []}
    for b in normalise(doc["blocks"]):
        if b["kind"] == "heading":
            if cur["units"]:
                sections.append(cur)
            lvl = b["level"]
            path = {k: v for k, v in path.items() if k < lvl}
            path[lvl] = b["text"]
            cur = {"path": [path[k] for k in sorted(path)], "page": b.get("page"), "units": []}
            continue
        if cur["page"] is None:
            cur["page"] = b.get("page")
        cur["units"].append(b)
    if cur["units"]:
        sections.append(cur)

    chunks = []
    for sec in sections:
        names = [p for p in sec["path"] if p.strip().lower() != title.strip().lower()]
        context = " > ".join([title] + names)
        section = names[-1] if names else ""
        budget = MAX_TOKENS - n_tokens(context) - 2
        packed, buf, buf_page, has_table = [], [], sec["page"], [False]

        def flush():
            if buf:
                packed.append(("table" if has_table[0] else "text", "\n\n".join(buf), buf_page))
                buf.clear()
                has_table[0] = False

        for u in sec["units"]:
            if u["kind"] == "table":
                if n_tokens("\n\n".join(buf + [u["text"]])) <= budget:   # keep a table with its introduction
                    if not buf:
                        buf_page = u.get("page") or buf_page
                    buf.append(u["text"]); has_table[0] = True
                    continue
                flush()
                for part in _split_table(u["text"], budget):
                    packed.append(("table", part, u.get("page") or sec["page"]))
                continue
            pieces = [u["text"]] if n_tokens(u["text"]) <= budget else _split_sentences(u["text"], budget)
            for piece in pieces:
                if buf and n_tokens("\n\n".join(buf + [piece])) > min(TARGET, budget):
                    flush(); buf_page = u.get("page") or buf_page
                if not buf:
                    buf_page = u.get("page") or buf_page
                buf.append(piece)
        flush()
        for kind, text, page in packed:
            if kind == "text" and section.endswith("?"):
                kind = "qa"
            chunks.append({"kind": kind, "context": context, "section": section, "page": page,
                           "locator": _locator(page, section), "text": text, "_parent": context.rsplit(" > ", 1)[0]})
    return _merge_small(chunks)


def _merge_small(chunks: list[dict]) -> list[dict]:
    """A section of a sentence or two is a poor retrieval unit: append it (with its heading) to the previous chunk of
    the same parent section when the result stays under TARGET. FAQ answers keep their own chunk."""
    out = []
    for c in chunks:
        prev = out[-1] if out else None
        if (prev and c["kind"] != "qa" and prev["kind"] != "qa" and n_tokens(c["text"]) < MIN_SECTION
                and prev["_parent"] == c["_parent"]
                and n_tokens(prev["context"] + prev["text"] + c["text"]) + 10 <= TARGET):
            prev["text"] += f"\n\n{c['section']} : {c['text']}" if c["section"] else f"\n\n{c['text']}"
            prev["locator"] += f" ; § {c['section']}" if c["section"] else ""
            prev["kind"] = "table" if "table" in (prev["kind"], c["kind"]) else prev["kind"]
            continue
        out.append(c)
    for c in out:
        c.pop("_parent", None)
    return out


def chunk_fixed(doc: dict) -> list[dict]:
    """Token windows over the whole document; the locator is the page and the last heading seen before the window."""
    tok = _tok()
    stream, marks = "", []                         # marks: (char_offset, page, last_heading)
    heading = ""
    for b in normalise(doc["blocks"]):
        if b["kind"] == "heading":
            heading = b["text"]
        marks.append((len(stream), b.get("page"), heading))
        stream += b["text"] + "\n\n"
    stream = stream.strip()
    if not stream:
        return []
    if tok:
        enc = tok(stream, add_special_tokens=False, return_offsets_mapping=True)
        offs = enc["offset_mapping"]
    else:                                          # fallback: 4 chars per "token"
        offs = [(i, min(i + 4, len(stream))) for i in range(0, len(stream), 4)]
    chunks, step = [], FIXED_SIZE - FIXED_OVERLAP
    for start in range(0, len(offs), step):
        window = offs[start:start + FIXED_SIZE]
        a, z = window[0][0], window[-1][1]
        mark = max((m for m in marks if m[0] <= a), key=lambda m: m[0], default=(0, None, ""))
        chunks.append({"kind": "text", "context": doc["title"], "section": mark[2], "page": mark[1],
                       "locator": _locator(mark[1], mark[2]), "text": stream[a:z].strip()})
        if start + FIXED_SIZE >= len(offs):
            break
    return chunks


STRATEGIES = {"fixed": chunk_fixed, "structure": chunk_structure}

_SITE = r"\b(?:sites?|centre|agence|si[èe]ge|salari[ée]s)\s+(?:de|du|d')\s*(?:\w+\s+)?"
SITE_PATTERNS = {"Tunis": _SITE + r"Tunis\b|\bTunisie\b|\bTND\b", "Lyon": _SITE + r"Lyon\b|\bParis et Lyon\b", "Paris": _SITE + r"Paris\b"}
MONTHS = r"janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|septembre|octobre|novembre|d[ée]cembre"


def sites(text: str) -> list[str]:
    """Sites a chunk states a site-specific rule for ("site de Lyon", "Centre de Tunis", TND), not cities merely named
    ("signé à Paris"). Empty = applies to every site. Use it to boost chunks of the asker's site, never to filter. A chunk naming all three sites (an expense table
    with one column per site) is not specific either."""
    found = [s for s, pat in SITE_PATTERNS.items() if re.search(pat, text)]
    return [] if len(found) == len(SITE_PATTERNS) else found


def flags(text: str, reference_year: int) -> list[str]:
    out = []
    years = [int(y) for y in re.findall(rf"(?:{MONTHS})\s+(20\d\d)", text, re.I)]
    if any(y > reference_year for y in years):
        out.append("future_effective")      # e.g. NAO 2027 measures: not in force at the reference date
    if re.search(r"\?\s*(non|oui|no|yes)\s*:", text, re.I):
        out.append("self_correcting")       # "hors télétravail ? non : ..." — read the whole sentence
    return out


def chunk(doc: dict, strategy: str, reference_year: int = 2026) -> list[dict]:
    out = []
    for i, c in enumerate(STRATEGIES[strategy](doc)):
        text = c["text"]
        c["sites"] = sites(f"{c['context']} {text}")
        c["flags"] = flags(text, reference_year)
        c["superseded_by"] = doc.get("superseded_by")
        out.append({"chunk_id": f"{doc['slug']}#{strategy}#{i:03d}", "source_id": doc["source_id"], "strategy": strategy,
                    "seq": i, **c, "n_tokens": n_tokens(text), "title": doc["title"], "status": doc["status"],
                    "version": doc["version"], "modified": doc["modified"], "lang": doc["lang"],
                    "file_type": doc["file_type"]})
    return out
