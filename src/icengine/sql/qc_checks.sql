-- =====================================================================
-- qc_checks.sql
-- Each block returns the records that FAIL a check: (entity, detail, value).
-- No rows = pass. Check metadata (severity, owner, resolution) lives in qc.py.
-- Input checks (QC01-QC11) read the raw feeds. Release checks (QC12-QC15)
-- read the payout calculation itself.
-- =====================================================================

-- name: QC01
-- Duplicate Rx records (same prescriber / product / week delivered twice)
SELECT week_ending::VARCHAR || ' | ' || hcp_id || ' | ' || product AS entity,
       'Record delivered ' || count(*) || ' times'               AS detail,
       count(*) - 1                                              AS value
FROM raw_weekly_rx
GROUP BY week_ending, hcp_id, product
HAVING count(*) > 1;

-- name: QC02
-- Weekly feed volume vs trailing 4-week average (catches missing or re-sent weeks)
WITH c AS (SELECT week_ending, count(*) AS n FROM raw_weekly_rx GROUP BY 1),
     w AS (SELECT week_ending, n,
                  avg(n) OVER (ORDER BY week_ending ROWS BETWEEN 4 PRECEDING AND 1 PRECEDING) AS trailing_avg
           FROM c)
SELECT week_ending::VARCHAR                                           AS entity,
       'Rows ' || n || ' vs trailing avg ' || round(trailing_avg)::INT    AS detail,
       round((n - trailing_avg) / trailing_avg, 4)                            AS value
FROM w, plan_tolerances t
WHERE trailing_avg IS NOT NULL AND abs(n - trailing_avg) / trailing_avg > t.weekly_row_pct;

-- name: QC03
-- Negative weekly values (Rx reversals): valid, but reviewed before release
SELECT week_ending::VARCHAR || ' | ' || hcp_id || ' | ' || product AS entity,
       'TRx ' || trx || ', NRx ' || nrx || ', NBRx ' || nbrx         AS detail,
       trx                                                           AS value
FROM raw_weekly_rx, plan_quarter q
WHERE (trx < 0 OR nrx < 0 OR nbrx < 0)
  AND week_ending BETWEEN q.first_week AND q.last_week;

-- name: QC04
-- Prescribers with quarter Rx whose ZIP is not in the alignment file (sales go uncredited)
SELECT h.hcp_id                                                       AS entity,
       'ZIP ' || h.zip || ' not aligned; ' || sum(x.nbrx) FILTER (WHERE x.product IN ('ORVEXA','LUNARIS'))
           || ' plan NBRx uncredited'                                 AS detail,
       sum(x.nbrx) FILTER (WHERE x.product IN ('ORVEXA','LUNARIS'))   AS value
FROM raw_hcp h
JOIN raw_weekly_rx x USING (hcp_id)
CROSS JOIN plan_quarter q
WHERE x.week_ending BETWEEN q.first_week AND q.last_week
  AND h.zip NOT IN (SELECT zip FROM raw_alignment)
GROUP BY h.hcp_id, h.zip;

-- name: QC05
-- Roster assignments pointing at a territory that does not exist
SELECT r.emp_id                                                       AS entity,
       r.first_name || ' ' || r.last_name || ' assigned to ' || r.territory_id
           || ' (not in territory master)'                            AS detail,
       NULL::DOUBLE                                                   AS value
FROM raw_roster r, plan_quarter q
WHERE r.territory_id NOT IN (SELECT territory_id FROM raw_territories)
  AND r.assignment_start <= q.q_end
  AND coalesce(r.assignment_end, q.q_end) >= q.q_start;

-- name: QC06
-- Two reps assigned to the same territory over overlapping dates
SELECT a.territory_id                                                 AS entity,
       a.emp_id || ' (' || a.assignment_start || ' to ' || coalesce(a.assignment_end::VARCHAR, 'open')
           || ') overlaps ' || b.emp_id || ' (from ' || b.assignment_start || ')' AS detail,
       NULL::DOUBLE                                                   AS value
FROM raw_roster a
JOIN raw_roster b
  ON a.territory_id = b.territory_id
 AND a.emp_id < b.emp_id
 AND a.assignment_start <= coalesce(b.assignment_end, DATE '9999-12-31')
 AND b.assignment_start <= coalesce(a.assignment_end, DATE '9999-12-31')
CROSS JOIN plan_quarter q
WHERE coalesce(a.assignment_end, q.q_end) >= q.q_start
  AND coalesce(b.assignment_end, q.q_end) >= q.q_start;

-- name: QC07
-- Roster status disagrees with the HR termination date
SELECT emp_id                                                         AS entity,
       first_name || ' ' || last_name || ': status ' || status
           || ', HR term date ' || coalesce(term_date::VARCHAR, 'none') AS detail,
       NULL::DOUBLE                                                   AS value
FROM raw_roster
WHERE (status = 'Active' AND term_date IS NOT NULL)
   OR (status = 'Terminated' AND term_date IS NULL);

-- name: QC08
-- Leave of absence overlapping the quarter (payout must be prorated)
SELECT l.emp_id                                                       AS entity,
       l.leave_type || ' ' || l.leave_start || ' to ' || l.leave_end  AS detail,
       date_diff('day', greatest(l.leave_start, q.q_start), least(l.leave_end, q.q_end)) + 1 AS value
FROM raw_leave l, plan_quarter q
WHERE l.leave_start <= q.q_end AND l.leave_end >= q.q_start;

-- name: QC09
-- Territory days with no rep assigned (vacancy: sales count, nobody is paid)
WITH cov AS (
    SELECT t.territory_id, coalesce(sum(s.days_in_territory), 0) AS covered
    FROM raw_territories t
    LEFT JOIN rep_segments s USING (territory_id)
    GROUP BY 1
)
SELECT territory_id                                                   AS entity,
       (q.days_in_quarter - covered) || ' vacant days'                AS detail,
       q.days_in_quarter - covered                                    AS value
FROM cov, plan_quarter q
WHERE covered < q.days_in_quarter;

-- name: QC10
-- Sum of territory goals vs national goal (control total)
SELECT g.component_id                                                 AS entity,
       'Territory goals ' || sum(g.goal) || ' vs national ' || any_value(n.national_goal) AS detail,
       round((sum(g.goal) - any_value(n.national_goal)) / any_value(n.national_goal), 4)   AS value
FROM raw_goals g
JOIN raw_national_goals n USING (component_id)
CROSS JOIN plan_tolerances t
GROUP BY g.component_id
HAVING abs(sum(g.goal) - any_value(n.national_goal)) / any_value(n.national_goal) > any_value(t.goal_vs_national_pct);

-- name: QC11
-- Territory x component with a missing or non-positive goal
SELECT t.territory_id || ' | ' || c.component_id                     AS entity,
       'Goal ' || coalesce(g.goal::VARCHAR, 'missing')               AS detail,
       g.goal                                                        AS value
FROM raw_territories t
CROSS JOIN plan_components c
LEFT JOIN raw_goals g ON g.territory_id = t.territory_id AND g.component_id = c.component_id
WHERE g.goal IS NULL OR g.goal <= 0;

-- name: QC12
-- Attainment outliers (above 200% or below 50%): confirm goal and credit before paying
SELECT territory_id || ' | ' || component_id                         AS entity,
       'Attainment ' || round(attainment * 100, 1) || '% (actual ' || actual || ' / goal ' || goal || ')' AS detail,
       round(attainment, 4)                                          AS value
FROM territory_attainment, plan_tolerances t
WHERE attainment > t.attainment_high OR attainment < t.attainment_low;

-- name: QC13
-- Component payout % outside 0%..cap
SELECT emp_id || ' | ' || territory_id || ' | ' || component_id     AS entity,
       'Payout ' || round(payout_pct * 100, 1) || '%'               AS detail,
       payout_pct                                                    AS value
FROM segment_component_payouts, plan_curve k
WHERE payout_pct < 0 OR payout_pct > k.cap + 1e-9;

-- name: QC14
-- Total payout vs budget (sum of prorated target incentive)
SELECT 'Total payout'                                                AS entity,
       'Payout $' || round(sum(payout_usd)) || ' vs budget $' || round(sum(prorated_target_usd)) AS detail,
       round(sum(payout_usd) / sum(prorated_target_usd) - 1, 4)      AS value
FROM rep_payouts, plan_tolerances t
HAVING abs(sum(payout_usd) / sum(prorated_target_usd) - 1) > any_value(t.payout_vs_budget_pct);

-- name: QC15
-- Eligibility integrity: ineligible reps with money, or eligible reps without a valid territory
SELECT p.emp_id                                                      AS entity,
       CASE WHEN NOT p.eligible THEN 'Ineligible but paid $' || p.payout_usd
            ELSE 'Eligible but territory ' || coalesce(p.territory_id, '?') || ' not in master' END AS detail,
       p.payout_usd                                                  AS value
FROM rep_payouts p
WHERE (NOT p.eligible AND p.payout_usd > 0)
   OR (p.eligible AND p.territory_name IS NULL);
