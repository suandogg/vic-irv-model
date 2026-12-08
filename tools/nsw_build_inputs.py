"""Build data/nsw/NSW_PRIMARY_INPUTS.csv for the NSW app.

Provisional NSW choices (each flagged in NSW_START_HERE.md, not decided):
- PVI = 2023 LA seat share minus the 93-seat mean (2023 only; Victoria's
  75/25 two-election weighting is not available on current NSW boundaries).
- ON_strength = Senate-adjusted 2025 federal One Nation strength (NSW-D14,
  tools/nsw_build_on_strength_senate.py): the House share allocated by SA1
  (tools/nsw_build_on_strength.py, the Victorian D-012 method, because ON stood
  in only 17 LA seats in 2023) times each district's division Senate/House ON
  ratio, removing House candidate-field effects. The unadjusted House index is
  kept as ON_strength_house2025 for comparison only.
  The earlier proxy (2023 LC group Q ATL share) is kept as ON_strength_lc2023
  for comparison only.
"""
import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
D = ROOT / "data" / "nsw"
PARTIES = ["ALP", "LNP", "GRN", "ON", "IND", "OTH"]
PVI_PARTIES = ["ALP", "LNP", "GRN", "IND", "OTH"]


def build():
    res = {r["district"]: r for r in csv.DictReader(open(D / "nsw2023_la_results_by_district.csv"))}
    seat = {r["district"]: r for r in csv.DictReader(open(D / "nsw_seat_helper_snapshot.csv"))}
    lc = {r["district"]: r for r in csv.DictReader(open(D / "nsw2023_lc_atl_by_district.csv"))}
    fed = {r["district"]: r for r in csv.DictReader(open(D / "nsw_on_strength_senate_adj.csv"))}
    names = sorted(res)
    assert set(names) == set(seat) == set(lc) and len(names) == 93
    mean = {p: sum(float(res[n][f"{p}_primary"]) for n in names) / len(names) for p in PARTIES}
    rows = []
    for n in names:
        r = res[n]
        row = {
            "district": n, "region": seat[n]["region"], "seat_type": seat[n]["seat_type"],
            "held_by": seat[n]["held_by"], "current_party": seat[n]["current_party"],
            "retiring_2027": seat[n]["retiring_2027"], "formal_2023": r["formal_votes"],
        }
        for p in PVI_PARTIES:
            row[f"{p}_pvi"] = round(float(r[f"{p}_primary"]) - mean[p], 6)
        row["ON_strength"] = float(fed[n]["ON_strength_senate_adj"])
        row["ON_strength_house2025"] = float(fed[n]["ON_strength_house2025"])
        row["ON_strength_lc2023"] = round(float(lc[n]["grp_Q"]) / float(lc[n]["Formal"]), 6)
        for p in PARTIES:
            row[f"{p}_2023"] = r[f"{p}_primary"]
        rows.append(row)
    with open(D / "NSW_PRIMARY_INPUTS.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    with open(D / "NSW_DEFAULT_TARGETS.csv", "w", newline="") as fh:
        w = csv.writer(fh); w.writerow(["party", "target_pct", "basis"])
        for p in PARTIES:
            w.writerow([p, round(100 * mean[p], 2), "2023 LA 93-seat mean share"])
    return rows, mean


if __name__ == "__main__":
    rows, mean = build()
    print(len(rows), {p: round(100 * v, 2) for p, v in mean.items()})
