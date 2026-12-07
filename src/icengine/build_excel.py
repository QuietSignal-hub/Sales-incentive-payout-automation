"""Build the Excel reconciliation workbook.

The workbook recomputes every payout with live Excel formulas (attainment ->
payout curve -> eligibility -> proration -> dollars) from the plan parameters
and territory results, then reconciles against the SQL engine's payout file
rep by rep. Change a plan input on the Plan sheet and the whole book reprices.
"""
from __future__ import annotations

import pandas as pd
from openpyxl import Workbook
from openpyxl.chart import LineChart, Reference
from openpyxl.comments import Comment
from openpyxl.formatting.rule import CellIsRule, FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from . import engine

OUT = engine.ROOT / "output"
FONT = "Arial"
BLUE = Font(name=FONT, color="0000FF")
BLACK = Font(name=FONT, color="000000")
GREEN = Font(name=FONT, color="008000")
BOLD = Font(name=FONT, bold=True)
HEAD = Font(name=FONT, bold=True, color="FFFFFF")
HEAD_FILL = PatternFill("solid", fgColor="1F3A5F")
INPUT_FILL = PatternFill("solid", fgColor="FFF2CC")
OK_FILL = PatternFill("solid", fgColor="E2F0D9")
BAD_FILL = PatternFill("solid", fgColor="F8CBAD")
THIN = Border(bottom=Side(style="thin", color="BFBFBF"))
USD = '$#,##0.00;($#,##0.00);"-"'
USD0 = '$#,##0;($#,##0);"-"'
PCT = '0.0%;(0.0%);"-"'
DATE = "yyyy-mm-dd"

# Plan sheet cell map (single source for every formula)
P = dict(target="Plan!$B$5", q_start="Plan!$B$6", q_end="Plan!$B$7", days="Plan!$B$8",
         min_days="Plan!$B$9", thr="Plan!$B$12", thr_pay="Plan!$B$13", exc="Plan!$B$14",
         cap="Plan!$B$15", w1="Plan!$B$18", w2="Plan!$B$19", w3="Plan!$B$20")


def curve_formula(att: str) -> str:
    return (f"IF({att}<{P['thr']},0,IF({att}<1,{P['thr_pay']}+({att}-{P['thr']})/(1-{P['thr']})"
            f"*(1-{P['thr_pay']}),MIN({P['cap']},1+({att}-1)/({P['exc']}-1)*({P['cap']}-1))))")


def header(ws, row: int, labels: list[str], widths: list[int] | None = None) -> None:
    for i, lab in enumerate(labels, start=1):
        c = ws.cell(row=row, column=i, value=lab)
        c.font, c.fill = HEAD, HEAD_FILL
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        if widths:
            ws.column_dimensions[get_column_letter(i)].width = widths[i - 1]
    ws.row_dimensions[row].height = 32


def put(ws, row, col, value, font=BLACK, fmt=None, fill=None):
    c = ws.cell(row=row, column=col, value=value)
    c.font = font
    if fmt:
        c.number_format = fmt
    if fill:
        c.fill = fill
    return c


def build(con, plan: dict) -> str:
    wb = Workbook()
    readme = wb.active
    readme.title = "README"
    ws_plan = wb.create_sheet("Plan")
    ws_terr = wb.create_sheet("Territory_Results")
    ws_seg = wb.create_sheet("Segments")
    ws_rep = wb.create_sheet("Rep_Reconciliation")
    ws_sum = wb.create_sheet("Summary")
    ws_qc = wb.create_sheet("QC_Checks")
    ws_wf = wb.create_sheet("QC_Waterfall")

    # ------------------------------------------------------------ Plan
    c, e = plan["payout_curve"], plan["eligibility"]
    ws = ws_plan
    ws.column_dimensions["A"].width = 34
    ws.column_dimensions["B"].width = 16
    ws.column_dimensions["C"].width = 58
    put(ws, 1, 1, f"{plan['plan_name']} - {plan['quarter']} parameters", BOLD)
    put(ws, 2, 1, "Blue cells on yellow are inputs. Change one and every sheet reprices.", Font(name=FONT, italic=True))
    put(ws, 4, 1, "Quarter", BOLD)
    rows = [
        (5, "Target incentive per rep ($ / quarter)", plan["target_incentive_usd"], USD0, "Plan document section 3"),
        (6, "Quarter start", pd.Timestamp(plan["quarter_start"]).to_pydatetime(), DATE, ""),
        (7, "Quarter end", pd.Timestamp(plan["quarter_end"]).to_pydatetime(), DATE, ""),
        (8, "Days in quarter", None, "0", "Formula: end - start + 1"),
        (9, "Minimum days in territory to be eligible", e["min_days_in_territory"], "0", "Plan rule R2"),
        (12, "Threshold attainment", c["threshold_attainment"], PCT, "Below this, the component pays 0%"),
        (13, "Payout at threshold", c["threshold_payout"], PCT, ""),
        (14, "Excellence attainment (cap point)", c["excellence_attainment"], PCT, "Payout reaches cap here"),
        (15, "Payout cap", c["cap_payout"], PCT, "No component pays above this"),
    ]
    for r, label, val, fmt, note in rows:
        put(ws, r, 1, label)
        if val is None:
            put(ws, r, 2, "=B7-B6+1", BLACK, fmt)
        else:
            put(ws, r, 2, val, BLUE, fmt, INPUT_FILL)
        put(ws, r, 3, note, Font(name=FONT, color="7F7F7F"))
    put(ws, 11, 1, "Payout curve", BOLD)
    put(ws, 17, 1, "Component weights", BOLD)
    for i, comp in enumerate(plan["components"]):
        put(ws, 18 + i, 1, f"{comp['label']} ({comp['component_id']})")
        put(ws, 18 + i, 2, comp["weight"], BLUE, PCT, INPUT_FILL)
    put(ws, 21, 1, "Total weight (must be 100%)", BOLD)
    put(ws, 21, 2, "=SUM(B18:B20)", BLACK, PCT)
    put(ws, 21, 3, '=IF(ROUND(B21,6)=1,"OK","Weights do not sum to 100%")')

    put(ws, 24, 1, "Payout curve lookup", BOLD)
    put(ws, 25, 1, "Attainment", HEAD, fill=HEAD_FILL)
    put(ws, 25, 2, "Payout % of target", HEAD, fill=HEAD_FILL)
    att_points = [round(0.70 + 0.05 * i, 2) for i in range(15)]
    for i, a in enumerate(att_points):
        r = 26 + i
        put(ws, r, 1, a, BLUE, PCT)
        put(ws, r, 2, "=" + curve_formula(f"A{r}"), BLACK, PCT)
    ch = LineChart()
    ch.title = "Payout curve"
    ch.y_axis.title = "Payout % of target"
    ch.x_axis.title = "Goal attainment"
    ch.y_axis.number_format = "0%"
    ch.add_data(Reference(ws, min_col=2, min_row=25, max_row=25 + len(att_points)), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=26, max_row=25 + len(att_points)))
    ch.roundedCorners = False
    ch.legend = None
    ch.title.overlay = False
    ch.x_axis.title.overlay = False
    ch.y_axis.title.overlay = False
    ch.x_axis.delete = False
    ch.y_axis.delete = False
    ch.x_axis.number_format = "0%"
    ch.height, ch.width = 8, 14
    ws.add_chart(ch, "D24")

    # ------------------------------------------------------------ Territory_Results
    terr = engine.df(con, """
        SELECT territory_id, any_value(territory_name) territory_name, any_value(district_name) district,
               any_value(region_name) region,
               max(goal)   FILTER (WHERE component_id='ORV_TRX')  g1,
               max(goal)   FILTER (WHERE component_id='ORV_NBRX') g2,
               max(goal)   FILTER (WHERE component_id='LUN_NBRX') g3,
               max(actual) FILTER (WHERE component_id='ORV_TRX')  a1,
               max(actual) FILTER (WHERE component_id='ORV_NBRX') a2,
               max(actual) FILTER (WHERE component_id='LUN_NBRX') a3
        FROM final_territory_attainment GROUP BY territory_id ORDER BY territory_id""")
    ws = ws_terr
    labels = ["Territory", "Territory name", "District", "Region",
              "Goal\nOrvexa TRx", "Goal\nOrvexa NBRx", "Goal\nLunaris NBRx",
              "Actual\nOrvexa TRx", "Actual\nOrvexa NBRx", "Actual\nLunaris NBRx",
              "Attain.\nOrvexa TRx", "Attain.\nOrvexa NBRx", "Attain.\nLunaris NBRx",
              "Payout %\nOrvexa TRx", "Payout %\nOrvexa NBRx", "Payout %\nLunaris NBRx",
              "Weighted\npayout %"]
    header(ws, 1, labels, [11, 18, 15, 11] + [11] * 13)
    for i, r in enumerate(terr.itertuples(index=False), start=2):
        for j, v in enumerate([r.territory_id, r.territory_name, r.district, r.region], start=1):
            put(ws, i, j, v)
        for j, v in enumerate([r.g1, r.g2, r.g3, r.a1, r.a2, r.a3], start=5):
            put(ws, i, j, int(v), BLUE, "#,##0")
        for k in range(3):
            g, a = get_column_letter(5 + k), get_column_letter(8 + k)
            put(ws, i, 11 + k, f"=IF({g}{i}>0,{a}{i}/{g}{i},0)", BLACK, PCT)
            put(ws, i, 14 + k, "=" + curve_formula(f"{get_column_letter(11 + k)}{i}"), BLACK, PCT)
        put(ws, i, 17, f"={P['w1']}*N{i}+{P['w2']}*O{i}+{P['w3']}*P{i}", BLACK, PCT)
    n_terr = len(terr) + 1
    ws.freeze_panes = "E2"
    ws.auto_filter.ref = f"A1:Q{n_terr}"
    ws.conditional_formatting.add(f"K2:M{n_terr}", CellIsRule(operator="greaterThan", formula=["2"], fill=BAD_FILL))
    ws.conditional_formatting.add(f"K2:M{n_terr}", CellIsRule(operator="lessThan", formula=["0.85"], fill=PatternFill("solid", fgColor="FCE4D6")))
    ws["E1"].comment = Comment("Goals after approved corrections (data/corrections/goal_corrections.csv).", "IC Engine")
    ws["H1"].comment = Comment("Quarter actuals credited by the engine through ZIP alignment, after QC fixes.", "IC Engine")

    # ------------------------------------------------------------ Segments
    seg = engine.df(con, """
        SELECT s.emp_id, s.first_name || ' ' || s.last_name AS rep_name, s.territory_id,
               s.seg_start, s.seg_end, s.loa_days, e.term_date
        FROM rep_segments s JOIN rep_eligibility e USING (emp_id)
        ORDER BY s.emp_id, s.seg_start""")
    ws = ws_seg
    labels = ["Emp ID", "Rep", "Territory", "Segment start", "Segment end", "HR term date",
              "Days in territory", "LOA days", "Paid days", "Rep total days", "Employed at\nquarter end",
              "Meets min\ndays", "Eligible", "Payout %\nOrvexa TRx", "Payout %\nOrvexa NBRx",
              "Payout %\nLunaris NBRx", "Proration", "$ Orvexa TRx", "$ Orvexa NBRx", "$ Lunaris NBRx",
              "$ Segment total"]
    header(ws, 1, labels, [9, 20, 11, 12, 12, 12, 10, 9, 9, 10, 11, 10, 9, 11, 11, 11, 10, 12, 12, 12, 13])
    n_seg = len(seg) + 1
    for i, r in enumerate(seg.itertuples(index=False), start=2):
        put(ws, i, 1, r.emp_id)
        put(ws, i, 2, r.rep_name)
        put(ws, i, 3, r.territory_id, BLUE)
        put(ws, i, 4, pd.Timestamp(r.seg_start).to_pydatetime(), BLUE, DATE)
        put(ws, i, 5, pd.Timestamp(r.seg_end).to_pydatetime(), BLUE, DATE)
        if pd.notna(r.term_date):
            put(ws, i, 6, pd.Timestamp(r.term_date).to_pydatetime(), BLUE, DATE)
        put(ws, i, 7, f"=E{i}-D{i}+1", BLACK, "0")
        put(ws, i, 8, int(r.loa_days), BLUE, "0")
        put(ws, i, 9, f"=G{i}-H{i}", BLACK, "0")
        put(ws, i, 10, f"=SUMIF($A$2:$A${n_seg},A{i},$G$2:$G${n_seg})", BLACK, "0")
        put(ws, i, 11, f'=IF(F{i}="",TRUE,F{i}>{P["q_end"]})')
        put(ws, i, 12, f"=J{i}>={P['min_days']}")
        put(ws, i, 13, f"=AND(K{i},L{i})")
        for k in range(3):
            col = get_column_letter(14 + k)
            src = get_column_letter(14 + k)  # Territory_Results N..P
            put(ws, i, 14 + k,
                f"=IFERROR(INDEX(Territory_Results!${src}$2:${src}${n_terr},"
                f"MATCH(C{i},Territory_Results!$A$2:$A${n_terr},0)),0)", GREEN, PCT)
        put(ws, i, 17, f"=I{i}/{P['days']}", BLACK, "0.0000")
        for k, w in enumerate(["w1", "w2", "w3"]):
            pct = get_column_letter(14 + k)
            put(ws, i, 18 + k, f"=IF(M{i},{P['target']}*{P[w]}*{pct}{i}*Q{i},0)", BLACK, USD)
        put(ws, i, 21, f"=SUM(R{i}:T{i})", BLACK, USD)
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = f"A1:U{n_seg}"
    ws.conditional_formatting.add(f"M2:M{n_seg}", CellIsRule(operator="equal", formula=["FALSE"], fill=BAD_FILL))

    # ------------------------------------------------------------ Rep_Reconciliation
    rp = engine.df(con, """SELECT emp_id, first_name || ' ' || last_name AS rep_name, territory_id,
                                  region_name, payout_usd FROM final_rep_payouts ORDER BY emp_id""")
    ws = ws_rep
    header(ws, 1, ["Emp ID", "Rep", "Territory", "Region", "Excel payout ($)",
                   "Engine payout ($)", "Difference ($)", "Match", "Eligible"],
           [9, 20, 11, 12, 15, 15, 14, 9, 9])
    n_rep = len(rp) + 1
    for i, r in enumerate(rp.itertuples(index=False), start=2):
        put(ws, i, 1, r.emp_id)
        put(ws, i, 2, r.rep_name)
        put(ws, i, 3, r.territory_id)
        put(ws, i, 4, r.region_name)
        put(ws, i, 5, f"=ROUND(SUMIF(Segments!$A$2:$A${n_seg},A{i},Segments!$U$2:$U${n_seg}),2)", GREEN, USD)
        put(ws, i, 6, float(r.payout_usd), BLUE, USD)
        put(ws, i, 7, f"=ROUND(E{i}-F{i},2)", BLACK, USD)
        put(ws, i, 8, f"=ABS(G{i})<=0.01")
        put(ws, i, 9, f"=INDEX(Segments!$M$2:$M${n_seg},MATCH(A{i},Segments!$A$2:$A${n_seg},0))", GREEN)
    ws["F1"].comment = Comment("Pasted from output/payout_file_2026Q3.csv (DuckDB engine).", "IC Engine")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:I{n_rep}"
    ws.conditional_formatting.add(f"H2:H{n_rep}", CellIsRule(operator="equal", formula=["FALSE"], fill=BAD_FILL))
    ws.conditional_formatting.add(f"H2:H{n_rep}", CellIsRule(operator="equal", formula=["TRUE"], fill=OK_FILL))

    # ------------------------------------------------------------ Summary
    ws = ws_sum
    ws.column_dimensions["A"].width = 38
    for col in "BCDE":
        ws.column_dimensions[col].width = 18
    put(ws, 1, 1, f"Reconciliation summary - {plan['quarter']}", Font(name=FONT, bold=True, size=14))
    put(ws, 2, 1, "Excel formulas vs SQL engine, rep by rep. Synthetic data.", Font(name=FONT, italic=True))
    R = "Rep_Reconciliation"
    items = [
        (4, "Reps on payout file", f"=COUNTA({R}!A2:A{n_rep})", "0"),
        (5, "Reps matching to the cent", f"=COUNTIF({R}!H2:H{n_rep},TRUE)", "0"),
        (6, "Reps not matching", "=B4-B5", "0"),
        (7, "Total payout - Excel", f"=SUM({R}!E2:E{n_rep})", USD),
        (8, "Total payout - Engine", f"=SUM({R}!F2:F{n_rep})", USD),
        (9, "Difference", "=ROUND(B7-B8,2)", USD),
        (10, "Eligible reps", f"=COUNTIF({R}!I2:I{n_rep},TRUE)", "0"),
        (11, "Budget (prorated target, eligible reps)", f"=SUMPRODUCT((Segments!M2:M{n_seg}=TRUE)*Segments!Q2:Q{n_seg})*{P['target']}", USD),
        (12, "Payout vs budget", "=IF(B11>0,B7/B11-1,0)", PCT),
    ]
    for r, label, f, fmt in items:
        put(ws, r, 1, label)
        put(ws, r, 2, f, GREEN if "!" in f else BLACK, fmt)
    put(ws, 14, 1, "Status", BOLD)
    put(ws, 14, 2, '=IF(AND(B6=0,ABS(B9)<=0.01),"RECONCILED","INVESTIGATE")', BOLD)
    ws.conditional_formatting.add("B14", FormulaRule(formula=['B14="RECONCILED"'], fill=OK_FILL))
    ws.conditional_formatting.add("B14", FormulaRule(formula=['B14<>"RECONCILED"'], fill=BAD_FILL))

    put(ws, 16, 1, "Payout by region", BOLD)
    header_row = 17
    for j, lab in enumerate(["Region", "Excel payout ($)", "Engine payout ($)", "Difference ($)"], start=1):
        cc = put(ws, header_row, j, lab, HEAD, fill=HEAD_FILL)
    for k, region in enumerate(["Northeast", "Southeast", "West"]):
        r = 18 + k
        put(ws, r, 1, region)
        put(ws, r, 2, f'=SUMIFS({R}!E2:E{n_rep},{R}!D2:D{n_rep},A{r})', GREEN, USD)
        put(ws, r, 3, f'=SUMIFS({R}!F2:F{n_rep},{R}!D2:D{n_rep},A{r})', GREEN, USD)
        put(ws, r, 4, f"=ROUND(B{r}-C{r},2)", BLACK, USD)
    put(ws, 21, 1, "Total", BOLD)
    for j, col in enumerate("BCD", start=2):
        put(ws, 21, j, f"=SUM({col}18:{col}20)", BOLD, USD)

    # ------------------------------------------------------------ QC sheets (values from pipeline)
    qcs = engine.df(con, "SELECT check_id, name, stage, severity, records_flagged, status, usd_impact, resolution FROM qc_summary")
    ws = ws_qc
    header(ws, 1, ["Check", "Name", "Stage", "Severity", "Records flagged", "Status", "$ impact", "Resolution"],
           [8, 44, 9, 10, 10, 11, 12, 80])
    for i, r in enumerate(qcs.itertuples(index=False), start=2):
        for j, v in enumerate(r, start=1):
            if j == 7:
                put(ws, i, j, None if pd.isna(v) else float(v), BLACK, USD0)
            else:
                put(ws, i, j, None if (isinstance(v, float) and pd.isna(v)) else v)
    ws.conditional_formatting.add(f"F2:F{len(qcs) + 1}", FormulaRule(formula=['F2="OPEN"'], fill=BAD_FILL))
    ws.conditional_formatting.add(f"F2:F{len(qcs) + 1}", FormulaRule(formula=['OR(F2="PASS",F2="RESOLVED")'], fill=OK_FILL))

    wf = engine.df(con, "SELECT step, label, check_id, reps_affected, delta_usd, total_usd FROM qc_waterfall ORDER BY step")
    ws = ws_wf
    header(ws, 1, ["Step", "Fix", "Check", "Reps affected", "Change ($)", "Total payout ($)"], [6, 42, 8, 10, 14, 16])
    for i, r in enumerate(wf.itertuples(index=False), start=2):
        put(ws, i, 1, int(r.step))
        put(ws, i, 2, r.label)
        put(ws, i, 3, r.check_id or "")
        put(ws, i, 4, int(r.reps_affected))
        put(ws, i, 5, float(r.delta_usd), BLUE, USD)
        put(ws, i, 6, float(r.total_usd) if i == 2 else f"=F{i - 1}+E{i}", BLUE if i == 2 else BLACK, USD)
    last = len(wf) + 1
    put(ws, last + 1, 2, "Released payout ties to engine total?", BOLD)
    put(ws, last + 1, 6, f"=ROUND(F{last}-Summary!B8,2)=0", GREEN)

    # ------------------------------------------------------------ README
    ws = readme
    ws.column_dimensions["A"].width = 110
    lines = [
        ("IC Reconciliation Workbook - " + plan["quarter"], Font(name=FONT, bold=True, size=14)),
        ("Synthetic data for a fictional HIV specialty sales force. Not real company or patient data.", Font(name=FONT, italic=True)),
        ("", BLACK),
        ("What this workbook does", BOLD),
        ("Recomputes every rep's quarterly incentive payout with live Excel formulas and reconciles it to the SQL engine's payout file.", BLACK),
        ("", BLACK),
        ("Sheets", BOLD),
        ("Plan - plan parameters (target incentive, payout curve, weights, eligibility). Inputs drive every formula.", BLACK),
        ("Territory_Results - goals and credited actuals -> attainment -> payout % per component (curve formula).", BLACK),
        ("Segments - one row per rep x territory: days, leave, eligibility rules R1-R3, proration, dollars.", BLACK),
        ("Rep_Reconciliation - Excel payout (SUMIF over segments) vs engine payout, difference and match flag per rep.", BLACK),
        ("Summary - match counts, totals, payout vs budget, region totals, RECONCILED / INVESTIGATE status.", BLACK),
        ("QC_Checks / QC_Waterfall - QC results and the dollar impact of each data fix, from the pipeline run.", BLACK),
        ("", BLACK),
        ("Color legend", BOLD),
        ("Blue text = input or value pasted from a source system.   Black text = formula.   Green text = formula pulling from another sheet.", BLACK),
        ("Yellow fill = plan inputs you can change on the Plan sheet.", BLACK),
        ("", BLACK),
        ("Scope", BOLD),
        ("Territory actuals are taken from the engine after sales crediting and QC fixes; this workbook checks the payout logic", BLACK),
        ("(curve, eligibility, proration, rounding). The independent check of sales crediting is the Python shadow calculation (QC16).", BLACK),
        ("", BLACK),
        ("Reconciliation status", BOLD),
        ("=Summary!B14", GREEN),
    ]
    for i, (txt, font) in enumerate(lines, start=1):
        put(ws, i, 1, txt, font)

    for sheet in wb.worksheets:
        sheet.sheet_view.showGridLines = sheet.title not in ("README", "Summary", "Plan")
    path = OUT / f"IC_Reconciliation_{plan['quarter'].replace('-', '')}.xlsx"
    wb.save(path)
    return str(path)
