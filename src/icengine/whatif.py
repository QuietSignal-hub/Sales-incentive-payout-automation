"""Plan design what-if: re-price the quarter under different weights and curves.

The question an IC team asks before changing a plan: what does it cost, and does
it pay for the behavior the brand strategy needs? In HIV, patients are stable on
therapy for years, so TRx mostly reflects patients who started long ago. Growth
comes from new-to-brand starts and switches (NBRx). A plan weighted on TRx pays
reps for history; a plan weighted on NBRx pays for growth.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .shadow_calc import curve


def reprice(seg: pd.DataFrame, weights: dict[str, float], thr: float, thr_pay: float,
            exc: float, cap: float, target: float) -> pd.DataFrame:
    """seg: one row per rep x segment x component with attainment, proration, eligible."""
    x = seg.copy()
    x["w"] = x.component_id.map(weights)
    x["pct"] = curve(x.attainment, thr, thr_pay, exc, cap)
    x["usd"] = np.where(x.eligible, target * x.w * x.pct * x.proration, 0.0)
    return x.groupby("emp_id", as_index=False).usd.sum()


def evaluate(seg: pd.DataFrame, growth: pd.DataFrame, weights: dict[str, float], plan: dict,
             thr: float | None = None, exc: float | None = None, cap: float | None = None) -> dict:
    c = plan["payout_curve"]
    thr = c["threshold_attainment"] if thr is None else thr
    exc = c["excellence_attainment"] if exc is None else exc
    cap = c["cap_payout"] if cap is None else cap
    target = plan["target_incentive_usd"]
    pay = reprice(seg, weights, thr, c["threshold_payout"], exc, cap, target)
    full = growth.merge(pay, on="emp_id")             # full-quarter reps only (fair comparison)
    full["pay_pct"] = full.usd / target
    rank_corr = full.pay_pct.rank().corr(full.new_patient_growth.rank())
    top_q = full.new_patient_growth >= full.new_patient_growth.quantile(0.75)
    bot_q = full.new_patient_growth <= full.new_patient_growth.quantile(0.25)
    return dict(
        total_payout_usd=round(pay.usd.sum(), 2),
        avg_payout_pct_of_target=round(full.pay_pct.mean(), 4),
        payout_spread_p90_p10=round(full.pay_pct.quantile(0.9) - full.pay_pct.quantile(0.1), 4),
        reps_zero_payout=int((full.usd == 0).sum()),
        growth_alignment_spearman=round(rank_corr, 4),
        top_quartile_growers_avg_pct=round(full.pay_pct[top_q].mean(), 4),
        bottom_quartile_growers_avg_pct=round(full.pay_pct[bot_q].mean(), 4),
    )


def scenarios(seg: pd.DataFrame, growth: pd.DataFrame, plan: dict) -> pd.DataFrame:
    current = {c["component_id"]: c["weight"] for c in plan["components"]}
    legacy = plan["legacy_plan_weights"]
    rows = [
        ("Plan A: legacy TRx-weighted (60/20/20)", legacy, {}),
        ("Plan B: proposed NBRx-weighted (25/35/40)", current, {}),
        ("Plan B, threshold 90%", current, dict(thr=0.90)),
        ("Plan B, threshold 80%", current, dict(thr=0.80)),
        ("Plan B, cap 150%", current, dict(cap=1.5)),
        ("Plan B, cap 250% at 137.5%", current, dict(cap=2.5, exc=1.375)),
    ]
    out = []
    for name, w, kw in rows:
        r = evaluate(seg, growth, w, plan, **kw)
        out.append(dict(scenario=name, weights=" / ".join(f"{k} {v:.0%}" for k, v in w.items()),
                        **r))
    return pd.DataFrame(out)
