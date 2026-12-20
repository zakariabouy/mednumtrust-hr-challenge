"""All NL2SQL prompts in one place (report appendix). Kept short on purpose: a 7B local model follows a
tight prompt better than a long one."""

TABLE_DOC = """You document a database table for a Text-to-SQL system.
From the free-text documentation below, return ONE JSON object with exactly these keys:
- "name": table name
- "summary": one sentence, what one row is
- "purpose": one or two sentences, which business questions this table answers
- "dependencies_thoughts": one or two sentences, how it relates to other tables and when a join is needed
- "keys": {{"primary": [columns], "foreign": [{{"column": "...", "references": "table.column"}}]}}
- "connected_tables": [names of tables it joins to]
Do not list the columns (they are read from the documentation directly). Use only what the documentation says.
Keep it short. JSON only.

DOCUMENTATION:
{section}"""

TABLE_ENTITIES = """List the business entities (concepts a user may mention in a question, in French or English) that
this table holds. Short noun phrases, lower case, singular, 5 to 12 items. Include common synonyms used by HR staff.
Return JSON: {{"entities": ["...", "..."]}}

TABLE DOCUMENTATION:
{section}"""

EXAMPLE_ANALYSIS = """You analyse a question asked to an HR database and its SQL answer.
Return ONE JSON object with exactly these keys:
- "normalized": the question rewritten in plain French, lower case, without politeness, with every concrete value
  replaced by a placeholder in angle brackets (<year>, <department>, <employee>, <site>, <number>, <leave type>...)
- "entities": business entities mentioned (short noun phrases, lower case, singular)
- "main_clause": the core request in a few words, without filters (for example "effectif actif")
- "details": {{"filters": [...], "group_by": [...], "period": "..." or null}}
- "operations": SQL operations used (for example ["count", "join", "group by", "filter", "latest row per employee"])
- "paraphrases": {n} different ways a user could ask the same question, mixing French and English,
  keeping the same concrete values as the original question
JSON only.

QUESTION: {question}
SQL: {sql}"""

QUESTION_ANALYSIS = """You analyse a question asked to an HR database. Reference date: {today}.
Return ONE JSON object with exactly these keys:
- "normalized": the question rewritten in plain French, lower case, without politeness, with every concrete value
  replaced by a placeholder in angle brackets (<year>, <department>, <employee>, <site>, <number>, <leave type>...)
- "entities": business entities mentioned (short noun phrases, lower case, singular)
- "main_clause": the core request in a few words, without filters
JSON only. Do not answer the question.

QUESTION: {question}"""

TABLE_REFINEMENT = """Select the tables needed to answer the question with one SQL query.
Keep every table required for the joins. Do not add tables that are not in the list.
Return JSON: {{"tables": ["...", "..."]}}

QUESTION: {question}

CANDIDATE TABLES:
{tables}"""

GENERATION_SYSTEM = """You write one PostgreSQL SELECT statement that answers a question about the MedNumTrust HR database.
Rules:
- Output only the SQL, inside a ```sql block. No explanation.
- One SELECT statement (a WITH clause is allowed). Never write INSERT, UPDATE, DELETE or DDL.
- Use only the tables and columns listed in SCHEMA, with the exact spelling. A column belongs to the table it is
  listed under: join through the keys instead of inventing a column.
- Text values are stored as listed in the column descriptions (for example status = 'pending'), never translated.
  Compare a text column only with a value listed for it. A site named by its city is matched on sites.city.
- A request "submitted", "made", "déposée", "soumise" or "faite" in a period is filtered on its created_at
  (submission date), not on start_date.
- An employee's grade is job_positions.grade, joined through employees.position_id; salary_grid gives the band and
  the status_label ('Cadre' or 'Non-cadre') of a grade. Never deduce a grade from a salary amount.
- "Who has not ..." / "aucun ... en <period>": use NOT EXISTS, with the period and status conditions inside the
  subquery.
- A count or total per group ("par département", "per site") lists only the groups that have rows: start from the
  counted table and join the group's table, without a LEFT JOIN that adds zero rows, unless every group is asked for.
- Today is {today}. "This year" is {year}, "last year" is {last_year}. Dates are ISO strings like '2026-12-01'.
- A period overlaps a range when start_date <= range_end AND end_date >= range_start.
- Apply the BUSINESS RULES exactly when the question uses one of their terms.
- Add a filter only if the question asks for it. Do not copy a year, a name or a status from an example.
- The person asking is employee_id = {employee_id} (role: {role}). "I", "me", "my", "je", "mon", "ma", "mes"
  refer to this employee_id. "My team" / "mon équipe" means active employees whose manager_id = {employee_id}.
- If the answer depends on a company policy (entitlement, allowance, number of days allowed), do not guess the
  policy: return the facts about the person that the policy depends on (hire_date, job_family, grade,
  contract_type, site, work_mode), filtered on their employee_id.
- Return the columns a reader needs (first_name and last_name rather than ids). Use DISTINCT when listing people
  from a table that has several rows per person. No LIMIT unless the question asks for a top N."""

GENERATION_USER = """SCHEMA:
{schema}

BUSINESS RULES:
{rules}
{examples}
QUESTION: {question}"""

EXAMPLES_BLOCK = """
QUESTIONS ALREADY ANSWERED ({quality}):
{examples}
"""

CORRECTION = """The statement failed.
ERROR: {error}
{hint}Write a corrected PostgreSQL SELECT for the same question. Output only the SQL in a ```sql block."""

RELEVANT_RULES = """RULES THAT MOST LIKELY APPLY TO THIS QUESTION:
{rules}

ALL BUSINESS RULES:
"""
