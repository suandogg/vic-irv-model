"""Build data/nsw/NSW_PRIMARY_INPUTS.csv for the NSW app.

Provisional NSW choices (each flagged in NSW_START_HERE.md, not decided):
- PVI (D-005, NSW-D17): ALP, LNP and GRN leans are 0.75 x (2023 seat share - 93-seat mean)
  + 0.25 x (2019 notional share on the 2021 boundaries - its 93-seat mean). The 2019 notional
  primaries are Antony Green's redistribution estimates (data/nsw/nsw2019_notional_fp_2021_boundaries.psv;
  Country Labor counted as ALP; LNP = LIB + NAT). IND and OTH stay 2023-only (independents use the
  latest election, 12 Nov decision; the 2019 "others" column is not comparable with OTH).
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
BLENDED = ["ALP", "LNP", "GRN"]
LATEST_WEIGHT = 0.75


def build():
    res = {r["district"]: r for r in csv.DictReader(open(D / "nsw2023_la_results_by_district.csv"))}
    seat = {r["district"]: r for r in csv.DictReader(open(D / "nsw_seat_helper_snapshot.csv"))}
    lc = {r["district"]: r for r in csv.DictReader(open(D / "nsw2023_lc_atl_by_district.csv"))}
    fed = {r["district"]: r for r in csv.DictReader(open(D / "nsw_on_strength_senate_adj.csv"))}
    names = sorted(res)
    assert set(names) == set(seat) == set(lc) and len(names) == 93
    mean = {p: sum(float(res[n][f"{p}_primary"]) for n in names) / len(names) for p in PARTIES}
    n19 = {}
    for r in csv.DictReader(open(D / "nsw2019_notional_fp_2021_boundaries.psv"), delimiter="|"):
        n19[r["district"]] = {"ALP": float(r["ALP"]) / 100, "GRN": float(r["GRN"]) / 100,
                              "LNP": (float(r["LIB"]) + float(r["NAT"])) / 100}
    assert set(n19) == set(names)
    mean19 = {p: sum(n19[n][p] for n in names) / len(names) for p in BLENDED}
    rows, only23 = [], {n: {} for n in names}
    for n in names:
        r = res[n]
        row = {
            "district": n, "region": seat[n]["region"], "seat_type": seat[n]["seat_type"],
            "held_by": seat[n]["held_by"], "current_party": seat[n]["current_party"],
            "retiring_2027": seat[n]["retiring_2027"], "formal_2023": r["formal_votes"],
        }
        for p in PVI_PARTIES:
            lean23 = float(r[f"{p}_primary"]) - mean[p]
            only23[n][f"{p}_pvi"] = round(lean23, 6)
            if p in BLENDED:
                lean23 = LATEST_WEIGHT * lean23 + (1 - LATEST_WEIGHT) * (n19[n][p] - mean19[p])
            row[f"{p}_pvi"] = round(lean23, 6)
        row["ON_strength"] = float(fed[n]["ON_strength_senate_adj"])
        row["ON_strength_house2025"] = float(fed[n]["ON_strength_house2025"])
        row["ON_strength_lc2023"] = round(float(lc[n]["grp_Q"]) / float(lc[n]["Formal"]), 6)
        for p in PARTIES:
            row[f"{p}_2023"] = r[f"{p}_primary"]
        rows.append(row)
    with open(D / "NSW_PRIMARY_INPUTS.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    # 2023-only leans for the 2023 replay test.
    with open(D / "NSW_PRIMARY_INPUTS_2023_ONLY.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader()
        w.writerows({**row, **only23[row["district"]]} for row in rows)
    with open(D / "NSW_DEFAULT_TARGETS.csv", "w", newline="") as fh:
        w = csv.writer(fh); w.writerow(["party", "target_pct", "basis"])
        for p in PARTIES:
            w.writerow([p, round(100 * mean[p], 2), "2023 LA 93-seat mean share"])
    return rows, mean


if __name__ == "__main__":
    rows, mean = build()
    print(len(rows), {p: round(100 * v, 2) for p, v in mean.items()})
