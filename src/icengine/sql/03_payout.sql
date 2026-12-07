-- =====================================================================
-- 03_payout.sql
-- Goal attainment -> payout curve -> prorated dollars.
--
-- Payout curve (per component, % of target incentive):
--   attainment <  85%   -> 0%            (threshold)
--   85%  .. 100%        -> 50% .. 100%   (linear)
--   100% .. 125%        -> 100% .. 200%  (linear, 4x slope "accelerator")
--   attainment >= 125%  -> 200%          (cap)
-- =====================================================================

CREATE OR REPLACE MACRO payout_curve(att, thr, thr_pay, exc, cap) AS
    CASE
        WHEN att IS NULL OR att < thr THEN 0.0
        WHEN att < 1.0 THEN thr_pay + (att - thr) / (1.0 - thr) * (1.0 - thr_pay)
        ELSE least(cap, 1.0 + (att - 1.0) / (exc - 1.0) * (cap - 1.0))
    END;

CREATE OR REPLACE VIEW territory_attainment AS
SELECT t.territory_id,
       t.territory_name, t.district_id, t.district_name, t.region_id, t.region_name,
       c.component_id, c.label, c.weight,
       g.goal,
       a.actual,
       a.prior_actual,
       a.actual / nullif(g.goal, 0)                                          AS attainment,
       payout_curve(a.actual / nullif(g.goal, 0), k.thr, k.thr_pay, k.exc, k.cap) AS payout_pct
FROM raw_territories t
CROSS JOIN plan_components c
CROSS JOIN plan_curve k
LEFT JOIN stg_goals g                    USING (territory_id, component_id)
LEFT JOIN territory_component_actuals a  USING (territory_id, component_id);

-- One row per rep x territory segment x component.
CREATE OR REPLACE VIEW segment_component_payouts AS
SELECT s.emp_id, s.first_name, s.last_name, s.territory_id, s.seg_start, s.seg_end,
       s.days_in_territory, s.loa_days, s.paid_days,
       c.component_id, c.weight,
       ta.goal, ta.actual, ta.attainment,
       coalesce(ta.payout_pct, 0.0)                                           AS payout_pct,
       s.paid_days::DOUBLE / q.days_in_quarter                                AS proration,
       CASE WHEN e.ineligible_reason IS NULL
            THEN q.target_incentive * c.weight * coalesce(ta.payout_pct, 0.0)
                 * s.paid_days::DOUBLE / q.days_in_quarter
            ELSE 0.0 END                                                       AS payout_usd
FROM rep_segments s
JOIN rep_eligibility e USING (emp_id)
CROSS JOIN plan_components c
CROSS JOIN plan_quarter q
LEFT JOIN territory_attainment ta
       ON ta.territory_id = s.territory_id AND ta.component_id = c.component_id;

-- Final payout file: one row per rep.
CREATE OR REPLACE VIEW rep_payouts AS
WITH comp AS (
    SELECT emp_id,
           sum(payout_usd) FILTER (WHERE component_id = 'ORV_TRX')  AS orv_trx_usd,
           sum(payout_usd) FILTER (WHERE component_id = 'ORV_NBRX') AS orv_nbrx_usd,
           sum(payout_usd) FILTER (WHERE component_id = 'LUN_NBRX') AS lun_nbrx_usd,
           sum(payout_usd)                                           AS total_usd
    FROM segment_component_payouts
    GROUP BY emp_id
),
home AS (   -- territory held at quarter end (or last held), for reporting
    SELECT emp_id, arg_max(territory_id, seg_end) AS territory_id
    FROM rep_segments GROUP BY emp_id
)
SELECT e.emp_id, e.first_name, e.last_name,
       h.territory_id,
       t.territory_name, t.district_id, t.district_name, t.region_id, t.region_name,
       e.n_segments, e.days_in_territory, e.loa_days, e.paid_days,
       e.paid_days::DOUBLE / q.days_in_quarter                          AS proration,
       e.ineligible_reason IS NULL                                     AS eligible,
       e.ineligible_reason,
       CASE WHEN e.ineligible_reason IS NULL
            THEN q.target_incentive * e.paid_days::DOUBLE / q.days_in_quarter
            ELSE 0 END                                                 AS prorated_target_usd,
       round(c.orv_trx_usd, 2)                                         AS orv_trx_usd,
       round(c.orv_nbrx_usd, 2)                                        AS orv_nbrx_usd,
       round(c.lun_nbrx_usd, 2)                                        AS lun_nbrx_usd,
       round(c.total_usd, 2)                                           AS payout_usd
FROM rep_eligibility e
JOIN comp c USING (emp_id)
JOIN home h USING (emp_id)
LEFT JOIN raw_territories t ON t.territory_id = h.territory_id
CROSS JOIN plan_quarter q;
