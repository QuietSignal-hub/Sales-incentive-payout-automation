-- =====================================================================
-- 04_scorecard.sql
-- Weekly field scorecard: quarter-to-date (QTD) pacing for every territory.
-- QTD goal is phased linearly (goal x weeks elapsed / 13). Projected payout
-- applies the payout curve to pacing attainment at full-quarter eligibility.
-- =====================================================================

CREATE OR REPLACE VIEW scorecard_component AS
WITH qtd AS (
    SELECT territory_id, component_id, week_ending, week_of_quarter,
           sum(actual) OVER (PARTITION BY territory_id, component_id
                             ORDER BY week_of_quarter)                        AS qtd_actual,
           actual                                                             AS week_actual
    FROM territory_component_week
)
SELECT q.territory_id, q.component_id, c.label, c.weight,
       q.week_ending, q.week_of_quarter,
       q.week_actual,
       q.qtd_actual,
       g.goal                                                                 AS quarter_goal,
       g.goal * q.week_of_quarter::DOUBLE / p.weeks_in_quarter                AS qtd_goal,
       q.qtd_actual / nullif(g.goal * q.week_of_quarter::DOUBLE / p.weeks_in_quarter, 0) AS pacing,
       payout_curve(q.qtd_actual / nullif(g.goal * q.week_of_quarter::DOUBLE / p.weeks_in_quarter, 0),
                    k.thr, k.thr_pay, k.exc, k.cap)                           AS projected_payout_pct,
       greatest(0, g.goal - q.qtd_actual)                                     AS remaining_to_goal
FROM qtd q
JOIN plan_components c USING (component_id)
LEFT JOIN stg_goals g USING (territory_id, component_id)
CROSS JOIN plan_quarter p
CROSS JOIN plan_curve k;

CREATE OR REPLACE VIEW scorecard_summary AS
WITH s AS (
    SELECT territory_id, week_ending, week_of_quarter,
           sum(weight * pacing)                                                AS composite_pacing,
           sum(weight * projected_payout_pct)                                  AS projected_payout_pct,
           max(pacing) FILTER (WHERE component_id = 'ORV_TRX')                 AS orv_trx_pacing,
           max(pacing) FILTER (WHERE component_id = 'ORV_NBRX')                AS orv_nbrx_pacing,
           max(pacing) FILTER (WHERE component_id = 'LUN_NBRX')                AS lun_nbrx_pacing
    FROM scorecard_component
    GROUP BY ALL
),
rep_on_week AS (
    SELECT s.territory_id, s.week_ending, r.emp_id,
           r.first_name || ' ' || r.last_name AS rep_name
    FROM (SELECT DISTINCT territory_id, week_ending FROM s) s
    JOIN stg_roster r
      ON r.territory_id = s.territory_id
     AND s.week_ending BETWEEN r.assignment_start AND coalesce(r.assignment_end, DATE '9999-12-31')
    QUALIFY row_number() OVER (PARTITION BY s.territory_id, s.week_ending
                               ORDER BY r.assignment_start DESC) = 1
)
SELECT s.*,
       t.territory_name, t.district_id, t.district_name, t.region_id, t.region_name,
       r.emp_id,
       coalesce(r.rep_name, 'VACANT')                                           AS rep_name,
       p.target_incentive * s.projected_payout_pct                              AS projected_payout_usd,
       rank() OVER (PARTITION BY s.week_ending ORDER BY s.composite_pacing DESC) AS national_rank,
       rank() OVER (PARTITION BY s.week_ending, t.district_id
                    ORDER BY s.composite_pacing DESC)                           AS district_rank
FROM s
JOIN raw_territories t USING (territory_id)
LEFT JOIN rep_on_week r USING (territory_id, week_ending)
CROSS JOIN plan_quarter p;
