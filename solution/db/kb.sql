-- NL2SQL knowledge base (Datrics Text2SQL), stored in SQL like everything else. Idempotent.
-- Written by `python -m nl2sql.train` and by the feedback loop, read by the API. Role: chatbot_app.
CREATE SCHEMA IF NOT EXISTS kb;
GRANT USAGE ON SCHEMA kb TO chatbot_app;

CREATE TABLE IF NOT EXISTS kb.table_docs (
  name            TEXT PRIMARY KEY,
  doc             JSONB NOT NULL,      -- name, summary, purpose, dependencies_thoughts, keys, connected_tables, columns
  entities        JSONB NOT NULL,      -- every entity seen in the voting samples, with its vote share
  strong_entities JSONB NOT NULL,      -- entities above the vote threshold
  vote_stability  REAL,                -- mean pairwise Jaccard between voting samples
  updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS kb.examples (
  example_id   BIGSERIAL PRIMARY KEY,
  question     TEXT NOT NULL,
  sql_text     TEXT NOT NULL,
  normalized   TEXT,                   -- N
  entities     JSONB,                  -- E
  main_clause  TEXT,                   -- M
  details      JSONB,                  -- details of M (filters, grouping, period)
  sources      JSONB,                  -- V: {tables: [...], columns: [...]} computed from the SQL AST
  operations   JSONB,                  -- O
  paraphrases  JSONB,
  origin       TEXT NOT NULL DEFAULT 'seed',   -- seed / feedback
  active       BOOLEAN NOT NULL DEFAULT true,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (question, origin)
);

CREATE TABLE IF NOT EXISTS kb.rules (
  rule_id  TEXT PRIMARY KEY,           -- R1..R16, then F1.. for rules learned from feedback
  text     TEXT NOT NULL,
  tables   JSONB NOT NULL DEFAULT '[]',
  origin   TEXT NOT NULL DEFAULT 'seed',
  active   BOOLEAN NOT NULL DEFAULT true
);

CREATE TABLE IF NOT EXISTS kb.entity_map (
  entity    TEXT NOT NULL,
  table_name TEXT NOT NULL,
  strength  TEXT NOT NULL,             -- major / minor
  support   INTEGER NOT NULL,          -- number of examples backing the mapping
  PRIMARY KEY (entity, table_name)
);

CREATE TABLE IF NOT EXISTS kb.embeddings (
  owner_type TEXT NOT NULL,            -- example / table
  owner_id   TEXT NOT NULL,
  kind       TEXT NOT NULL,            -- example: question, normalized, normalized_main, paraphrase
                                       -- table: description, entities, connected_tables, table_name
  seq        INTEGER NOT NULL DEFAULT 0,
  text       TEXT NOT NULL,
  model      TEXT NOT NULL,
  vec        REAL[] NOT NULL,
  PRIMARY KEY (owner_type, owner_id, kind, seq, model)
);

CREATE TABLE IF NOT EXISTS kb.calibration (
  model      TEXT NOT NULL,
  key        TEXT NOT NULL,            -- p95_inter_normalized, p99_inter_normalized_main, p01_intra, ...
  value      REAL NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (model, key)
);

GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA kb TO chatbot_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA kb TO chatbot_app;
