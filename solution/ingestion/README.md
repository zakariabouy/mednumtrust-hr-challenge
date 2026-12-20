# ingestion

SharePoint export (`data/sharepoint/`) → clean blocks → chunks (2 strategies) → `docs` schema in Postgres.
Owner: Adam. Feeds report sections 1 (PDF), 2 (HTML), 3 (chunking).

```bash
cd solution
python -m ingestion.build                       # extract + chunk, uses the cached VLM/OCR transcripts
python -m ingestion.build --vision compute      # recompute missing transcripts (Ollama + qwen2.5vl:7b)
python -m ingestion.load --export               # applies schema.sql, loads chunks, embeds (EMBEDDING_MODEL), writes the seed
python -m ingestion.load --models bge-m3,intfloat/multilingual-e5-base   # several models side by side
```

The artefacts and the `bge-m3` embedding seed are committed, so the jury's machine needs no VLM and no re-embedding:
loading them from `db.bootstrap` on a fresh `docker compose up` is proposed in a separate PR (Zakaria's file).

| File | Role |
|---|---|
| `sanitize.py` | Injection patterns (FR/EN), payload log, removal of instruction-like sentences in visible text |
| `html_extract.py` | Keeps `<main class="content">`; drops comments, hidden elements, scripts, nav, cookie banner, footer; tables → Markdown |
| `pdf_extract.py` | Header/footer bands, invisible spans (white, < 4 pt, off-page), tables via `find_tables`, headings by font size |
| `vision.py` | Scanned pages and big images: VLM (used) and Tesseract (comparison), both cached in `artifacts/ingestion/vision/` |
| `chunking.py` | `fixed` (300 tokens, 50 overlap) and `structure` (section-aware, path prefix, ≤ 480 tokens, tables kept whole) |
| `build.py`, `load.py`, `schema.sql` | Pipeline, Postgres loader, `docs` schema (with the `docs.current_chunks` view: published only) |

## Outputs (`solution/artifacts/ingestion/`, shared with Zakaria, see `docs/INTERFACES.md` §5)

`documents.jsonl`, `chunks_fixed.jsonl`, `chunks_structure.jsonl`, `tables/*.csv` + `tables.json`, `payloads.jsonl`,
`report.json`, `embeddings_bge_m3.jsonl`, `vision/*.md`.

Chunk fields: `chunk_id, source_id, strategy, seq, kind (text/table/qa), context, section, locator, page, text,
n_tokens, title, status, version, modified, lang, file_type, sites, flags, superseded_by`.
`sites`: site-specific rule (Tunis, Lyon…), empty = every site: boost, never filter. `flags`: `future_effective`,
`self_correcting`. Every trap and how it is handled: `docs/research/data-traps.md`. Embed `context + "\n\n" + text`; for e5 models prefix
`passage: ` (and `query: ` on the question side).

## First numbers (19 Dec, `report.json`)

| What | Result |
|---|---|
| Documents | 16 (5 PDF, 1 scan, 1 image PDF, 9 HTML), 1 archived (`politique-teletravail-v2.html`) |
| Injected payloads removed | 3/3 known: hidden `div` and HTML comment (IT charter), white 1 pt text (expenses PDF). 0 false positives on the corpus |
| HTML boilerplate removed | 47 % of the page text (13,961 → 8,054 chars) |
| PDF header/footer/invisible text removed | 1,528 chars over 11 pages |
| Tables extracted | 9 (8 from the text layer, 1 from the scan by the VLM) |
| Extraction time | text PDF ≈ 0.1 s/page, Tesseract ≈ 0.8 s/page, VLM ≈ 15 s/page (once, then cached) |
| Scan, OCR vs VLM | Tesseract misses the Article 2 contributions table entirely; the VLM recovers it. CER/WER on a hand-typed sample: to do |
| Org chart (image) | VLM: 10/10 department heads + the 5 committees; Tesseract reads the text but loses the layout and one e-mail |
| Chunks | `fixed`: 31 (mean 229 tokens). `structure`: 65 (mean 91, max 465, 9 FAQ answers, tables kept whole) |

## Known points for retrieval (next step)

- The archived v2 page outranks v3 on "plafond mensuel de l'indemnité de télétravail": search `docs.current_chunks`.
- French stemming splits "plafond" / "plafonnée": build the full-text query with OR (`|`), not AND.
