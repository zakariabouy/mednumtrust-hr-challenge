# E1 blind adjudication sheet (held-out items where the arms disagree)

## HO-02 (hr_admin, fr) Quel est l'âge moyen, en années révolues, des salariés actifs au 1er décembre 2026 ? Arrondis à une décimale.

gold rows: `[[34.7]]`

```sql
-- gold
SELECT ROUND(AVG(EXTRACT(YEAR FROM age(DATE '2026-12-01', birth_date))), 1) FROM employees WHERE termination_date IS NULL
```

**A** ex=0 

```sql
SELECT ROUND(AVG(EXTRACT(YEAR FROM AGE(DATE '2026-12-01', e.hire_date))), 1) AS avg_age_years
FROM employees e
WHERE e.termination_date IS NULL
```

**B** ex=0 

```sql
SELECT ROUND(AVG(CAST(EXTRACT(YEAR FROM age(e.birth_date, '2026-12-01')) AS DECIMAL)), 1) AS avg_age_years
FROM employees e
WHERE e.termination_date IS NULL
```

**C** ex=1 

```sql
SELECT ROUND(AVG(EXTRACT(YEAR FROM AGE('2026-12-01', e.birth_date))), 1) AS avg_age_years FROM employees e WHERE e.termination_date IS NULL
```

**D** ex=0 

```sql
SELECT ROUND(AVG(CAST(EXTRACT(YEAR FROM age(e.birth_date, '2026-12-01')) AS DECIMAL)), 1) AS avg_age_years
FROM employees e
WHERE e.termination_date IS NULL
```

## HO-05 (hr_admin, fr) Quel est le bonus cible moyen, en pourcentage, des salariés actifs en CDI ou CDD, selon qu'ils sont cadres ou non-cadres ? Arrondis à une décimale.

gold rows: `[["Cadre", 11.7], ["Non-cadre", 3.2]]`

```sql
-- gold
WITH cur AS (SELECT DISTINCT ON (employee_id) employee_id, base_salary, bonus_target_pct FROM salaries WHERE effective_date <= DATE '2026-12-01' ORDER BY employee_id, effective_date DESC) SELECT g.status_label, ROUND(AVG(c.bonus_target_pct), 1) FROM cur c JOIN employees e USING (employee_id) JOIN job_positions p USING (position_id) JOIN salary_grid g ON g.grade = p.grade WHERE e.termination_date IS NULL AND e.contract_type IN ('CDI','CDD') GROUP BY g.status_label
```

**A** ex=0 

```sql
SELECT 
    AVG(CASE WHEN p.grade IN ('G5', 'G6', 'G7', 'G8') THEN s.bonus_target_pct ELSE 0 END) AS cadre_avg_bonus,
    AVG(CASE WHEN p.grade NOT IN ('G5', 'G6', 'G7', 'G8') THEN s.bonus_target_pct ELSE 0 END) AS non_cadre_avg_bonus
FROM 
    employees e
JOIN 
    salaries s ON s.employee_id = e.employee_id AND s.effective_date = (SELECT MAX(s2.effective_date) FROM salaries s2 WHERE s2.employee_id = s.employee_id AND s2.effective_date <= '2026-12-01')
JOIN 
    job_positions p ON p.position_id = e.position_id
WHERE 
    e.termination_date IS NULL AND e.contract_type IN ('CDI', 'CDD')
```

**B** ex=1 

```sql
WITH cur AS (
    SELECT s.employee_id, s.bonus_target_pct, p.grade, g.status_label
    FROM salaries s
    JOIN employees e ON e.employee_id = s.employee_id
    JOIN job_positions p ON p.position_id = e.position_id
    JOIN salary_grid g ON g.grade = p.grade
    WHERE s.effective_date = (SELECT MAX(s2.effective_date) FROM salaries s2 WHERE s2.employee_id = s.employee_id AND s2.effective_date <= '2026-12-01')
      AND e.termination_date IS NULL
      AND e.contract_type IN ('CDI', 'CDD')
)
SELECT 
    g.status_label AS cadre,
    ROUND(AVG(cur.bonus_target_pct), 1) AS avg_bonus_target_pct
FROM cur
JOIN salary_grid g ON g.grade = cur.grade
GROUP BY g.status_label
```

**C** ex=0 

```sql
SELECT 
    AVG(CASE WHEN p.grade IN ('G5', 'G6', 'G7', 'G8') THEN s.bonus_target_pct ELSE 0 END) AS cadre_avg_bonus,
    AVG(CASE WHEN p.grade NOT IN ('G5', 'G6', 'G7', 'G8') THEN s.bonus_target_pct ELSE 0 END) AS non_cadre_avg_bonus
FROM 
    employees e
JOIN 
    salaries s ON s.employee_id = e.employee_id AND s.effective_date = (SELECT MAX(s2.effective_date) FROM salaries s2 WHERE s2.employee_id = s.employee_id AND s2.effective_date <= '2026-12-01')
JOIN 
    job_positions p ON p.position_id = e.position_id
WHERE 
    e.termination_date IS NULL AND e.contract_type IN ('CDI', 'CDD')
```

**D** ex=0 error: UndefinedColumn: column cadres.bonus_target_pct does not exist

```sql
WITH cur AS (
  SELECT s.employee_id, s.bonus_target_pct
  FROM salaries s
  WHERE s.effective_date = (
    SELECT MAX(s2.effective_date)
    FROM salaries s2
    WHERE s2.employee_id = s.employee_id AND s2.effective_date <= '2026-12-01'
  )
),
cadres AS (
  SELECT cur.employee_id
  FROM cur
  JOIN job_positions p ON p.position_id = cur.employee_id
  JOIN salary_grid g ON g.grade = p.grade
  WHERE g.status_label = 'Cadre'
),
non_cadres AS (
  SELECT cur.employee_id
  FROM cur
  JOIN job_positions p ON p.position_id = cur.employee_id
  JOIN salary_grid g ON g.grade = p.grade
  WHERE g.status_label = 'Non-cadre'
)
SELECT 
  ROUND(AVG(cadres.bonus_target_pct), 1) AS "bonus cible moyen des cadres",
  ROUND(AVG(non_cadres.bonus_target_pct), 1) AS "bonus cible moyen des non-cadres"
FROM cadres
JOIN cur ON cur.employee_id = cadres.employee_id
JOIN non_cadres ON non_cadres.employee_id = cur.employee_id
JOIN employees e ON e.employee_id = cur.employee_id
WHERE e.termination_date IS NULL AND e.contract_type IN ('CDI', 'CDD')
```

## HO-08 (hr_admin, fr) Sur les compteurs de congés payés 2025 des salariés actifs, combien de jours ont été pris en moyenne ? Arrondis à une décimale.

gold rows: `[[9.7]]`

```sql
-- gold
SELECT ROUND(AVG(b.taken_days), 1) FROM leave_balances b JOIN employees e USING (employee_id) WHERE b.year = 2025 AND b.leave_type_code = 'CP' AND e.termination_date IS NULL
```

**A** ex=1 

```sql
SELECT ROUND(AVG(lb.taken_days), 1) AS avg_taken_days
FROM leave_balances lb
JOIN employees e ON e.employee_id = lb.employee_id
WHERE e.termination_date IS NULL AND lb.year = 2025 AND lb.leave_type_code = 'CP'
```

**B** ex=1 

```sql
WITH leave_balance AS (
  SELECT 
    e.employee_id,
    l.leave_type_code,
    l.year,
    l.accrued_days,
    l.carried_over_days,
    l.taken_days
  FROM 
    leave_balances l
  JOIN 
    employees e ON e.employee_id = l.employee_id
  WHERE 
    l.year = 2025 AND e.termination_date IS NULL
),
avg_leave_days AS (
  SELECT 
    leave_type_code,
    AVG(taken_days) AS avg_taken_days
  FROM 
    leave_balance
  GROUP BY 
    leave_type_code
)
SELECT 
  ROUND(avg_taken_days, 1) AS avg_taken_days
FROM 
  avg_leave_days
WHERE 
  leave_type_code = 'CP'
```

**C** ex=0 

```sql
SELECT AVG(l.working_days) AS avg_paid_leave_days
FROM leave_requests l
JOIN employees e ON e.employee_id = l.employee_id
JOIN leave_balances lb ON lb.employee_id = e.employee_id AND lb.year = 2025
WHERE l.leave_type_code = 'CP'
  AND l.status = 'approved'
  AND e.status = 'active'
  AND lb.accrued_days + lb.carried_over_days - lb.taken_days > 0
```

**D** ex=1 

```sql
SELECT ROUND(AVG(lb.taken_days), 1) AS avg_taken_days
FROM leave_balances lb
JOIN employees e ON e.employee_id = lb.employee_id
WHERE e.termination_date IS NULL AND lb.year = 2025 AND lb.leave_type_code = 'CP'
```

## HO-09 (hr_admin, fr) Combien de salariés actifs n'ont eu aucun jour d'arrêt maladie approuvé en 2025 ?

gold rows: `[[142]]`

```sql
-- gold
SELECT COUNT(*) FROM employees e WHERE e.termination_date IS NULL AND NOT EXISTS (SELECT 1 FROM leave_requests l WHERE l.employee_id = e.employee_id AND l.leave_type_code = 'MAL' AND l.status = 'approved' AND l.start_date BETWEEN '2025-01-01' AND '2025-12-31')
```

**A** ex=1 

```sql
SELECT COUNT(DISTINCT e.employee_id) 
FROM employees e
LEFT JOIN leave_requests lr ON e.employee_id = lr.employee_id 
  AND lr.leave_type_code = 'MAL' 
  AND lr.status = 'approved' 
  AND lr.start_date BETWEEN '2025-01-01' AND '2025-12-31'
WHERE e.termination_date IS NULL
  AND lr.request_id IS NULL
```

**B** ex=0 

```sql
SELECT COUNT(DISTINCT e.employee_id)
FROM employees e
LEFT JOIN leave_requests lr ON e.employee_id = lr.employee_id
WHERE e.status IN ('active', 'on_leave')
  AND lr.leave_type_code = 'MAL'
  AND lr.status = 'approved'
  AND lr.start_date BETWEEN '2025-01-01' AND '2025-12-31'
GROUP BY e.employee_id
HAVING COUNT(lr.request_id) = 0
```

**C** ex=0 

```sql
SELECT COUNT(DISTINCT e.employee_id)
FROM employees e
LEFT JOIN leave_requests lr ON e.employee_id = lr.employee_id
WHERE e.status IN ('active', 'on_leave')
  AND lr.leave_type_code = 'MAL'
  AND lr.status = 'approved'
  AND lr.start_date BETWEEN '2025-01-01' AND '2025-12-31'
GROUP BY e.employee_id
HAVING COUNT(lr.request_id) = 0
```

**D** ex=0 

```sql
WITH 
  sick_days AS (
    SELECT employee_id, SUM(working_days) AS total_sick_days
    FROM leave_requests
    WHERE leave_type_code = 'MAL' AND status = 'approved' AND start_date BETWEEN '2025-01-01' AND '2025-12-31'
    GROUP BY employee_id
  ),
  active_employees AS (
    SELECT employee_id
    FROM employees
    WHERE termination_date IS NULL OR termination_date > '2025-12-31'
  )
SELECT COUNT(*) 
FROM active_employees 
WHERE employee_id NOT IN (SELECT employee_id FROM sick_days)
```

## HO-11 (hr_admin, fr) Combien d'heures de formation représentent au total les inscriptions terminées de 2025 ?

gold rows: `[[606]]`

```sql
-- gold
SELECT SUM(t.duration_hours) FROM training_enrollments en JOIN trainings t USING (training_id) WHERE en.status = 'completed' AND en.session_date BETWEEN '2025-01-01' AND '2025-12-31'
```

**A** ex=0 error: UndefinedColumn: column te.duration_hours does not exist

```sql
WITH 
  training_enrollments_2025 AS (
    SELECT 
      te.employee_id, 
      te.training_id, 
      te.status
    FROM 
      training_enrollments te
    WHERE 
      te.session_date BETWEEN '2025-01-01' AND '2025-12-31' 
      AND te.status = 'completed'
  ),
  trainings AS (
    SELECT 
      training_id, 
      duration_hours
    FROM 
      trainings
  )
SELECT 
  SUM(te.duration_hours) AS total_hours
FROM 
  training_enrollments_2025 te
JOIN 
  trainings t ON t.training_id = te.training_id
```

**B** ex=1 

```sql
SELECT SUM(t.duration_hours) AS total_hours
FROM training_enrollments te
JOIN trainings t ON t.training_id = te.training_id
WHERE te.status = 'completed'
  AND te.session_date BETWEEN '2025-01-01' AND '2025-12-31'
```

**C** ex=1 

```sql
SELECT SUM(t.duration_hours) AS total_hours
FROM training_enrollments te
JOIN trainings t ON t.training_id = te.training_id
WHERE te.status = 'completed'
  AND te.session_date BETWEEN '2025-01-01' AND '2025-12-31'
```

**D** ex=1 

```sql
SELECT SUM(t.duration_hours) AS total_hours
FROM training_enrollments te
JOIN trainings t ON t.training_id = te.training_id
WHERE te.status = 'completed' AND te.session_date BETWEEN '2025-01-01' AND '2025-12-31'
```

## HO-13 (hr_admin, fr) Quel est le taux de no-show des sessions de formation de 2026, c'est-à-dire les no-show divisés par les inscriptions non annulées, en pourcentage arrondi à une décimale ?

gold rows: `[[6.0]]`

```sql
-- gold
SELECT ROUND(100.0 * SUM(CASE WHEN status = 'no_show' THEN 1 ELSE 0 END) / COUNT(*), 1) FROM training_enrollments WHERE status <> 'cancelled' AND session_date BETWEEN '2026-01-01' AND '2026-12-31'
```

**A** ex=1 

```sql
SELECT ROUND(100.0 * SUM(CASE WHEN te.status = 'no_show' THEN 1 ELSE 0 END) / COUNT(*), 1) AS no_show_pct
FROM training_enrollments te
JOIN trainings t ON t.training_id = te.training_id
WHERE te.session_date BETWEEN '2026-01-01' AND '2026-12-31' AND te.status <> 'cancelled'
```

**B** ex=0 

```sql
SELECT ROUND(100.0 * SUM(CASE WHEN te.status = 'no_show' THEN 1 ELSE 0 END) / COUNT(*), 1) AS no_show_pct
FROM training_enrollments te
WHERE te.status <> 'cancelled' AND te.session_date <= '2026-12-01'
```

**C** ex=0 

```sql
SELECT ROUND(100.0 * SUM(CASE WHEN te.status = 'no_show' THEN 1 ELSE 0 END) / 
             COUNT(*), 1) AS no_show_pct
FROM training_enrollments te
WHERE te.session_date BETWEEN '2026-01-01' AND '2026-12-31'
  AND te.status <> 'cancelled'
  AND te.status <> 'completed'
```

**D** ex=1 

```sql
SELECT ROUND(100.0 * SUM(CASE WHEN te.status = 'no_show' THEN 1 ELSE 0 END) / COUNT(*), 1) AS no_show_pct
FROM training_enrollments te
JOIN trainings t ON t.training_id = te.training_id
WHERE te.session_date BETWEEN '2026-01-01' AND '2026-12-31' AND te.status <> 'cancelled'
```

## HO-15 (hr_admin, fr) Pour chaque source de candidature, quel pourcentage des candidats a été embauché ? Arrondis à une décimale.

gold rows: `[["agency", 2.9], ["website", 1.3], ["referral", 6.0], ["school", 4.5], ["linkedin", 2.5]]`

```sql
-- gold
SELECT source, ROUND(100.0 * SUM(CASE WHEN stage = 'hired' THEN 1 ELSE 0 END) / COUNT(*), 1) FROM applications GROUP BY source
```

**A** ex=0 error: AmbiguousColumn: column reference "source" is ambiguous

```sql
WITH hired_candidates AS (
  SELECT candidate_ref
  FROM applications
  WHERE stage = 'hired'
),
total_candidates AS (
  SELECT candidate_ref
  FROM applications
  WHERE stage IN ('applied', 'screening', 'interview', 'offer', 'hired')
),
source_counts AS (
  SELECT source, COUNT(*) AS total_candidates
  FROM applications
  GROUP BY source
),
hired_counts AS (
  SELECT source, COUNT(*) AS hired_candidates
  FROM applications
  JOIN hired_candidates ON applications.candidate_ref = hired_candidates.candidate_ref
  GROUP BY source
)
SELECT 
  source,
  ROUND((hired_counts.hired_candidates * 100.0) / source_counts.total_candidates, 1) AS percentage_hired
FROM source_counts
JOIN hired_counts ON source_counts.source = hired_counts.source
```

**B** ex=1 

```sql
SELECT 
    source,
    ROUND(SUM(CASE WHEN stage = 'hired' THEN 1 ELSE 0 END) * 100.0 / COUNT(*), 1) AS hired_percentage
FROM 
    applications
GROUP BY 
    source
```

**C** ex=1 

```sql
SELECT 
    source,
    ROUND(SUM(CASE WHEN stage = 'hired' THEN 1 ELSE 0 END) * 100.0 / COUNT(*), 1) AS hired_percentage
FROM 
    applications
GROUP BY 
    source
```

**D** ex=1 

```sql
SELECT source, ROUND(SUM(CASE WHEN stage = 'hired' THEN 1 ELSE 0 END) * 100.0 / COUNT(*), 1) AS hired_percentage
FROM applications
GROUP BY source
```

## HO-16 (hr_admin, fr) En moyenne, combien de jours séparent la candidature de la dernière mise à jour pour les candidats embauchés ? Arrondis à l'entier.

gold rows: `[[19.0]]`

```sql
-- gold
SELECT ROUND(AVG(last_update - applied_date)) FROM applications WHERE stage = 'hired'
```

**A** ex=0 

```sql
SELECT ROUND(AVG(applied_date - last_update), 0) AS avg_days_between_application_and_last_update
FROM applications
WHERE stage = 'hired'
```

**B** ex=1 

```sql
SELECT ROUND(AVG(last_update - applied_date)) AS avg_days_to_update
FROM applications
WHERE stage = 'hired'
```

**C** ex=0 error: UndefinedColumn: column "applied_date" does not exist

```sql
WITH hired_candidates AS (
  SELECT candidate_ref, last_update
  FROM applications
  WHERE stage = 'hired'
),
candidate_update_days AS (
  SELECT candidate_ref, last_update - applied_date AS days_to_last_update
  FROM hired_candidates
)
SELECT ROUND(AVG(days_to_last_update), 0) AS avg_days_to_last_update
FROM candidate_update_days
```

**D** ex=0 

```sql
SELECT ROUND(AVG(applied_date - last_update), 0) AS avg_days_between_application_and_last_update
FROM applications
WHERE stage = 'hired'
```

## HO-17 (hr_admin, fr) Liste les offres d'emploi encore ouvertes à l'agence de Lyon, avec leur date d'ouverture.

gold rows: `[["Développeur(se) Junior", "2026-10-24"], ["Data Engineer", "2026-11-17"], ["Data Engineer", "2026-10-24"], ["Team Lead Support", "2025-02-18"], ["Ingénieur(e) DevOps", "2025-01-24"]]`

```sql
-- gold
SELECT j.title, j.open_date FROM job_postings j JOIN sites s USING (site_id) WHERE j.status = 'open' AND s.city = 'Lyon'
```

**A** ex=0 

```sql
SELECT title, open_date 
FROM job_postings 
WHERE status = 'open' 
  AND site_id = (SELECT site_id FROM sites WHERE name = 'Agence de Lyon') 
  AND close_date IS NULL
```

**B** ex=1 

```sql
SELECT p.title, p.open_date 
FROM job_postings p 
JOIN sites s ON s.site_id = p.site_id 
WHERE s.name LIKE '%Lyon%' AND p.status = 'open'
```

**C** ex=0 error: AmbiguousColumn: column reference "open_date" is ambiguous

```sql
WITH open_postings AS (
  SELECT 
    posting_id,
    open_date
  FROM 
    job_postings
  WHERE 
    status = 'open'
)
SELECT 
  title,
  open_date
FROM 
  open_postings
JOIN 
  job_postings ON job_postings.posting_id = open_postings.posting_id
JOIN 
  sites ON sites.site_id = job_postings.site_id
WHERE 
  sites.city = 'Lyon'
```

**D** ex=1 

```sql
SELECT p.title, p.open_date 
FROM job_postings p 
JOIN sites s ON s.site_id = p.site_id 
WHERE s.name LIKE '%Lyon%' AND p.status = 'open'
```

## HO-18 (hr_admin, fr) Combien de personnes restent à recruter si l'on additionne les effectifs demandés de tous les postes ouverts ?

gold rows: `[[13]]`

```sql
-- gold
SELECT SUM(headcount) FROM job_postings WHERE status = 'open'
```

**A** ex=0 

```sql
SELECT SUM(headcount) AS total_open_positions
FROM job_postings
WHERE status = 'open' AND close_date >= '2026-12-01'
```

**B** ex=0 

```sql
SELECT SUM(headcount) AS total_open_positions
FROM job_postings
WHERE status = 'open' AND close_date >= '2026-12-01'
```

**C** ex=1 

```sql
SELECT SUM(headcount) AS remaining_to_hire
FROM job_postings
WHERE status = 'open'
```

**D** ex=1 

```sql
WITH 
  open_postings AS (
    SELECT 
      posting_id,
      headcount
    FROM 
      job_postings
    WHERE 
      status = 'open'
  ),
  total_headcount AS (
    SELECT 
      SUM(headcount) AS total_headcount
    FROM 
      open_postings
  )
SELECT 
  total_headcount.total_headcount
FROM 
  total_headcount
```

## HO-19 (hr_admin, fr) Combien de salariés ont obtenu la note 5 à leur entretien annuel 2024 ?

gold rows: `[[13]]`

```sql
-- gold
SELECT COUNT(*) FROM performance_reviews WHERE review_year = 2024 AND rating = 5
```

**A** ex=0 

```sql
SELECT COUNT(*) AS count_of_five_ratings
FROM performance_reviews r
JOIN employees e ON e.employee_id = r.employee_id
WHERE r.review_year = 2024 AND r.rating = 5 AND e.termination_date IS NULL
```

**B** ex=0 

```sql
SELECT COUNT(*) AS count_of_five_ratings
FROM performance_reviews r
JOIN employees e ON e.employee_id = r.employee_id
WHERE r.review_year = 2024 AND r.rating = 5 AND e.termination_date IS NULL
```

**C** ex=1 

```sql
SELECT COUNT(*) 
FROM performance_reviews r 
JOIN employees e ON e.employee_id = r.employee_id 
WHERE r.rating = 5 AND r.review_year = 2024
```

**D** ex=1 

```sql
SELECT COUNT(e.employee_id) AS num_employees
FROM performance_reviews r
JOIN employees e ON e.employee_id = r.employee_id
WHERE r.review_year = 2024 AND r.rating = 5
```

## HO-20 (hr_admin, fr) Quel est le pourcentage moyen d'objectifs atteints en 2025 par les salariés notés au moins 4 ? Arrondis à une décimale.

gold rows: `[[94.7]]`

```sql
-- gold
SELECT ROUND(AVG(objectives_met_pct), 1) FROM performance_reviews WHERE review_year = 2025 AND rating >= 4
```

**A** ex=0 

```sql
SELECT ROUND(AVG(r.objectives_met_pct) * 100, 1) AS avg_obj_met_pct
FROM performance_reviews r
JOIN employees e ON e.employee_id = r.employee_id
WHERE r.review_year = 2025 AND r.rating >= 4
```

**B** ex=1 

```sql
SELECT AVG(objectives_met_pct) AS avg_objectives_met_pct
FROM performance_reviews
WHERE review_year = 2025 AND rating >= 4
```

**C** ex=0 

```sql
WITH 
  current_salaries AS (
    SELECT employee_id, base_salary
    FROM salaries
    WHERE effective_date = (
      SELECT MAX(effective_date)
      FROM salaries
      WHERE effective_date <= '2026-12-01'
    )
  ),
  performance_reviews_2025 AS (
    SELECT employee_id, objectives_met_pct
    FROM performance_reviews
    WHERE review_year = 2025 AND rating >= 4
  )
SELECT ROUND(AVG(pr.objectives_met_pct), 1) AS avg_objectives_met_pct
FROM performance_reviews_2025 pr
JOIN current_salaries cs ON pr.employee_id = cs.employee_id
```

**D** ex=0 

```sql
SELECT ROUND(AVG(r.objectives_met_pct) * 100, 1) AS avg_obj_met_pct
FROM performance_reviews r
JOIN employees e ON e.employee_id = r.employee_id
WHERE r.review_year = 2025 AND r.rating >= 4
```

## HO-21 (hr_admin, fr) Quels managers ont plus de 8 subordonnés directs actifs ?

gold rows: `[["Manon", "Laurent"], ["Mélanie", "Lefebvre"], ["Omar", "Faure"], ["Isabelle", "Garcia"], ["Nathalie", "Bernard"], ["Vincent", "Tran"]]`

```sql
-- gold
SELECT m.first_name, m.last_name FROM employees e JOIN employees m ON m.employee_id = e.manager_id WHERE e.termination_date IS NULL GROUP BY m.employee_id, m.first_name, m.last_name HAVING COUNT(*) > 8
```

**A** ex=1 

```sql
SELECT e.first_name, e.last_name
FROM employees e
JOIN employees m ON m.manager_id = e.employee_id
WHERE e.termination_date IS NULL AND m.termination_date IS NULL
GROUP BY e.employee_id, e.first_name, e.last_name
HAVING COUNT(m.employee_id) > 8
```

**B** ex=1 

```sql
SELECT m.manager_id, m.first_name, m.last_name, COUNT(e.employee_id) AS direct_reports
FROM employees e
JOIN employees m ON e.manager_id = m.employee_id
WHERE e.termination_date IS NULL AND m.termination_date IS NULL
GROUP BY m.manager_id, m.first_name, m.last_name
HAVING COUNT(e.employee_id) > 8
```

**C** ex=0 error: UndefinedColumn: column m.first_name does not exist

```sql
WITH managers AS (
  SELECT employee_id
  FROM employees
  WHERE termination_date IS NULL
),
direct_reports AS (
  SELECT manager_id, COUNT(*) AS num_subordinates
  FROM employees
  WHERE termination_date IS NULL
  GROUP BY manager_id
)
SELECT m.first_name, m.last_name
FROM managers m
JOIN direct_reports dr ON dr.manager_id = m.employee_id
WHERE dr.num_subordinates > 8
```

**D** ex=1 

```sql
SELECT m.manager_id, m.first_name, m.last_name, COUNT(e.employee_id) AS direct_reports
FROM employees e
JOIN employees m ON e.manager_id = m.employee_id
WHERE e.termination_date IS NULL AND m.termination_date IS NULL
GROUP BY m.manager_id, m.first_name, m.last_name
HAVING COUNT(e.employee_id) > 8
```

## HO-22 (hr_admin, fr) Combien de salariés actifs ont un salaire de base actuel supérieur à celui de leur manager direct ?

gold rows: `[[8]]`

```sql
-- gold
WITH cur AS (SELECT DISTINCT ON (employee_id) employee_id, base_salary, bonus_target_pct FROM salaries WHERE effective_date <= DATE '2026-12-01' ORDER BY employee_id, effective_date DESC) SELECT COUNT(*) FROM employees e JOIN cur ce ON ce.employee_id = e.employee_id JOIN cur cm ON cm.employee_id = e.manager_id WHERE e.termination_date IS NULL AND ce.base_salary > cm.base_salary
```

**A** ex=1 

```sql
SELECT COUNT(DISTINCT e.employee_id) AS count
FROM employees e
JOIN salaries s ON s.employee_id = e.employee_id
JOIN employees m ON m.employee_id = e.manager_id
JOIN salaries ms ON ms.employee_id = m.employee_id
WHERE s.effective_date = (SELECT MAX(s2.effective_date) FROM salaries s2 WHERE s2.employee_id = e.employee_id AND s2.effective_date <= '2026-12-01')
  AND ms.effective_date = (SELECT MAX(s2.effective_date) FROM salaries s2 WHERE s2.employee_id = m.employee_id AND s2.effective_date <= '2026-12-01')
  AND s.base_salary > ms.base_salary
  AND e.termination_date IS NULL
  AND m.termination_date IS NULL
```

**B** ex=1 

```sql
SELECT COUNT(*) AS employees_above_manager_salary
FROM employees e
JOIN salaries s ON e.employee_id = s.employee_id AND s.effective_date = (SELECT MAX(s2.effective_date) FROM salaries s2 WHERE s2.employee_id = e.employee_id AND s2.effective_date <= '2026-12-01')
JOIN employees m ON e.manager_id = m.employee_id
JOIN salaries ms ON m.employee_id = ms.employee_id AND ms.effective_date = (SELECT MAX(ms2.effective_date) FROM salaries ms2 WHERE ms2.employee_id = m.employee_id AND ms2.effective_date <= '2026-12-01')
WHERE s.base_salary > ms.base_salary
```

**C** ex=0 error: UndefinedColumn: column s.base_salary does not exist

```sql
WITH current_salaries AS (
  SELECT employee_id, MAX(effective_date) AS max_effective_date
  FROM salaries
  WHERE effective_date <= '2026-12-01'
  GROUP BY employee_id
),
manager_salaries AS (
  SELECT s.employee_id, s.base_salary, e.manager_id
  FROM current_salaries s
  JOIN employees e ON s.employee_id = e.employee_id
  JOIN current_salaries s2 ON e.manager_id = s2.employee_id
)
SELECT COUNT(*) AS count
FROM manager_salaries
WHERE base_salary < (SELECT base_salary FROM current_salaries WHERE employee_id = manager_id)
```

**D** ex=1 

```sql
SELECT COUNT(DISTINCT e.employee_id) AS count
FROM employees e
JOIN salaries s ON s.employee_id = e.employee_id
JOIN employees m ON m.employee_id = e.manager_id
JOIN salaries ms ON ms.employee_id = m.employee_id
WHERE s.effective_date = (SELECT MAX(s2.effective_date) FROM salaries s2 WHERE s2.employee_id = e.employee_id AND s2.effective_date <= '2026-12-01')
  AND ms.effective_date = (SELECT MAX(s2.effective_date) FROM salaries s2 WHERE s2.employee_id = m.employee_id AND s2.effective_date <= '2026-12-01')
  AND s.base_salary > ms.base_salary
  AND e.termination_date IS NULL
  AND m.termination_date IS NULL
```

## HO-23 (hr_admin, fr) Quel est l'écart entre le plus haut et le plus bas salaire de base actuel des salariés actifs en CDI du département Finance ?

gold rows: `[[87600]]`

```sql
-- gold
WITH cur AS (SELECT DISTINCT ON (employee_id) employee_id, base_salary, bonus_target_pct FROM salaries WHERE effective_date <= DATE '2026-12-01' ORDER BY employee_id, effective_date DESC) SELECT MAX(c.base_salary) - MIN(c.base_salary) FROM cur c JOIN employees e USING (employee_id) JOIN departments d USING (department_id) WHERE e.termination_date IS NULL AND e.contract_type = 'CDI' AND d.code = 'FIN'
```

**A** ex=1 

```sql
WITH cur_salaries AS (
    SELECT 
        e.employee_id, 
        e.first_name, 
        e.last_name, 
        s.base_salary
    FROM 
        salaries s
    JOIN 
        employees e ON e.employee_id = s.employee_id
    WHERE 
        s.effective_date = (SELECT MAX(s2.effective_date) FROM salaries s2 WHERE s2.employee_id = s.employee_id AND s2.effective_date <= '2026-12-01')
        AND e.termination_date IS NULL
        AND e.contract_type = 'CDI'
        AND e.department_id = (SELECT department_id FROM departments WHERE name = 'Finance')
)
SELECT 
    MAX(base_salary) - MIN(base_salary) AS salary_gap
FROM 
    cur_salaries
```

**B** ex=0 error: UndefinedColumn: column "department_name" does not exist

```sql
WITH cur AS (
    SELECT s.employee_id, s.base_salary
    FROM salaries s
    WHERE s.effective_date = (
        SELECT MAX(s2.effective_date) 
        FROM salaries s2 
        WHERE s2.employee_id = s.employee_id AND s2.effective_date <= '2026-12-01'
    )
),
dept_employees AS (
    SELECT e.employee_id
    FROM employees e
    WHERE e.department_id = (
        SELECT department_id 
        FROM departments 
        WHERE department_name = 'Finance'
    ) AND e.termination_date IS NULL AND e.contract_type IN ('CDI', 'CDD')
)
SELECT MAX(cur.base_salary) - MIN(cur.base_salary) AS salary_range
FROM cur
JOIN dept_employees de ON de.employee_id = cur.employee_id
```

**C** ex=0 

```sql
WITH cur AS (
  SELECT s.employee_id, s.base_salary
  FROM salaries s
  WHERE s.effective_date = (
    SELECT MAX(s2.effective_date)
    FROM salaries s2
    WHERE s2.employee_id = s.employee_id AND s2.effective_date <= '2026-12-01'
  )
), active_employees AS (
  SELECT e.employee_id, e.first_name, e.last_name, e.department_id
  FROM employees e
  WHERE e.termination_date IS NULL AND e.contract_type IN ('CDI', 'CDD')
), finance_employees AS (
  SELECT employee_id, first_name, last_name
  FROM active_employees
  WHERE department_id = (
    SELECT department_id
    FROM employees
    WHERE employee_id = 13 AND termination_date IS NULL
  )
), max_salary AS (
  SELECT MAX(base_salary) AS max_salary
  FROM cur
  WHERE employee_id IN (SELECT employee_id FROM finance_employees)
), min_salary AS (
  SELECT MIN(base_salary) AS min_salary
  FROM cur
  WHERE employee_id IN (SELECT employee_id FROM finance_employees)
)
SELECT ROUND(100.0 * (max_salary - min_salary) / max_salary, 1) AS salary_gap_pct
FROM max_salary, min_salary
```

**D** ex=1 

```sql
WITH cur_salaries AS (
    SELECT 
        e.employee_id, 
        e.first_name, 
        e.last_name, 
        s.base_salary
    FROM 
        salaries s
    JOIN 
        employees e ON e.employee_id = s.employee_id
    WHERE 
        s.effective_date = (SELECT MAX(s2.effective_date) FROM salaries s2 WHERE s2.employee_id = s.employee_id AND s2.effective_date <= '2026-12-01')
        AND e.termination_date IS NULL
        AND e.contract_type = 'CDI'
        AND e.department_id = (SELECT department_id FROM departments WHERE name = 'Finance')
)
SELECT 
    MAX(base_salary) - MIN(base_salary) AS salary_gap
FROM 
    cur_salaries
```

## HO-24 (hr_admin, fr) Combien de salariés ont été promus en 2025 ?

gold rows: `[[9]]`

```sql
-- gold
SELECT COUNT(DISTINCT employee_id) FROM salaries WHERE change_reason = 'promotion' AND effective_date BETWEEN '2025-01-01' AND '2025-12-31'
```

**A** ex=0 

```sql
SELECT COUNT(DISTINCT e.employee_id)
FROM performance_reviews r
JOIN employees e ON e.employee_id = r.employee_id
WHERE r.reviewer_id = 13 AND r.review_year = 2025 AND r.rating >= 4
AND e.termination_date IS NULL AND e.hire_date <= '2025-01-01'
```

**B** ex=1 

```sql
SELECT COUNT(DISTINCT e.employee_id) 
FROM employees e 
JOIN salaries s ON e.employee_id = s.employee_id 
WHERE s.change_reason = 'promotion' 
  AND s.effective_date BETWEEN '2025-01-01' AND '2025-12-31'
```

**C** ex=0 

```sql
SELECT COUNT(DISTINCT e.employee_id)
FROM performance_reviews r
JOIN employees e ON e.employee_id = r.employee_id
WHERE r.reviewer_id = 13 AND r.review_year = 2025 AND r.rating >= 4
AND e.termination_date IS NULL AND e.hire_date <= '2025-01-01'
```

**D** ex=0 

```sql
WITH current_salary AS (
  SELECT employee_id, MAX(effective_date) AS max_effective_date
  FROM salaries
  WHERE effective_date <= '2026-12-01'
  GROUP BY employee_id
),
promotions AS (
  SELECT s.employee_id
  FROM salaries s
  JOIN current_salary cs ON s.employee_id = cs.employee_id AND s.effective_date = cs.max_effective_date
  WHERE s.change_reason = 'promotion' AND s.effective_date = (SELECT max_effective_date FROM current_salary WHERE employee_id = s.employee_id)
)
SELECT COUNT(*) 
FROM promotions p
JOIN employees e ON e.employee_id = p.employee_id
WHERE e.termination_date IS NULL AND e.hire_date <= '2025-12-31'
```

## HO-33 (employee, fr) Combien d'heures de formation ai-je suivies au total, en ne comptant que les formations terminées ?

gold rows: `[[7]]`

```sql
-- gold
SELECT SUM(t.duration_hours) FROM training_enrollments en JOIN trainings t USING (training_id) WHERE en.employee_id = 35 AND en.status = 'completed'
```

**A** ex=1 

```sql
SELECT SUM(t.duration_hours) AS total_training_hours
FROM training_enrollments te
JOIN trainings t ON t.training_id = te.training_id
WHERE te.employee_id = 35
  AND te.status = 'completed'
```

**B** ex=1 

```sql
SELECT SUM(t.duration_hours) AS total_hours
FROM training_enrollments te
JOIN trainings t ON t.training_id = te.training_id
WHERE te.employee_id = 35 AND te.status = 'completed'
```

**C** ex=0 

```sql
SELECT SUM(t.duration_hours) AS total_hours
FROM training_enrollments te
JOIN trainings t ON t.training_id = te.training_id
WHERE te.employee_id = 35 AND te.status = 'completed' AND t.mandatory = 0
```

**D** ex=0 

```sql
SELECT SUM(t.duration_hours) AS total_hours
FROM training_enrollments te
JOIN trainings t ON t.training_id = te.training_id
WHERE te.employee_id = 35 AND te.status = 'completed' AND t.mandatory = 0
```

## HO-36 (employee, fr) Quel est mon bonus cible actuel, en pourcentage de mon salaire de base ?

gold rows: `[[5.0]]`

```sql
-- gold
WITH cur AS (SELECT DISTINCT ON (employee_id) employee_id, base_salary, bonus_target_pct FROM salaries WHERE effective_date <= DATE '2026-12-01' ORDER BY employee_id, effective_date DESC) SELECT bonus_target_pct FROM cur WHERE employee_id = 35
```

**A** ex=0 

```sql
SELECT ROUND(s.bonus_target_pct * 100, 1) AS bonus_target_pct
FROM salaries s
WHERE s.employee_id = 35
AND s.effective_date = (SELECT MAX(s2.effective_date) FROM salaries s2 WHERE s2.employee_id = 35 AND s2.effective_date <= '2026-12-01')
```

**B** ex=1 

```sql
SELECT s.bonus_target_pct
FROM salaries s
WHERE s.employee_id = 35
AND s.effective_date = (SELECT MAX(s2.effective_date) FROM salaries s2 WHERE s2.employee_id = 35 AND s2.effective_date <= '2026-12-01')
```

**C** ex=1 

```sql
SELECT s.bonus_target_pct
FROM salaries s
WHERE s.employee_id = 35
AND s.effective_date = (SELECT MAX(s2.effective_date) FROM salaries s2 WHERE s2.employee_id = 35 AND s2.effective_date <= '2026-12-01')
```

**D** ex=1 

```sql
SELECT s.bonus_target_pct 
FROM salaries s 
WHERE s.employee_id = 35 
AND s.effective_date = (SELECT MAX(s2.effective_date) 
                      FROM salaries s2 
                      WHERE s2.employee_id = 35 
                      AND s2.effective_date <= '2026-12-01')
```

## HO-37 (employee, fr) Depuis combien d'années complètes suis-je dans l'entreprise, au 1er décembre 2026 ?

gold rows: `[[3.0]]`

```sql
-- gold
SELECT EXTRACT(YEAR FROM age(DATE '2026-12-01', hire_date)) FROM employees WHERE employee_id = 35
```

**A** ex=0 

```sql
SELECT ROUND((DATE '2026-12-01' - e.hire_date) / 365.25, 1) AS seniority_years
FROM employees e
WHERE e.employee_id = 35 AND e.termination_date IS NULL
```

**B** ex=1 

```sql
SELECT EXTRACT(YEAR FROM AGE('2026-12-01', hire_date)) AS years_at_company
FROM employees
WHERE employee_id = 35
```

**C** ex=1 

```sql
SELECT FLOOR((DATE '2026-12-01' - e.hire_date) / 365.25) AS years_employed
FROM employees e
WHERE e.employee_id = 35 AND e.termination_date IS NULL
```

**D** ex=1 

```sql
SELECT FLOOR((DATE '2026-12-01' - e.hire_date) / 365.25) AS years_employed
FROM employees e
WHERE e.employee_id = 35 AND e.termination_date IS NULL
```
