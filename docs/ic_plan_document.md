# HIV Specialty Field Force: Incentive Compensation Plan, 2026-Q3

> **Synthetic.** The company, products (Orvexa, Lunaris LA), reps and prescribers are fictional.
> The document follows the structure of a real IC plan document so the engine has a spec to implement.

## 1. Purpose

Reward HIV Specialty Representatives for growing the number of patients who start on, or switch
to, our two brands, while keeping the existing patient base on therapy.

| Brand | Type | What the plan rewards |
|---|---|---|
| **Orvexa** | Once-daily oral single-tablet regimen (mature brand) | Keep the base (TRx), win new starts and switches (NBRx) |
| **Lunaris LA** | Long-acting injectable (launch brand) | New starts and switches (NBRx) |

### Why the plan is weighted toward NBRx

People living with HIV usually stay on a working regimen for years. Most of a territory's total
prescriptions (TRx) are patients who started long ago, so TRx mostly measures history, not this
quarter's selling. **New-to-brand prescriptions (NBRx)** are the leading indicator of growth: a
new patient, or a patient switching regimens, choosing our brand.

The legacy plan paid 60% on Orvexa TRx. Re-pricing 2026-Q3 under both plans (see
`output/plan_whatif_2026Q3.csv`):

| | Plan A: legacy 60/20/20 | **Plan B: released 25/35/40** |
|---|---|---|
| Quarter cost | $1,011,111 | **$994,352** (-1.7%) |
| Rank correlation of payout with new-patient growth | 0.84 | **0.92** |
| Avg payout, top-quartile growers | 135% of target | **153%** |
| Avg payout, bottom-quartile growers | 61% of target | **39%** |

Plan B costs less and moves money from reps whose territories are not growing to reps whose
territories are.

## 2. Eligibility

| Rule | Detail |
|---|---|
| **R1** Employed at quarter end | Must be employed on the last day of the quarter (2026-09-30). The **HR termination date** decides this, not the roster status field. |
| **R2** Minimum time in role | At least **30 days** in a territory during the quarter. New hires under 30 days are paid outside this plan (new-hire guarantee). |
| **R3** Leave of absence | Payout is prorated by **paid days / 92**, where paid days = days in territory minus approved leave days. |
| **R4** Transfers | A rep who changes territory mid-quarter is paid on each territory's results, weighted by days in each (one "segment" per territory). |
| **R5** Vacancies | Sales in a vacant territory still count toward that territory's results. Nobody is paid for vacant days. |

## 3. Target incentive and components

Target incentive: **$9,000 per rep per quarter** at 100% attainment on every component.

| Component | Metric | Weight | Target $ |
|---|---|---|---|
| ORV_TRX | Orvexa total prescriptions | 25% | $2,250 |
| ORV_NBRX | Orvexa new-to-brand prescriptions | 35% | $3,150 |
| LUN_NBRX | Lunaris LA new-to-brand prescriptions | 40% | $3,600 |

## 4. Payout curve (applied to each component)

| Goal attainment | Payout % of component target |
|---|---|
| Below 85% | 0% (threshold) |
| 85% | 50% |
| 85% to 100% | Linear from 50% to 100% |
| 100% | 100% |
| 100% to 125% | Linear from 100% to 200% (each +1% attainment adds +4% payout) |
| 125% and above | **200% (cap)** |

```
payout % = 0                                         if att < 85%
         = 50% + (att - 85%) / 15% x 50%             if 85% <= att < 100%
         = min(200%, 100% + (att - 100%) / 25% x 100%)  if att >= 100%
```

**Rep payout** = sum over segments and components of
`$9,000 x weight x payout % x paid days / 92`, rounded to the cent.

## 5. Goal setting

1. **National goal** per component = forecast for the quarter.
2. **Territory share** = 70% x territory share of prior-quarter (Q2) actuals + 30% x territory
   share of Q2 HIV market TRx (potential).
3. Territory goal = national goal x territory share, rounded to whole prescriptions.
4. Control total: territory goals must sum to the national goal within 0.5% (QC10).

Blending in market potential stops goals from simply carrying forward history: a territory with a
large untapped HIV market gets a stretch goal.

## 6. Data sources and crediting

| Feed | Grain | Use |
|---|---|---|
| Weekly Rx (Xponent-style) | Prescriber x product x week | TRx / NRx / NBRx actuals |
| Prescriber master | Prescriber | ZIP code, specialty |
| ZIP-to-territory alignment | ZIP | Credits each prescriber's Rx to one territory |
| Field roster | Rep x territory assignment | Who covers what, and when |
| HR leave feed | Rep x leave period | Proration (R3) |
| Territory goals + national control total | Territory x component | Attainment denominator |

Sales are credited **prescriber -> ZIP -> territory**. Quarter actuals use weeks ending 2026-07-03
through 2026-09-25 (13 weeks).

## 7. Quality control and release

No payout file is released until every **Blocker** check passes or is resolved through an
approved adjustment (`data/corrections/`, with approver and date). Sixteen checks run every cycle;
see `src/icengine/sql/qc_checks.sql` and `output/qc_report_2026Q3.md`.

Two independent calculations must agree to the cent for every rep before release:

1. the DuckDB SQL engine (system of record), and
2. a pandas shadow calculation that shares no code with it (QC16).

The Excel reconciliation workbook is a third, formula-based check that Finance and the field
operations leads can audit cell by cell.

## 8. Field inquiries

Reps see QTD pacing, rank and projected payout on the weekly scorecard. Questions about sales
credit (for example, a prescriber who moved practices) go to Sales Ops through the inquiry
process. Approved changes are logged in `data/corrections/` and applied in the next run, so every
adjustment stays traceable.
