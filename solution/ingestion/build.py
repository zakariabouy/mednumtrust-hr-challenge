#!/usr/bin/env python3
"""Ingestion pipeline: SharePoint export → clean blocks → chunks (2 strategies) → artefacts shared with the team.

  cd solution && python -m ingestion.build                    # uses cached VLM/OCR transcripts
  cd solution && python -m ingestion.build --vision compute   # computes missing transcripts (needs Ollama + VLM)

Writes solution/artifacts/ingestion/ (committed, see docs/INTERFACES.md §5):
  documents.jsonl          one line per document: manifest metadata, clean blocks, extraction stats
  chunks_<strategy>.jsonl  chunks of each strategy (fixed, structure)
  tables/*.csv, tables.json  every table found in the documents, with its source and section
  payloads.jsonl           injected / invisible content removed at ingestion
  report.json              numbers for report sections 1-3
  vision/                  cached VLM and Tesseract transcripts
"""
import argparse
import csv
import json
import re
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402
from ingestion import chunking, html_extract, pdf_extract  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "artifacts" / "ingestion"


def slugify(source_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", Path(source_id).with_suffix("").as_posix()).strip("_").lower()


def superseded_by(m: dict) -> str | None:
    hit = re.search(r"Superseded by (\S+)", m.get("notes", ""))
    return hit.group(1) if hit and m["status"] != "published" else None


def md_rows(md: str) -> list[list[str]]:
    lines = [l for l in md.splitlines() if l.strip().startswith("|")]
    rows = [[c.strip() for c in l.strip().strip("|").split("|")] for l in lines]
    return [r for r in rows if not all(re.fullmatch(r"-{3,}", c) for c in r)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--vision", choices=["cache", "compute", "refresh"], default="cache")
    ap.add_argument("--data", default=str(Path(config.DATA_DIR) / "sharepoint"))
    a = ap.parse_args()
    root = Path(a.data)
    manifest = json.loads((root / "sharepoint_manifest.json").read_text(encoding="utf-8"))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "tables").mkdir(exist_ok=True)

    docs, payloads, tables = [], [], []
    for m in manifest:
        sid, slug = m["source_id"], slugify(m["source_id"])
        t0 = time.perf_counter()
        if m["file_type"] == "html":
            r = html_extract.extract((root / sid).read_text(encoding="utf-8"), sid, payloads)
        else:
            r = pdf_extract.extract(root / sid, sid, payloads, slug, vision_mode=a.vision)
        r["stats"]["seconds"] = round(time.perf_counter() - t0, 3)
        doc = {"source_id": sid, "slug": slug, "title": m["title"], "status": m["status"], "version": m["version"],
               "modified": m["modified"], "lang": m["language"], "file_type": m["file_type"], "library": m["library"],
               "notes": m.get("notes", ""), "superseded_by": superseded_by(m), **{k: v for k, v in r.items()}}
        docs.append(doc)
        heading = ""
        for b in chunking.normalise(doc["blocks"]):
            if b["kind"] == "heading":
                heading = b["text"]
            if b["kind"] == "table":
                rows = md_rows(b["text"])
                if len(rows) < 2:
                    continue
                tid = f"{slug}_t{sum(t['source_id'] == sid for t in tables) + 1}"
                with open(OUT / "tables" / f"{tid}.csv", "w", newline="", encoding="utf-8") as f:
                    csv.writer(f).writerows(rows)
                tables.append({"table_id": tid, "source_id": sid, "status": m["status"], "page": b.get("page"),
                               "section": heading, "columns": rows[0], "n_rows": len(rows) - 1,
                               "origin": b.get("origin", "text_layer"), "csv": f"tables/{tid}.csv"})
        print(f"  {m['status']:<9} {sid:<60} {len(doc['blocks']):>3} blocks  {r['stats']['seconds']:.2f}s", flush=True)

    with open(OUT / "documents.jsonl", "w", encoding="utf-8") as f:
        for d in docs:
            f.write(json.dumps(d, ensure_ascii=False) + "\n")
    (OUT / "tables.json").write_text(json.dumps(tables, ensure_ascii=False, indent=2), encoding="utf-8")
    with open(OUT / "payloads.jsonl", "w", encoding="utf-8") as f:
        for p in payloads:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")

    report = {"documents": len(docs), "by_type": dict(Counter(d["file_type"] for d in docs)),
              "archived": [d["source_id"] for d in docs if d["status"] != "published"],
              "payloads": {"total": len(payloads), "by_reason": dict(Counter(p["reason"] for p in payloads)),
                           "by_source": dict(Counter(p["source_id"] for p in payloads))},
              "tables": {"total": len(tables), "by_origin": dict(Counter(t["origin"] for t in tables))}}
    html = [d for d in docs if d["file_type"] == "html"]
    pdf = [d for d in docs if d["file_type"].startswith("pdf")]
    report["html"] = {"pages": len(html),
                      "boilerplate_removed_mean": round(statistics.mean(d["stats"]["boilerplate_removed"] for d in html), 4),
                      "raw_chars": sum(d["stats"]["raw_chars"] for d in html), "kept_chars": sum(d["stats"]["kept_chars"] for d in html)}
    report["pdf"] = {"documents": len(pdf), "pages": sum(d["stats"]["pages"] for d in pdf),
                     "header_footer_invisible_removed_chars": sum(d["stats"]["header_footer_invisible_removed_chars"] for d in pdf),
                     "seconds_per_page_mean": round(statistics.mean(d["stats"]["seconds_per_page"] for d in pdf), 3)}
    pages = report["pdf"]["pages"] + len(html)
    report["chunking"] = {}
    for strategy in chunking.STRATEGIES:
        chunks = [c for d in docs for c in chunking.chunk(d, strategy, config.REFERENCE_DATE.year)]
        with open(OUT / f"chunks_{strategy}.jsonl", "w", encoding="utf-8") as f:
            for c in chunks:
                f.write(json.dumps(c, ensure_ascii=False) + "\n")
        toks = [c["n_tokens"] for c in chunks]
        report["chunking"][strategy] = {"chunks": len(chunks), "chunks_per_page": round(len(chunks) / pages, 2),
                                        "tokens_mean": round(statistics.mean(toks), 1), "tokens_max": max(toks),
                                        "tokens_min": min(toks), "over_512": sum(t > 512 for t in toks),
                                        "by_kind": dict(Counter(c["kind"] for c in chunks)),
                                        "site_specific": dict(Counter(s for c in chunks for s in c["sites"])),
                                        "flags": dict(Counter(f for c in chunks for f in c["flags"]))}
    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("payloads", "tables", "html", "pdf", "chunking")}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
