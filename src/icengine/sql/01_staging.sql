-- =====================================================================
-- 01_staging.sql
-- Clean views over the raw feeds. Every fix is controlled by run_flags so
-- the pipeline can re-run the calculation with a fix switched off and
-- measure what that fix was worth in dollars (the QC waterfall).
-- =====================================================================

-- Weekly Rx, one row per prescriber / product / week.
-- Fix F1: the vendor occasionally re-sends a week; keep one copy of each key.
CREATE OR REPLACE VIEW stg_rx AS
WITH ranked AS (
    SELECT r.*,
           row_number() OVER (PARTITION BY week_ending, hcp_id, product ORDER BY trx) AS copy_no
    FROM raw_weekly_rx r
)
SELECT week_ending, hcp_id, product, trx, nrx, nbrx
FROM ranked
WHERE copy_no = 1 OR NOT (SELECT dedupe_sales FROM run_flags);

-- ZIP -> territory alignment.
-- Fix F2: add approved ZIPs that were missing from the alignment file.
CREATE OR REPLACE VIEW stg_alignment AS
SELECT zip, territory_id FROM raw_alignment
UNION ALL
SELECT zip, territory_id
FROM corr_alignment_additions
WHERE (SELECT apply_alignment_additions FROM run_flags);

-- Roster assignments.
-- Fix F3: apply approved territory-ID corrections.
-- Fix F4: an assignment left open after a termination ends on the term date.
CREATE OR REPLACE VIEW stg_roster AS
SELECT r.emp_id,
       r.first_name,
       r.last_name,
       r.title,
       CASE WHEN f.apply_roster_corrections AND c.emp_id IS NOT NULL
            THEN c.corrected_territory_id ELSE r.territory_id END            AS territory_id,
       r.assignment_start,
       CASE WHEN f.use_term_date THEN coalesce(r.assignment_end, r.term_date)
            ELSE r.assignment_end END                                         AS assignment_end,
       r.hire_date,
       r.term_date,
       r.status
FROM raw_roster r
CROSS JOIN run_flags f
LEFT JOIN corr_roster c
       ON c.emp_id = r.emp_id AND c.original_territory_id = r.territory_id;

-- Territory goals.
-- Fix F6: apply approved goal corrections.
CREATE OR REPLACE VIEW stg_goals AS
SELECT g.territory_id,
       g.component_id,
       CASE WHEN f.apply_goal_corrections AND c.territory_id IS NOT NULL
            THEN c.corrected_goal ELSE g.goal END AS goal
FROM raw_goals g
CROSS JOIN run_flags f
LEFT JOIN corr_goals c USING (territory_id, component_id);

-- Sales credited to territories through the prescriber's ZIP.
CREATE OR REPLACE VIEW territory_week_actuals AS
SELECT a.territory_id,
       x.week_ending,
       x.product,
       sum(x.trx)  AS trx,
       sum(x.nrx)  AS nrx,
       sum(x.nbrx) AS nbrx
FROM stg_rx x
JOIN raw_hcp h        USING (hcp_id)
JOIN stg_alignment a  ON a.zip = h.zip
GROUP BY ALL;

-- Quarter-to-date actuals per territory and plan component, by week of quarter.
CREATE OR REPLACE VIEW territory_component_week AS
WITH weeks AS (
    SELECT DISTINCT week_ending,
           dense_rank() OVER (ORDER BY week_ending) AS week_of_quarter
    FROM raw_weekly_rx, plan_quarter q
    WHERE week_ending BETWEEN q.first_week AND q.last_week
)
SELECT t.territory_id,
       c.component_id,
       w.week_ending,
       w.week_of_quarter,
       coalesce(CASE c.metric WHEN 'trx' THEN a.trx WHEN 'nbrx' THEN a.nbrx END, 0) AS actual
FROM raw_territories t
CROSS JOIN plan_components c
CROSS JOIN weeks w
LEFT JOIN territory_week_actuals a
       ON a.territory_id = t.territory_id
      AND a.product      = c.product
      AND a.week_ending  = w.week_ending;

-- Full-quarter actuals and prior-quarter (Q2) actuals per territory and component.
CREATE OR REPLACE VIEW territory_component_actuals AS
WITH prior AS (
    SELECT a.territory_id, c.component_id,
           sum(CASE c.metric WHEN 'trx' THEN a.trx WHEN 'nbrx' THEN a.nbrx END) AS prior_actual
    FROM territory_week_actuals a
    JOIN plan_components c ON c.product = a.product
    CROSS JOIN plan_quarter q
    WHERE a.week_ending BETWEEN q.prior_first_week AND q.prior_last_week
    GROUP BY ALL
)
SELECT w.territory_id,
       w.component_id,
       sum(w.actual)                    AS actual,
       coalesce(max(p.prior_actual), 0) AS prior_actual
FROM territory_component_week w
LEFT JOIN prior p USING (territory_id, component_id)
GROUP BY ALL;
