"""Text from images: the scanned agreement (no text layer) and the org chart (content inside an image).

Two engines, both cached as files in artifacts/ingestion/vision/ and committed, so a rebuild (and the jury's machine)
never needs the VLM:
  vlm        qwen2.5vl:7b through core.models.get_vlm (keeps tables, restores layout). Used for the chunks.
  tesseract  Tesseract 5 French, 300 dpi. Kept for the OCR-vs-VLM comparison of report section 1.

mode = "cache"   : use cached transcripts only (missing → empty, with a warning)
       "compute" : compute what is missing
       "refresh" : recompute everything
"""
import io
import sys
from pathlib import Path

import pymupdf

CACHE = Path(__file__).resolve().parents[1] / "artifacts" / "ingestion" / "vision"
ENGINE = "vlm"          # engine whose transcript goes into the chunks

PROMPTS = {
    "page": ("Transcris fidèlement tout le texte de ce document scanné, dans l'ordre de lecture. "
             "Reproduis les tableaux en Markdown. Garde les titres d'articles sur leur propre ligne. "
             "N'ajoute rien, ne résume pas, ne corrige pas les chiffres."),
    "image": ("Cette image est extraite d'un document d'entreprise (organigramme ou schéma). Transcris son contenu une "
              "seule fois, en listes Markdown : chaque entité avec la personne qui la dirige, puis chaque comité ou "
              "instance avec toutes les informations écrites sous son nom, puis les phrases de texte libre. Recopie "
              "uniquement ce qui est écrit dans l'image : aucune entrée, aucun nom, aucun espace réservé inventé."),
}


def _render(path, pno: int, clip=None, dpi: int = 150) -> bytes:
    page = pymupdf.open(path)[pno - 1]
    return page.get_pixmap(dpi=dpi, clip=pymupdf.Rect(clip) if clip else None).tobytes("png")


def _tesseract(png: bytes) -> str:
    import pytesseract
    from PIL import Image
    return pytesseract.image_to_string(Image.open(io.BytesIO(png)), lang="fra")


def _vlm(png: bytes, what: str) -> str:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core.models import get_vlm
    return get_vlm().describe(png, PROMPTS[what], max_tokens=2500)


def cache_path(slug: str, pno: int, engine: str) -> Path:
    return CACHE / f"{slug}_p{pno}_{engine}.md"


def transcribe(path, slug: str, pno: int, mode: str = "cache", clip=None, what: str = "page") -> str:
    """Transcript used in the chunks (ENGINE). In compute/refresh mode, also fills the comparison engine."""
    CACHE.mkdir(parents=True, exist_ok=True)
    for engine in ("vlm", "tesseract"):
        f = cache_path(slug, pno, engine)
        if mode == "refresh" or (mode == "compute" and not f.exists()):
            png = _render(path, pno, clip, dpi=300 if engine == "tesseract" else 150)
            text = _tesseract(png) if engine == "tesseract" else _vlm(png, what)
            f.write_text(text.strip() + "\n", encoding="utf-8")
            print(f"    vision {engine:<9} {f.name} ({len(text)} chars)", flush=True)
    f = cache_path(slug, pno, ENGINE)
    if not f.exists():
        print(f"    WARNING no {ENGINE} transcript for {slug} p.{pno}: run `python -m ingestion.build --vision compute`")
        return ""
    return f.read_text(encoding="utf-8").strip()
