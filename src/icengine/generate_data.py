"""Generate a synthetic HIV specialty field-force dataset for one IC cycle (2026-Q3).

Everything here is fictional: the products (Orvexa, Lunaris LA), the reps, the
prescribers and the ZIP-to-territory alignment. The data is shaped like the feeds
a pharma Sales Operations / IC team receives every week:

    hcp_master.csv               prescriber master (ID, specialty, ZIP)
    weekly_rx.csv                weekly prescriber-level Rx (TRx / NRx / NBRx), Xponent-style
    alignment_zip_territory.csv  ZIP -> territory alignment
    territories.csv              territory -> district -> region hierarchy
    roster.csv                   field roster with assignment history
    hr_leave.csv                 leave-of-absence feed from HR
    goals_q3_2026.csv            territory goals per plan component
    national_goals_q3_2026.csv   national goal per component (control total)

Real feeds are never clean, so a handful of realistic errors are planted on
purpose. The QC layer has to catch every one of them before payouts are released:

    1. A vendor re-sent one week of New York district data (duplicate rows).
    2. 12 prescribers moved to new ZIP codes that are not in the alignment file.
    3. A few Rx reversals produced negative weekly TRx (valid, but must be reviewed).
    4. One rep was keyed into a territory that does not exist (T-NE2-11 vs T-NE2-01).
    5. One terminated rep is still marked "Active" in the roster.
    6. One territory assignment was never closed when its rep left.
    7. One territory goal was loaded with a decimal shift (1/10th of the real value).

The approved fixes for 2, 4 and 7 are written to data/corrections/, the way a
Sales Ops analyst would log an approved adjustment.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw"
CORR = ROOT / "data" / "corrections"
CONFIG = ROOT / "config" / "plan_q3_2026.json"

SEED = 2027
N_WEEKS = 39                      # 2026-Q1 .. 2026-Q3, weeks ending Friday
FIRST_WEEK = date(2026, 1, 2)
Q3_FIRST_WEEK_IDX = 26

REGIONS = {
    "NE": ("Northeast", [("NE1", "Boston", "021"), ("NE2", "New York", "100"),
                         ("NE3", "Philadelphia", "191"), ("NE4", "Washington DC", "200")]),
    "SE": ("Southeast", [("SE1", "Atlanta", "303"), ("SE2", "Charlotte", "282"),
                         ("SE3", "Miami", "331"), ("SE4", "Houston", "770")]),
    "WE": ("West", [("WE1", "Los Angeles", "900"), ("WE2", "San Francisco", "941"),
                    ("WE3", "Seattle", "981"), ("WE4", "Phoenix", "850")]),
}
TERRITORIES_PER_DISTRICT = 10

FIRST_NAMES = [
    "Aaliyah", "Adrian", "Aisha", "Alejandro", "Amara", "Andre", "Anika", "Brandon", "Camila",
    "Carlos", "Chloe", "Daniel", "Deepa", "Derek", "Elena", "Emeka", "Erin", "Fatima", "Gabriel",
    "Grace", "Hannah", "Hiro", "Imani", "Isaac", "Jasmine", "Javier", "Jordan", "Kayla", "Kevin",
    "Lauren", "Leila", "Marcus", "Maria", "Maya", "Michael", "Mina", "Nadia", "Nathan", "Nia",
    "Olivia", "Omar", "Priya", "Rafael", "Rachel", "Rohan", "Samantha", "Sean", "Sofia", "Tariq",
    "Taylor", "Trevor", "Valerie", "Victor", "Wei", "Whitney", "Xavier", "Yasmin", "Zachary",
]
LAST_NAMES = [
    "Abbott", "Alvarez", "Bennett", "Brooks", "Carter", "Chen", "Coleman", "Delgado", "Diaz",
    "Ellis", "Fischer", "Foster", "Garcia", "Gupta", "Hayes", "Herrera", "Hughes", "Iyer", "Jackson",
    "Kim", "Kowalski", "Lambert", "Lee", "Mendez", "Mitchell", "Morales", "Nakamura", "Nguyen",
    "Okafor", "Ortiz", "Patel", "Pierce", "Quinn", "Ramirez", "Reed", "Rivera", "Robinson", "Russo",
    "Sanchez", "Shah", "Silva", "Sullivan", "Thompson", "Torres", "Tran", "Turner", "Vargas",
    "Walker", "Washington", "Watson", "Williams", "Wright", "Yamamoto", "Young", "Zhang",
]


def d(s: str) -> date:
    return date.fromisoformat(s)


def main() -> None:
    rng = np.random.default_rng(SEED)
    RAW.mkdir(parents=True, exist_ok=True)
    CORR.mkdir(parents=True, exist_ok=True)
    plan = json.loads(CONFIG.read_text())

    weeks = [FIRST_WEEK + timedelta(days=7 * i) for i in range(N_WEEKS)]
    w_idx = np.arange(N_WEEKS)

    # ------------------------------------------------------------------ hierarchy + ZIPs
    terr_rows, align_rows = [], []
    spare_zips: dict[str, list[str]] = {}
    for region_id, (region_name, districts) in REGIONS.items():
        for district_id, city, prefix in districts:
            pool = [f"{prefix}{i:02d}" for i in rng.permutation(100)]
            cursor = 0
            for t in range(1, TERRITORIES_PER_DISTRICT + 1):
                tid = f"T-{district_id}-{t:02d}"
                terr_rows.append(dict(territory_id=tid, territory_name=f"{city} {t:02d}",
                                      district_id=district_id, district_name=city,
                                      region_id=region_id, region_name=region_name))
                n_zip = int(rng.integers(6, 10))
                for z in pool[cursor:cursor + n_zip]:
                    align_rows.append(dict(zip=z, territory_id=tid, effective_date="2026-01-01"))
                cursor += n_zip
            spare_zips[district_id] = pool[cursor:]
    territories = pd.DataFrame(terr_rows)
    alignment = pd.DataFrame(align_rows)
    tids = territories.territory_id.tolist()
    t_pos = {t: i for i, t in enumerate(tids)}
    T = len(tids)

    # ------------------------------------------------------------------ prescribers
    hcp_rows = []
    zips_by_t = alignment.groupby("territory_id").zip.apply(list).to_dict()
    for tid in tids:
        for _ in range(int(rng.integers(15, 27))):
            hcp_rows.append(dict(territory_id=tid, zip=str(rng.choice(zips_by_t[tid]))))
    hcp = pd.DataFrame(hcp_rows)
    H = len(hcp)
    hcp.insert(0, "hcp_id", [f"H{100001 + i}" for i in range(H)])
    hcp["specialty"] = rng.choice(
        ["Infectious Disease", "Internal Medicine", "Family Medicine", "Nurse Practitioner"],
        size=H, p=[0.55, 0.22, 0.15, 0.08])
    h_t = hcp.territory_id.map(t_pos).to_numpy()

    base = rng.lognormal(np.log(9), 0.55, H)                       # HIV market TRx / week
    base *= np.where(hcp.specialty == "Infectious Disease", 1.35, 0.7)
    share = rng.beta(4, 14, H)                                       # Orvexa share of market
    share_new = np.clip(share * rng.uniform(0.7, 1.3, H), 0.02, 0.6)
    adopt = rng.beta(2, 3, H)                                        # Lunaris LA adoption
    season = 1 + 0.03 * np.sin(2 * np.pi * w_idx / 52)

    # ------------------------------------------------------------------ rep effect (Q3)
    # NBRx responds to selling effort; TRx is mostly inertia from patients already on therapy.
    z = rng.normal(size=T)
    g_trx = 1 + 0.03 * (0.3 * z + 0.95 * rng.normal(size=T))
    g_onb = 1 + 0.11 * (0.7 * z + 0.71 * rng.normal(size=T))
    g_lnb = 1 + 0.15 * (0.75 * z + 0.66 * rng.normal(size=T))
    in_q3 = (w_idx >= Q3_FIRST_WEEK_IDX)[None, :]

    def effect(g: np.ndarray) -> np.ndarray:
        return np.where(in_q3, g[h_t][:, None], 1.0)

    # vacancy windows (no rep calling on the territory) depress new-patient starts
    vacancies = {
        "T-WE2-07": ("2026-06-12", "2026-07-19"),
        "T-NE3-05": ("2026-06-05", "2026-08-16"),
        "T-SE3-08": ("2026-08-10", "2026-09-13"),
        "T-WE4-02": ("2026-09-12", "2026-09-30"),
    }
    coverage = np.ones((T, N_WEEKS))
    for tid, (s, e) in vacancies.items():
        for i, wk in enumerate(weeks):
            if d(s) <= wk <= d(e):
                coverage[t_pos[tid], i] = 0.85
    cov = coverage[h_t]

    trend = lambda slope: (1 + slope * w_idx)[None, :]               # noqa: E731
    mkt_lam = base[:, None] * season[None, :]
    orv_trx_lam0 = mkt_lam * share[:, None] * trend(0.001)
    orv_nb_lam0 = base[:, None] * 0.15 * share_new[:, None] * season[None, :] * trend(0.002)
    lun_trx_lam0 = base[:, None] * adopt[:, None] * 0.06 * trend(0.03)
    lun_nb_lam0 = base[:, None] * adopt[:, None] * 0.035 * trend(0.025)

    orv_trx_lam = orv_trx_lam0 * effect(g_trx) * (1 - (1 - cov) * 0.1)
    orv_nb_lam = orv_nb_lam0 * effect(g_onb) * cov
    lun_trx_lam = lun_trx_lam0 * effect(g_trx)
    lun_nb_lam = lun_nb_lam0 * effect(g_lnb) * cov

    P = rng.poisson
    orv_nbrx = P(orv_nb_lam)
    orv_nrx = orv_nbrx + P(0.6 * orv_nb_lam)
    orv_trx = orv_nrx + P(np.maximum(orv_trx_lam - 1.6 * orv_nb_lam, 0))
    lun_nbrx = P(lun_nb_lam)
    lun_nrx = lun_nbrx + P(0.15 * lun_nb_lam)
    lun_trx = lun_nrx + P(np.maximum(lun_trx_lam - 1.15 * lun_nb_lam, 0))
    mkt_trx = np.maximum(P(mkt_lam), orv_trx + lun_trx)
    mkt_nbrx = np.maximum(P(mkt_lam * 0.12), orv_nbrx + lun_nbrx)

    frames = []
    for product, trx, nrx, nbrx in [("ORVEXA", orv_trx, orv_nrx, orv_nbrx),
                                    ("LUNARIS", lun_trx, lun_nrx, lun_nbrx),
                                    ("HIV_MARKET", mkt_trx, mkt_trx * 0 + mkt_nbrx, mkt_nbrx)]:
        frames.append(pd.DataFrame({
            "week_ending": np.repeat([np.array(weeks, dtype="datetime64[D]")], H, axis=0).ravel(),
            "hcp_id": np.repeat(hcp.hcp_id.to_numpy(), N_WEEKS),
            "product": product,
            "trx": trx.ravel(), "nrx": nrx.ravel(), "nbrx": nbrx.ravel(),
        }))
    rx = pd.concat(frames, ignore_index=True)
    rx = rx[(rx.trx != 0) | (rx.nbrx != 0)].reset_index(drop=True)   # vendors drop all-zero rows
    rx["week_ending"] = pd.to_datetime(rx.week_ending).dt.date

    # ------------------------------------------------------------------ goals
    # national goal = forecast (no rep effect, no vacancy); allocated 70% on Q2 share
    # of actuals and 30% on Q2 share of HIV market potential.
    q2 = slice(13, 26)
    q3 = slice(26, 39)
    comp_spec = {
        "ORV_TRX": (orv_trx, orv_trx_lam0),
        "ORV_NBRX": (orv_nbrx, orv_nb_lam0),
        "LUN_NBRX": (lun_nbrx, lun_nb_lam0),
    }
    mkt_q2_t = np.bincount(h_t, weights=mkt_trx[:, q2].sum(1), minlength=T)
    mkt_share = mkt_q2_t / mkt_q2_t.sum()
    goal_rows, national_rows = [], []
    for cid, (actual, lam0) in comp_spec.items():
        q2_t = np.bincount(h_t, weights=actual[:, q2].sum(1), minlength=T)
        forecast = lam0[:, q3].sum() * (actual[:, q2].sum() / lam0[:, q2].sum())
        alloc = 0.7 * q2_t / q2_t.sum() + 0.3 * mkt_share
        goals = np.maximum(np.round(forecast * alloc), 1).astype(int)
        for tid, g in zip(tids, goals):
            goal_rows.append(dict(territory_id=tid, component_id=cid, goal=int(g)))
        national_rows.append(dict(component_id=cid, national_goal=int(goals.sum())))
    goals = pd.DataFrame(goal_rows)
    national = pd.DataFrame(national_rows)

    # ------------------------------------------------------------------ roster
    used = set()

    def name() -> tuple[str, str]:
        while True:
            fn, ln = str(rng.choice(FIRST_NAMES)), str(rng.choice(LAST_NAMES))
            if (fn, ln) not in used:
                used.add((fn, ln))
                return fn, ln

    roster = []
    next_id = [10001]

    def rep(tid, hire, start=None, end=None, term=None, status="Active"):
        fn, ln = name()
        emp = f"E{next_id[0]}"
        next_id[0] += 1
        roster.append(dict(emp_id=emp, first_name=fn, last_name=ln,
                           title="HIV Specialty Representative", territory_id=tid,
                           assignment_start=start or hire, assignment_end=end,
                           hire_date=hire, term_date=term, status=status))
        return emp

    def random_hire() -> str:
        return (date(2015, 1, 1) + timedelta(days=int(rng.integers(0, 3800)))).isoformat()

    special = {}
    for tid in tids:
        if tid == "T-WE2-07":   # previous rep left in June; assignment never closed (QC06)
            special["stale_assignment"] = rep(tid, "2021-03-15", term="2026-06-12", status="Terminated")
            special["new_hire_jul"] = rep(tid, "2026-07-20")
        elif tid == "T-NE3-05":  # vacant since June, new hire mid-August (prorated)
            rep(tid, "2019-09-09", end="2026-06-05", term="2026-06-05", status="Terminated")
            special["new_hire_aug"] = rep(tid, "2026-08-17")
        elif tid == "T-SE3-04":  # rep resigned in August; filled by a transfer from SE3-08
            special["termed_aug"] = rep(tid, random_hire(), end="2026-08-07",
                                        term="2026-08-07", status="Terminated")
        elif tid == "T-SE3-08":
            hire = random_hire()
            emp = rep(tid, hire, end="2026-08-09")
            fn, ln = roster[-1]["first_name"], roster[-1]["last_name"]
            roster.append(dict(emp_id=emp, first_name=fn, last_name=ln,
                               title="HIV Specialty Representative", territory_id="T-SE3-04",
                               assignment_start="2026-08-10", assignment_end=None,
                               hire_date=hire, term_date=None, status="Active"))
            special["transfer"] = emp
            special["new_hire_sep"] = rep(tid, "2026-09-14")   # < 30 days: not eligible
        elif tid == "T-WE4-02":  # terminated in September, roster status never updated (QC07)
            special["stale_status"] = rep(tid, random_hire(), term="2026-09-11", status="Active")
        elif tid == "T-NE2-01":  # keyed into a territory that does not exist (QC05)
            special["roster_typo"] = rep("T-NE2-11", random_hire())
        else:
            rep(tid, random_hire())
    roster = pd.DataFrame(roster)
    emp_of = roster.drop_duplicates("territory_id", keep="last").set_index("territory_id").emp_id

    leave = pd.DataFrame([
        dict(emp_id=emp_of["T-NE1-04"], leave_type="Leave of Absence",
             leave_start="2026-07-06", leave_end="2026-07-26"),
        dict(emp_id=emp_of["T-SE4-06"], leave_type="Leave of Absence",
             leave_start="2026-08-03", leave_end="2026-09-06"),
        dict(emp_id=emp_of["T-WE3-02"], leave_type="Leave of Absence",
             leave_start="2026-07-13", leave_end="2026-08-23"),
        dict(emp_id=emp_of["T-SE1-09"], leave_type="Leave of Absence",
             leave_start="2026-08-05", leave_end="2026-09-29"),
        dict(emp_id=emp_of["T-NE4-03"], leave_type="Leave of Absence",   # Q2 only: no Q3 impact
             leave_start="2026-04-06", leave_end="2026-04-30"),
    ])

    # ------------------------------------------------------------------ plant data errors
    # (2) prescribers moved to new ZIPs missing from the alignment file
    moved_rows, additions = [], []
    for tid, n in [("T-SE2-03", 6), ("T-WE3-05", 6)]:
        dist = tid.split("-")[1]
        new_zip = spare_zips[dist][0]
        spare_zips[dist] = spare_zips[dist][1:]
        cand = hcp.index[hcp.territory_id == tid]
        pick = rng.choice(cand, size=n, replace=False)
        hcp.loc[pick, "zip"] = new_zip
        moved_rows += list(hcp.loc[pick, "hcp_id"])
        additions.append(dict(zip=new_zip, territory_id=tid, effective_date="2026-07-01",
                              reason="New ZIP code for relocated prescriber practices; missing from alignment file",
                              approved_by="Sales Ops - Alignment Analyst", approved_on="2026-10-05"))

    # (1) vendor re-sent week ending 2026-08-14 for the New York district
    ny_hcps = set(hcp.hcp_id[hcp.territory_id.str.startswith("T-NE2-")])
    dup = rx[(rx.week_ending == date(2026, 8, 14)) & rx.hcp_id.isin(ny_hcps)]
    rx = pd.concat([rx, dup], ignore_index=True)

    # (3) Rx reversals -> negative net weekly TRx
    q3_orv = rx.index[(rx["product"] == "ORVEXA") & (rx.week_ending >= date(2026, 7, 3))]
    neg = rng.choice(q3_orv, size=6, replace=False)
    rx.loc[neg, "trx"] = -rng.integers(1, 3, size=6)
    rx.loc[neg, ["nrx", "nbrx"]] = 0

    # (7) decimal shift in one goal
    m = (goals.territory_id == "T-WE1-06") & (goals.component_id == "LUN_NBRX")
    true_goal = int(goals.loc[m, "goal"].iloc[0])
    goals.loc[m, "goal"] = round(true_goal / 10)
    goal_corr = pd.DataFrame([dict(territory_id="T-WE1-06", component_id="LUN_NBRX",
                                   loaded_goal=round(true_goal / 10), corrected_goal=true_goal,
                                   reason="Decimal shift in goal upload; corrected from goal-setting model",
                                   approved_by="Sales Ops - IC Lead", approved_on="2026-10-06")])
    roster_corr = pd.DataFrame([dict(emp_id=special["roster_typo"], original_territory_id="T-NE2-11",
                                     corrected_territory_id="T-NE2-01",
                                     reason="Territory ID keyed incorrectly in roster upload",
                                     approved_by="Sales Ops - Roster Analyst", approved_on="2026-10-05")])

    # ------------------------------------------------------------------ write
    rx = rx.sort_values(["week_ending", "hcp_id", "product"], kind="stable")
    rx.to_csv(RAW / "weekly_rx.csv", index=False)
    hcp.drop(columns="territory_id").to_csv(RAW / "hcp_master.csv", index=False)
    alignment.to_csv(RAW / "alignment_zip_territory.csv", index=False)
    territories.to_csv(RAW / "territories.csv", index=False)
    roster.to_csv(RAW / "roster.csv", index=False)
    leave.to_csv(RAW / "hr_leave.csv", index=False)
    goals.to_csv(RAW / "goals_q3_2026.csv", index=False)
    national.to_csv(RAW / "national_goals_q3_2026.csv", index=False)
    pd.DataFrame(additions).to_csv(CORR / "alignment_additions.csv", index=False)
    roster_corr.to_csv(CORR / "roster_corrections.csv", index=False)
    goal_corr.to_csv(CORR / "goal_corrections.csv", index=False)

    print(f"territories={T} prescribers={H} rx_rows={len(rx):,} reps={roster.emp_id.nunique()}")
    print("planted:", {k: v for k, v in special.items()},
          f"| moved prescribers={len(moved_rows)} | duplicate rows={len(dup)}")


if __name__ == "__main__":
    main()
