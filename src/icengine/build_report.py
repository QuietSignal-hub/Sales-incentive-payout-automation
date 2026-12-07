"""Build the full project report (HTML -> PDF) from the pipeline outputs.

    python -m src.icengine.build_report

Every number in the report is read from output/ic_engine.duckdb, output/*.csv or the plan
config, so the report cannot drift from the run it describes. Run the pipeline first.
Rendering needs Google Chrome; the table of contents gets page numbers when pypdf is installed.
"""
from __future__ import annotations

import html
import json
import re
import subprocess
from datetime import date
from pathlib import Path

import duckdb
import openpyxl
import pandas as pd

from src.icengine import engine
from src.icengine.qc import CATALOG

ROOT = engine.ROOT
OUT_HTML = ROOT / "docs" / "IC_Engine_Project_Report.html"
OUT_PDF = ROOT / "docs" / "IC_Engine_Project_Report.pdf"
CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")

# palette: validated categorical slots (same as the dashboard) plus report inks
S1, S2, S3 = "#257de0", "#f47230", "#00b894"
INK, MUTED, GRID, BASE = "#191919", "#5b6b73", "#e3e3e3", "#9aa5ab"
HEAD, ACCENT = "#134a58", "#0e7c86"

esc = html.escape


# ------------------------------------------------------------------ formatting
def usd(x: float, d: int = 0) -> str:
    s = f"${abs(x):,.{d}f}"
    return f"-{s}" if x < 0 else s


def k(x: float) -> str:
    return f"${abs(x) / 1000:,.1f}K"


def pct(x: float, d: int = 0) -> str:
    return f"{x * 100:,.{d}f}%"


def signed_usd(x: float) -> str:
    return ("+" if x >= 0 else "-") + f"${abs(x):,.0f}"


# ------------------------------------------------------------------ SVG helpers
def _bar_h(x0: float, x1: float, y: float, h: float, r: float = 4) -> str:
    """Horizontal bar from baseline x0 to data end x1, rounded only at the data end."""
    w = abs(x1 - x0)
    r = min(r, w, h / 2)
    if x1 >= x0:
        return (f"M{x0},{y} H{x1 - r} Q{x1},{y} {x1},{y + r} V{y + h - r} "
                f"Q{x1},{y + h} {x1 - r},{y + h} H{x0} Z")
    return (f"M{x0},{y} H{x1 + r} Q{x1},{y} {x1},{y + r} V{y + h - r} "
            f"Q{x1},{y + h} {x1 + r},{y + h} H{x0} Z")


def _bar_v(x: float, w: float, y0: float, y1: float, r: float = 4) -> str:
    """Vertical bar from baseline y0 up to data end y1 (y1 < y0), rounded at the top."""
    r = min(r, w / 2, max(y0 - y1, 0))
    return (f"M{x},{y0} V{y1 + r} Q{x},{y1} {x + r},{y1} H{x + w - r} "
            f"Q{x + w},{y1} {x + w},{y1 + r} V{y0} Z")


def svg(w: int, h: int, body: str, label: str) -> str:
    return (f'<svg viewBox="0 0 {w} {h}" width="100%" role="img" aria-label="{esc(label)}" '
            f'xmlns="http://www.w3.org/2000/svg">{body}</svg>')


def legend(items: list[tuple[str, str, str]]) -> str:
    """items: (kind, color, label); kind = box | line | dash."""
    out = []
    for kind, color, label in items:
        if kind == "box":
            sw = f'<span class="sw" style="background:{color}"></span>'
        elif kind == "line":
            sw = f'<span class="sw ln" style="border-color:{color}"></span>'
        else:
            sw = f'<span class="sw ln dash" style="border-color:{color}"></span>'
        out.append(f"<span>{sw}{esc(label)}</span>")
    return f'<div class="legend">{"".join(out)}</div>'


def curve_value(a: float, thr: float, thr_pay: float, exc: float, cap: float) -> float:
    if a < thr:
        return 0.0
    if a < 1:
        return thr_pay + (a - thr) / (1 - thr) * (1 - thr_pay)
    return min(cap, 1 + (a - 1) / (exc - 1) * (cap - 1))


def chart_curve(c: dict) -> str:
    W, H, L, R, T, B = 640, 162, 50, 20, 14, 36
    x0, x1, y1 = 0.70, 1.40, 2.2
    X = lambda a: L + (a - x0) / (x1 - x0) * (W - L - R)
    Y = lambda p: T + (1 - p / y1) * (H - T - B)
    g = []
    for p in [0, 0.5, 1.0, 1.5, 2.0]:
        g.append(f'<line x1="{L}" x2="{W - R}" y1="{Y(p)}" y2="{Y(p)}" stroke="{GRID if p else "#bbb"}"/>'
                 f'<text x="{L - 8}" y="{Y(p) + 4}" text-anchor="end">{pct(p)}</text>')
    for a in [0.70, 0.80, 0.90, 1.00, 1.10, 1.20, 1.30, 1.40]:
        g.append(f'<text x="{X(a)}" y="{H - B + 16}" text-anchor="middle">{pct(a)}</text>')
    g.append(f'<text x="{(L + W - R) / 2}" y="{H - 4}" text-anchor="middle" class="ax">Goal attainment</text>')
    thr, tp, exc, cap = c["threshold"], c["threshold_payout"], c["excellence"], c["cap"]
    seg1 = f"M{X(x0)},{Y(0)} L{X(thr)},{Y(0)}"
    seg2 = f"M{X(thr)},{Y(tp)} L{X(1)},{Y(1)} L{X(exc)},{Y(cap)} L{X(x1)},{Y(cap)}"
    g.append(f'<line x1="{X(thr)}" x2="{X(thr)}" y1="{Y(0)}" y2="{Y(tp)}" stroke="{BASE}" stroke-dasharray="3 3"/>')
    g.append(f'<path d="{seg1}" fill="none" stroke="{S1}" stroke-width="2.5"/>')
    g.append(f'<path d="{seg2}" fill="none" stroke="{S1}" stroke-width="2.5" stroke-linejoin="round"/>')
    for a, p, lab, dx, anchor in [(thr, tp, f"Threshold: {pct(thr)} pays {pct(tp)}", 8, "start"),
                                  (1, 1, "Goal: 100% pays 100%", 8, "start"),
                                  (exc, cap, f"Cap: {pct(exc)} pays {pct(cap)}", -10, "end")]:
        g.append(f'<circle cx="{X(a)}" cy="{Y(p)}" r="4.5" fill="{S1}" stroke="#fff" stroke-width="2"/>')
        g.append(f'<text x="{X(a) + dx}" y="{Y(p) + (14 if anchor == "start" else -10)}" '
                 f'text-anchor="{anchor}" class="lbl">{lab}</text>')
    return svg(W, H, "".join(g), "Payout curve")


def chart_hbar(rows: list[tuple[str, float]], *, xmax: float, ref: float | None, fmt, color: str,
               ticks: list[float], label_w: int = 150, row_h: int = 22, W: int = 640, title: str = "") -> str:
    T, B, R = 6, 24, 54
    H = T + B + row_h * len(rows)
    X = lambda v: label_w + v / xmax * (W - label_w - R)
    g = []
    for t in ticks:
        g.append(f'<line x1="{X(t)}" x2="{X(t)}" y1="{T}" y2="{H - B}" stroke="{GRID}"/>'
                 f'<text x="{X(t)}" y="{H - B + 15}" text-anchor="middle">{fmt(t)}</text>')
    if ref is not None:
        g.append(f'<line x1="{X(ref)}" x2="{X(ref)}" y1="{T - 2}" y2="{H - B}" stroke="{INK}" '
                 f'stroke-width="1.5" stroke-dasharray="4 3"/>')
    for i, (lab, v) in enumerate(rows):
        y = T + i * row_h + 4
        g.append(f'<text x="{label_w - 8}" y="{y + row_h / 2 + 0}" text-anchor="end">{esc(lab)}</text>')
        g.append(f'<path d="{_bar_h(X(0), X(v), y, row_h - 8)}" fill="{color}"/>')
        g.append(f'<text x="{X(v) + 5}" y="{y + row_h / 2}" class="val">{fmt(v)}</text>')
    return svg(W, H, "".join(g), title)


def chart_waterfall_deltas(wf: pd.DataFrame) -> str:
    rows = wf[wf.step > 0]
    W, L, R, T, B, rh = 640, 200, 64, 6, 26, 25
    H = T + B + rh * len(rows)
    m = max(abs(rows.delta_usd).max(), 1) * 1.02
    px0 = L + 58
    half = (W - R - px0) / 2
    X = lambda v: px0 + half + v / m * half
    g = []
    for t in [-15000, -10000, -5000, 0, 5000, 10000, 15000]:
        if abs(t) > m:
            continue
        g.append(f'<line x1="{X(t)}" x2="{X(t)}" y1="{T}" y2="{H - B}" stroke="{GRID if t else "#999"}"/>'
                 f'<text x="{X(t)}" y="{H - B + 15}" text-anchor="middle">'
                 f'{"$0" if t == 0 else ("-" if t < 0 else "+") + "$" + str(abs(t) // 1000) + "K"}</text>')
    for i, r in enumerate(rows.itertuples()):
        y = T + i * rh + 6
        col = S2 if r.delta_usd < 0 else S1
        g.append(f'<text x="{L - 10}" y="{y + 9}" text-anchor="end">{esc(r.label)}</text>'
                 f'<text x="{L - 10}" y="{y + 21}" text-anchor="end" class="sm">{r.check_id} · '
                 f'{r.reps_affected} rep{"s" if r.reps_affected != 1 else ""}</text>')
        g.append(f'<path d="{_bar_h(X(0), X(r.delta_usd), y + 2, rh - 12)}" fill="{col}"/>')
        tx = X(r.delta_usd) + (6 if r.delta_usd >= 0 else -6)
        g.append(f'<text x="{tx}" y="{y + rh / 2 - 1}" text-anchor="{"start" if r.delta_usd >= 0 else "end"}" '
                 f'class="val">{signed_usd(r.delta_usd)}</text>')
    return svg(W, H, "".join(g), "Payout change by fix")


def chart_histogram(values: pd.Series) -> str:
    bins = [(i * 0.25, (i + 1) * 0.25) for i in range(8)]
    counts = [int(((values >= lo) & ((values < hi) if hi < 2 else (values <= hi + 1e-9))).sum())
              for lo, hi in bins]
    W, H, L, R, T, B = 330, 270, 30, 4, 16, 44
    ymax = max(counts) * 1.15
    bw = (W - L - R) / len(bins)
    Y = lambda v: T + (1 - v / ymax) * (H - T - B)
    g = []
    step = 10 if ymax > 30 else 5
    for t in range(0, int(ymax) + 1, step):
        g.append(f'<line x1="{L}" x2="{W - R}" y1="{Y(t)}" y2="{Y(t)}" stroke="{GRID if t else "#bbb"}"/>'
                 f'<text x="{L - 6}" y="{Y(t) + 4}" text-anchor="end">{t}</text>')
    for i, ((lo, hi), n) in enumerate(zip(bins, counts)):
        x = L + i * bw + 3
        if n:
            g.append(f'<path d="{_bar_v(x, bw - 6, Y(0), Y(n))}" fill="{S1}"/>')
        g.append(f'<text x="{x + (bw - 6) / 2}" y="{Y(n) - 5}" text-anchor="middle" class="val">{n}</text>')
        g.append(f'<text x="{x + (bw - 6) / 2}" y="{H - B + 14}" text-anchor="middle" class="sm">{int(lo * 100)}–</text>'
                 f'<text x="{x + (bw - 6) / 2}" y="{H - B + 25}" text-anchor="middle" class="sm">{int(hi * 100)}%</text>')
    g.append(f'<text x="{(L + W - R) / 2}" y="{H - 6}" text-anchor="middle" class="ax">'
             f'Payout as % of target (reps per band)</text>')
    return svg(W, H, "".join(g), "Payout distribution")


def chart_pacing(sc: pd.DataFrame, labels: dict[str, str]) -> str:
    W, H, L, R, T, B = 640, 205, 46, 120, 10, 34
    weeks = sorted(sc.week_of_quarter.unique())
    ymin, ymax = 0.4, 1.4
    X = lambda w: L + (w - 1) / (len(weeks) - 1) * (W - L - R)
    Y = lambda v: T + (1 - (min(max(v, ymin), ymax) - ymin) / (ymax - ymin)) * (H - T - B)
    g = []
    for t in [0.4, 0.6, 0.8, 1.0, 1.2, 1.4]:
        g.append(f'<line x1="{L}" x2="{W - R}" y1="{Y(t)}" y2="{Y(t)}" stroke="{GRID}"/>'
                 f'<text x="{L - 6}" y="{Y(t) + 4}" text-anchor="end">{pct(t)}</text>')
    g.append(f'<line x1="{L}" x2="{W - R}" y1="{Y(1)}" y2="{Y(1)}" stroke="{INK}" stroke-dasharray="4 3"/>')
    g.append(f'<line x1="{L}" x2="{W - R}" y1="{Y(0.85)}" y2="{Y(0.85)}" stroke="{BASE}" stroke-dasharray="2 3"/>')
    g.append(f'<text x="{W - R - 4}" y="{Y(0.85) + 12}" text-anchor="end" class="sm">85% threshold</text>')
    for w in weeks:
        g.append(f'<text x="{X(w)}" y="{H - B + 15}" text-anchor="middle">{w}</text>')
    g.append(f'<text x="{(L + W - R) / 2}" y="{H - 4}" text-anchor="middle" class="ax">Week of quarter</text>')
    ends = []
    for comp, col in zip(["LUN_NBRX", "ORV_NBRX", "ORV_TRX"], [S1, S2, S3]):
        d = sc[sc.component_id == comp].sort_values("week_of_quarter")
        pts = " ".join(f"{X(w)},{Y(p)}" for w, p in zip(d.week_of_quarter, d.pacing))
        g.append(f'<polyline points="{pts}" fill="none" stroke="{col}" stroke-width="2" stroke-linejoin="round"/>')
        last = d.iloc[-1]
        g.append(f'<circle cx="{X(last.week_of_quarter)}" cy="{Y(last.pacing)}" r="4" fill="{col}" '
                 f'stroke="#fff" stroke-width="2"/>')
        ends.append([Y(last.pacing), f"{labels[comp]} {pct(last.pacing)}"])
    ends.sort()
    for i in range(1, len(ends)):  # keep end labels at least 13px apart
        ends[i][0] = max(ends[i][0], ends[i - 1][0] + 13)
    for y, lab in ends:
        g.append(f'<text x="{W - R + 8}" y="{y + 4}" class="lbl">{esc(lab)}</text>')
    return svg(W, H, "".join(g), "Weekly pacing vs goal")


def chart_whatif(a: pd.Series, b: pd.Series) -> str:
    cats = [("Top-quartile growers", "top_quartile_growers_avg_pct"),
            ("All full-quarter reps", "avg_payout_pct_of_target"),
            ("Bottom-quartile growers", "bottom_quartile_growers_avg_pct")]
    W, H, L, R, T, B = 640, 220, 46, 10, 18, 30
    ymax = 1.65
    Y = lambda v: T + (1 - v / ymax) * (H - T - B)
    gw = (W - L - R) / len(cats)
    bw = 58
    g = []
    for t in [0, 0.5, 1.0, 1.5]:
        g.append(f'<line x1="{L}" x2="{W - R}" y1="{Y(t)}" y2="{Y(t)}" stroke="{GRID if t else "#bbb"}"/>'
                 f'<text x="{L - 6}" y="{Y(t) + 4}" text-anchor="end">{pct(t)}</text>')
    for i, (lab, col) in enumerate(cats):
        cx = L + gw * i + gw / 2
        for j, (row, color) in enumerate([(a, BASE), (b, S1)]):
            x = cx - bw - 1 + j * (bw + 2)
            v = float(row[col])
            g.append(f'<path d="{_bar_v(x, bw, Y(0), Y(v))}" fill="{color}"/>')
            g.append(f'<text x="{x + bw / 2}" y="{Y(v) - 5}" text-anchor="middle" class="val">{pct(v)}</text>')
        g.append(f'<text x="{cx}" y="{H - B + 16}" text-anchor="middle">{lab}</text>')
    return svg(W, H, "".join(g), "Average payout by growth quartile, Plan A vs Plan B")


def diagram_architecture() -> str:
    W, H = 680, 300
    g = [f'<defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
         f'orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="{MUTED}"/></marker></defs>']

    def box(x, y, w, h, title, lines, fill="#f3f6f7", stroke="#c9d3d6", tcol=HEAD):
        s = [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{fill}" stroke="{stroke}"/>',
             f'<text x="{x + 10}" y="{y + 18}" class="bt" fill="{tcol}">{esc(title)}</text>']
        for i, ln in enumerate(lines):
            s.append(f'<text x="{x + 10}" y="{y + 34 + i * 13}" class="sm">{esc(ln)}</text>')
        return "".join(s)

    def arrow(x1, y1, x2, y2):
        return (f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{MUTED}" stroke-width="1.5" '
                f'marker-end="url(#ah)"/>')

    g.append(box(0, 40, 128, 150, "Raw feeds", ["Weekly Rx", "Prescriber master", "ZIP alignment",
                                                "Roster", "HR leave", "Goals + national", "total"]))
    g.append(box(0, 222, 128, 62, "Corrections log", ["Approved fixes with", "reason, approver, date"],
                 fill="#fff8f2", stroke="#f2c7a8"))
    g.append(box(160, 40, 120, 92, "Input QC gate", ["QC01–QC11", "duplicates, ZIPs,", "roster vs HR,", "goal tie-out"],
                 fill="#eef7f7", stroke="#9cc9cc"))
    # SQL engine container
    g.append(f'<rect x="306" y="10" width="200" height="280" rx="10" fill="none" stroke="{ACCENT}" '
             f'stroke-dasharray="5 4"/><text x="316" y="28" class="bt" fill="{ACCENT}">DuckDB SQL engine</text>')
    layers = [("01 Staging", "clean, dedupe, credit"), ("02 Eligibility", "segments, R1–R4, LOA"),
              ("03 Payout", "attainment, curve macro"), ("04 Scorecard", "weekly QTD pacing, ranks")]
    for i, (t, s) in enumerate(layers):
        y = 40 + i * 62
        g.append(box(320, y, 172, 48, t, [s], fill="#ffffff"))
        if i:
            g.append(arrow(406, y - 14, 406, y - 1))
    g.append(box(536, 40, 144, 92, "Release QC gate", ["QC12–QC15 checks", "QC16 shadow calc", "(pandas, no shared", "code)"],
                 fill="#eef7f7", stroke="#9cc9cc"))
    g.append(box(536, 160, 144, 124, "Outputs", ["Payout file", "QC & release report", "Excel reconciliation",
                                                 "Weekly scorecard", "Dashboard", "Tableau extracts"],
                 fill="#f2f7ff", stroke="#a9c8ef"))
    g.append(arrow(128, 86, 158, 86))
    g.append(arrow(280, 86, 318, 64))
    g.append(arrow(128, 253, 318, 74))
    g.append(arrow(492, 188, 534, 100))
    g.append(arrow(608, 132, 608, 158))
    g.append(arrow(492, 250, 534, 236))
    return svg(W, H, "".join(g), "Pipeline architecture")


# ------------------------------------------------------------------ tables
def table(df: pd.DataFrame, cols: list[tuple[str, str, str]], cls: str = "") -> str:
    """cols: (column, header, kind) with kind in text | num | usd | usd2 | pct | pill | html."""
    head = "".join(f'<th class="{"n" if kind in ("num", "usd", "usd2", "pct") else ""}">{esc(h)}</th>'
                   for _, h, kind in cols)
    body = []
    for _, r in df.iterrows():
        cells = []
        for c, _, kind in cols:
            v = r[c]
            if kind == "html":
                cells.append(f"<td>{v}</td>")
            elif kind == "pill":
                cells.append(f'<td><span class="pill {str(v).lower()}">{esc(str(v))}</span></td>')
            elif pd.isna(v) or v == "":
                cells.append('<td class="n muted">–</td>' if kind != "text" else "<td></td>")
            elif kind == "num":
                cells.append(f'<td class="n">{v:,.0f}</td>')
            elif kind == "usd":
                cells.append(f'<td class="n">{usd(v)}</td>')
            elif kind == "usd2":
                cells.append(f'<td class="n">{usd(v, 2)}</td>')
            elif kind == "pct":
                cells.append(f'<td class="n">{pct(v)}</td>')
            else:
                cells.append(f"<td>{esc(str(v))}</td>")
        body.append(f"<tr>{''.join(cells)}</tr>")
    return f'<table class="{cls}"><thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table>'


def figure(content: str, caption: str, legend_html: str = "") -> str:
    return f'<figure>{legend_html}{content}<figcaption>{caption}</figcaption></figure>'


# ------------------------------------------------------------------ data
def load() -> dict:
    db = ROOT / "output" / "ic_engine.duckdb"
    con = duckdb.connect(str(db), read_only=True)
    q = lambda sql: con.execute(sql).df()
    d = dict(
        plan=engine.load_plan(),
        pay=q("SELECT * FROM final_rep_payouts"),
        elig=q("SELECT * FROM final_rep_eligibility"),
        att=q("SELECT * FROM final_territory_attainment"),
        sc=q("SELECT * FROM final_scorecard_component"),
        scs=q("SELECT * FROM final_scorecard_summary"),
        qc=q("SELECT * FROM qc_summary"),
        wf=q("SELECT * FROM qc_waterfall ORDER BY step"),
        recon=q("SELECT * FROM shadow_reconciliation"),
        counts={t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                for t in ["raw_weekly_rx", "raw_hcp", "raw_alignment", "raw_roster", "raw_leave", "raw_goals"]},
        n_terr=con.execute("SELECT count(DISTINCT territory_id) FROM final_territory_attainment").fetchone()[0],
        n_dist=con.execute("SELECT count(DISTINCT district_id) FROM final_territory_attainment").fetchone()[0],
        n_reg=con.execute("SELECT count(DISTINCT region_id) FROM final_territory_attainment").fetchone()[0],
    )
    con.close()
    d["impacts"] = pd.read_csv(ROOT / "output" / "qc_rep_impacts_2026Q3.csv")
    d["whatif"] = pd.read_csv(ROOT / "output" / "plan_whatif_2026Q3.csv")
    corr = ROOT / "data" / "corrections"
    d["corrections"] = sum(len(pd.read_csv(p)) for p in sorted(corr.glob("*.csv")))
    wb = openpyxl.load_workbook(ROOT / "output" / "IC_Reconciliation_2026Q3.xlsx")
    d["xl_formulas"] = sum(1 for ws in wb for row in ws.iter_rows() for c in row
                           if isinstance(c.value, str) and c.value.startswith("="))
    d["xl_sheets"] = wb.sheetnames
    try:
        out = subprocess.run([str(ROOT / ".venv" / "bin" / "python"), "-m", "pytest", "--collect-only", "-q"],
                             cwd=ROOT, capture_output=True, text=True, timeout=120).stdout
        d["n_tests"] = int(re.search(r"(\d+) tests? collected", out).group(1))
    except Exception:
        d["n_tests"] = None
    return d


# ------------------------------------------------------------------ report
CSS = f"""
@page {{ size: Letter; margin: 0.7in 0.75in 0.75in;
  @bottom-left {{ content: "Field Force IC Engine · Project report · Synthetic data"; font: 8pt Helvetica, Arial, sans-serif; color: {MUTED}; }}
  @bottom-right {{ content: "Page " counter(page) " of " counter(pages); font: 8pt Helvetica, Arial, sans-serif; color: {MUTED}; }} }}
@page :first {{ margin: 0; @bottom-left {{ content: none; }} @bottom-right {{ content: none; }} }}
* {{ box-sizing: border-box; }}
html {{ -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
body {{ font: 9.6pt/1.45 "Helvetica Neue", Helvetica, Arial, sans-serif; color: {INK}; margin: 0; }}
h1, h2, h3 {{ font-family: Georgia, "Times New Roman", serif; color: {HEAD}; font-weight: 700; }}
h2 {{ font-size: 17pt; margin: 0 0 10px; padding-bottom: 6px; border-bottom: 2px solid {HEAD}; break-after: avoid; }}
h2 .no {{ color: {ACCENT}; margin-right: 8px; }}
h3 {{ font-size: 11.5pt; margin: 16px 0 6px; break-after: avoid; }}
p {{ margin: 0 0 8px; }}
ul, ol {{ margin: 0 0 8px; padding-left: 18px; }} li {{ margin: 2px 0; }}
section {{ break-before: page; }}
section.flow {{ break-before: auto; margin-top: 22px; }}
table {{ width: 100%; border-collapse: collapse; font-size: 8.6pt; line-height: 1.32; margin: 4px 0 10px; break-inside: auto; }}
thead {{ display: table-header-group; }}
tr {{ break-inside: avoid; }}
th, td {{ text-align: left; padding: 4px 6px; border-bottom: 1px solid {GRID}; vertical-align: top; }}
th {{ color: {MUTED}; font-weight: 600; border-bottom: 1.5px solid #c6cdd0; }}
td.n, th.n {{ text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }}
table.compact td, table.compact th {{ padding: 3px 5px; font-size: 8.2pt; }}
tr.total td {{ font-weight: 700; border-top: 1.5px solid {INK}; border-bottom: none; }}
.muted {{ color: {MUTED}; }}
figure {{ margin: 6px 0 14px; break-inside: avoid; }}
figcaption {{ font-size: 8.4pt; color: {MUTED}; margin-top: 4px; }}
figcaption b {{ color: {INK}; }}
svg text {{ font-family: "Helvetica Neue", Helvetica, Arial, sans-serif; font-size: 10px; fill: {MUTED}; }}
svg text.val {{ fill: {INK}; font-weight: 600; paint-order: stroke; stroke: #fff; stroke-width: 3px; stroke-linejoin: round; }}
svg text.lbl {{ fill: {INK}; font-size: 10.5px; }}
svg text.ax {{ font-size: 10px; fill: {MUTED}; }}
svg text.sm {{ font-size: 9px; }}
svg text.bt {{ font-size: 11px; font-weight: 700; }}
.legend {{ display: flex; gap: 16px; font-size: 8.4pt; color: {INK}; margin: 0 0 4px; }}
.legend .sw {{ display: inline-block; width: 10px; height: 10px; border-radius: 2px; margin-right: 5px; vertical-align: -1px; }}
.legend .sw.ln {{ width: 16px; height: 0; border-top: 2.5px solid; border-radius: 0; vertical-align: 3px; }}
.legend .sw.dash {{ border-top-style: dashed; border-top-width: 2px; }}
.pill {{ display: inline-block; padding: 0 6px; border-radius: 8px; font-size: 7.6pt; font-weight: 700; letter-spacing: .02em; }}
.pill.pass, .pill.resolved {{ background: #e3f5ec; color: #0b6b45; }}
.pill.reviewed {{ background: #fdf1d8; color: #8a5a00; }}
.pill.info {{ background: #e5effb; color: #1d5fae; }}
.pill.open {{ background: #fde5e3; color: #a3231b; }}
.callout {{ background: #f3f7f7; border-left: 3px solid {ACCENT}; padding: 9px 12px; margin: 8px 0 12px; break-inside: avoid; }}
.callout.warn {{ background: #fff8f2; border-left-color: {S2}; }}
.kpis {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin: 10px 0 14px; }}
.kpi {{ border: 1px solid #d5dde0; border-radius: 8px; padding: 9px 11px; break-inside: avoid; }}
.kpi .v {{ font: 700 17pt/1.1 Georgia, serif; color: {HEAD}; }}
.kpi .l {{ font-size: 8.2pt; color: {MUTED}; margin-top: 3px; }}
.two {{ display: grid; grid-template-columns: 1fr 1fr; gap: 18px; }}
.shot {{ width: 100%; border: 1px solid #d5dde0; border-radius: 6px; }}
code {{ font: 8.4pt Menlo, Consolas, monospace; background: #f1f3f4; padding: 0 3px; border-radius: 3px; }}
pre {{ font: 8.2pt/1.4 Menlo, Consolas, monospace; background: #f4f6f7; padding: 8px 10px; border-radius: 6px; white-space: pre-wrap; break-inside: avoid; }}
/* cover */
.cover {{ height: 11in; overflow: hidden; padding: 0.9in 0.9in 0.6in; display: flex; flex-direction: column;
  background: {HEAD}; color: #fff; }}
.cover .kicker {{ font-size: 10pt; letter-spacing: .14em; text-transform: uppercase; color: #9fd3d6; }}
.cover h1 {{ color: #fff; font-size: 34pt; line-height: 1.1; margin: 14px 0 12px; }}
.cover .sub {{ font-size: 13pt; color: #d7e7e9; max-width: 5.6in; }}
.cover .kpis {{ margin-top: auto; }}
.cover .shotwin {{ margin: 24px 0 22px; height: 3.55in; overflow: hidden; border-radius: 8px; box-shadow: 0 6px 24px rgba(0,0,0,.35); flex: none; }}
.cover .shotwin img {{ width: 100%; display: block; }}
.crop {{ height: 2.85in; overflow: hidden; border: 1px solid #d5dde0; border-radius: 6px; }}
.crop img {{ width: 100%; display: block; }}
.cover .kpi {{ border-color: #3d6c78; background: #1a5868; }}
.cover .kpi .v {{ color: #fff; }} .cover .kpi .l {{ color: #c4dadd; }}
.cover .meta {{ margin-top: 26px; font-size: 9.5pt; color: #c4dadd; display: flex; justify-content: space-between; }}
.cover .note {{ margin-top: 22px; font-size: 8.8pt; color: #c4dadd; border-top: 1px solid #3d6c78; padding-top: 10px; }}
/* contents */
.toc {{ list-style: none; padding: 0; margin: 8px 0 18px; }}
.toc li {{ display: flex; align-items: baseline; padding: 5px 0; border-bottom: 1px dotted #c6cdd0; font-size: 10.5pt; }}
.toc li .t {{ flex: 1; }} .toc li .pg {{ color: {MUTED}; font-variant-numeric: tabular-nums; }}
.toc li.sub {{ font-size: 9.4pt; padding-left: 18px; color: {MUTED}; }}
"""


def build_html(d: dict, toc_pages: dict[str, int] | None = None) -> tuple[str, list[tuple[str, str]]]:
    plan, pay, qc, wf = d["plan"], d["pay"], d["qc"], d["wf"]
    pc = plan["payout_curve"]
    curve = dict(threshold=pc["threshold_attainment"], threshold_payout=pc["threshold_payout"],
                 excellence=pc["excellence_attainment"], cap=pc["cap_payout"])
    tol = plan["qc_tolerances"]
    comps = {c["component_id"]: c for c in plan["components"]}
    comp_label = {"LUN_NBRX": "Lunaris LA NBRx", "ORV_NBRX": "Orvexa NBRx", "ORV_TRX": "Orvexa TRx"}
    target = plan["target_incentive_usd"]

    released = pay.payout_usd.sum()
    budget = pay.prorated_target_usd.sum()
    eligible = int(pay.eligible.sum())
    n_reps = len(pay)
    uncorrected = float(wf.total_usd.iloc[0])
    over = float(wf.overpayment_prevented_usd.sum())
    under = float(wf.underpayment_prevented_usd.sum())
    reps_fixed = d["impacts"].emp_id.nunique()
    recon = d["recon"]
    n_match = int(recon.match.sum())
    max_diff = float(recon.diff_usd.abs().max())
    n_blockers = int((qc.severity == "Blocker").sum())
    n_open = int((qc.status == "OPEN").sum())
    status_counts = qc.status.value_counts().to_dict()
    planted = qc[qc.status.isin(["RESOLVED", "INFO", "REVIEWED"]) & (qc.stage == "Input")]

    full = pay[pay.eligible & (pay.n_segments == 1) & (pay.proration == 1)].copy()
    full["pct"] = full.payout_usd / full.prorated_target_usd
    dist = (pay[pay.eligible].groupby(["region_name", "district_name"])
            .agg(payout=("payout_usd", "sum"), target=("prorated_target_usd", "sum"), reps=("emp_id", "count"))
            .reset_index())
    dist["pct"] = dist.payout / dist.target
    dist = dist.sort_values("pct", ascending=False)
    reg = (pay.groupby("region_name").agg(reps=("emp_id", "count"), eligible=("eligible", "sum"),
                                          payout=("payout_usd", "sum"), target=("prorated_target_usd", "sum"))
           .reset_index())
    reg["pct"] = reg.payout / reg.target
    reg = reg.sort_values("region_name")
    low_d, high_d = dist.iloc[-1], dist.iloc[0]
    low_r = reg.sort_values("pct").iloc[0]

    att = d["att"]
    comp_att = (att.groupby("component_id").agg(goal=("goal", "sum"), actual=("actual", "sum"),
                                                 above=("attainment", lambda s: (s >= 1).mean()),
                                                 below_thr=("attainment", lambda s: (s < curve["threshold"]).mean()))
                .reset_index())
    comp_att["att"] = comp_att.actual / comp_att.goal

    wi = d["whatif"]
    A, B = wi.iloc[0], wi.iloc[1]
    thr90 = wi[wi.scenario.str.contains("threshold 90")].iloc[0]
    thr80 = wi[wi.scenario.str.contains("threshold 80")].iloc[0]
    cap150 = wi[wi.scenario.str.contains("cap 150")].iloc[0]
    cap250 = wi[wi.scenario.str.contains("cap 250")].iloc[0]

    ex_tid = "T-SE1-03"
    ex_sc = d["sc"][d["sc"].territory_id == ex_tid]
    ex_s = d["scs"][d["scs"].territory_id == ex_tid].set_index("week_of_quarter")
    ex_pay = pay[pay.territory_id == ex_tid].iloc[0]
    ex6 = ex_s.loc[6]
    ex13 = ex_s.loc[13]

    counts = d["counts"]
    q = dict(id=plan["quarter"], start=plan["quarter_start"], end=plan["quarter_end"])
    tests = f"{d['n_tests']} automated tests" if d["n_tests"] else "the automated test suite"

    sections: list[tuple[str, str]] = []  # (id, title) for the contents

    def sec(num: str, sid: str, title: str, body: str, flow: bool = False) -> str:
        sections.append((sid, f"{num}  {title}" if num else title))
        no = f'<span class="no">{num}</span>' if num else ""
        return f'<section id="{sid}" class="{"flow" if flow else ""}"><h2>{no}{esc(title)}</h2>{body}</section>'

    # ---------------------------------------------------------------- cover
    cover = f"""
<div class="cover">
  <div class="kicker">Project report · Sales performance &amp; incentive compensation</div>
  <h1>Field Force Incentive<br>Compensation Engine</h1>
  <div class="sub">One quarterly IC cycle for a {d['n_terr']}-territory pharma field force, automated end to end:
    raw feeds, a QC gate, payout calculation, independent reconciliation, the payout file, a weekly
    field scorecard and a plan-design what-if.</div>
  <div class="shotwin"><img src="../deck/assets/dash_qc.png" alt="QC and release view of the dashboard"></div>
  <div class="kpis">
    <div class="kpi"><div class="v">{usd(released)}</div><div class="l">Released {q['id']} payout, {eligible} of {n_reps} reps eligible</div></div>
    <div class="kpi"><div class="v">{k(over + under)}</div><div class="l">Payout errors caught before release, across {reps_fixed} reps</div></div>
    <div class="kpi"><div class="v">{n_match} / {len(recon)}</div><div class="l">Reps reconciled to the cent: SQL = Python = Excel</div></div>
    <div class="kpi"><div class="v">{len(CATALOG)}</div><div class="l">QC checks gate every release ({n_blockers} are blockers)</div></div>
  </div>
  <div class="meta"><span><b style="color:#fff">Jayesh Patil</b> · MS Analytics</span><span>{date.today():%B %Y}</span></div>
  <div class="note"><b style="color:#fff">All data is synthetic.</b> The company, the HIV specialty sales force, the
    products (Orvexa and Lunaris LA), reps, prescribers and ZIP alignment are fictional and generated by a seeded
    script. Seven realistic data errors are planted on purpose so the QC layer has something real to catch.</div>
</div>"""

    # ---------------------------------------------------------------- 1 executive summary
    s1 = f"""
<p>Quarterly incentive compensation (IC) for a pharma field force is usually a manual cycle: paste the weekly
prescription extract into Excel, look up each prescriber's territory, check hires and leaves by hand, apply the
payout curve with nested formulas and email the file. Each step is a place where a silent error gets in, and in IC
a silent error means a rep is paid the wrong amount.</p>
<p>This project rebuilds that cycle as one reproducible run. A DuckDB SQL engine calculates attainment and payouts
for {n_reps} reps across {d['n_terr']} territories from {counts['raw_weekly_rx']:,} weekly prescription records.
{len(CATALOG)} quality-control checks gate the release, an independent Python calculation and a formula-driven
Excel workbook reconcile every payout, and the same tables feed a weekly field scorecard and a plan what-if.</p>

<div class="kpis">
  <div class="kpi"><div class="v">{usd(released)}</div><div class="l">Released payout vs {usd(budget)} target budget ({pct(released / budget - 1, 1)})</div></div>
  <div class="kpi"><div class="v">{k(over)}</div><div class="l">Overpayments prevented</div></div>
  <div class="kpi"><div class="v">{k(under)}</div><div class="l">Underpayments corrected</div></div>
  <div class="kpi"><div class="v">ρ {B.growth_alignment_spearman:.2f}</div><div class="l">Rank correlation of payout with new-patient growth, NBRx plan (legacy plan {A.growth_alignment_spearman:.2f})</div></div>
</div>

<h3>Key findings</h3>
<ol>
  <li><b>Uncorrected, the cycle would have paid {usd(uncorrected)}</b>, {usd(uncorrected - released)} more than the
    correct file, and the net figure hides errors in both directions: {k(over)} of overpayments
    and {k(under)} of underpayments across {reps_fixed} reps. Two reps would have been paid $0 by mistake.</li>
  <li><b>Every planted error was caught before release.</b> Each was traced to a check, fixed through a logged
    correction and priced on its own in the QC waterfall (section 6). The release decision was
    <b>cleared for payroll</b> with {n_open} open blockers.</li>
  <li><b>Three independent calculations agree</b> for {n_match} of {len(recon)} reps (largest difference
    {usd(max_diff, 2)}): the SQL engine, a pandas shadow calculation that shares no code with it, and an Excel
    workbook with {d['xl_formulas']:,} live formulas.</li>
  <li><b>Payout landed {pct(1 - released / budget, 1)} under the target budget.</b> {esc(low_r.region_name)} paid
    {pct(low_r.pct)} of target; the lowest district is {esc(low_d.district_name)} at {pct(low_d.pct)} and the highest
    {esc(high_d.district_name)} at {pct(high_d.pct)}.</li>
  <li><b>The NBRx-weighted plan pays for growth.</b> Re-pricing the quarter under the legacy TRx-weighted plan costs
    {usd(A.total_payout_usd - B.total_payout_usd)} more, yet pays top-quartile growers {pct(A.top_quartile_growers_avg_pct)}
    of target instead of {pct(B.top_quartile_growers_avg_pct)}, and bottom-quartile growers {pct(A.bottom_quartile_growers_avg_pct)}
    instead of {pct(B.bottom_quartile_growers_avg_pct)}.</li>
</ol>

<h3>Recommendations</h3>
<ul>
  <li>Run the input checks <b>when each feed lands</b>, not at quarter end, so a re-sent vendor file or an
    unaligned ZIP is fixed in the week it appears and the weekly scorecard stays right.</li>
  <li>Take eligibility from the <b>HR termination and leave feeds</b>, not the roster status field.</li>
  <li>Keep the <b>NBRx-weighted plan</b> with the 85% threshold and the 200% cap (section 10).</li>
  <li>Make a <b>second, independent calculation a release requirement</b>; it is cheap and it turns "we checked" into evidence.</li>
</ul>
"""

    # ---------------------------------------------------------------- 2 problem
    steps = [("Paste the weekly Rx extract into Excel", "Load all six feeds in one run (DuckDB, typed columns)"),
             ("VLOOKUP every prescriber ZIP to a territory", "Credit prescriber → ZIP → territory, plus approved alignment fixes"),
             ("Check hires, leaves and terminations by hand", "Eligibility rules R1–R5 written once, in SQL"),
             ("Paste goals and compute attainment", "Goals tie out to the national control total before use"),
             ("Apply the payout curve with nested IFs", "One curve macro used by every output"),
             ("Spot-check, then email the payout file", f"{len(CATALOG)} QC checks and a shadow calculation gate the release")]
    rows = "".join(f"<tr><td class='n muted'>{i + 1}</td><td>{esc(a)}</td><td>{esc(b)}</td></tr>"
                   for i, (a, b) in enumerate(steps))
    jd = [("Maintain and enhance manual field-ops processes", "A six-step manual cycle became one tested, reproducible run (section 5)"),
          ("Weekly and quarterly IC deliverables", "Weekly scorecard and quarterly payout file from the same tables (sections 8–9)"),
          ("Data management and quality control", f"{len(CATALOG)} checks, a logged corrections file and a dollar-priced waterfall (section 6)"),
          ("Power BI or Tableau", "Interactive dashboard, Tableau extracts and a build guide with Power BI DAX (appendix A)"),
          ("Advanced Excel and SQL", f"DuckDB SQL engine; {d['xl_formulas']:,}-formula reconciliation workbook (section 7)"),
          ("Simplify technical concepts", "One-page rep explainer, \"How your bonus is calculated\" (appendix A)")]
    jdrows = "".join(f"<tr><td><b>{esc(a)}</b></td><td>{esc(b)}</td></tr>" for a, b in jd)
    s2 = f"""
<p>An IC team owns two recurring deliverables: a <b>weekly</b> view that tells each rep where they stand against goal,
and a <b>quarterly</b> payout file that goes to payroll. Both depend on the same chain of feeds (prescription data,
alignment, roster, HR and goals), and every feed arrives with its own errors. The team's credibility with the field
rests on getting that chain right every time and being able to explain any number a rep asks about.</p>
<h3>Objectives</h3>
<ol>
  <li><b>Accuracy:</b> no payout is released until every blocking check passes and two independent calculations agree.</li>
  <li><b>Traceability:</b> every adjustment is logged with a reason, an approver and a dollar impact.</li>
  <li><b>Repeatability:</b> the whole cycle reruns from raw files with one command and gives identical results.</li>
  <li><b>Explainability:</b> reps, managers and Finance each get the view they need, in their own terms.</li>
</ol>
<h3>From manual steps to a tested pipeline</h3>
<table><thead><tr><th class="n">#</th><th>Typical manual step</th><th>What replaced it</th></tr></thead><tbody>{rows}</tbody></table>
<h3>How the project maps to the role</h3>
<table><thead><tr><th style="width:38%">Responsibility</th><th>Evidence in this project</th></tr></thead><tbody>{jdrows}</tbody></table>
"""

    # ---------------------------------------------------------------- 3 data
    feeds = pd.DataFrame([
        ("Weekly Rx (Xponent-style)", "Prescriber × product × week", counts["raw_weekly_rx"], "TRx, NRx and NBRx actuals"),
        ("Prescriber master", "Prescriber", counts["raw_hcp"], "ZIP code and specialty"),
        ("ZIP-to-territory alignment", "ZIP", counts["raw_alignment"], "Credits each prescriber to one territory"),
        ("Field roster", "Rep × territory assignment", counts["raw_roster"], "Who covers which territory, and when"),
        ("HR leave feed", "Rep × leave period", counts["raw_leave"], "Proration for leaves of absence"),
        ("Territory goals", "Territory × component", counts["raw_goals"], "Attainment denominator, with a national control total"),
    ], columns=["feed", "grain", "rows", "use"])
    planted_rows = pd.DataFrame([
        (1, "Vendor re-sent one week of New York data (451 duplicate rows)", "QC01, QC02"),
        (2, "12 prescribers moved to ZIPs missing from the alignment", "QC04"),
        (3, "Rep keyed into a non-existent territory (T-NE2-11)", "QC05, QC15"),
        (4, "Terminated rep still shown as Active in the roster", "QC07"),
        (5, "Territory assignment never closed when a rep left", "QC06"),
        (6, "Leaves of absence recorded but not prorated", "QC08"),
        (7, "Territory goal loaded with a decimal shift", "QC10, QC12"),
    ], columns=["n", "error", "checks"])
    s3 = f"""
<p>The data covers one quarter, <b>{q['id']}</b> ({q['start']} to {q['end']}, 13 weeks), plus the prior quarter used
for goal setting. The field force has <b>{d['n_terr']} territories</b> in <b>{d['n_dist']} districts</b> and
<b>{d['n_reg']} regions</b> (Northeast, Southeast, West), each district built on real city ZIP prefixes.</p>
{table(feeds, [("feed", "Feed", "text"), ("grain", "Grain", "text"), ("rows", "Rows", "num"), ("use", "Use in the cycle", "text")])}
<h3>How the synthetic data is generated</h3>
<p><code>generate_data.py</code> builds the feeds from a fixed random seed, so every run reproduces the same numbers
to the cent. Prescriber volumes follow a skewed distribution (a few high writers, many low ones); each territory has
its own growth trend; and goals are set with the same 70/30 method the plan document describes. The roster
includes the situations a real quarter brings: new hires, a termination, a mid-quarter transfer, vacancies and four
leaves of absence.</p>
<h3>Seven planted errors</h3>
<p>Real feeds are messy, so the generator plants the kinds of errors an IC analyst sees most often. The engine is not
told where they are; the checks have to find them.</p>
{table(planted_rows, [("n", "#", "num"), ("error", "Planted error", "text"), ("checks", "Caught by", "text")])}
"""

    # ---------------------------------------------------------------- 4 plan design
    comp_rows = pd.DataFrame([(cid, comp_label[cid], c["weight"], target * c["weight"])
                              for cid, c in sorted(comps.items(), key=lambda kv: -kv[1]["weight"])],
                             columns=["id", "label", "weight", "usd"])
    comp_tbl = table(comp_rows, [("label", "Component", "text"), ("weight", "Weight", "pct"), ("usd", "Target at 100%", "usd")])
    comp_tbl = comp_tbl.replace("</tbody>", f"<tr class='total'><td>Total</td><td class='n'>100%</td>"
                                            f"<td class='n'>{usd(target)}</td></tr></tbody>")
    elig_rules = pd.DataFrame([
        ("R1", "Employed at quarter end", "The HR termination date decides, not the roster status field."),
        ("R2", "Minimum time in role", f"At least {plan['eligibility']['min_days_in_territory']} days in a territory during the quarter."),
        ("R3", "Leave of absence", "Payout prorated by paid days ÷ 92 (days in territory minus approved leave)."),
        ("R4", "Transfers", "Paid on each territory's results, weighted by days in each (one segment per territory)."),
        ("R5", "Vacancies", "Sales in a vacant territory still count toward it; nobody is paid for vacant days."),
    ], columns=["r", "rule", "detail"])
    s4 = f"""
<p>The plan pays a <b>{usd(target)} quarterly target incentive</b> at 100% attainment on every component. Because
people living with HIV usually stay on a working regimen for years, total prescriptions (TRx) mostly reflect patients
who started long ago. New-to-brand prescriptions (NBRx), meaning a new patient or a switch, are where growth comes from,
so {pct(comps['LUN_NBRX']['weight'] + comps['ORV_NBRX']['weight'])} of the target rides on NBRx.</p>
<h3>Components and weights</h3>
<div class="two">
  <div>{comp_tbl}</div>
  <div><p><b>Orvexa</b> is a mature once-daily oral regimen: the plan rewards keeping the base (TRx) and winning
    switches (NBRx). <b>Lunaris LA</b> is a long-acting injectable in launch: the plan rewards new starts and switches.</p>
    <p class="muted">Each component has its own curve: a miss on one does not cancel a win on another.</p></div>
</div>
<h3>Payout curve, applied to each component</h3>
{figure(chart_curve(curve), f"<b>Figure 1.</b> No payout below {pct(curve['threshold'])}; each +1% of attainment above goal adds "
        f"+{pct((curve['cap'] - 1) / (curve['excellence'] - 1) / 100)} of payout, up to the {pct(curve['cap'])} cap.")}
<pre>payout %   = 0                                           if attainment &lt; 85%
           = 50% + (attainment - 85%) / 15% x 50%      if 85% &lt;= attainment &lt; 100%
           = min(200%, 100% + (attainment - 100%) / 25% x 100%)   if attainment &gt;= 100%
rep payout = sum over segments and components of $9,000 x weight x payout % x paid days / 92</pre>
<h3>Eligibility</h3>
{table(elig_rules, [("r", "Rule", "text"), ("rule", "", "text"), ("detail", "Detail", "text")], cls="compact")}
<h3>Goal setting</h3>
<p>Territory share of the national forecast goal = <b>70% of its prior-quarter share + 30% of its share of HIV
market potential</b>, so untapped markets get stretch goals. Goals must tie to the national total within
{pct(tol['goal_vs_national_pct'], 1)} (QC10).</p>
"""

    # ---------------------------------------------------------------- 5 architecture
    s5 = f"""
{figure(diagram_architecture(), "<b>Figure 2.</b> Pipeline. Input checks run on the raw feeds; the SQL engine applies approved "
        "corrections in staging; release checks and the shadow calculation run on the calculated payouts before any output is written.")}
<h3>The SQL engine</h3>
<p>The engine is four layers of DuckDB views, each a plain SQL file that can be read and reviewed on its own:</p>
<ul>
  <li><b>01 Staging</b> types and cleans each feed, removes duplicates, and credits prescriptions from prescriber to
    ZIP to territory, applying approved corrections from <code>data/corrections/</code>.</li>
  <li><b>02 Eligibility</b> splits each rep's quarter into territory segments, applies termination and minimum-days
    rules from HR dates, and computes leave proration.</li>
  <li><b>03 Payout</b> computes attainment per territory and component and applies a single
    <code>payout_curve</code> macro, then sums segments into the rep payout file.</li>
  <li><b>04 Scorecard</b> builds weekly quarter-to-date pacing, projected payout and district and national ranks.</li>
</ul>
<h3>Every fix is a flag</h3>
<p>Each data fix (dedupe, alignment additions, roster correction, HR term dates, leave proration, goal correction) is a
switch in a <code>run_flags</code> table. The pipeline first runs with every fix off, which reproduces what a manual
process would have paid, then turns the fixes on one at a time. The difference at each step is that fix's exact
dollar impact and list of affected reps: the QC waterfall in section 6.</p>
<h3>Reproducible by construction</h3>
<ul>
  <li>The full cycle (load, QC, calculation, shadow calculation, outputs, Excel and dashboard) runs in under 1.5 seconds.</li>
  <li>Regenerating the data from the seed and rerunning gives byte-identical payout files.</li>
  <li>{tests} cover the payout curve in SQL and Python, detection of every planted error, the eligibility rules,
    the release decision, three-way reconciliation and the cap.</li>
</ul>
"""

    # ---------------------------------------------------------------- 6 QC
    qc_t = qc.copy()
    qc_t["impact"] = qc_t.usd_impact
    qc_tbl = table(qc_t, [("check_id", "Check", "text"), ("name", "Name", "text"), ("stage", "Stage", "text"),
                          ("severity", "Severity", "text"), ("records_flagged", "Flagged", "num"),
                          ("status", "Status", "pill"), ("impact", "$ impact", "usd")], cls="compact")
    imp = d["impacts"].copy()
    imp["fix"] = imp.label
    imp_tbl = table(imp, [("fix", "Fix", "text"), ("emp_id", "Rep", "text"), ("rep_name", "Name", "text"),
                          ("before_usd", "Before", "usd2"), ("after_usd", "After", "usd2"),
                          ("delta_usd", "Change", "usd2")], cls="compact")
    s6 = f"""
<p>{len(CATALOG)} checks run every cycle in two gates. <b>Input checks</b> (QC01–QC11) test the raw feeds before
anything is calculated. <b>Release checks</b> (QC12–QC16) test the calculated payouts, including a full independent
recalculation. A blocker must pass, or be resolved through a logged correction, before the file is released.</p>
<div class="callout"><b>Release decision: cleared for payroll.</b> {status_counts.get('PASS', 0)} checks passed outright,
{status_counts.get('RESOLVED', 0)} found issues that were resolved through approved corrections,
{status_counts.get('REVIEWED', 0)} was reviewed and accepted (valid pharmacy reversals), and
{status_counts.get('INFO', 0)} are informational (leaves and vacancies, handled by plan rules). Open blockers: {n_open}.</div>
{qc_tbl}
<p class="muted">Dollar impact is the change in total payout when that check's fix is applied, from the waterfall below.
Flagged counts for release checks are taken on the uncorrected run, where those checks fired.</p>

<h3>What each fix was worth</h3>
{figure(chart_waterfall_deltas(wf),
        f"<b>Figure 3.</b> Change in total payout as each fix is applied in turn, from the uncorrected {usd(uncorrected)} to the "
        f"released {usd(released)}. The net change is only {usd(uncorrected - released)}; the gross error is {k(over + under)}.",
        legend([("box", S2, f"Overpayment prevented ({k(over)})"), ("box", S1, f"Underpayment corrected ({k(under)})")]))}
<ul>
  <li><b>Duplicates and HR status are overpayment risks.</b> The re-sent New York week inflated nine reps' actuals, and
    a terminated rep still marked Active would have received a full payout.</li>
  <li><b>Alignment and roster errors are underpayment risks</b>, and the worst kind for trust: two reps would have
    been paid $0 for a quarter they worked.</li>
  <li><b>The cap limited one error.</b> The decimal-shifted goal produced 1,183% attainment, but the 200% cap held the
    overpayment to {usd(abs(wf[wf.check_id == 'QC10'].delta_usd.iloc[0]))}. A release check (QC12) flags any attainment
    above 200% or below 50% so a goal error is caught even when the cap hides it.</li>
</ul>
<h3>Rep-level corrections</h3>
<p>{reps_fixed} reps' payouts changed; each change traces to a fix and to the corrections log (reason, approver, date).</p>
{imp_tbl}
"""

    # ---------------------------------------------------------------- 7 reconciliation
    sheets = ", ".join(d["xl_sheets"])
    s7 = f"""
<p>A payout file is only as trustworthy as the evidence that it is right. Three calculations, built separately,
must agree before release.</p>
<table><thead><tr><th>Calculation</th><th>How it is built</th><th>Role</th><th class="n">Agrees</th></tr></thead><tbody>
<tr><td><b>DuckDB SQL engine</b></td><td>Views over the raw feeds plus the corrections log</td><td>System of record</td><td class="n">–</td></tr>
<tr><td><b>Python shadow calculation</b></td><td>pandas, written separately, shares no code or SQL with the engine</td><td>Release check QC16</td><td class="n">{n_match} / {len(recon)}</td></tr>
<tr><td><b>Excel workbook</b></td><td>{d['xl_formulas']:,} live formulas: SUMIFS, INDEX/MATCH and the curve as a formula</td><td>Finance and audit review</td><td class="n">{n_match} / {len(recon)}</td></tr>
</tbody></table>
<p>The largest difference between the engine and the shadow calculation is <b>{usd(max_diff, 2)}</b>. The workbook's
summary sheet compares every rep's formula-derived payout with the engine's and shows <b>RECONCILED</b> only when all
{len(recon)} match; an automated test evaluates the workbook's formulas and asserts that status.</p>
<h3>What is in the workbook</h3>
<p>Sheets: {esc(sheets)}. Plan inputs are blue, cross-sheet links green, and every payout is a formula that traces back
to the plan inputs, so changing the cap or a weight on the Plan sheet reprices the whole book. This is the form most
Finance partners want to audit: no code, every number clickable.</p>
<div class="callout warn"><b>Why three and not one?</b> Each calculation catches a different kind of mistake. The shadow
calculation catches logic errors in the SQL; the workbook catches anything that only looks right in code and lets a
non-technical reviewer check a single rep by hand.</div>
"""

    # ---------------------------------------------------------------- 8 results
    reg_t = reg.copy()
    reg_t.loc[len(reg_t)] = ["Total", reg.reps.sum(), reg.eligible.sum(), reg.payout.sum(), reg.target.sum(),
                             reg.payout.sum() / reg.target.sum()]
    reg_tbl = table(reg_t, [("region_name", "Region", "text"), ("reps", "Reps", "num"), ("eligible", "Eligible", "num"),
                            ("payout", "Payout", "usd"), ("target", "Target", "usd"), ("pct", "% of target", "pct")])
    reg_tbl = reg_tbl.replace("<tr><td>Total", "<tr class='total'><td>Total")
    inel = pay[~pay.eligible].merge(d["elig"][["emp_id", "hire_date", "term_date"]], on="emp_id")
    inel["name"] = inel.first_name + " " + inel.last_name
    inel["dates"] = inel.apply(lambda r: f"Terminated {r.term_date:%b %-d}" if pd.notna(r.term_date)
                               else f"Hired {r.hire_date:%b %-d}", axis=1)
    inel_tbl = table(inel, [("emp_id", "Rep", "text"), ("name", "Name", "text"), ("territory_name", "Territory", "text"),
                            ("dates", "HR date", "text"), ("ineligible_reason", "Reason", "text")], cls="compact")
    comp_att["label"] = comp_att.component_id.map(comp_label)
    comp_tbl2 = table(comp_att.sort_values("component_id"),
                      [("label", "Component", "text"), ("goal", "National goal", "num"), ("actual", "Actual", "num"),
                       ("att", "Attainment", "pct"), ("above", "Territories ≥ 100%", "pct"),
                       ("below_thr", f"Below {pct(curve['threshold'])}", "pct")], cls="compact")
    s8 = f"""
<p>The released file pays <b>{usd(released, 2)}</b> to {eligible} eligible reps, {pct(1 - released / budget, 1)} under
the {usd(budget)} target budget (the sum of each eligible rep's prorated target). Release check QC14 requires the
total to land within ±{pct(tol['payout_vs_budget_pct'])} of budget; it passed.</p>
{reg_tbl}
<div class="two">
  <div>
    <h3>Payout by district</h3>
    {figure(chart_hbar([(r.district_name, r.pct) for r in dist.itertuples()], xmax=1.25, ref=1.0, fmt=lambda v: pct(v), ticks=[0, 0.25, 0.5, 0.75, 1.0, 1.25],
                       color=S1, label_w=92, W=330, row_h=20, title="Payout as % of target by district"),
            "<b>Figure 4.</b> Payout as % of prorated target. Dashed line: 100%.")}
  </div>
  <div>
    <h3>Payout distribution</h3>
    {figure(chart_histogram(full.pct), f"<b>Figure 5.</b> {len(full)} reps with a full, single-territory quarter. "
            f"Median {pct(full.pct.median())} of target; {int((full.pct >= 1).sum())} reps at or above 100%, "
            f"{int((full.pct >= curve['cap'] - 1e-9).sum())} at the cap.")}
  </div>
</div>
<h3>Attainment by component</h3>
{comp_tbl2}
<h3>Eligibility exceptions</h3>
<p>{n_reps - eligible} reps are on the file at $0, each for a plan rule rather than performance. Four reps on leave
were prorated under rule R3, and one rep who transferred mid-quarter was paid on two territory segments under R4.</p>
{inel_tbl}
"""

    # ---------------------------------------------------------------- 9 scorecard
    s9 = f"""
<p>The weekly scorecard runs on the same tables as the payout file, so what a rep sees mid-quarter is calculated
exactly the way they will be paid. For each territory and week it shows quarter-to-date actuals against
quarter-to-date goal (<b>pacing</b>), the remaining volume to goal, the projected payout if the current pace holds,
and the rep's rank in the district and nationally.</p>
<h3>Example: {esc(ex_pay.territory_name)} ({esc(ex_pay.first_name)} {esc(ex_pay.last_name)})</h3>
{figure(chart_pacing(ex_sc, comp_label),
        f"<b>Figure 6.</b> Quarter-to-date pacing against goal by component, weeks 1–13. Dashed line: on pace for 100%.",
        legend([("line", S1, comp_label["LUN_NBRX"]), ("line", S2, comp_label["ORV_NBRX"]), ("line", S3, comp_label["ORV_TRX"])]))}
<table class="compact"><thead><tr><th>View</th><th class="n">Composite pacing</th><th class="n">Projected payout</th>
<th class="n">District rank</th><th class="n">National rank</th></tr></thead><tbody>
<tr><td>Week 6 (mid-quarter)</td><td class="n">{pct(ex6.composite_pacing)}</td><td class="n">{usd(ex6.projected_payout_usd)}</td><td class="n">{int(ex6.district_rank)}</td><td class="n">{int(ex6.national_rank)}</td></tr>
<tr><td>Week 13 (quarter end)</td><td class="n">{pct(ex13.composite_pacing)}</td><td class="n">{usd(ex13.projected_payout_usd)}</td><td class="n">{int(ex13.district_rank)}</td><td class="n">{int(ex13.national_rank)}</td></tr>
<tr class="total"><td>Released payout</td><td></td><td class="n">{usd(ex_pay.payout_usd, 2)}</td><td></td><td></td></tr>
</tbody></table>
<p>Orvexa NBRx started the quarter well below the 85% threshold, which on its own would have paid nothing on that
component; the weekly view showed it while there was time to act. The week-13 projection equals the released payout,
because both come from the same curve.</p>
<figure><div class="crop"><img src="../deck/assets/dash_field.png" alt="Field scorecard tab of the dashboard"></div>
<figcaption><b>Figure 7.</b> The field scorecard tab of the offline dashboard: pick a territory and a week to see the
rep's view at that point in the quarter (top of the tab shown; the tab also has the pacing chart and district leaderboard).</figcaption></figure>
"""

    # ---------------------------------------------------------------- 10 what-if
    wi_t = wi.copy()
    wi_t["delta"] = wi_t.total_payout_usd - B.total_payout_usd
    wi_tbl = table(wi_t, [("scenario", "Scenario", "text"), ("total_payout_usd", "Cost", "usd"),
                          ("delta", "vs released", "usd"), ("growth_alignment_spearman", "Growth ρ", "text"),
                          ("top_quartile_growers_avg_pct", "Top quartile", "pct"),
                          ("bottom_quartile_growers_avg_pct", "Bottom quartile", "pct"),
                          ("reps_zero_payout", "Reps at $0", "num")], cls="compact")
    wi_tbl = re.sub(r"<td>(0\.\d+)</td>", lambda m: f"<td class='n'>{float(m.group(1)):.2f}</td>", wi_tbl)
    wi_tbl = wi_tbl.replace("<th class=\"\">Growth ρ</th>", "<th class=\"n\">Growth ρ</th>")
    s10 = f"""
<p>Because the curve and weights are parameters, the quarter can be re-priced under any plan in a second. Each scenario
below recalculates all {len(full)} full-quarter reps from the same attainment. <b>Growth ρ</b> is the Spearman rank
correlation between a rep's payout and their territory's new-patient growth: the closer to 1, the more the plan pays
for the behavior it is meant to reward.</p>
{figure(chart_whatif(A, B), f"<b>Figure 8.</b> Average payout as % of target, by territory new-patient growth quartile.",
        legend([("box", BASE, "Plan A: legacy TRx-weighted (60/20/20)"), ("box", S1, "Plan B: NBRx-weighted (25/35/40), the released plan")]))}
{wi_tbl}
<h3>Reading the scenarios</h3>
<ul>
  <li><b>Plan B over Plan A.</b> Plan B costs {usd(A.total_payout_usd - B.total_payout_usd)} less
    ({pct(1 - B.total_payout_usd / A.total_payout_usd, 1)}) and lifts growth ρ from {A.growth_alignment_spearman:.2f}
    to {B.growth_alignment_spearman:.2f}. It moves money toward reps whose territories are growing. The trade-off is a wider
    spread of payouts, which needs a clear explanation to the field (the rep explainer does this).</li>
  <li><b>Keep the 85% threshold.</b> Raising it to 90% saves {usd(B.total_payout_usd - thr90.total_payout_usd)} but
    drops {int(thr90.reps_zero_payout)} reps to $0 and lowers growth ρ; lowering it to 80% costs
    {usd(thr80.total_payout_usd - B.total_payout_usd)} more.</li>
  <li><b>Keep the 200% cap.</b> A 150% cap saves {usd(B.total_payout_usd - cap150.total_payout_usd)} almost entirely
    from top growers (their average falls to {pct(cap150.top_quartile_growers_avg_pct)}), which weakens the incentive the
    plan exists for. A 250% cap adds {usd(cap250.total_payout_usd - B.total_payout_usd)} for little gain in alignment.</li>
</ul>
"""

    # ---------------------------------------------------------------- 11 recommendations
    s11 = f"""
<h3>Process</h3>
<table><thead><tr><th style="width:32%">Recommendation</th><th>Why</th></tr></thead><tbody>
<tr><td><b>Run input checks on every weekly load</b></td><td>The duplicate week and the unaligned ZIPs also distort the weekly
scorecard. Catching them in the week they arrive keeps reps' mid-quarter view right, not just the payout.</td></tr>
<tr><td><b>Ask the data vendor for a file manifest</b></td><td>Row counts and a file ID per delivery make a re-sent file
detectable on arrival (QC01, QC02) instead of by inference.</td></tr>
<tr><td><b>Source eligibility from HR, not the roster</b></td><td>The roster still showed a rep as Active weeks after the HR termination date and
would have paid {usd(abs(wf[wf.check_id == 'QC07'].delta_usd.iloc[0]))} to an ineligible rep.</td></tr>
<tr><td><b>Refresh the alignment monthly from the prescriber master</b></td><td>New ZIPs appear when prescribers move
practices; an unaligned ZIP silently removes credit from a rep.</td></tr>
<tr><td><b>Tie goals out before they are published</b></td><td>A goal that does not tie to the national control total is
cheapest to fix before reps see it.</td></tr>
<tr><td><b>Require two independent calculations to release</b></td><td>The shadow calculation costs seconds per run and gives
Finance and audit evidence rather than assurance.</td></tr>
</tbody></table>
<h3>Plan design</h3>
<ul>
  <li>Keep Plan B (NBRx-weighted 25/35/40) with the 85% threshold and the 200% cap at 125% attainment.</li>
  <li>Monitor the payout spread each quarter; if bottom-quartile payouts stay low for reasons outside the rep's
    control (for example a large account loss), handle it through goal relief, not by flattening the curve.</li>
</ul>
<h3>Next steps</h3>
<ol>
  <li>Rebuild the dashboard in Tableau Public from the extracts (build guide included) and publish the link.</li>
  <li>Add district and regional manager roll-up plans on top of the rep payouts.</li>
  <li>Add a field inquiry tracker: each sales-credit question logged, resolved and, if approved, fed into the
    corrections log for the next run.</li>
  <li>Backtest the goal-setting method (70/30 history vs potential) across several quarters for fairness by territory size.</li>
</ol>
"""

    # ---------------------------------------------------------------- 12 limitations
    s12 = """
<ul>
  <li><b>Synthetic data.</b> Volumes, growth and errors are generated, not observed. The point is the process (catch,
    correct, reconcile, explain), not the specific figures.</li>
  <li><b>One quarter.</b> Real plans carry quarter-over-quarter items this model leaves out: true-ups, clawbacks,
    mid-quarter goal changes, and draws or guarantees for new hires.</li>
  <li><b>Simplified crediting.</b> Each prescriber maps to one ZIP and one territory. Real alignments include split
    credit, account-based crediting and exclusions such as institutional or 340B volume.</li>
  <li><b>Rep plan only.</b> Manager and specialty-team plans, SPIFs and contests are not modeled.</li>
  <li><b>Excel check.</b> The workbook's formulas are evaluated by a Python formula engine in the test suite; the
    workbook has not been recalculated inside Microsoft Excel itself as part of the automated tests.</li>
</ul>
"""

    # ---------------------------------------------------------------- appendices
    deliverables = [
        ("Quarterly payout file", "output/payout_file_2026Q3.csv", "Payroll"),
        ("QC & release report", "output/qc_report_2026Q3.md", "IC lead sign-off"),
        ("Excel reconciliation workbook", "output/IC_Reconciliation_2026Q3.xlsx", "Finance, audit"),
        ("Weekly field scorecard", "output/weekly_scorecard_2026Q3.csv", "Reps and managers"),
        ("Interactive dashboard (offline, one file)", "dashboard/index.html", "Everyone"),
        ("Tableau extracts + build guide", "output/tableau/, docs/tableau_build_guide.md", "BI rebuild"),
        ("IC plan document", "docs/ic_plan_document.md", "The spec the engine implements"),
        ("Rep-facing explainer", "docs/rep_explainer.pdf", "\"How your bonus is calculated\""),
        ("Interview deck with speaker notes", "deck/IC_Engine_Interview_Deck.pptx", "Presentation"),
        ("This report", "docs/IC_Engine_Project_Report.pdf", "Written record of the project"),
    ]
    dl = "".join(f"<tr><td><b>{esc(a)}</b></td><td><code>{esc(b)}</code></td><td>{esc(c)}</td></tr>" for a, b, c in deliverables)
    sa = f"""
<table><thead><tr><th>Deliverable</th><th>File</th><th>For</th></tr></thead><tbody>{dl}</tbody></table>
<h3>How to run</h3>
<pre>make setup     # virtualenv + Python dependencies (and npm for the deck)
make data      # regenerate the synthetic feeds (same seed, same numbers)
make run       # one IC cycle: QC, payouts, reconciliation, Excel, dashboard
make test      # automated tests, including Excel formula reconciliation
make report    # rebuild this report (needs Google Chrome)</pre>
<h3>Repository map</h3>
<pre>config/plan_q3_2026.json     plan parameters: weights, curve, eligibility, QC tolerances
data/raw/                    synthetic feeds (generated)
data/corrections/            approved adjustments log
src/icengine/sql/            01 staging · 02 eligibility · 03 payout · 04 scorecard · qc_checks
src/icengine/qc.py           check catalog, status rules, release decision
src/icengine/shadow_calc.py  independent pandas recalculation
src/icengine/whatif.py       plan re-pricing scenarios
src/icengine/pipeline.py     orchestration and outputs
tests/test_engine.py         rules, planted-error detection, reconciliation</pre>
"""
    cat = pd.DataFrame([(c.check_id, c.name, c.area, c.severity, c.resolution) for c in CATALOG],
                       columns=["id", "name", "area", "sev", "res"])
    sb = table(cat, [("id", "Check", "text"), ("name", "What it tests", "text"), ("area", "Area", "text"),
                     ("sev", "Severity", "text"), ("res", "Resolution when it fires", "text")], cls="compact")
    terms = [("TRx", "Total prescriptions, new and refills."),
             ("NBRx", "New-to-brand prescriptions: a patient new to the brand, including switches."),
             ("Attainment", "Quarter actual ÷ quarter goal for one component."),
             ("Pacing", "Quarter-to-date actual ÷ quarter-to-date goal, used mid-quarter."),
             ("Proration", "Paid days ÷ 92; reduces payout for leave or partial quarters."),
             ("Segment", "One rep in one territory for a stretch of the quarter; a transfer creates two."),
             ("Shadow calculation", "An independent recomputation used only to verify the system of record.")]
    sc_terms = "".join(f"<tr><td><b>{esc(a)}</b></td><td>{esc(b)}</td></tr>" for a, b in terms)
    sb += f"<h3>Terms used in this report</h3><table class='compact'><tbody>{sc_terms}</tbody></table>"

    body = "".join([
        sec("1", "summary", "Executive summary", s1),
        sec("2", "problem", "Business problem and objectives", s2),
        sec("3", "data", "Data and scope", s3),
        sec("4", "plan", "Incentive plan design", s4),
        sec("5", "architecture", "Solution architecture", s5),
        sec("6", "qc", "Quality control and release", s6),
        sec("7", "recon", "Reconciliation", s7),
        sec("8", "results", "Cycle results", s8),
        sec("9", "scorecard", "Weekly field scorecard", s9),
        sec("10", "whatif", "Plan design what-if", s10),
        sec("11", "recs", "Recommendations and next steps", s11),
        sec("12", "limits", "Limitations", s12, flow=True),
        sec("", "appA", "Appendix A: Deliverables and how to run", sa),
        sec("", "appB", "Appendix B: QC check catalog and terms", sb),
    ])
    toc_items = "".join(
        f'<li><span class="t">{esc(t)}</span><span class="pg">{toc_pages.get(sid, "") if toc_pages else ""}</span></li>'
        for sid, t in sections)
    contents = f"""
<section id="contents" style="break-before: page"><h2>Contents</h2><ul class="toc">{toc_items}</ul>
<div class="callout"><b>About this report.</b> It documents one complete IC cycle ({q['id']}) run by the Field Force IC
Engine: what the cycle does, how the payout is calculated and checked, what the QC layer caught, and what the results
and plan analysis show. Every figure is generated from the pipeline's own outputs by
<code>src/icengine/build_report.py</code>, so the report always matches the run.</div>
</section>"""
    doc = (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
           f'<title>Field Force IC Engine: Project report ({q["id"]})</title><style>{CSS}</style></head>'
           f'<body>{cover}{contents}{body}</body></html>')
    return doc, sections


# ------------------------------------------------------------------ render
def render_pdf(html_path: Path, pdf_path: Path) -> None:
    subprocess.run([str(CHROME), "--headless=new", "--no-pdf-header-footer", "--disable-gpu",
                    "--blink-settings=preferredColorScheme=1",
                    f"--print-to-pdf={pdf_path}", html_path.as_uri()],
                   check=True, capture_output=True, timeout=120)


def find_pages(pdf_path: Path, sections: list[tuple[str, str]]) -> dict[str, int]:
    """Page number of each section heading, searching after the contents page."""
    from pypdf import PdfReader
    pages = [re.sub(r"\s+", " ", p.extract_text() or "") for p in PdfReader(str(pdf_path)).pages]
    found, start = {}, 2  # page 1 = cover, page 2 = contents
    for sid, title in sections:
        name = title.split("  ", 1)[-1]
        for i in range(start, len(pages)):
            if name in pages[i]:
                found[sid] = i + 1
                start = i
                break
    return found


def main() -> Path:
    d = load()
    doc, sections = build_html(d)
    OUT_HTML.write_text(doc, encoding="utf-8")
    if not CHROME.exists():
        print(f"HTML written to {OUT_HTML.relative_to(ROOT)} (Chrome not found, no PDF)")
        return OUT_HTML
    render_pdf(OUT_HTML, OUT_PDF)
    try:
        pages = find_pages(OUT_PDF, sections)
        doc, _ = build_html(d, pages)
        OUT_HTML.write_text(doc, encoding="utf-8")
        render_pdf(OUT_HTML, OUT_PDF)
        missing = [t for sid, t in sections if sid not in pages]
        if missing:
            print("contents: no page found for", missing)
    except ImportError:
        print("pypdf not installed: contents written without page numbers")
    print(f"report written to {OUT_PDF.relative_to(ROOT)}")
    return OUT_PDF


if __name__ == "__main__":
    main()
