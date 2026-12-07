# Tableau Public build guide

Rebuild the IC dashboard in Tableau Public (free, runs on macOS) from the extracts the pipeline
writes to `output/tableau/`. About 60–90 minutes the first time. The HTML dashboard
(`dashboard/index.html`) is the reference for the finished design.

## 1. Data sources

| File | Grain | Rows | Use |
|---|---|---|---|
| `rep_payouts.csv` | One row per rep | 121 | Payout file, HQ view |
| `territory_component.csv` | Territory x component | 360 | Attainment, goal vs actual |
| `weekly_scorecard_long.csv` | Territory x component x week | 4,680 | Weekly field scorecard |
| `qc_summary.csv` | One row per QC check | 16 | QC & release view |
| `qc_waterfall.csv` | One row per fix | 7 | Payout waterfall |

Connect each file as its own data source (**Connect → Text file**). They don't need joining:
each sheet uses one source. Check types: `week_ending` = Date, `eligible` = Boolean,
`*_usd` = Number (decimal), `attainment` / `pacing` / `proration` = Number (decimal), formatted as %.

## 2. Calculated fields

**weekly_scorecard_long**

```
// Selected Week (parameter: integer, range 1..13, default 13)
[week_of_quarter] = [p Week]

// QTD vs pace label
STR(ROUND([pacing] * 100, 1)) + "% of goal pace"
```

**rep_payouts**

```
// Payout % of target
[payout_usd] / 9000

// Payout band (histogram bins; 8 bands of 25%)
IF [payout_usd] / 9000 >= 1.75 THEN "175–200%"
ELSE STR(INT([payout_usd] / 9000 / 0.25) * 25) + "–" + STR(INT([payout_usd] / 9000 / 0.25) * 25 + 25) + "%"
END

// Full quarter (for fair comparisons)
[eligible] AND [n_segments] = 1 AND [proration] = 1
```

**territory_component**

```
// Payout curve check (should equal payout_pct)
IF [attainment] < 0.85 THEN 0
ELSEIF [attainment] < 1 THEN 0.5 + ([attainment] - 0.85) / 0.15 * 0.5
ELSE MIN(2, 1 + ([attainment] - 1) / 0.25)
END
```

Add the curve check to a quick table next to `payout_pct`: if the two columns match, you have
re-derived the plan in Tableau. That's a good line for the interview.

## 3. Sheets

1. **KPI tiles**: four text sheets using `SUM([payout_usd])`, `SUM([prorated_target_usd])`,
   `COUNTD([emp_id])` filtered on `eligible`, and the QC totals from `qc_waterfall`
   (`SUM([overpayment_prevented_usd])`, `SUM([underpayment_prevented_usd])`).
2. **Payout distribution**: columns = `Payout band`, rows = `CNT([emp_id])`, filter `Full quarter = True`.
3. **District payout vs target**: bars = `SUM([payout_usd]) / SUM([prorated_target_usd])` by
   `district_name`, sorted descending, with a reference line at 1.0.
4. **Rep scorecard (weekly)**: from `weekly_scorecard_long`, filter `Selected Week`; text table of
   `label`, `qtd_actual`, `qtd_goal`, `pacing`, `remaining_to_goal`; filter on `territory_name`
   (single-value dropdown, shown).
5. **QTD vs goal pace**: line chart, columns = `week_of_quarter`, rows = `qtd_actual` and
   `qtd_goal` (dual measure on **one** shared axis, not a dual axis), filtered to one territory and
   one component.
6. **District leaderboard**: rows = `district_rank`, `territory_name`, `rep_name`; measures
   `composite_pacing`, projected payout; filter `Selected Week` and the selected territory's district.
7. **QC checks**: text table of `qc_summary` with `status` as a color legend (PASS / RESOLVED = green,
   REVIEWED = amber, INFO = blue, OPEN = red), always shown with the status text too, not color alone.
8. **Waterfall**: from `qc_waterfall`, Gantt bar chart: columns = running total
   (`RUNNING_SUM(SUM([delta_usd]))` + starting total), size = `-SUM([delta_usd])`, color =
   `SUM([delta_usd]) < 0` (overpayment prevented vs underpayment corrected).

## 4. Dashboards

- **Field scorecard**: sheets 4, 5, 6 plus the territory and week filters. Use the territory filter
  as a dashboard action so clicking a leaderboard row switches the rep.
- **HQ & QC**: sheets 1, 2, 3, 7, 8.

Size: Automatic, or 1366 x 900. Publish to Tableau Public and put the link next to the GitHub link
on your resume.

## 5. Power BI equivalent

The same extracts load into Power BI Desktop (Windows). The DAX for the payout curve:

```
Payout % (check) =
VAR a = SELECTEDVALUE(territory_component[attainment])
RETURN SWITCH(TRUE(), a < 0.85, 0, a < 1, 0.5 + (a - 0.85) / 0.15 * 0.5, MIN(2, 1 + (a - 1) / 0.25))
```
