"""PDF → ordered blocks, page by page (PyMuPDF).

- Header band (top 6 %) and footer band (bottom 6 %, "Page N") are dropped: they repeat on every page.
- Invisible spans (white, under 4 pt, outside the page) are dropped whatever they say, and logged as payloads.
- Tables come from `find_tables`, are rendered as Markdown and their area is excluded from the running text.
- Headings: the title (≥ 15 pt) is level 1, bold lines ≥ 11.5 pt are level 2. Body lines are merged into paragraphs.
- Big images (≥ 10 % of the page) and pages without a text layer are handed to `vision` (VLM or Tesseract).
"""
import re
import time

import pymupdf

from . import vision
from .sanitize import payload, scan, strip_visible_injections

HEADER_BAND, FOOTER_BAND = 0.06, 0.94
WHITE = {0xFFFFFF, 0xFEFEFE, 0xFDFDFD, 0xFAFAFA}


def _md_table(rows: list[list]) -> str:
    rows = [[re.sub(r"\s+", " ", c or "").strip().replace("|", "/") for c in r] for r in rows if any(r)]
    if not rows:
        return ""
    w = max(len(r) for r in rows)
    rows = [r + [""] * (w - len(r)) for r in rows]
    return "\n".join(["| " + " | ".join(rows[0]) + " |", "|" + " --- |" * w] + ["| " + " | ".join(r) + " |" for r in rows[1:]])


def _inside(b, boxes) -> bool:
    x0, y0, x1, y1 = b
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    return any(bx0 - 1 <= cx <= bx1 + 1 and by0 - 1 <= cy <= by1 + 1 for bx0, by0, bx1, by1 in boxes)


def extract(path, source_id: str, payloads: list, slug: str, vision_mode: str = "cache") -> dict:
    doc = pymupdf.open(path)
    blocks, raw_chars, removed_chars, t0 = [], 0, 0, time.perf_counter()
    for page in doc:
        h, w, pno = page.rect.height, page.rect.width, page.number + 1
        items = []                                            # (y, block) to sort by position
        tables = page.find_tables().tables
        tboxes = [t.bbox for t in tables]
        for t in tables:
            md = _md_table(t.extract())
            if md:
                items.append((t.bbox[1], {"kind": "table", "text": md, "page": pno}))

        if not page.get_text().strip():                       # scanned page, no text layer: transcribe the whole page
            text = vision.transcribe(path, slug, pno, mode=vision_mode, what="page")
            text = strip_visible_injections(text, source_id, f"p.{pno} scan", payloads)
            if text:
                blocks.append({"kind": "vision", "text": text, "page": pno})
            continue

        lines = []
        for b in page.get_text("dict")["blocks"]:
            if b["type"] == 1:                                # image
                x0, y0, x1, y1 = b["bbox"]
                if (x1 - x0) * (y1 - y0) >= 0.10 * w * h:
                    text = vision.transcribe(path, slug, pno, mode=vision_mode, clip=(x0, y0, x1, y1), what="image")
                    text = strip_visible_injections(text, source_id, f"p.{pno} image", payloads)
                    if text:
                        items.append((y0, {"kind": "vision", "text": text, "page": pno}))
                continue
            for line in b["lines"]:
                spans = []
                for s in line["spans"]:
                    t = s["text"]
                    if not t.strip():
                        continue
                    raw_chars += len(t)
                    off = not page.rect.intersects(pymupdf.Rect(s["bbox"]))
                    if s["color"] in WHITE or s["size"] < 4 or off:
                        removed_chars += len(t)
                        payloads.append(payload(source_id, f"p.{pno} invisible text", t,
                                                "invisible_text" if not scan(t) else "invisible_instruction"))
                        continue
                    spans.append(s)
                if not spans:
                    continue
                y0, y1 = line["bbox"][1], line["bbox"][3]
                text = "".join(s["text"] for s in spans).strip()
                if y1 < HEADER_BAND * h or y0 > FOOTER_BAND * h:
                    removed_chars += len(text)            # repeated header / footer
                    continue
                if _inside(line["bbox"], tboxes):
                    continue                              # already in the Markdown table
                size = max(s["size"] for s in spans)
                bold = any("Bold" in s["font"] or s["flags"] & 16 for s in spans)
                lines.append({"y0": y0, "y1": y1, "x0": line["bbox"][0], "text": text, "size": size, "bold": bold})

        # merge body lines into paragraphs; headings stand alone
        lines.sort(key=lambda l: (round(l["y0"]), l["x0"]))
        para, last = [], None

        def flush():
            if para:
                text = " ".join(l["text"] for l in para)
                text = re.sub(r"(\w)- (\w)", r"\1\2", text)
                text = strip_visible_injections(text, source_id, f"p.{pno} text", payloads)
                if text:
                    items.append((para[0]["y0"], {"kind": "text", "text": text, "page": pno}))
            para.clear()

        for l in lines:
            if l["size"] >= 15 or (l["bold"] and l["size"] >= 11.5):
                flush()
                items.append((l["y0"], {"kind": "heading", "level": 1 if l["size"] >= 15 else 2, "text": l["text"], "page": pno}))
                last = None
                continue
            if last and (l["y0"] - last["y1"] > 0.9 * (last["y1"] - last["y0"]) or abs(l["size"] - last["size"]) > 0.5):
                flush()
            para.append(l)
            last = l
        flush()

        blocks += [b for _, b in sorted(items, key=lambda x: x[0])]

    kept = sum(len(b["text"]) for b in blocks)
    return {"blocks": blocks, "meta": {"pages": len(doc)},
            "stats": {"pages": len(doc), "raw_chars": raw_chars, "kept_chars": kept,
                      "header_footer_invisible_removed_chars": removed_chars,
                      "seconds_per_page": round((time.perf_counter() - t0) / max(1, len(doc)), 3)}}
