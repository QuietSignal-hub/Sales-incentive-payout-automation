"""Independent shadow calculation in pandas.

It shares no code with the SQL engine: it reads the raw CSVs and the approved
corrections and applies the plan rules from scratch. The release check QC16
requires both calculations to agree to the cent for every rep, which is how
IC teams catch logic errors before payroll.
"""
from __future__ import annotations

import pandas as pd

from .engine import CORR, RAW, load_plan


def curve(att: pd.Series, thr: float, thr_pay: float, exc: float, cap: float) -> pd.Series:
    att = att.fillna(0.0)
    below_target = thr_pay + (att - thr) / (1 - thr) * (1 - thr_pay)
    above_target = (1 + (att - 1) / (exc - 1) * (cap - 1)).clip(upper=cap)
    out = above_target.where(att >= 1, below_target)
    return out.where(att >= thr, 0.0)


def shadow_payouts(plan: dict | None = None) -> pd.DataFrame:
    plan = plan or load_plan()
    q_start, q_end = pd.Timestamp(plan["quarter_start"]), pd.Timestamp(plan["quarter_end"])
    days_q = (q_end - q_start).days + 1
    wk0, wk1 = pd.Timestamp(plan["first_week_ending"]), pd.Timestamp(plan["last_week_ending"])
    c = plan["payout_curve"]

    # sales credit
    rx = pd.read_csv(RAW / "weekly_rx.csv", parse_dates=["week_ending"])
    rx = rx.drop_duplicates(["week_ending", "hcp_id", "product"])
    rx = rx[(rx.week_ending >= wk0) & (rx.week_ending <= wk1)]
    hcp = pd.read_csv(RAW / "hcp_master.csv", dtype={"zip": str})
    align = pd.concat([pd.read_csv(RAW / "alignment_zip_territory.csv", dtype={"zip": str}),
                       pd.read_csv(CORR / "alignment_additions.csv", dtype={"zip": str})])
    rx = rx.merge(hcp[["hcp_id", "zip"]], on="hcp_id").merge(align[["zip", "territory_id"]], on="zip")

    comps = pd.DataFrame(plan["components"])
    actual_rows = []
    for comp in comps.itertuples():
        s = rx[rx["product"] == comp.product].groupby("territory_id")[comp.metric].sum()
        actual_rows.append(s.rename("actual").reset_index().assign(component_id=comp.component_id))
    actuals = pd.concat(actual_rows)

    goals = pd.read_csv(RAW / "goals_q3_2026.csv")
    gc = pd.read_csv(CORR / "goal_corrections.csv")
    goals = goals.merge(gc[["territory_id", "component_id", "corrected_goal"]], how="left",
                        on=["territory_id", "component_id"])
    goals["goal"] = goals.corrected_goal.fillna(goals.goal)
    att = goals.merge(actuals, how="left", on=["territory_id", "component_id"])
    att["actual"] = att.actual.fillna(0)
    att["payout_pct"] = curve(att.actual / att.goal, c["threshold_attainment"], c["threshold_payout"],
                              c["excellence_attainment"], c["cap_payout"])

    # roster segments
    ros = pd.read_csv(RAW / "roster.csv", parse_dates=["assignment_start", "assignment_end",
                                                       "hire_date", "term_date"])
    rc = pd.read_csv(CORR / "roster_corrections.csv")
    fix = dict(zip(zip(rc.emp_id, rc.original_territory_id), rc.corrected_territory_id))
    ros["territory_id"] = [fix.get((e, t), t) for e, t in zip(ros.emp_id, ros.territory_id)]
    ros["assignment_end"] = ros.assignment_end.fillna(ros.term_date)
    ros["seg_start"] = ros.assignment_start.clip(lower=q_start)
    ros["seg_end"] = ros.assignment_end.fillna(q_end).clip(upper=q_end)
    seg = ros[ros.seg_start <= ros.seg_end].copy()
    seg["days"] = (seg.seg_end - seg.seg_start).dt.days + 1

    leave = pd.read_csv(RAW / "hr_leave.csv", parse_dates=["leave_start", "leave_end"])
    seg["loa"] = 0
    for lv in leave.itertuples():
        m = seg.emp_id == lv.emp_id
        lo = seg.loc[m, "seg_start"].where(seg.loc[m, "seg_start"] > lv.leave_start, lv.leave_start)
        hi = seg.loc[m, "seg_end"].where(seg.loc[m, "seg_end"] < lv.leave_end, lv.leave_end)
        seg.loc[m, "loa"] += ((hi - lo).dt.days + 1).clip(lower=0)
    seg["paid_days"] = seg.days - seg.loa

    rep = seg.groupby("emp_id").agg(days=("days", "sum"), term_date=("term_date", "first"))
    rep["eligible"] = (rep.term_date.isna() | (rep.term_date > q_end)) & \
                      (rep.days >= plan["eligibility"]["min_days_in_territory"])

    # dollars
    x = seg.merge(att, on="territory_id").merge(comps[["component_id", "weight"]], on="component_id")
    x["usd"] = plan["target_incentive_usd"] * x.weight * x.payout_pct * x.paid_days / days_q
    out = x.groupby("emp_id").usd.sum().reindex(rep.index, fill_value=0.0)
    out = out.where(rep.eligible, 0.0).round(2)
    return out.rename("shadow_payout_usd").reset_index()


def compare(engine_payouts: pd.DataFrame) -> pd.DataFrame:
    s = shadow_payouts()
    m = engine_payouts[["emp_id", "payout_usd"]].merge(s, on="emp_id", how="outer")
    m["diff_usd"] = (m.payout_usd.fillna(0) - m.shadow_payout_usd.fillna(0)).round(2)
    m["match"] = m.diff_usd.abs() <= 0.01
    return m
