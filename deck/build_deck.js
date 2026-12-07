// Build the interview deck from the pipeline outputs.
//   cd deck && node build_deck.js
const fs = require("fs");
const path = require("path");
const pptxgen = require("pptxgenjs");

const SKILL_THEME = process.env.APPLY_THEME_JS; // optional: path to apply_theme.js
const ROOT = path.resolve(__dirname, "..");
const OUT = path.join(__dirname, "IC_Engine_Interview_Deck.pptx");

// ------------------------------------------------------------------ data
function csv(file) {
  const text = fs.readFileSync(path.join(ROOT, "output", file), "utf8").trim();
  const rows = [];
  for (const line of text.split(/\r?\n/)) {
    const out = []; let cur = "", q = false;
    for (let i = 0; i < line.length; i++) {
      const c = line[i];
      if (q) { if (c === '"' && line[i + 1] === '"') { cur += '"'; i++; } else if (c === '"') q = false; else cur += c; }
      else if (c === '"') q = true; else if (c === ",") { out.push(cur); cur = ""; } else cur += c;
    }
    out.push(cur); rows.push(out);
  }
  const [h, ...body] = rows;
  return body.map(r => Object.fromEntries(h.map((k, i) => [k, r[i]])));
}
const wf = csv("qc_waterfall_2026Q3.csv");
const scen = csv("plan_whatif_2026Q3.csv");
const pay = csv("payout_file_2026Q3.csv");
const recon = csv("shadow_reconciliation_2026Q3.csv");
const qcs = csv("qc_summary_2026Q3.csv");
const plan = JSON.parse(fs.readFileSync(path.join(ROOT, "config", "plan_q3_2026.json"), "utf8"));

const num = v => Number(v || 0);
const over = wf.reduce((s, r) => s + num(r.overpayment_prevented_usd), 0);
const under = wf.reduce((s, r) => s + num(r.underpayment_prevented_usd), 0);
const repsFixed = wf.reduce((s, r) => s + num(r.reps_affected), 0);
const total = pay.reduce((s, r) => s + num(r.payout_usd), 0);
const budget = pay.reduce((s, r) => s + num(r.prorated_target_usd), 0);
const matches = recon.filter(r => r.match === "True").length;
const planA = scen[0], planB = scen[1];
const k = v => "$" + (v / 1000).toFixed(1) + "K";
const usd = v => "$" + Math.round(v).toLocaleString("en-US");

// ------------------------------------------------------------------ theme
const THEME = {
  name: "IC Engine",
  headFontFace: "Cambria",
  bodyFontFace: "Calibri",
  colors: {
    dk1: "1B2A33", lt1: "FFFFFF", dk2: "0B3C49", lt2: "EEF4F5",
    accent1: "0E7C86", accent2: "F47230", accent3: "257DE0",
    accent4: "00B894", accent5: "F2A600", accent6: "6A4CE2",
    hlink: "0E7C86", folHlink: "6A4CE2",
  },
};
const HEX = THEME.colors;
const pres = new pptxgen();
pres.layout = "LAYOUT_WIDE"; // 13.33 x 7.5
pres.author = "Jayesh Patil";
pres.title = "Field Force IC Engine";
pres.theme = { headFontFace: THEME.headFontFace, bodyFontFace: THEME.bodyFontFace };
// Hex values (not scheme colors) so the deck renders correctly without the theme post-processor.
const C = { text1: HEX.dk1, text2: HEX.dk2, background1: HEX.lt1, background2: HEX.lt2,
            accent1: HEX.accent1, accent2: HEX.accent2, accent3: HEX.accent3 };

const W = 13.333, H = 7.5, MX = 0.6;
pres.defineSlideMaster({
  title: "DARK",
  background: { color: C.text2 },
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: MX, y: 2.0, w: 9.5, h: 1.3, fontFace: THEME.headFontFace,
      fontSize: 44, bold: true, color: C.background1, valign: "bottom", align: "left", margin: 0 }, text: "" } },
    { placeholder: { options: { name: "body", type: "body", x: MX, y: 3.45, w: 9.5, h: 1.2, fontSize: 20,
      color: C.background2, valign: "top", align: "left", margin: 0 }, text: "" } },
  ],
});
pres.defineSlideMaster({
  title: "CONTENT",
  background: { color: C.background1 },
  margin: [0.5, 0.6, 0.6, 0.6],
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: MX, y: 0.38, w: W - 2 * MX, h: 0.85, fontFace: THEME.headFontFace,
      fontSize: 32, bold: true, color: C.text2, valign: "middle", align: "left", margin: 0 }, text: "" } },
    { text: { text: "Field Force IC Engine  ·  synthetic data", options: { x: MX, y: H - 0.42, w: 6, h: 0.3, fontSize: 10,
      color: "7A8A92", margin: 0, isTextBox: true } } },
  ],
  slideNumber: { x: W - MX - 0.6, y: H - 0.42, w: 0.6, h: 0.3, fontSize: 10, color: "7A8A92", align: "right" },
});

// ------------------------------------------------------------------ helpers
let objN = 0;
const name = (s) => `${s}-${++objN}`;
function card(slide, x, y, w, h, fill = C.background2) {
  slide.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y, w, h, rectRadius: 0.12, fill: { color: fill },
    line: { color: fill, width: 0 }, objectName: name("card") });
}
function txt(slide, text, o) {
  slide.addText(text, { margin: 0, isTextBox: true, valign: "top", color: C.text1, fontSize: 16, objectName: name("text"), ...o });
}
function circleNum(slide, n, x, y, fill = C.accent1, d = 0.42) {
  slide.addShape(pres.shapes.OVAL, { x, y, w: d, h: d, fill: { color: fill }, line: { color: fill, width: 0 }, objectName: name("dot") });
  slide.addText(String(n), { x, y, w: d, h: d, align: "center", valign: "middle", fontSize: 14, bold: true,
    color: C.background1, margin: 0, isTextBox: true, objectName: name("num") });
}
const axisOpts = () => ({
  catAxisLabelColor: "5B6B73", valAxisLabelColor: "5B6B73", catAxisLabelFontFace: "+mn-lt", valAxisLabelFontFace: "+mn-lt",
  catAxisLabelFontSize: 12, valAxisLabelFontSize: 12, dataLabelFontFace: "+mn-lt", dataLabelFontSize: 12,
  dataLabelColor: "1B2A33", valGridLine: { color: "E3E8EA", size: 0.75 }, catGridLine: { style: "none" },
  catAxisLineColor: "C2CACE", valAxisLineShow: false, titleFontFace: "+mn-lt",
});

// ================================================================== 1. Title
pres.addSection({ title: "Opening" });
let s = pres.addSlide({ masterName: "DARK", sectionTitle: "Opening" });
s.addText("Field Force IC Engine", { placeholder: "title" });
s.addText("Automating a quarterly incentive compensation cycle, with quality control built in", { placeholder: "body" });
txt(s, "Jayesh Patil  ·  Portfolio project for the Sales Performance & IC Co-op", { x: MX, y: 4.75, w: 9, h: 0.4, fontSize: 16, color: C.background1 });
const stats1 = [["120", "territories"], ["202K", "weekly Rx records"], ["16", "QC checks"], ["$0.00", "reconciliation gap"]];
stats1.forEach(([v, l], i) => {
  const x = MX + i * 3.05;
  txt(s, v, { x, y: 5.75, w: 2.8, h: 0.7, fontSize: 36, bold: true, color: C.background1, fontFace: THEME.headFontFace });
  txt(s, l, { x, y: 6.45, w: 2.8, h: 0.35, fontSize: 14, color: C.background2 });
});
txt(s, "All companies, products (Orvexa, Lunaris LA), reps and prescribers are fictional.", { x: MX, y: 0.45, w: 9, h: 0.3, fontSize: 12, color: "9FB9C0" });
s.addNotes(`Thank you for the time. I built this project for this role, because the job description centers on three things: maintaining and improving the manual processes behind field operations, the weekly and quarterly IC deliverables, and data quality.

So I simulated one full IC cycle for a fictional HIV specialty sales force: 120 territories, about 2,500 prescribers, 202 thousand weekly prescription records, roster and HR feeds, and goals. I planted the kinds of errors real feeds have, and built the pipeline that catches them, calculates payouts, and publishes the payout file, a weekly scorecard, an Excel reconciliation and a dashboard.

Everything is synthetic, and I'll walk through it in about six minutes.`);

// ================================================================== 2. Problem
pres.addSection({ title: "Problem" });
s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "Problem" });
s.addText("A manual IC cycle is slow and fragile", { placeholder: "title" });
const manual = ["Paste the weekly Rx extract into Excel", "VLOOKUP every prescriber ZIP to a territory",
  "Check hires, leaves and terminations by hand", "Paste goals and compute attainment",
  "Apply the payout curve with nested IFs", "Spot-check, then email the payout file"];
const auto = ["Load all eight feeds in one run (DuckDB)", "Credit through alignment plus approved corrections",
  "Eligibility rules R1-R4 written once, in SQL", "Goals tie out to the national control total",
  "One curve definition used by every output", "16 QC checks and a shadow calc gate the release"];
[[manual, "Manual process", "F47230", "Each step is a place for a silent error"], [auto, "What I built", "0E7C86", "Each step is code, tested every run"]].forEach(([items, head, col, sub], c) => {
  const x = MX + c * 6.2, y = 1.5;
  card(s, x, y, 5.9, 4.95, c ? C.background2 : "FDF1EA");
  txt(s, head, { x: x + 0.35, y: y + 0.25, w: 5.2, h: 0.45, fontSize: 22, bold: true, color: C.text2, fontFace: THEME.headFontFace });
  txt(s, sub, { x: x + 0.35, y: y + 0.72, w: 5.2, h: 0.35, fontSize: 14, color: "5B6B73", italic: true });
  items.forEach((t, i) => {
    circleNum(s, i + 1, x + 0.35, y + 1.25 + i * 0.6, col, 0.38);
    txt(s, t, { x: x + 0.92, y: y + 1.25 + i * 0.6, w: 4.75, h: 0.38, fontSize: 15, valign: "middle" });
  });
});
txt(s, [{ text: "The whole cycle runs in about 1.3 seconds ", options: { bold: true } },
        { text: "and reproduces exactly from the raw files." }], { x: MX, y: 6.6, w: 12, h: 0.35, fontSize: 15, color: C.text2 });
s.addNotes(`The job description says "maintain and enhance manual processes supporting field operations", so I started there.

A typical manual cycle looks like the left column: paste an extract, VLOOKUP ZIP codes, check the roster by hand, nested IF formulas for the payout curve, then email the file. None of these steps is hard, but every one is a place where a silent error gets in, and in IC a silent error means a rep gets paid wrong and stops trusting the scorecard.

On the right is what each step became. The point is not replacing Excel. Excel is still in the process, as the reconciliation. The point is that the rules live in one place and every run is checked.`);

// ================================================================== 3. Architecture
pres.addSection({ title: "How it works" });
s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "How it works" });
s.addText("From raw feeds to a released payout file", { placeholder: "title" });
const cols = [
  { h: "1  Feeds", c: "5B6B73", items: ["Weekly Rx by prescriber", "Prescriber master", "ZIP-to-territory alignment", "Field roster", "HR leave of absence", "Goals + national total"] },
  { h: "2  SQL engine", c: C.accent1, items: ["Staging + approved fixes", "Eligibility + proration", "Attainment + payout curve", "Weekly QTD scorecard"] },
  { h: "3  QC gate", c: C.accent2, items: ["11 input checks", "4 release checks", "Shadow calc (pandas)", "Release only at 0 open blockers"] },
  { h: "4  Outputs", c: C.accent3, items: ["Quarterly payout file", "Weekly field scorecard", "Excel reconciliation", "Dashboard + Tableau extracts"] },
];
const cw = 2.75, gap = 0.37, top = 1.55;
cols.forEach((col, i) => {
  const x = MX + i * (cw + gap);
  txt(s, col.h, { x, y: top, w: cw, h: 0.4, fontSize: 18, bold: true, color: C.text2, fontFace: THEME.headFontFace });
  const bh = col.items.length > 4 ? 0.56 : 0.8, bg = col.items.length > 4 ? 0.1 : 0.15;
  col.items.forEach((t, j) => {
    const y = top + 0.6 + j * (bh + bg);
    card(s, x, y, cw, bh, C.background2);
    s.addShape(pres.shapes.OVAL, { x: x + 0.18, y: y + bh / 2 - 0.08, w: 0.16, h: 0.16,
      fill: { color: col.c }, line: { color: col.c, width: 0 }, objectName: name("dot") });
    txt(s, t, { x: x + 0.45, y, w: cw - 0.55, h: bh, fontSize: 14, valign: "middle" });
  });
  if (i < cols.length - 1)
    s.addShape(pres.shapes.RIGHT_ARROW, { x: x + cw + 0.06, y: 3.55, w: gap - 0.12, h: 0.32,
      fill: { color: "B7C4C9" }, line: { color: "B7C4C9", width: 0 }, objectName: name("arrow") });
});
txt(s, "Every data fix is a flag. Switching fixes off one at a time measures what each one is worth in dollars.",
  { x: MX, y: 6.55, w: 12, h: 0.4, fontSize: 15, color: C.text2, italic: true });
s.addNotes(`Four stages. The feeds on the left are what a Sales Ops team actually receives: prescriber-level weekly prescriptions in an Xponent-style layout, the prescriber master, the ZIP-to-territory alignment, the roster, an HR leave feed, and goals.

The SQL engine runs in DuckDB, so anyone can clone the repo and reproduce it in one command. It stages the data, applies approved corrections that are logged with an approver and a date, works out eligibility and proration, then attainment and the payout curve.

Nothing is released until the QC gate passes: 11 input checks on the raw feeds, 4 release checks on the payout itself, and an independent shadow calculation in pandas.

One design choice I want to point out: every fix is a flag. Because I can switch fixes off one at a time, I can measure exactly what each fix was worth, which is the next two slides.`);

// ================================================================== 4. Plan design
s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "How it works" });
s.addText("Plan design: 75% of pay rides on new patients", { placeholder: "title" });
const comps = [["40%", "Lunaris LA NBRx", "Long-acting injectable, launch brand", C.accent1],
               ["35%", "Orvexa NBRx", "New starts and switches, mature oral", C.accent1],
               ["25%", "Orvexa TRx", "Keep the existing patient base", "7A8A92"]];
comps.forEach(([v, l, d, col], i) => {
  const y = 1.55 + i * 1.32;
  card(s, MX, y, 5.3, 1.12, C.background2);
  txt(s, v, { x: MX + 0.3, y: y + 0.14, w: 1.4, h: 0.8, fontSize: 40, bold: true, color: col, fontFace: THEME.headFontFace, valign: "middle" });
  txt(s, l, { x: MX + 1.85, y: y + 0.2, w: 3.3, h: 0.4, fontSize: 18, bold: true, color: C.text2 });
  txt(s, d, { x: MX + 1.85, y: y + 0.6, w: 3.3, h: 0.35, fontSize: 14, color: "5B6B73" });
});
txt(s, "HIV patients stay on a working regimen for years, so total Rx mostly measures history. New-to-brand Rx is where growth comes from.",
  { x: MX, y: 5.6, w: 5.3, h: 0.9, fontSize: 14, color: C.text1 });
const att = [70, 80, 85, 90, 95, 100, 105, 110, 115, 120, 125, 130, 140, 150];
const cv = a => { a /= 100; const c = plan.payout_curve; if (a < c.threshold_attainment) return 0;
  if (a < 1) return c.threshold_payout + (a - c.threshold_attainment) / (1 - c.threshold_attainment) * (1 - c.threshold_payout);
  return Math.min(c.cap_payout, 1 + (a - 1) / (c.excellence_attainment - 1) * (c.cap_payout - 1)); };
s.addChart(pres.charts.LINE, [{ name: "Payout % of target", labels: att.map(a => a + "%"), values: att.map(a => +(cv(a) * 100).toFixed(1)) }], {
  x: 6.4, y: 1.45, w: 6.3, h: 5.0, ...axisOpts(), chartColors: [HEX.accent3], lineSize: 2.5, lineDataSymbol: "circle", lineDataSymbolSize: 7,
  showTitle: true, title: "Payout curve: 0% below 85%, 4x accelerator, 200% cap", titleFontSize: 14, titleColor: "1B2A33",
  showLegend: false, valAxisMaxVal: 220, valAxisMinVal: 0, valAxisMajorUnit: 50, valAxisLabelFormatCode: '0"%"',
  showCatAxisTitle: true, catAxisTitle: "Goal attainment", catAxisTitleColor: "5B6B73", catAxisTitleFontSize: 12,
  showValAxisTitle: true, valAxisTitle: "Payout % of target", valAxisTitleColor: "5B6B73", valAxisTitleFontSize: 12,
  objectName: name("curve-chart"),
});
s.addNotes(`The plan has three components on a $9,000 quarterly target.

The design decision is the weighting. In HIV, patients usually stay on a working regimen for years, so a territory's total prescriptions mostly reflect patients who started long ago. Growth comes from new-to-brand prescriptions: new patients, or patients switching. So 75% of the plan pays on NBRx, with the heaviest weight on the launch brand.

The curve is standard: nothing below 85% of goal, 50 to 100% between 85 and 100, then an accelerator where each extra point of attainment adds four points of payout, capped at 200%. Goals are set at forecast and allocated 70% on last quarter's share and 30% on market potential, so a territory with a large untapped HIV market gets a stretch goal.`);

// ================================================================== 5. QC impact
pres.addSection({ title: "Results" });
s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "Results" });
s.addText(`QC caught ${k(over + under)} of payout errors before release`, { placeholder: "title" });
[[k(over), "in overpayments prevented", C.accent2], [k(under), "in underpayments corrected", C.accent3], [String(repsFixed), "rep payouts fixed before payroll", C.text2]].forEach(([v, l, col], i) => {
  const y = 1.6 + i * 1.6;
  txt(s, v, { x: MX, y, w: 4.2, h: 0.9, fontSize: 54, bold: true, color: col, fontFace: THEME.headFontFace });
  txt(s, l, { x: MX, y: y + 0.88, w: 4.2, h: 0.4, fontSize: 16, color: "5B6B73" });
});
const fixes = wf.slice(1).map(r => ({ l: `${r.check_id}  ${r.label}`, v: Math.abs(num(r.delta_usd)), neg: num(r.delta_usd) < 0 }))
  .sort((a, b) => b.v - a.v);
s.addChart(pres.charts.BAR, [{ name: "Payout correction ($)", labels: fixes.map(f => f.l), values: fixes.map(f => Math.round(f.v)) }], {
  x: 5.1, y: 1.45, w: 7.6, h: 4.7, barDir: "bar", ...axisOpts(), catAxisOrientation: "maxMin",
  chartColors: fixes.map(f => f.neg ? HEX.accent2 : HEX.accent3), showLegend: false, barGapWidthPct: 55,
  showValue: true, dataLabelPosition: "outEnd", dataLabelFormatCode: '$#,##0', valAxisHidden: true, valGridLine: { style: "none" },
  showTitle: true, title: "Dollar impact of each fix", titleFontSize: 14, titleColor: "1B2A33", objectName: name("qc-chart"),
});
[[HEX.accent2, "Overpayment prevented"], [HEX.accent3, "Underpayment corrected"]].forEach(([col, l], i) => {
  const x = 5.4 + i * 3.1;
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y: 6.3, w: 0.22, h: 0.22, rectRadius: 0.04, fill: { color: col }, line: { color: col, width: 0 }, objectName: name("key") });
  txt(s, l, { x: x + 0.32, y: 6.26, w: 2.7, h: 0.3, fontSize: 13, color: "5B6B73" });
});
s.addNotes(`This is the result I'd lead with. Before release, the QC layer changed 17 rep payouts: about ${k(over)} that would have been overpaid and ${k(under)} that would have been underpaid.

The biggest items: the data vendor re-sent one week for the New York district, which inflated nine reps' attainment. Four reps on leave weren't prorated. One rep had left in September, but the roster still said Active, so the eligibility rule follows the HR termination date, not the status field. On the other side, 12 prescribers moved to ZIP codes missing from the alignment file, so two reps were being shorted, one of them to zero. And one goal was loaded with a decimal shift, which showed up as 1,183% attainment.

I'd stress that underpayments matter as much as overpayments: a rep who is shorted is the fastest way to lose the field's trust in the plan.`);

// ================================================================== 6. Reconciliation
s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "Results" });
s.addText("Three independent calculations agree to the cent", { placeholder: "title" });
const engines = [["DuckDB SQL engine", "System of record. Plan rules as SQL views; every fix switchable.", C.accent1],
                 ["Python shadow calc", "Re-implements the rules from the raw CSVs. Shares no code with the engine.", C.accent3],
                 ["Excel workbook", "3,080 live formulas Finance can audit cell by cell. Change an input and it reprices.", C.accent2]];
engines.forEach(([h, d, col], i) => {
  const x = MX + i * 4.12;
  card(s, x, 1.55, 3.85, 3.55, C.background2);
  s.addShape(pres.shapes.OVAL, { x: x + 0.35, y: 1.85, w: 0.6, h: 0.6, fill: { color: col }, line: { color: col, width: 0 }, objectName: name("icon") });
  txt(s, "✓", { x: x + 0.35, y: 1.85, w: 0.6, h: 0.6, fontSize: 22, bold: true, color: C.background1, align: "center", valign: "middle" });
  txt(s, h, { x: x + 0.35, y: 2.65, w: 3.2, h: 0.45, fontSize: 20, bold: true, color: C.text2, fontFace: THEME.headFontFace });
  txt(s, d, { x: x + 0.35, y: 3.15, w: 3.2, h: 0.95, fontSize: 14, color: "5B6B73" });
  txt(s, `${matches} / ${recon.length}`, { x: x + 0.35, y: 4.1, w: 3.2, h: 0.6, fontSize: 30, bold: true, color: C.text2, fontFace: THEME.headFontFace });
  txt(s, "reps match", { x: x + 0.35, y: 4.65, w: 3.2, h: 0.3, fontSize: 13, color: "5B6B73" });
});
card(s, MX, 5.4, 12.1, 1.0, "FDF1EA");
txt(s, [{ text: "Release rule: ", options: { bold: true } },
        { text: `the payout file goes to payroll only when every blocker check passes and all three totals tie (${usd(total)} vs a ${usd(budget)} budget, ${((total / budget - 1) * 100).toFixed(1)}%).` }],
  { x: MX + 0.35, y: 5.4, w: 11.4, h: 1.0, fontSize: 15, valign: "middle" });
s.addNotes(`Catching data errors is half of it. The other half is knowing the calculation itself is right.

So payouts are calculated three ways. The SQL engine is the system of record. A pandas shadow calculation re-implements the plan rules from the raw files without sharing any code. And the Excel workbook recomputes every payout with live formulas: attainment, the curve, eligibility, proration, then a rep-by-rep reconciliation against the engine. All three agree to the cent for all ${recon.length} reps.

The Excel piece matters for this team specifically: it's the version Finance and the Performance Engagement Leads can open and audit without reading SQL.`);

// ================================================================== 7. What-if
s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "Results" });
s.addText("The NBRx plan costs less and pays for growth", { placeholder: "title" });
s.addChart(pres.charts.BAR, [
  { name: "Plan A: legacy, 60% TRx", labels: ["Top-quartile growers", "Bottom-quartile growers"],
    values: [Math.round(num(planA.top_quartile_growers_avg_pct) * 100), Math.round(num(planA.bottom_quartile_growers_avg_pct) * 100)] },
  { name: "Plan B: released, 75% NBRx", labels: ["Top-quartile growers", "Bottom-quartile growers"],
    values: [Math.round(num(planB.top_quartile_growers_avg_pct) * 100), Math.round(num(planB.bottom_quartile_growers_avg_pct) * 100)] },
], {
  x: MX, y: 1.45, w: 7.0, h: 5.0, barDir: "col", ...axisOpts(), chartColors: ["9AA7AD", HEX.accent1], barGapWidthPct: 60,
  showValue: true, dataLabelPosition: "outEnd", dataLabelFormatCode: '0"%"', valAxisLabelFormatCode: '0"%"', valAxisMinVal: 0, valAxisMaxVal: 180,
  valAxisMajorUnit: 50, showLegend: true, legendPos: "b", legendFontFace: "+mn-lt", legendFontSize: 13, legendColor: "5B6B73",
  showTitle: true, title: "Average payout % of target, by new-patient growth quartile", titleFontSize: 14, titleColor: "1B2A33",
  objectName: name("whatif-chart"),
});
const cmp = [["Quarter cost", usd(num(planA.total_payout_usd)), usd(num(planB.total_payout_usd))],
             ["Pay-for-growth alignment (rank corr.)", num(planA.growth_alignment_spearman).toFixed(2), num(planB.growth_alignment_spearman).toFixed(2)],
             ["Payout gap, top vs bottom quartile", Math.round((num(planA.top_quartile_growers_avg_pct) - num(planA.bottom_quartile_growers_avg_pct)) * 100) + " pts",
               Math.round((num(planB.top_quartile_growers_avg_pct) - num(planB.bottom_quartile_growers_avg_pct)) * 100) + " pts"]];
const hdr = o => ({ bold: true, color: "5B6B73", fontSize: 13, ...o });
s.addTable([
  [{ text: "", options: hdr() }, { text: "Plan A", options: hdr({ align: "right" }) }, { text: "Plan B", options: hdr({ align: "right", color: HEX.accent1 }) }],
  ...cmp.map(r => [{ text: r[0], options: { fontSize: 14 } }, { text: r[1], options: { fontSize: 14, align: "right" } },
                   { text: r[2], options: { fontSize: 14, align: "right", bold: true } }]),
], { x: 8.0, y: 1.75, w: 4.7, colW: [2.5, 1.1, 1.1], border: { type: "solid", pt: 0.75, color: "E3E8EA" },
     fill: { color: C.background1 }, color: C.text1, margin: [0.08, 0.06, 0.08, 0.06], objectName: name("cmp-table") });
txt(s, "Re-pricing the same quarter under both plans. Interactive version: dashboard, Plan what-if tab, with sliders for weights, threshold and cap.",
  { x: 8.0, y: 4.6, w: 4.7, h: 1.2, fontSize: 14, color: "5B6B73", italic: true });
s.addNotes(`IC teams don't only run plans, they help design them. So I re-priced the same quarter under the legacy TRx-weighted plan and the NBRx-weighted plan.

Plan B costs about $${Math.round((num(planA.total_payout_usd) - num(planB.total_payout_usd)) / 1000)}K less for the quarter, and it moves money toward the territories that are actually growing new patients: the top quartile goes from ${Math.round(num(planA.top_quartile_growers_avg_pct) * 100)}% to ${Math.round(num(planB.top_quartile_growers_avg_pct) * 100)}% of target, and the bottom quartile from ${Math.round(num(planA.bottom_quartile_growers_avg_pct) * 100)}% to ${Math.round(num(planB.bottom_quartile_growers_avg_pct) * 100)}%.

The dashboard has this as a live tool, so in a plan-design conversation you can move the threshold or the cap and see the cost and fairness trade-off immediately. For example, raising the threshold to 90% saves about 7% of cost but leaves six reps with nothing, which is a retention conversation, not just a cost one.`);

// ================================================================== 8. Scorecard
s = pres.addSlide({ masterName: "CONTENT", sectionTitle: "Results" });
s.addText("The weekly scorecard each rep sees", { placeholder: "title" });
const bullets = [["Where am I?", "Quarter-to-date attainment against goal pace for each component"],
                 ["Where do I rank?", "District and national rank on plan-weighted pacing"],
                 ["What will I earn?", "Projected payout if pacing holds, and units still needed to reach goal"]];
bullets.forEach(([h, d], i) => {
  const y = 1.6 + i * 1.45;
  circleNum(s, i + 1, MX, y, C.accent1, 0.45);
  txt(s, h, { x: MX + 0.65, y: y - 0.02, w: 3.6, h: 0.4, fontSize: 18, bold: true, color: C.text2 });
  txt(s, d, { x: MX + 0.65, y: y + 0.4, w: 3.6, h: 0.8, fontSize: 14, color: "5B6B73" });
});
txt(s, "Same data as the payout file, so the scorecard and the paycheck never disagree.", { x: MX, y: 5.95, w: 4.2, h: 0.6, fontSize: 14, italic: true, color: C.text2 });
s.addImage({ path: path.join(__dirname, "assets", "dash_field.png"), x: 5.4, y: 1.4, w: 7.33, h: 5.55,
  sizing: { type: "cover", w: 7.33, h: 5.55 }, altText: "Dashboard field scorecard: pacing tiles, component cards, QTD chart and district leaderboard", objectName: name("screenshot") });
s.addNotes(`The weekly deliverable is the field scorecard. A rep picks their territory and week and sees three things: how they're pacing against goal on each component, where they rank in the district and the nation, and what they'd earn if the pace holds.

It's built from the same tables as the payout file, so the number a rep sees in week 13 is the number they're paid. That consistency is what cuts down field inquiries.

If there's time I'll switch to the live dashboard. It's a single HTML file that works offline, and I've also prepared Tableau extracts and a build guide, because the role uses Power BI or Tableau.`);

// ================================================================== 9. Close
pres.addSection({ title: "Close" });
s = pres.addSlide({ masterName: "DARK", sectionTitle: "Close" });
txt(s, "What I would bring to the team", { x: MX, y: 0.5, w: 12, h: 0.8, fontSize: 36, bold: true, color: C.background1, fontFace: THEME.headFontFace, valign: "middle" });
const mapRows = [
  ["Maintain and enhance manual processes", "Turned a 6-step manual cycle into one reproducible run"],
  ["Weekly and quarterly IC deliverables", "Weekly scorecard + quarterly payout file from the same tables"],
  ["Data management and quality control", `16 checks, logged corrections, ${k(over + under)} caught pre-release`],
  ["Analytics and visualization", "Interactive dashboard; Tableau extracts and build guide"],
  ["Advanced Excel, SQL", "DuckDB SQL engine; 3,080-formula reconciliation workbook"],
  ["Simplifying technical concepts", "One-page \"How your bonus is calculated\" for reps"],
];
mapRows.forEach(([a, b], i) => {
  const y = 1.6 + i * 0.78;
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: MX, y, w: 12.1, h: 0.64, rectRadius: 0.08, fill: { color: "134A58" }, line: { color: "134A58", width: 0 }, objectName: name("row") });
  txt(s, a, { x: MX + 0.3, y, w: 4.6, h: 0.64, fontSize: 16, bold: true, color: C.background1, valign: "middle" });
  txt(s, b, { x: MX + 5.0, y, w: 6.9, h: 0.64, fontSize: 16, color: C.background2, valign: "middle" });
});
txt(s, "Next steps I'd want to learn here: district and regional manager roll-up plans, a field inquiry tracker, and goal-setting models.",
  { x: MX, y: 6.4, w: 12, h: 0.6, fontSize: 15, color: "9FB9C0", italic: true });
s.addNotes(`To close, here is how the project maps to the job description, line by line. I built it to show I can do the work from day one: keep the recurring deliverables running, make them more reliable, and explain them to people who don't read SQL.

What I'd want to learn from the team are the things a simulation can't teach: how your managers' roll-up plans work, how field inquiries are handled in practice, and how goals are negotiated.

Thank you. I'm happy to go deeper on any part, or open the dashboard.`);

// ------------------------------------------------------------------ write
(async () => {
  await pres.writeFile({ fileName: OUT });
  if (SKILL_THEME) {
    const { applyTheme } = require(SKILL_THEME);
    await applyTheme(OUT, THEME);
  }
  console.log("wrote", OUT);
})();
