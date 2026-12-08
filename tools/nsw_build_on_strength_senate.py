"""Senate-adjusted NSW One Nation seat strength (NSW-D14, 8 Dec 2026; amends NSW-D8).

The 2025 federal House ON vote is distorted by each division's House candidate field: short fields inflate ON
(e.g. Kingsford Smith, Sydney, Grayndler) and strong independents suppress it (e.g. Calare, Farrer, Page).
The Senate ballot is the same in every division, so the Senate ON vote is free of local House-field effects.

Method (no fitted parameters):
1. House ON_strength by district: data/nsw/nsw_on_strength_fed2025.csv (tools/nsw_build_on_strength.py, unchanged).
2. Division adjustment = (division Senate ON share / NSW Senate ON share) / (division House ON share / NSW House ON share),
   from AEC 2025 first preferences by division, all vote types, formal votes only
   (raw: nsw_2027_ground_work/data/raw/federal2025/aec2025_nsw_division_on_house_senate.csv).
3. District factor = vote-weighted mean of its divisions' adjustments. Weights are AEC 2025 votes-by-SA1, split to
   2021-redistribution districts by ABS SED 2025 mesh-block area: the same SA1 rule as nsw_build_on_strength.py.
4. ON_strength_senate_adj = House ON_strength x factor, rescaled to the House column's mean (scale is irrelevant to the
   model, which normalises ON_strength^alpha by its mean).

Evidence: Victoria 2026. With actual primaries, standalone ON seat RMSE fell 4.50 -> 2.82 and central seats rose
71 -> 76/88 (reports/residual_study_2026-12-08). Output: data/nsw/nsw_on_strength_senate_adj.csv.
"""
import csv, collections
from pathlib import Path
import openpyxl

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT.parent / "nsw_2027_ground_work" / "data" / "raw" / "federal2025"
OUT = ROOT / "data" / "nsw"


def district_division_weights():
    mb_sa1 = {}
    ws = openpyxl.load_workbook(RAW / "MB_2021_AUST.xlsx", read_only=True).worksheets[0]
    it = ws.iter_rows(values_only=True); h = next(it); ix = {k: i for i, k in enumerate(h)}
    for r in it:
        if r and str(r[ix["STATE_CODE_2021"]]) == "1":
            mb_sa1[str(r[ix["MB_CODE_2021"]])] = str(r[ix["SA1_CODE_2021"]])
    sa1_sed = collections.defaultdict(collections.Counter)
    ws = openpyxl.load_workbook(RAW / "SED_2025_AUST.xlsx", read_only=True).worksheets[0]
    it = ws.iter_rows(values_only=True); h = next(it); ix = {k: i for i, k in enumerate(h)}
    for r in it:
        if not r or str(r[ix["STATE_CODE_2021"]]) != "1":
            continue
        sa1 = mb_sa1.get(str(r[ix["MB_CODE_2021"]]))
        if sa1:
            sa1_sed[sa1][r[ix["SED_NAME_2025"]]] += float(r[ix["AREA_ALBERS_SQKM"]] or 0)
    seven = {s[0] + s[-6:]: s for s in sa1_sed}
    w = collections.defaultdict(collections.Counter)
    with open(RAW / "2025-federal-election-votes-sa1-nsw.csv", newline="") as fh:
        for r in csv.DictReader(fh):
            if not r.get("votes") or not r.get("ccd_id"):
                continue
            full = seven.get(r["ccd_id"])
            if not full:
                continue
            areas = sa1_sed[full]; tot = sum(areas.values())
            for sed, a in areas.items():
                w[sed][r["div_nm"]] += int(r["votes"]) * (a / tot if tot > 0 else 1 / len(areas))
    return w


def main():
    div = {r["div"]: {k: float(v) for k, v in r.items() if k != "div"}
           for r in csv.DictReader(open(RAW / "aec2025_nsw_division_on_house_senate.csv"))}
    h_state = sum(d["house_on"] for d in div.values()) / sum(d["house_formal"] for d in div.values())
    s_state = sum(d["senate_on"] for d in div.values()) / sum(d["senate_formal"] for d in div.values())
    adj = {k: (d["senate_on"] / d["senate_formal"] / s_state) / (d["house_on"] / d["house_formal"] / h_state)
           for k, d in div.items()}
    house = {r["district"]: float(r["ON_strength_fed2025"]) for r in csv.DictReader(open(OUT / "nsw_on_strength_fed2025.csv"))
             if not r["district"].startswith("Migratory")}  # ABS non-district SED row
    weights = district_division_weights()
    rows = []
    for dist in sorted(house):
        w = weights[dist]; tot = sum(v for k, v in w.items() if k in adj)
        if tot <= 0:
            raise SystemExit(f"No division weights for {dist}")
        factor = sum(v * adj[k] for k, v in w.items() if k in adj) / tot
        main_div, main_w = max(((k, v / tot) for k, v in w.items() if k in adj), key=lambda x: x[1])
        rows.append(dict(district=dist, ON_strength_house2025=house[dist], senate_adj_factor=factor,
                         main_division=main_div, main_division_weight=round(main_w, 3)))
    raw = [r["ON_strength_house2025"] * r["senate_adj_factor"] for r in rows]
    scale = (sum(house.values()) / len(house)) / (sum(raw) / len(raw))
    for r, v in zip(rows, raw):
        r["ON_strength_senate_adj"] = round(v * scale, 6)
        r["senate_adj_factor"] = round(r["senate_adj_factor"], 4)
    cols = ["district", "ON_strength_house2025", "senate_adj_factor", "ON_strength_senate_adj", "main_division", "main_division_weight"]
    with open(OUT / "nsw_on_strength_senate_adj.csv", "w", newline="") as fh:
        wr = csv.DictWriter(fh, fieldnames=cols); wr.writeheader(); wr.writerows(rows)
    print(f"NSW House ON {100*h_state:.2f}%, Senate ON {100*s_state:.2f}%; districts {len(rows)}; "
          f"factor range {min(r['senate_adj_factor'] for r in rows):.2f}-{max(r['senate_adj_factor'] for r in rows):.2f}")


if __name__ == "__main__":
    main()
