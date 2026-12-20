#!/usr/bin/env python3
"""Table extraction: cell-level accuracy and coverage against a manual reference (report sections 1 and 4).

  cd solution && python -m benchmarks.table_eval

Reference: benchmarks/datasets/table_reference/*.csv, one per table in the corpus, checked cell by cell against the
rendered PDF pages (19 Dec) and, for the HTML catalogue, against the HTML source. The corpus has 9 tables (8 in PDFs,
of which 1 in the scan, and 1 in HTML); the org chart is a diagram, not a table. A cell is correct when its text is
identical after whitespace normalisation; a missing table counts all its cells as wrong.
"""
import csv
import re
from pathlib import Path

from benchmarks.record import record

HERE = Path(__file__).resolve().parent
REF = HERE / "datasets" / "table_reference"
EXT = HERE.parent / "artifacts" / "ingestion" / "tables"


def read(p: Path) -> list[list[str]]:
    return [[re.sub(r"\s+", " ", c).strip() for c in row] for row in csv.reader(open(p, encoding="utf-8"))]


def main():
    tot = ok = found = 0
    per_origin = {}
    for ref_f in sorted(REF.glob("*.csv")):
        ref = read(ref_f)
        n = sum(len(r) for r in ref)
        ext_f = EXT / ref_f.name
        ext = read(ext_f) if ext_f.exists() else []
        found += ext_f.exists()
        good = sum(a == b for ra, rb in zip(ref, ext) for a, b in zip(ra, rb))
        origin = "vision" if "scan" in ref_f.name else "text_layer"
        o = per_origin.setdefault(origin, [0, 0]); o[0] += good; o[1] += n
        tot, ok = tot + n, ok + good
        print(f"  {ref_f.stem:<58} {good:>3}/{n:<3} {'' if good == n else 'diff'}")
    print(f"\n  tables found {found}/{len(list(REF.glob('*.csv')))}   cells {ok}/{tot} = {ok / tot:.1%}")
    for origin, (g, n) in per_origin.items():
        print(f"  {origin:<11} {g}/{n} = {g / n:.1%}")
        record("ingestion", f"tables_{origin}", "pymupdf.find_tables" if origin == "text_layer" else "qwen2.5vl:7b",
               "cell_accuracy", round(g / n, 4), "table_reference_9", n=n)
    record("ingestion", "tables", "pymupdf+qwen2.5vl", "cell_accuracy", round(ok / tot, 4), "table_reference_9", n=tot)
    record("ingestion", "tables", "pymupdf+qwen2.5vl", "table_coverage", round(found / len(list(REF.glob('*.csv'))), 4),
           "table_reference_9", n=len(list(REF.glob("*.csv"))))


if __name__ == "__main__":
    main()
