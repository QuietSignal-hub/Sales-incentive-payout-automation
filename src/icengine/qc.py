"""QC framework: check catalog, execution, and release decision."""
from __future__ import annotations

from dataclasses import dataclass

import duckdb
import pandas as pd

from . import engine


@dataclass(frozen=True)
class Check:
    check_id: str
    name: str
    stage: str          # Input | Release
    area: str           # Sales feed | Alignment | Roster & HR | Goals | Payout
    severity: str       # Blocker | Warning | Info
    fix: str | None     # waterfall step that resolves it, if any
    resolution: str     # what the analyst does when the check fires


CATALOG = [
    Check("QC01", "Duplicate Rx records", "Input", "Sales feed", "Blocker", "F1",
          "Auto-dedupe on prescriber / product / week; notify data vendor of the re-sent file."),
    Check("QC02", "Weekly feed volume vs trailing average", "Input", "Sales feed", "Blocker", "F1",
          "Investigate the week; a spike usually means a re-sent file, a drop means a missing one."),
    Check("QC03", "Negative weekly Rx (reversals)", "Input", "Sales feed", "Warning", None,
          "Reviewed: valid pharmacy reversals, kept in the net count."),
    Check("QC04", "Prescriber ZIP not in alignment", "Input", "Alignment", "Blocker", "F2",
          "Alignment analyst adds the new ZIPs to the correct territory (approved adjustment)."),
    Check("QC05", "Roster territory not in territory master", "Input", "Roster & HR", "Blocker", "F3",
          "Roster analyst corrects the territory ID (approved adjustment)."),
    Check("QC06", "Overlapping territory assignments", "Input", "Roster & HR", "Blocker", "F4",
          "Close the open assignment at the HR termination date."),
    Check("QC07", "Roster status vs HR termination date", "Input", "Roster & HR", "Blocker", "F4",
          "Eligibility follows the HR termination date, not the roster status field."),
    Check("QC08", "Leave of absence in quarter", "Input", "Roster & HR", "Info", "F5",
          "Prorate payout by days on leave (plan rule R3)."),
    Check("QC09", "Vacant territory days", "Input", "Roster & HR", "Info", None,
          "Sales still count toward the territory; nobody is paid for vacant days."),
    Check("QC10", "Territory goals vs national control total", "Input", "Goals", "Blocker", "F6",
          "Trace the gap to the territory goal that does not tie out; reload the corrected goal."),
    Check("QC11", "Missing or non-positive goals", "Input", "Goals", "Blocker", None,
          "Request the missing goal from the goal-setting team before calculating."),
    Check("QC12", "Attainment outliers (>200% or <50%)", "Release", "Payout", "Warning", "F6",
          "Confirm goal and sales credit before releasing; outliers are usually data, not performance."),
    Check("QC13", "Component payout within 0% .. cap", "Release", "Payout", "Blocker", None,
          "Fix the curve configuration; nothing above cap may be paid."),
    Check("QC14", "Total payout vs budget (+/-15%)", "Release", "Payout", "Warning", None,
          "Explain the variance to Finance before release."),
    Check("QC15", "Eligibility integrity", "Release", "Payout", "Blocker", None,
          "No payout to ineligible reps; every eligible rep maps to a valid territory."),
    Check("QC16", "Shadow calculation (independent Python recompute)", "Release", "Payout", "Blocker", None,
          "Two independent calculations must agree to the cent for every rep."),
]
BY_ID = {c.check_id: c for c in CATALOG}


def run_sql_checks(con: duckdb.DuckDBPyConnection) -> dict[str, pd.DataFrame]:
    return {cid: engine.df(con, sql) for cid, sql in engine.qc_queries().items()}


def summarize(final: dict[str, pd.DataFrame], pre: dict[str, pd.DataFrame],
              shadow_mismatches: int, waterfall: pd.DataFrame) -> pd.DataFrame:
    """One row per check. `pre` = release checks on the uncorrected calculation."""
    # dollar impact of each fix is credited to the check named for it in the waterfall
    impact = waterfall[waterfall.check_id != ""].set_index("check_id")["delta_usd"].to_dict()
    rows = []
    for c in CATALOG:
        if c.check_id == "QC16":
            n_final, n_pre = shadow_mismatches, None
        else:
            n_final = len(final[c.check_id])
            n_pre = len(pre[c.check_id]) if c.stage == "Release" else None
        flagged = n_pre if n_pre is not None else n_final
        if c.stage == "Input":
            if n_final == 0:
                status = "PASS"
            elif c.severity == "Info":
                status = "INFO"
            elif c.fix:
                status = "RESOLVED"
            elif c.severity == "Warning":
                status = "REVIEWED"
            else:
                status = "OPEN"
        else:
            if n_final == 0:
                status = "RESOLVED" if (n_pre or 0) > 0 else "PASS"
            else:
                status = "REVIEWED" if c.severity == "Warning" else "OPEN"
        usd = round(impact[c.check_id], 2) if c.check_id in impact else None
        rows.append(dict(
            check_id=c.check_id, name=c.name, stage=c.stage, area=c.area, severity=c.severity,
            records_flagged=flagged,
            records_after_fixes=n_final if c.stage == "Release" else None,
            status=status, fix=c.fix,
            usd_impact=usd,
            resolution=c.resolution if (flagged or n_final) else "",
        ))
    return pd.DataFrame(rows)


def release_decision(summary: pd.DataFrame) -> tuple[bool, str]:
    open_blockers = summary[(summary.status == "OPEN") & (summary.severity == "Blocker")]
    if len(open_blockers):
        return False, "BLOCKED: " + ", ".join(open_blockers.check_id)
    return True, "CLEARED FOR PAYROLL"


def exceptions_long(final: dict[str, pd.DataFrame], pre: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Every flagged record, for the analyst's exception worklist."""
    out = []
    for cid, frame in final.items():
        src = pre[cid] if BY_ID[cid].stage == "Release" and len(pre[cid]) else frame
        when = "before corrections" if BY_ID[cid].stage == "Release" and len(pre[cid]) else "input feed"
        for r in src.itertuples(index=False):
            out.append(dict(check_id=cid, check_name=BY_ID[cid].name, severity=BY_ID[cid].severity,
                            found_in=when, entity=r.entity, detail=r.detail, value=r.value))
    return pd.DataFrame(out)
