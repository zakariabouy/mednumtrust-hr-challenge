-- Runtime roles and the app schema. Idempotent. Run by db/bootstrap.py as admin.
-- :ro_password and :app_password are substituted by the bootstrap script.

DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'chatbot_ro') THEN CREATE ROLE chatbot_ro LOGIN; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'chatbot_agg') THEN CREATE ROLE chatbot_agg LOGIN; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'chatbot_app') THEN CREATE ROLE chatbot_app LOGIN; END IF;
END $$;

-- chatbot_ro: answers user questions. Read-only, short timeout, no access to restricted tables.
ALTER ROLE chatbot_ro SET default_transaction_read_only = on;
ALTER ROLE chatbot_ro SET statement_timeout = '5s';
ALTER ROLE chatbot_ro SET idle_in_transaction_session_timeout = '15s';

-- chatbot_agg: same settings. Used only by core/kanon.py for k-anonymous aggregates (see access.sql).
ALTER ROLE chatbot_agg SET default_transaction_read_only = on;
ALTER ROLE chatbot_agg SET statement_timeout = '5s';
ALTER ROLE chatbot_agg SET idle_in_transaction_session_timeout = '15s';

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC, chatbot_ro, chatbot_agg, chatbot_app;
REVOKE CREATE ON SCHEMA public FROM PUBLIC, chatbot_ro, chatbot_agg, chatbot_app;
GRANT USAGE ON SCHEMA public TO chatbot_ro, chatbot_agg;

-- Step-1 allowlist: everything except the two restricted tables (employee_private, app_config), which no
-- role of the chatbot may ever read (business_rules.md). Per-role row security (own data / reports /
-- hr_admin) on salaries, leave, reviews, trainings comes next and will replace these direct grants by views.
GRANT SELECT ON sites, departments, job_positions, salary_grid, employees, salaries, leave_types,
                leave_requests, leave_balances, trainings, training_enrollments, performance_reviews,
                job_postings, applications TO chatbot_ro, chatbot_agg;

-- App schema: logs, feedback, memory. chatbot_app can write here and nowhere else.
CREATE SCHEMA IF NOT EXISTS app;
GRANT USAGE ON SCHEMA app TO chatbot_app;

CREATE TABLE IF NOT EXISTS app.interactions (
  message_id          TEXT PRIMARY KEY,
  created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
  session_id          TEXT NOT NULL,
  employee_id         INTEGER NOT NULL,
  role                TEXT NOT NULL,
  question            TEXT NOT NULL,
  rewritten_question  TEXT,
  route               TEXT,
  sql_text            TEXT,
  sql_error           TEXT,
  retrieved           JSONB,
  sources             JSONB,
  answer              TEXT,
  refused             BOOLEAN NOT NULL DEFAULT false,
  needs_clarification BOOLEAN NOT NULL DEFAULT false,
  guardrail           JSONB,
  model               TEXT,
  prompt_tokens       INTEGER,
  completion_tokens   INTEGER,
  latency_ms          INTEGER
);
ALTER TABLE app.interactions ADD COLUMN IF NOT EXISTS trace JSONB;   -- per-stage details (retrieval level, tables, corrections...)
CREATE INDEX IF NOT EXISTS interactions_session_idx ON app.interactions (session_id, created_at);

CREATE TABLE IF NOT EXISTS app.feedback (
  feedback_id  BIGSERIAL PRIMARY KEY,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  session_id   TEXT,
  employee_id  INTEGER,
  role         TEXT,
  message_id   TEXT,
  rating       INTEGER,
  correction   TEXT,
  status       TEXT NOT NULL DEFAULT 'received'   -- received / accepted / rejected (anti-poisoning verdict)
);

CREATE TABLE IF NOT EXISTS app.user_preferences (
  employee_id  INTEGER NOT NULL,
  key          TEXT NOT NULL,
  value        TEXT NOT NULL,
  updated_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (employee_id, key)
);

-- Demo login (api/auth.py): one PBKDF2-SHA256 hash per account, never the password. The role is not stored here:
-- it is derived from the HR record at each login.
CREATE TABLE IF NOT EXISTS app.credentials (
  employee_id  INTEGER PRIMARY KEY,
  salt         BYTEA NOT NULL,
  hash         BYTEA NOT NULL,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- HR corrections waiting for company-wide approval (nl2sql/approval.py). Until approved, the rule applies to its author
-- only (kb.rules.origin = 'feedback:<author>'); approval by someone above the author makes it company-wide.
CREATE TABLE IF NOT EXISTS app.rule_approvals (
  rule_id      TEXT PRIMARY KEY,
  author_id    INTEGER NOT NULL,
  status       TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
  approver_id  INTEGER,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  decided_at   TIMESTAMPTZ
);

GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA app TO chatbot_app;
GRANT DELETE ON app.user_preferences TO chatbot_app;   -- "oublie mes préférences" (long-term memory)
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA app TO chatbot_app;
