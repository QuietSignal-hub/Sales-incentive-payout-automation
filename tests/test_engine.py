"""End-to-end and rule-level tests for the IC engine.

    pytest -q
"""
from __future__ import annotations

import duckdb
import pandas as pd
import pytest

from src.icengine import engine, pipeline, qc, shadow_calc
from src.icengine.engine import Flags

CURVE_POINTS = [  # attainment -> payout % (plan document section 4)
    (0.00, 0.0), (0.849, 0.0), (0.85, 0.5), (0.925, 0.75), (1.00, 1.0),
    (1.10, 1.4), (1.25, 2.0), (1.60, 2.0),
]


@pytest.fixture(scope="module")
def con():
    c = engine.connect()
    yield c
    c.close()


@pytest.fixture(scope="module")
def run():
    """Run the full pipeline once (without the slow artifact builders)."""
    pipeline.main(build_artifacts=False)
    c = duckdb.connect(str(engine.ROOT / "output" / "ic_engine.duckdb"), read_only=True)
    yield c
    c.close()


@pytest.mark.parametrize("att,expected", CURVE_POINTS)
def test_payout_curve_sql(con, att, expected):
    got = con.execute("SELECT payout_curve(?, 0.85, 0.5, 1.25, 2.0)", [att]).fetchone()[0]
    assert got == pytest.approx(expected)


@pytest.mark.parametrize("att,expected", CURVE_POINTS)
def test_payout_curve_python(att, expected):
    got = shadow_calc.curve(pd.Series([att]), 0.85, 0.5, 1.25, 2.0).iloc[0]
    assert got == pytest.approx(expected)


def test_planted_errors_are_detected(con):
    engine.set_flags(con, Flags())
    res = qc.run_sql_checks(con)
    assert len(res["QC01"]) == 451          # re-sent New York week
    assert len(res["QC02"]) == 1            # volume spike in that week
    assert len(res["QC04"]) == 12           # prescribers on unaligned ZIPs
    assert len(res["QC05"]) == 1            # mis-keyed territory
    assert len(res["QC06"]) == 1            # open assignment after termination
    assert len(res["QC07"]) == 1            # terminated but "Active"
    assert len(res["QC10"]) == 1            # decimal-shifted goal breaks control total
    for release_check in ["QC12", "QC13", "QC14", "QC15"]:
        assert res[release_check].empty, release_check


def test_uncorrected_run_trips_release_checks(con):
    engine.set_flags(con, Flags.none())
    res = qc.run_sql_checks(con)
    assert any("1183" in d for d in res["QC12"].detail)   # decimal-shifted goal
    assert len(res["QC15"]) == 1                          # rep pointing at a missing territory
    engine.set_flags(con, Flags())


def test_eligibility_rules(con):
    engine.set_flags(con, Flags())
    e = engine.df(con, "SELECT * FROM rep_eligibility").set_index("emp_id")
    seg = engine.df(con, "SELECT * FROM rep_segments")
    roster = engine.df(con, "SELECT * FROM raw_roster")
    # R1: anyone terminated on or before quarter end is ineligible
    termed = roster[roster.term_date.notna() & (roster.term_date <= pd.Timestamp("2026-09-30"))].emp_id
    for emp in set(termed) & set(e.index):
        assert e.loc[emp, "ineligible_reason"] == "Not employed at quarter end"
    # R2: a new hire with fewer than 30 days is ineligible
    short = e[e.days_in_territory < 30]
    assert len(short) >= 1 and (short.ineligible_reason == "Fewer than 30 days in territory").all()
    # R4: the transfer rep has two segments covering the full quarter
    multi = seg.groupby("emp_id").filter(lambda g: len(g) > 1)
    assert multi.emp_id.nunique() == 1 and multi.days_in_territory.sum() == 92
    # R3: leave days reduce paid days
    loa = e[e.loa_days > 0]
    assert len(loa) == 4 and (loa.paid_days == loa.days_in_territory - loa.loa_days).all()


def test_pipeline_releases_and_reconciles(run):
    summary = run.execute("SELECT * FROM qc_summary").df()
    assert qc.release_decision(summary) == (True, "CLEARED FOR PAYROLL")
    recon = run.execute("SELECT * FROM shadow_reconciliation").df()
    assert recon.match.all() and len(recon) == 121
    wf = run.execute("SELECT * FROM qc_waterfall ORDER BY step").df()
    released = run.execute("SELECT round(sum(payout_usd), 2) FROM final_rep_payouts").fetchone()[0]
    assert wf.total_usd.iloc[-1] == pytest.approx(released, abs=0.01)
    assert wf.total_usd.iloc[0] == pytest.approx(released - wf.delta_usd.sum(), abs=0.05)


def test_payouts_never_exceed_cap(run):
    max_pct = run.execute("""SELECT max(payout_usd / nullif(prorated_target_usd, 0))
                             FROM final_rep_payouts WHERE eligible""").fetchone()[0]
    assert max_pct <= 2.0 + 1e-9


@pytest.mark.slow
def test_excel_workbook_reconciles(run):
    formulas = pytest.importorskip("formulas")
    from src.icengine import build_excel
    path = build_excel.build(run, engine.load_plan())
    sol = formulas.ExcelModel().loads(path).finish().calculate()
    status = next(v.value[0, 0] for k, v in sol.items() if k.upper().endswith("SUMMARY'!B14"))
    mismatches = next(v.value[0, 0] for k, v in sol.items() if k.upper().endswith("SUMMARY'!B6"))
    assert status == "RECONCILED" and mismatches == 0
