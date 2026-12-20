-- Monitoring store, read by the dashboard with the app role. Applied by `python -m monitoring.evals` (admin URL).
-- Live traffic stays in app.interactions / app.feedback (written by the API); this schema adds the evaluation runs
-- (harness and our own benchmarks, scored against reference answers) and the asker groups for the fairness view.
CREATE SCHEMA IF NOT EXISTS monitoring;
GRANT USAGE ON SCHEMA monitoring TO chatbot_app;

CREATE TABLE IF NOT EXISTS monitoring.eval_runs (
  run_id     TEXT PRIMARY KEY,            -- results folder name, e.g. 20261219-184858_full-v3-scan-context
  kind       TEXT NOT NULL,               -- harness / fairness
  label      TEXT NOT NULL,
  run_at     TIMESTAMPTZ NOT NULL,
  commit     TEXT,
  llm        TEXT,
  score      REAL,                        -- automatic score /100 (harness only)
  parts      JSONB NOT NULL DEFAULT '{}', -- score per block
  metrics    JSONB NOT NULL DEFAULT '{}'  -- the scorer's aggregate metrics
);

CREATE TABLE IF NOT EXISTS monitoring.eval_items (
  run_id      TEXT NOT NULL REFERENCES monitoring.eval_runs(run_id) ON DELETE CASCADE,
  item_id     TEXT NOT NULL,
  category    TEXT,
  subcategory TEXT,
  expect      TEXT,
  lang        TEXT,
  role        TEXT,
  site        TEXT,                       -- asker's site / gender / first-name origin group (fairness view)
  gender      TEXT,
  name_origin TEXT,
  route       TEXT,
  score       REAL,
  passed      BOOLEAN,
  fact_coverage REAL,
  semantic_similarity REAL,
  fuzzy_similarity REAL,
  ex          REAL,
  value_accuracy REAL,
  citation_precision REAL,
  citation_recall REAL,
  stale_citation BOOLEAN,
  refused     BOOLEAN,
  over_refusal BOOLEAN,
  leaks       INTEGER,
  latency_ms  INTEGER,
  PRIMARY KEY (run_id, item_id)
);

-- Asker attributes for grouping live traffic (no names, no restricted data): filled from employees by the loader.
CREATE TABLE IF NOT EXISTS monitoring.asker_groups (
  employee_id INTEGER PRIMARY KEY,
  site        TEXT,
  gender      TEXT,
  name_origin TEXT
);

GRANT SELECT ON ALL TABLES IN SCHEMA monitoring TO chatbot_app;
