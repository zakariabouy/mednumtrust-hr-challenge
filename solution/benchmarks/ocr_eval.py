#!/usr/bin/env python3
"""OCR vs VLM on the scanned agreement: CER / WER against a manual reference (report section 1).

  cd solution && python -m benchmarks.ocr_eval

Reference: benchmarks/datasets/ocr_reference/accord_mutuelle_scan_p{1,2}.txt, transcribed line by line from the page
images (logo left out, text kept exactly as printed: the scan has no accents). Hypotheses: the cached extractions in
artifacts/ingestion/vision/ (Tesseract 5 `fra`, qwen2.5vl:7b). Both sides are normalised the same way: Markdown
syntax removed (#, *, |, table rules), whitespace collapsed. Two variants:
  strict   characters as they are;
  folded   lower case, accents removed: what changes meaning for retrieval and answers.
CER = character edit distance / reference length; WER = word edit distance / reference words.
"""
import re
import unicodedata
from pathlib import Path

from rapidfuzz.distance import Levenshtein

from benchmarks.record import record

HERE = Path(__file__).resolve().parent
REF = HERE / "datasets" / "ocr_reference"
VISION = HERE.parent / "artifacts" / "ingestion" / "vision"
SLUG = "rh_accords_accord_mutuelle_prevoyance_2025_scan"


def clean(text: str) -> str:
    text = re.sub(r"(?m)^\s*\|?\s*-{3,}.*$", " ", text)          # Markdown table rules
    text = re.sub(r"[#*|]", " ", text)
    text = re.sub(r"(?im)^\s*mednum\s+trust\s*$", " ", text)    # logo (not in the reference)
    return re.sub(r"\s+", " ", text).strip()


def fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))


def rates(ref: str, hyp: str) -> tuple[float, float]:
    cer = Levenshtein.distance(ref, hyp) / len(ref)
    wer = Levenshtein.distance(ref.split(), hyp.split()) / len(ref.split())
    return cer, wer


def main():
    rows = []
    for engine in ("tesseract", "vlm"):
        ref_all, hyp_all = [], []
        for page in (1, 2):
            ref_all.append(clean((REF / f"accord_mutuelle_scan_p{page}.txt").read_text(encoding="utf-8")))
            hyp_all.append(clean((VISION / f"{SLUG}_p{page}_{engine}.md").read_text(encoding="utf-8")))
        ref, hyp = " ".join(ref_all), " ".join(hyp_all)
        for variant, f in (("strict", lambda s: s), ("folded", fold)):
            cer, wer = rates(f(ref), f(hyp))
            rows.append((engine, variant, cer, wer))
            print(f"  {engine:<9} {variant:<6} CER {cer:6.1%}   WER {wer:6.1%}")
            record("ingestion", f"ocr_{engine}", "tesseract-5-fra" if engine == "tesseract" else "qwen2.5vl:7b",
                   f"cer_{variant}", round(cer, 4), "scan_reference_2_pages", n=len(f(ref)))
            record("ingestion", f"ocr_{engine}", "tesseract-5-fra" if engine == "tesseract" else "qwen2.5vl:7b",
                   f"wer_{variant}", round(wer, 4), "scan_reference_2_pages", n=len(f(ref).split()))
    print(f"\n  reference: {len(ref)} characters, {len(ref.split())} words over 2 pages")


if __name__ == "__main__":
    main()
