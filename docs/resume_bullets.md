# Resume entry

Written to match the format of the current resume (bold key phrases, one line per bullet where possible).

**Field Force Incentive Compensation Engine & QC Pipeline** | GitHub · December 2026

- Automated a **quarterly incentive compensation cycle** for a simulated 120-territory pharma field force,
  turning a manual Excel process into a reproducible **SQL (DuckDB) + Python** pipeline over 202K weekly Rx records.
- Built **16 quality-control checks** (duplicates, unaligned ZIPs, roster/HR conflicts, goal tie-outs) that caught
  **$63.8K in payout errors** across 17 reps before release, and reconciled payouts to the cent in an
  **Excel workbook** and an independent shadow calculation.
- Designed a **weekly field scorecard and plan what-if dashboard** showing an NBRx-weighted plan cut cost 1.7%
  while raising payout for top-growth territories from 135% to 153% of target.

## Shorter version (two bullets)

- Automated a **quarterly incentive compensation** cycle for a simulated 120-territory pharma field force in
  **SQL and Python**, with **16 QC checks** that caught **$63.8K in payout errors** before release.
- Reconciled payouts to the cent across **SQL, Python and Excel**, and built a **weekly field scorecard** and
  plan what-if dashboard comparing TRx- vs NBRx-weighted plans.

## Skills line update

Move "Incentive Compensation Plans" out of *Familiar / Working Knowledge*, since this project now backs it:

- **Process**: ..., Incentive Compensation Calculation, Payout Reconciliation
- **Familiar / Working Knowledge**: Pharmaceutical Field Sales Operations, Territory Alignment

## Talking points if asked "is this real data?"

"No. It's synthetic, and I say so on the first slide. Real IC data is confidential, so I generated data
shaped like real feeds (prescriber-level weekly Rx, ZIP-to-territory alignment, roster, HR leave, goals) and
planted the kinds of errors those feeds really have. What I wanted to show is the process: catching errors
before release, reconciling independently, and explaining the plan to the field."
