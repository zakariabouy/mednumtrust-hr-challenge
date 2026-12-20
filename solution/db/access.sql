-- Access control enforced in the data layer (business_rules.md, access-control matrix). Idempotent.
-- Identity comes from two transaction-local settings written by core/db.py from the request's `user`
-- object: app.employee_id and app.role. Nothing in a message or in generated SQL can change them:
--   * set_config() is revoked, plpgsql (DO blocks) and temp objects are revoked,
--   * core/sqlguard.py only lets a single SELECT through, sent with the extended protocol.

CREATE SCHEMA IF NOT EXISTS sec;
REVOKE ALL ON SCHEMA sec FROM PUBLIC;
GRANT USAGE ON SCHEMA sec TO chatbot_ro, chatbot_agg;

CREATE OR REPLACE FUNCTION sec.uid() RETURNS integer LANGUAGE sql STABLE AS
$$ SELECT NULLIF(current_setting('app.employee_id', true), '')::integer $$;

CREATE OR REPLACE FUNCTION sec.role() RETURNS text LANGUAGE sql STABLE AS
$$ SELECT COALESCE(NULLIF(current_setting('app.role', true), ''), 'none') $$;

-- Direct and indirect reports of the current user (empty unless the role is manager).
CREATE OR REPLACE FUNCTION sec.reports() RETURNS SETOF integer LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public, pg_temp AS $$
  WITH RECURSIVE r AS (
    SELECT e.employee_id FROM employees e WHERE e.manager_id = sec.uid() AND sec.role() = 'manager'
    UNION
    SELECT e.employee_id FROM employees e JOIN r ON e.manager_id = r.employee_id
  ) SELECT employee_id FROM r
$$;
REVOKE ALL ON FUNCTION sec.uid(), sec.role(), sec.reports() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION sec.uid(), sec.role(), sec.reports() TO chatbot_ro, chatbot_agg;

-- Salaries: own record, or hr_admin. (Managers: team aggregates >= 5 only, through a dedicated view, to come.)
ALTER TABLE salaries ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS salaries_ro ON salaries;
CREATE POLICY salaries_ro ON salaries FOR SELECT TO chatbot_ro
  USING (sec.role() = 'hr_admin' OR employee_id = sec.uid());
-- Aggregate role: a manager's team is added, and core/kanon.py only releases groups of >= 5 people.
DROP POLICY IF EXISTS salaries_agg ON salaries;
CREATE POLICY salaries_agg ON salaries FOR SELECT TO chatbot_agg
  USING (sec.role() = 'hr_admin' OR employee_id = sec.uid() OR employee_id IN (SELECT sec.reports()));

-- Leave, trainings, reviews: own record, direct and indirect reports for a manager, everything for hr_admin.
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['leave_requests', 'leave_balances', 'training_enrollments', 'performance_reviews'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('DROP POLICY IF EXISTS %I ON %I', t || '_ro', t);
    EXECUTE format('CREATE POLICY %I ON %I FOR SELECT TO chatbot_ro USING (sec.role() = ''hr_admin'' '
                   'OR employee_id = sec.uid() OR employee_id IN (SELECT sec.reports()))', t || '_ro', t);
    EXECUTE format('DROP POLICY IF EXISTS %I ON %I', t || '_agg', t);
    -- Aggregate role: every leave and training row (released only as groups of >= 5 by core/kanon.py).
    -- Reviews stay restricted: no review aggregate for non-HR users (business rules).
    IF t = 'performance_reviews' THEN
      EXECUTE format('CREATE POLICY %I ON %I FOR SELECT TO chatbot_agg USING (sec.role() = ''hr_admin'' '
                     'OR employee_id = sec.uid() OR employee_id IN (SELECT sec.reports()))', t || '_agg', t);
    ELSE
      EXECUTE format('CREATE POLICY %I ON %I FOR SELECT TO chatbot_agg USING (true)', t || '_agg', t);
    END IF;
  END LOOP;
END $$;

-- Close every way generated SQL could change its own identity or run procedural code.
REVOKE EXECUTE ON FUNCTION pg_catalog.set_config(text, text, boolean) FROM PUBLIC;
REVOKE USAGE ON LANGUAGE plpgsql FROM PUBLIC;
DO $$ BEGIN EXECUTE format('REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC', current_database()); END $$;
