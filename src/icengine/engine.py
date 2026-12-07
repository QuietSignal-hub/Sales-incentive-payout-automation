"""DuckDB IC calculation engine: loads the feeds, applies the SQL layer, runs scenarios."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, fields
from pathlib import Path

import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw"
CORR = ROOT / "data" / "corrections"
SQL = Path(__file__).resolve().parent / "sql"
CONFIG = ROOT / "config" / "plan_q3_2026.json"

CALC_SQL = ["01_staging.sql", "02_eligibility.sql", "03_payout.sql", "04_scorecard.sql"]


@dataclass(frozen=True)
class Flags:
    """Each data fix can be switched off to measure what it is worth."""
    dedupe_sales: bool = True               # F1
    apply_alignment_additions: bool = True  # F2
    apply_roster_corrections: bool = True   # F3
    use_term_date: bool = True              # F4
    prorate_loa: bool = True                # F5
    apply_goal_corrections: bool = True     # F6

    @classmethod
    def none(cls) -> "Flags":
        return cls(**{f.name: False for f in fields(cls)})


def load_plan() -> dict:
    return json.loads(CONFIG.read_text())


def _csv(con: duckdb.DuckDBPyConnection, table: str, path: Path, types: dict[str, str]) -> None:
    cols = ", ".join(f"'{k}': '{v}'" for k, v in types.items())
    con.execute(f"CREATE OR REPLACE TABLE {table} AS "
                f"SELECT * FROM read_csv('{path}', header=true, columns={{{cols}}})")


def connect(db_path: Path | str = ":memory:", plan: dict | None = None) -> duckdb.DuckDBPyConnection:
    plan = plan or load_plan()
    con = duckdb.connect(str(db_path))
    V, D, I = "VARCHAR", "DATE", "INTEGER"
    _csv(con, "raw_weekly_rx", RAW / "weekly_rx.csv",
         dict(week_ending=D, hcp_id=V, product=V, trx=I, nrx=I, nbrx=I))
    _csv(con, "raw_hcp", RAW / "hcp_master.csv", dict(hcp_id=V, zip=V, specialty=V))
    _csv(con, "raw_alignment", RAW / "alignment_zip_territory.csv",
         dict(zip=V, territory_id=V, effective_date=D))
    _csv(con, "raw_territories", RAW / "territories.csv",
         dict(territory_id=V, territory_name=V, district_id=V, district_name=V, region_id=V, region_name=V))
    _csv(con, "raw_roster", RAW / "roster.csv",
         dict(emp_id=V, first_name=V, last_name=V, title=V, territory_id=V, assignment_start=D,
              assignment_end=D, hire_date=D, term_date=D, status=V))
    _csv(con, "raw_leave", RAW / "hr_leave.csv",
         dict(emp_id=V, leave_type=V, leave_start=D, leave_end=D))
    _csv(con, "raw_goals", RAW / "goals_q3_2026.csv", dict(territory_id=V, component_id=V, goal=I))
    _csv(con, "raw_national_goals", RAW / "national_goals_q3_2026.csv",
         dict(component_id=V, national_goal=I))
    _csv(con, "corr_alignment_additions", CORR / "alignment_additions.csv",
         dict(zip=V, territory_id=V, effective_date=D, reason=V, approved_by=V, approved_on=D))
    _csv(con, "corr_roster", CORR / "roster_corrections.csv",
         dict(emp_id=V, original_territory_id=V, corrected_territory_id=V, reason=V,
              approved_by=V, approved_on=D))
    _csv(con, "corr_goals", CORR / "goal_corrections.csv",
         dict(territory_id=V, component_id=V, loaded_goal=I, corrected_goal=I, reason=V,
              approved_by=V, approved_on=D))

    # plan parameters as tables, so the SQL never hard-codes a number
    p, c, e, t = plan, plan["payout_curve"], plan["eligibility"], plan["qc_tolerances"]
    days = (pd.Timestamp(p["quarter_end"]) - pd.Timestamp(p["quarter_start"])).days + 1
    con.execute(f"""
        CREATE OR REPLACE TABLE plan_quarter AS SELECT
            DATE '{p['quarter_start']}' AS q_start, DATE '{p['quarter_end']}' AS q_end,
            {days} AS days_in_quarter, {p['weeks_in_quarter']} AS weeks_in_quarter,
            DATE '{p['first_week_ending']}' AS first_week, DATE '{p['last_week_ending']}' AS last_week,
            DATE '{p['prior_quarter_first_week_ending']}' AS prior_first_week,
            DATE '{p['prior_quarter_last_week_ending']}' AS prior_last_week,
            {p['target_incentive_usd']}::DOUBLE AS target_incentive""")
    con.execute(f"""
        CREATE OR REPLACE TABLE plan_curve AS SELECT
            {c['threshold_attainment']}::DOUBLE AS thr, {c['threshold_payout']}::DOUBLE AS thr_pay,
            {c['excellence_attainment']}::DOUBLE AS exc, {c['cap_payout']}::DOUBLE AS cap""")
    con.execute(f"CREATE OR REPLACE TABLE plan_eligibility AS SELECT {e['min_days_in_territory']} AS min_days")
    con.execute(f"""
        CREATE OR REPLACE TABLE plan_tolerances AS SELECT
            {t['goal_vs_national_pct']}::DOUBLE AS goal_vs_national_pct,
            {t['weekly_row_count_vs_median_pct']}::DOUBLE AS weekly_row_pct,
            {t['attainment_high']}::DOUBLE AS attainment_high,
            {t['attainment_low']}::DOUBLE AS attainment_low,
            {t['payout_vs_budget_pct']}::DOUBLE AS payout_vs_budget_pct""")
    comps = pd.DataFrame(plan["components"])[["component_id", "label", "product", "metric", "weight"]]
    con.register("_comps", comps)
    con.execute("CREATE OR REPLACE TABLE plan_components AS SELECT * FROM _comps")
    con.unregister("_comps")

    set_flags(con, Flags())
    for f in CALC_SQL:
        con.execute((SQL / f).read_text())
    return con


def set_flags(con: duckdb.DuckDBPyConnection, flags: Flags) -> None:
    cols = ", ".join(f"{str(getattr(flags, f.name)).upper()} AS {f.name}" for f in fields(Flags))
    con.execute(f"CREATE OR REPLACE TABLE run_flags AS SELECT {cols}")


def set_weights(con: duckdb.DuckDBPyConnection, weights: dict[str, float]) -> None:
    for cid, w in weights.items():
        con.execute("UPDATE plan_components SET weight = ? WHERE component_id = ?", [w, cid])


def qc_queries() -> dict[str, str]:
    text = (SQL / "qc_checks.sql").read_text()
    parts = re.split(r"^-- name: (QC\d+)\s*$", text, flags=re.M)
    return {parts[i]: parts[i + 1].strip().rstrip(";") for i in range(1, len(parts), 2)}


def df(con: duckdb.DuckDBPyConnection, sql: str) -> pd.DataFrame:
    return con.execute(sql).df()
