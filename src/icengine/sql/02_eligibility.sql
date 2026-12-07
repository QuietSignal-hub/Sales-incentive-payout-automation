-- =====================================================================
-- 02_eligibility.sql
-- Who gets paid, for which territory, and for how many days.
--
-- Plan rules (see docs/ic_plan_document.md):
--   R1  Must be employed on the last day of the quarter.
--   R2  Must have at least 30 days in a territory during the quarter.
--   R3  Payout is prorated by paid days / days in quarter, where paid days are
--       days in the territory minus approved leave-of-absence days.
--   R4  A mid-quarter transfer is paid on each territory's results, weighted by
--       the days spent in each one (one row per rep x territory "segment").
-- =====================================================================

CREATE OR REPLACE VIEW rep_segments AS
WITH seg AS (
    SELECT r.emp_id, r.first_name, r.last_name, r.territory_id,
           r.hire_date, r.term_date, r.status,
           greatest(r.assignment_start, q.q_start)                     AS seg_start,
           least(coalesce(r.assignment_end, q.q_end), q.q_end)         AS seg_end
    FROM stg_roster r
    CROSS JOIN plan_quarter q
    WHERE r.assignment_start <= q.q_end
      AND coalesce(r.assignment_end, q.q_end) >= q.q_start
),
loa AS (
    SELECT s.emp_id, s.territory_id, s.seg_start,
           sum(greatest(0, date_diff('day', greatest(l.leave_start, s.seg_start),
                                            least(l.leave_end, s.seg_end)) + 1)) AS loa_days
    FROM seg s
    JOIN raw_leave l ON l.emp_id = s.emp_id
    WHERE (SELECT prorate_loa FROM run_flags)
    GROUP BY ALL
)
SELECT s.*,
       date_diff('day', s.seg_start, s.seg_end) + 1                              AS days_in_territory,
       coalesce(l.loa_days, 0)                                                   AS loa_days,
       date_diff('day', s.seg_start, s.seg_end) + 1 - coalesce(l.loa_days, 0)    AS paid_days,
       (t.territory_id IS NOT NULL)                                              AS territory_exists
FROM seg s
LEFT JOIN loa l USING (emp_id, territory_id, seg_start)
LEFT JOIN raw_territories t ON t.territory_id = s.territory_id;

CREATE OR REPLACE VIEW rep_eligibility AS
WITH r AS (
    SELECT emp_id,
           any_value(first_name)       AS first_name,
           any_value(last_name)        AS last_name,
           any_value(hire_date)        AS hire_date,
           any_value(term_date)        AS term_date,
           any_value(status)           AS status,
           sum(days_in_territory)      AS days_in_territory,
           sum(loa_days)               AS loa_days,
           sum(paid_days)              AS paid_days,
           count(*)                    AS n_segments
    FROM rep_segments
    GROUP BY emp_id
)
SELECT r.*,
       CASE WHEN f.use_term_date THEN (r.term_date IS NULL OR r.term_date > q.q_end)
            ELSE r.status = 'Active' END                                  AS employed_at_quarter_end,
       r.days_in_territory >= e.min_days                                  AS meets_min_days,
       CASE WHEN NOT (CASE WHEN f.use_term_date THEN (r.term_date IS NULL OR r.term_date > q.q_end)
                           ELSE r.status = 'Active' END)
                 THEN 'Not employed at quarter end'
            WHEN r.days_in_territory < e.min_days
                 THEN 'Fewer than ' || e.min_days || ' days in territory'
            ELSE NULL END                                                 AS ineligible_reason
FROM r
CROSS JOIN run_flags f
CROSS JOIN plan_quarter q
CROSS JOIN plan_eligibility e;
