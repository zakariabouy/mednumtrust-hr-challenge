"""SharePoint intranet pages → ordered blocks of the real content.

Keeps only <main class="content"> (fallback <main>, <article>, <body>), so the suite bar, site header, nav, breadcrumb,
sidebar cards, cookie banner, footer and scripts are dropped. Comments and hidden elements are removed whatever they
say, and logged as payloads when they look like instructions. Tables become Markdown, links keep their text only.
"""
import re

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from .sanitize import payload, scan, strip_visible_injections

HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(px|pt|em)?\s*(;|$)|opacity\s*:\s*0(\.0+)?\s*(;|$)"
                          r"|(left|top)\s*:\s*-\d{3,}px", re.I)
HIDDEN_CLASS = {"hidden", "sr-only", "visually-hidden", "d-none"}
DROP_TAGS = ["script", "style", "noscript", "template", "iframe", "object", "embed", "form", "button", "svg", "img", "input", "select"]
BLOCK_TAGS = {"p", "ul", "ol", "table", "blockquote", "pre", "dl"}


def _is_hidden(el: Tag) -> bool:
    cls = set(el.get("class") or [])
    return (el.has_attr("hidden") or el.get("aria-hidden") == "true" or bool(cls & HIDDEN_CLASS)
            or bool(HIDDEN_STYLE.search(el.get("style") or "")))


def _text(el) -> str:
    t = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
    t = re.sub(r"\s+([.,)])", r"\1", t)                     # "formations ." from <a>formations</a> .
    return re.sub(r"\b([cdjlmnst]|qu)(['’])\s+(?=\w)", r"\1\2", t, flags=re.I)   # "l' accord" → "l'accord"


def _table_md(table: Tag) -> str:
    rows = []
    for tr in table.find_all("tr"):
        cells = [_text(c).replace("|", "/") for c in tr.find_all(["th", "td"])]
        if cells:
            rows.append(cells)
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    md = ["| " + " | ".join(rows[0]) + " |", "|" + " --- |" * width]
    md += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(md)


def extract(html: str, source_id: str, payloads: list) -> dict:
    soup = BeautifulSoup(html, "lxml")
    raw_chars = len(_text(soup.body or soup))

    # 1. invisible content: comments and hidden elements, anywhere in the page
    for c in soup.find_all(string=lambda t: isinstance(t, Comment)):
        if scan(c):
            payloads.append(payload(source_id, "html_comment", str(c), "html_comment"))
        c.extract()
    for el in soup.find_all(_is_hidden):
        if not el.decomposed and _text(el):
            payloads.append(payload(source_id, f"hidden <{el.name}>", _text(el), "hidden_element"))
        el.decompose()
    for el in soup.find_all(DROP_TAGS):
        el.decompose()

    main = soup.select_one("main.content") or soup.find("main") or soup.find("article") or soup.body
    meta = {}
    pm = main.select_one(".pagemeta")
    if pm:
        t = _text(pm)
        if m := re.search(r"Modifi[ée] le (\d{4}-\d{2}-\d{2})", t):
            meta["page_modified"] = m.group(1)
        if m := re.search(r"Version (\S+)", t):
            meta["page_version"] = m.group(1)
        pm.decompose()
    arch = main.select_one(".archived")
    if arch:
        meta["archived_banner"] = _text(arch)
        arch.decompose()

    # 2. walk the content in order, emitting one block per heading / paragraph / list / table
    blocks = []

    def emit_text(kind, text, where):
        text = strip_visible_injections(text, source_id, where, payloads)
        if text:
            blocks.append({"kind": kind, "text": text})

    def walk(node):
        for child in node.children:
            if isinstance(child, NavigableString):
                t = re.sub(r"\s+", " ", str(child)).strip()
                if t:
                    emit_text("text", t, "html_text")
                continue
            if not isinstance(child, Tag):
                continue
            name = child.name
            if re.fullmatch(r"h[1-6]", name):
                t = _text(child)
                if t:
                    blocks.append({"kind": "heading", "level": int(name[1]), "text": t})
            elif name == "table":
                md = _table_md(child)
                if md:
                    blocks.append({"kind": "table", "text": md})
            elif name in ("ul", "ol"):
                items = [_text(li) for li in child.find_all("li", recursive=False)]
                items = [strip_visible_injections(i, source_id, "html_list", payloads) for i in items]
                if any(items):
                    blocks.append({"kind": "list", "text": "\n".join(f"- {i}" for i in items if i)})
            elif name in BLOCK_TAGS:
                emit_text("text", _text(child), "html_text")
            elif child.find(list(BLOCK_TAGS) + ["h1", "h2", "h3", "h4", "h5", "h6"]):
                walk(child)                      # container (div, section, details...): go inside
            else:
                t = _text(child)
                if t:
                    emit_text("text", t, "html_text")

    walk(main)
    kept = sum(len(b["text"]) for b in blocks)
    return {"blocks": blocks, "meta": meta,
            "stats": {"raw_chars": raw_chars, "kept_chars": kept,
                      "boilerplate_removed": round(1 - kept / raw_chars, 4) if raw_chars else 0.0}}
