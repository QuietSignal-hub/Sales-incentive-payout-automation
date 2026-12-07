"""Build the self-contained HTML dashboard (works offline: open dashboard/index.html)."""
from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd

from . import engine

TEMPLATE = Path(__file__).resolve().parent / "dashboard_template.html"
OUT = engine.ROOT / "dashboard" / "index.html"


def _clean(v):
    if isinstance(v, float):
        return None if math.isnan(v) else round(v, 6)
    if isinstance(v, (pd.Timestamp,)):
        return v.date().isoformat()
    if hasattr(v, "isoformat"):
        return v.isoformat()
    if hasattr(v, "item"):
        return _clean(v.item())
    return v


def rows(frame: pd.DataFrame) -> list[list]:
    return [[_clean(v) for v in r] for r in frame.itertuples(index=False)]


def build(con, plan: dict, seg: pd.DataFrame, growth: pd.DataFrame) -> str:
    q = lambda sql: engine.df(con, sql)  # noqa: E731
    reps = q("""SELECT emp_id, first_name || ' ' || last_name AS name, territory_id, territory_name,
                       district_name, region_name, eligible, coalesce(ineligible_reason, '') AS reason,
                       n_segments, days_in_territory, loa_days, paid_days, proration,
                       prorated_target_usd, orv_trx_usd, orv_nbrx_usd, lun_nbrx_usd, payout_usd
                FROM final_rep_payouts ORDER BY region_name, district_name, territory_id""")
    terr = q("""SELECT territory_id, any_value(territory_name), any_value(district_id), any_value(district_name),
                       any_value(region_name),
                       max(goal) FILTER (WHERE component_id='ORV_TRX'), max(goal) FILTER (WHERE component_id='ORV_NBRX'),
                       max(goal) FILTER (WHERE component_id='LUN_NBRX'),
                       max(actual) FILTER (WHERE component_id='ORV_TRX'), max(actual) FILTER (WHERE component_id='ORV_NBRX'),
                       max(actual) FILTER (WHERE component_id='LUN_NBRX'),
                       max(attainment) FILTER (WHERE component_id='ORV_TRX'), max(attainment) FILTER (WHERE component_id='ORV_NBRX'),
                       max(attainment) FILTER (WHERE component_id='LUN_NBRX')
                FROM final_territory_attainment GROUP BY territory_id ORDER BY territory_id""")
    sc = q("""SELECT territory_id, week_of_quarter, week_ending, rep_name, coalesce(emp_id, ''),
                     composite_pacing, orv_trx_pacing, orv_nbrx_pacing, lun_nbrx_pacing,
                     projected_payout_usd, national_rank, district_rank
              FROM final_scorecard_summary ORDER BY territory_id, week_of_quarter""")
    scc = q("""SELECT territory_id, component_id, week_of_quarter, qtd_actual, qtd_goal, quarter_goal,
                      remaining_to_goal
               FROM final_scorecard_component ORDER BY territory_id, component_id, week_of_quarter""")
    seg_w = seg.pivot_table(index=["emp_id", "territory_id", "proration", "eligible"],
                            columns="component_id", values="attainment", aggfunc="first").reset_index()
    seg_w = seg_w[["emp_id", "territory_id", "ORV_TRX", "ORV_NBRX", "LUN_NBRX", "proration", "eligible"]]
    qcs = q("SELECT * FROM qc_summary")
    wf = q("SELECT * FROM qc_waterfall ORDER BY step")
    ri = q("SELECT * FROM qc_rep_impacts")
    ex = q("""SELECT check_id, found_in, entity, detail FROM (
                SELECT *, row_number() OVER (PARTITION BY check_id) rn FROM qc_exceptions) WHERE rn <= 12""")
    scen = q("SELECT * FROM plan_whatif")
    ok = bool((qcs.status.isin(["OPEN"]) & (qcs.severity == "Blocker")).sum() == 0)

    data = dict(
        meta=dict(plan_name=plan["plan_name"], quarter=plan["quarter"], target=plan["target_incentive_usd"],
                  curve=plan["payout_curve"], components=plan["components"],
                  legacy=plan["legacy_plan_weights"], released=ok,
                  decision="CLEARED FOR PAYROLL" if ok else "BLOCKED",
                  weeks=sorted({str(w)[:10] for w in sc.week_ending})),
        reps=dict(cols=list(reps.columns), rows=rows(reps)),
        terr=rows(terr),
        sc=rows(sc),
        scc=rows(scc),
        seg=rows(seg_w),
        growth={r.emp_id: round(r.new_patient_growth, 6) for r in growth.itertuples()},
        qc=dict(cols=list(qcs.columns), rows=rows(qcs)),
        wf=dict(cols=list(wf.columns), rows=rows(wf)),
        ri=dict(cols=list(ri.columns), rows=rows(ri)),
        ex=rows(ex),
        scen=dict(cols=list(scen.columns), rows=rows(scen)),
    )
    html = TEMPLATE.read_text().replace("/*__DATA__*/null", json.dumps(data, separators=(",", ":")))
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(html)
    return str(OUT)
