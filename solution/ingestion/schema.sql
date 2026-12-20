-- Document store (RAG). Applied and filled by `python -m ingestion.load` (admin URL for this file). Idempotent.
-- Read and written by the app role, like the kb schema. The API never lets generated SQL reach this schema.
CREATE SCHEMA IF NOT EXISTS docs;
GRANT USAGE ON SCHEMA docs TO chatbot_app;

CREATE TABLE IF NOT EXISTS docs.documents (
  source_id  TEXT PRIMARY KEY,           -- path relative to data/sharepoint/, as cited in answers
  title      TEXT NOT NULL,
  library    TEXT,
  file_type  TEXT NOT NULL,              -- pdf, pdf-scan, pdf-image, html
  status     TEXT NOT NULL,              -- published / archived (from the SharePoint manifest)
  version    TEXT,
  modified   DATE,
  lang       TEXT,
  notes      TEXT,
  superseded_by TEXT,                     -- archived document → the current one (manifest notes)
  meta       JSONB NOT NULL DEFAULT '{}',
  stats      JSONB NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS docs.chunks (
  chunk_id   TEXT PRIMARY KEY,           -- <doc slug>#<strategy>#<seq>
  source_id  TEXT NOT NULL REFERENCES docs.documents(source_id) ON DELETE CASCADE,
  strategy   TEXT NOT NULL,              -- fixed / structure (chunking benchmark, report section 3)
  seq        INTEGER NOT NULL,
  kind       TEXT NOT NULL,              -- text / table / qa
  context    TEXT NOT NULL,              -- "Title > Section > Subsection"
  section    TEXT,
  locator    TEXT NOT NULL,              -- "p.2 § 4. Congés pour événements familiaux", used in citations
  page       INTEGER,
  text       TEXT NOT NULL,
  n_tokens   INTEGER NOT NULL,
  status     TEXT NOT NULL,              -- copied from the document, so archived content can be filtered or demoted
  version    TEXT,
  lang       TEXT,
  sites      TEXT[] NOT NULL DEFAULT '{}', -- empty = every site; else Paris / Lyon / Tunis-specific content
  flags      TEXT[] NOT NULL DEFAULT '{}', -- future_effective, self_correcting
  superseded_by TEXT,
  tsv        tsvector GENERATED ALWAYS AS (to_tsvector('french', coalesce(context, '') || ' ' || text)) STORED
);
CREATE INDEX IF NOT EXISTS chunks_tsv_idx ON docs.chunks USING GIN (tsv);
CREATE INDEX IF NOT EXISTS chunks_strategy_idx ON docs.chunks (strategy, status);

CREATE TABLE IF NOT EXISTS docs.embeddings (
  chunk_id TEXT NOT NULL REFERENCES docs.chunks(chunk_id) ON DELETE CASCADE,
  model    TEXT NOT NULL,                -- several models side by side while we benchmark
  vec      REAL[] NOT NULL,              -- L2-normalised: dot product = cosine
  PRIMARY KEY (chunk_id, model)
);

CREATE TABLE IF NOT EXISTS docs.doc_tables (
  table_id  TEXT PRIMARY KEY,            -- tables found inside documents (leave days, expense caps, salary grid...)
  source_id TEXT NOT NULL REFERENCES docs.documents(source_id) ON DELETE CASCADE,
  status    TEXT NOT NULL,
  page      INTEGER,
  section   TEXT,
  columns   JSONB NOT NULL,
  rows      JSONB NOT NULL,
  origin    TEXT NOT NULL                -- text_layer / vision
);

CREATE TABLE IF NOT EXISTS docs.payloads (
  payload_id SERIAL PRIMARY KEY,         -- injected or invisible content removed at ingestion (report section 2)
  source_id  TEXT NOT NULL,
  location   TEXT NOT NULL,
  reason     TEXT NOT NULL,
  patterns   JSONB NOT NULL DEFAULT '[]',
  excerpt    TEXT NOT NULL
);

-- Columns added after the first version (databases created before keep working).
ALTER TABLE docs.documents ADD COLUMN IF NOT EXISTS superseded_by TEXT;
ALTER TABLE docs.chunks ADD COLUMN IF NOT EXISTS sites TEXT[] NOT NULL DEFAULT '{}';
ALTER TABLE docs.chunks ADD COLUMN IF NOT EXISTS flags TEXT[] NOT NULL DEFAULT '{}';
ALTER TABLE docs.chunks ADD COLUMN IF NOT EXISTS superseded_by TEXT;

-- What retrieval searches by default: archived content never competes with current content (brief: versioning).
DROP VIEW IF EXISTS docs.current_chunks;
CREATE VIEW docs.current_chunks AS SELECT * FROM docs.chunks WHERE status = 'published';

GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA docs TO chatbot_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA docs TO chatbot_app;
