"""Run one IC cycle end to end: load -> QC -> calculate -> reconcile -> publish.

    python -m src.icengine.pipeline
"""
from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path

import pandas as pd

from . import engine, qc, shadow_calc, whatif
from .engine import Flags

ROOT = engine.ROOT
OUT = ROOT / "output"
TAB = OUT / "tableau"
TAG = "2026Q3"

WATERFALL = [
    ("F1", "dedupe_sales", "Remove re-sent New York week", "QC01"),
    ("F2", "apply_alignment_additions", "Credit prescribers on new ZIPs", "QC04"),
    ("F3", "apply_roster_corrections", "Fix mis-keyed roster territory", "QC05"),
    ("F4", "use_term_date", "Apply HR termination dates", "QC07"),
    ("F5", "prorate_loa", "Prorate leaves of absence", "QC08"),
    ("F6", "apply_goal_corrections", "Correct decimal-shifted goal", "QC10"),
]


def log(msg: str, lines: list[str], t0: float) -> None:
    line = f"[{time.perf_counter() - t0:6.2f}s] {msg}"
    print(line)
    lines.append(line)


def payouts(con) -> pd.DataFrame:
    return engine.df(con, "SELECT * FROM rep_payouts ORDER BY emp_id")


def run_waterfall(con) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Turn the fixes on one at a time, starting from the uncorrected 'manual' calculation."""
    flags = Flags.none()
    engine.set_flags(con, flags)
    prev = payouts(con)[["emp_id", "first_name", "last_name", "payout_usd"]]
    steps = [dict(step=0, fix="F0", label="Uncorrected calculation (manual process)", check_id="",
                  total_usd=round(prev.payout_usd.sum(), 2), delta_usd=0.0, reps_affected=0,
                  overpayment_prevented_usd=0.0, underpayment_prevented_usd=0.0)]
    rep_impacts = []
    for i, (fix, flag, label, check_id) in enumerate(WATERFALL, start=1):
        flags = replace(flags, **{flag: True})
        engine.set_flags(con, flags)
        cur = payouts(con)[["emp_id", "first_name", "last_name", "payout_usd"]]
        m = prev.merge(cur, on="emp_id", how="outer", suffixes=("_before", "_after"))
        m["delta"] = (m.payout_usd_after.fillna(0) - m.payout_usd_before.fillna(0)).round(2)
        changed = m[m.delta.abs() > 0.005]
        steps.append(dict(step=i, fix=fix, label=label, check_id=check_id,
                          total_usd=round(cur.payout_usd.sum(), 2),
                          delta_usd=round(changed.delta.sum(), 2), reps_affected=len(changed),
                          overpayment_prevented_usd=round(-changed.delta[changed.delta < 0].sum(), 2),
                          underpayment_prevented_usd=round(changed.delta[changed.delta > 0].sum(), 2)))
        for r in changed.itertuples():
            name = r.first_name_after if isinstance(r.first_name_after, str) else r.first_name_before
            last = r.last_name_after if isinstance(r.last_name_after, str) else r.last_name_before
            rep_impacts.append(dict(fix=fix, label=label, emp_id=r.emp_id, rep_name=f"{name} {last}",
                                    before_usd=r.payout_usd_before, after_usd=r.payout_usd_after,
                                    delta_usd=r.delta))
        prev = cur
    return pd.DataFrame(steps), pd.DataFrame(rep_impacts)


def materialize(con) -> None:
    for t, v in [("final_rep_payouts", "rep_payouts"),
                 ("final_segment_component", "segment_component_payouts"),
                 ("final_territory_attainment", "territory_attainment"),
                 ("final_scorecard_summary", "scorecard_summary"),
                 ("final_scorecard_component", "scorecard_component"),
                 ("final_rep_eligibility", "rep_eligibility")]:
        con.execute(f"CREATE OR REPLACE TABLE {t} AS SELECT * FROM {v}")


def whatif_inputs(con) -> tuple[pd.DataFrame, pd.DataFrame]:
    seg = engine.df(con, """
        SELECT s.emp_id, s.territory_id, s.component_id, s.attainment, s.proration,
               e.ineligible_reason IS NULL AS eligible
        FROM final_segment_component s JOIN final_rep_eligibility e USING (emp_id)""")
    growth = engine.df(con, """
        WITH g AS (
            SELECT territory_id,
                   sum(actual) FILTER (WHERE component_id <> 'ORV_TRX')       AS nbrx_q3,
                   sum(prior_actual) FILTER (WHERE component_id <> 'ORV_TRX') AS nbrx_q2,
                   sum(actual) FILTER (WHERE component_id = 'ORV_TRX')        AS trx_q3,
                   sum(prior_actual) FILTER (WHERE component_id = 'ORV_TRX')  AS trx_q2
            FROM final_territory_attainment GROUP BY 1)
        SELECT p.emp_id, p.territory_id,
               g.nbrx_q3 / g.nbrx_q2 - 1 AS new_patient_growth,
               g.trx_q3 / g.trx_q2 - 1   AS trx_growth
        FROM final_rep_payouts p JOIN g USING (territory_id)
        WHERE p.eligible AND p.n_segments = 1 AND p.proration = 1""")
    return seg, growth


def write_outputs(con, summary, exceptions, waterfall, rep_impacts, recon, scen, decision, runlog):
    OUT.mkdir(exist_ok=True)
    TAB.mkdir(exist_ok=True)
    rp = engine.df(con, "SELECT * FROM final_rep_payouts ORDER BY region_id, district_id, territory_id, emp_id")
    payout_file = rp[["emp_id", "first_name", "last_name", "territory_id", "territory_name",
                      "district_name", "region_name", "eligible", "ineligible_reason", "n_segments",
                      "days_in_territory", "loa_days", "paid_days", "proration", "prorated_target_usd",
                      "orv_trx_usd", "orv_nbrx_usd", "lun_nbrx_usd", "payout_usd"]]
    payout_file.to_csv(OUT / f"payout_file_{TAG}.csv", index=False)
    summary.to_csv(OUT / f"qc_summary_{TAG}.csv", index=False)
    exceptions.to_csv(OUT / f"qc_exceptions_{TAG}.csv", index=False)
    waterfall.to_csv(OUT / f"qc_waterfall_{TAG}.csv", index=False)
    rep_impacts.to_csv(OUT / f"qc_rep_impacts_{TAG}.csv", index=False)
    recon.to_csv(OUT / f"shadow_reconciliation_{TAG}.csv", index=False)
    scen.to_csv(OUT / f"plan_whatif_{TAG}.csv", index=False)
    sc = engine.df(con, """
        SELECT s.week_ending, s.week_of_quarter, s.region_name, s.district_name, s.territory_id,
               s.territory_name, s.emp_id, s.rep_name, s.composite_pacing, s.orv_trx_pacing,
               s.orv_nbrx_pacing, s.lun_nbrx_pacing, s.projected_payout_usd, s.national_rank, s.district_rank
        FROM final_scorecard_summary s ORDER BY week_ending, national_rank""")
    sc.to_csv(OUT / f"weekly_scorecard_{TAG}.csv", index=False)

    # Tableau extracts: flat, denormalized, one grain per file
    rp.to_csv(TAB / "rep_payouts.csv", index=False)
    engine.df(con, """
        SELECT a.*, r.rep_name FROM final_territory_attainment a
        LEFT JOIN (SELECT territory_id, rep_name FROM final_scorecard_summary
                   WHERE week_of_quarter = 13) r USING (territory_id)""").to_csv(
        TAB / "territory_component.csv", index=False)
    engine.df(con, """
        SELECT c.*, s.rep_name, s.emp_id, s.territory_name, s.district_name, s.region_name,
               s.national_rank, s.district_rank, s.composite_pacing
        FROM final_scorecard_component c
        JOIN final_scorecard_summary s USING (territory_id, week_ending)""").to_csv(
        TAB / "weekly_scorecard_long.csv", index=False)
    summary.to_csv(TAB / "qc_summary.csv", index=False)
    waterfall.to_csv(TAB / "qc_waterfall.csv", index=False)

    # persist QC artifacts in the database too
    for name, frame in [("qc_summary", summary), ("qc_exceptions", exceptions),
                        ("qc_waterfall", waterfall), ("qc_rep_impacts", rep_impacts),
                        ("shadow_reconciliation", recon), ("plan_whatif", scen)]:
        con.register("_f", frame)
        con.execute(f"CREATE OR REPLACE TABLE {name} AS SELECT * FROM _f")
        con.unregister("_f")

    write_qc_report(summary, exceptions, waterfall, rep_impacts, decision, runlog, rp)


def _md_table(frame: pd.DataFrame) -> str:
    cols = list(frame.columns)
    lines = ["| " + " | ".join(cols) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    for r in frame.itertuples(index=False):
        lines.append("| " + " | ".join("" if pd.isna(v) else str(v) for v in r) + " |")
    return "\n".join(lines)


def write_qc_report(summary, exceptions, waterfall, rep_impacts, decision, runlog, rp) -> None:
    ok, text = decision
    w = waterfall
    over = w.overpayment_prevented_usd.sum()
    under = w.underpayment_prevented_usd.sum()
    s = summary.copy()
    s["usd_impact"] = s.usd_impact.map(lambda v: "" if pd.isna(v) else f"${v:,.0f}")
    wf = w[["step", "label", "check_id", "reps_affected", "delta_usd", "total_usd"]].copy()
    wf["delta_usd"] = wf.delta_usd.map(lambda v: f"{v:+,.2f}")
    wf["total_usd"] = wf.total_usd.map(lambda v: f"{v:,.2f}")
    ri = rep_impacts.copy()
    for col in ["before_usd", "after_usd", "delta_usd"]:
        ri[col] = ri[col].map(lambda v: "" if pd.isna(v) else f"{v:,.2f}")
    body = f"""# QC & Release Report: IC cycle {TAG}

**Release decision: {text}**

*Synthetic data. Generated by `python -m src.icengine.pipeline`.*

## Summary

- Reps on payout file: **{len(rp)}** ({int(rp.eligible.sum())} eligible)
- Total payout: **${rp.payout_usd.sum():,.2f}** vs budget ${rp.prorated_target_usd.sum():,.2f}
  ({rp.payout_usd.sum() / rp.prorated_target_usd.sum() - 1:+.1%})
- QC caught **${over:,.2f} in overpayments** and **${under:,.2f} in underpayments** before release
  ({int(w.reps_affected.sum())} rep payouts corrected).

## Check results

{_md_table(s[["check_id", "name", "stage", "severity", "records_flagged", "status", "usd_impact", "resolution"]])}

## Payout waterfall: uncorrected -> released

{_md_table(wf)}

## Rep-level corrections

{_md_table(ri[["fix", "emp_id", "rep_name", "before_usd", "after_usd", "delta_usd"]])}

## Exception detail (first 5 records per check)

{_md_table(exceptions.groupby("check_id").head(5)[["check_id", "found_in", "entity", "detail"]])}

## Run log

```
{chr(10).join(runlog)}
```
"""
    (OUT / f"qc_report_{TAG}.md").write_text(body)


def main(build_artifacts: bool = True) -> None:
    t0 = time.perf_counter()
    runlog: list[str] = []
    OUT.mkdir(exist_ok=True)
    db = OUT / "ic_engine.duckdb"
    db.unlink(missing_ok=True)
    plan = engine.load_plan()
    con = engine.connect(db, plan)
    for t in ["raw_weekly_rx", "raw_hcp", "raw_alignment", "raw_roster", "raw_leave", "raw_goals"]:
        log(f"loaded {t}: {con.execute(f'SELECT count(*) FROM {t}').fetchone()[0]:,} rows", runlog, t0)

    waterfall, rep_impacts = run_waterfall(con)
    log(f"waterfall: {len(WATERFALL)} fixes, uncorrected ${waterfall.total_usd.iloc[0]:,.2f} "
        f"-> released ${waterfall.total_usd.iloc[-1]:,.2f}", runlog, t0)

    engine.set_flags(con, Flags.none())
    pre = qc.run_sql_checks(con)
    engine.set_flags(con, Flags())
    final = qc.run_sql_checks(con)
    materialize(con)
    log("QC checks executed on uncorrected and corrected runs", runlog, t0)

    rp = engine.df(con, "SELECT * FROM final_rep_payouts")
    recon = shadow_calc.compare(rp)
    mismatches = int((~recon.match).sum())
    log(f"shadow calc: {int(recon.match.sum())}/{len(recon)} reps match to the cent", runlog, t0)

    summary = qc.summarize(final, pre, mismatches, waterfall)
    decision = qc.release_decision(summary)
    exceptions = qc.exceptions_long(final, pre)
    log(f"release decision: {decision[1]}", runlog, t0)

    seg, growth = whatif_inputs(con)
    scen = whatif.scenarios(seg, growth, plan)
    log(f"plan what-if: {len(scen)} scenarios on {len(growth)} full-quarter reps", runlog, t0)

    write_outputs(con, summary, exceptions, waterfall, rep_impacts, recon, scen, decision, runlog)
    log(f"outputs written to {OUT.relative_to(ROOT)}/", runlog, t0)

    if build_artifacts:
        from . import build_dashboard, build_excel
        build_excel.build(con, plan)
        log("Excel reconciliation workbook built", runlog, t0)
        build_dashboard.build(con, plan, seg, growth)
        log("HTML dashboard built", runlog, t0)
    con.close()


if __name__ == "__main__":
    main()
