"""Build NSW One Nation seat strength from the 2025 federal House result
(the Victorian D-012 method, applied to NSW).

Pipeline (Victorian 2026 model approach):
1. AEC 2025 'votes by SA1' gives indicative votes from each SA1 at each
   polling place (and declaration types).
2. Each polling place's ON share comes from AEC House first preferences by
   polling place.  Declaration rows (Postal, Pre-Poll, Absent, Provisional)
   use the division's ON share for that vote type (AEC first preferences by
   vote type).
3. SA1 ON votes = sum(SA1 votes x source ON share).
4. SA1 -> 2021-redistribution state districts via ABS SED 2025 (Mesh Block
   allocation, ASGS Ed. 3) and the Mesh Block -> SA1 file: each SA1 is split
   across districts by Mesh Block area share (the Victorian area_share rule).
5. ON_strength = district federal ON share / NSW federal ON share.

Raw inputs (too large for the repo) live in
nsw_2027_ground_work/data/raw/federal2025/.  Output:
data/nsw/nsw_on_strength_fed2025.csv plus an unmatched-SA1 audit.
"""
import csv
import collections
import sys
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT.parent / "nsw_2027_ground_work" / "data" / "raw" / "federal2025"
OUT = ROOT / "data" / "nsw"
DECL = {"Postal": "PostalVotes", "Pre-Poll": "PrePollVotes", "Absent": "AbsentVotes",
        "Provisional": "ProvisionalVotes"}


def read_aec(path):
    with open(path, newline="") as fh:
        rows = list(csv.reader(fh))
    head_i = next(i for i, r in enumerate(rows) if "PartyAb" in r)
    head = rows[head_i]
    return [dict(zip(head, r)) for r in rows[head_i + 1:] if len(r) == len(head)]


def main():
    # 2. booth ON shares
    booth_on, booth_tot = collections.Counter(), collections.Counter()
    for r in read_aec(RAW / "HouseStateFirstPrefsByPollingPlaceDownload-31496-NSW.csv"):
        v = int(r["OrdinaryVotes"] or 0)
        if r["Surname"] == "Informal":
            continue
        booth_tot[r["PollingPlaceID"]] += v
        if r["PartyAb"] == "ON":
            booth_on[r["PollingPlaceID"]] += v
    decl_on, decl_tot = collections.Counter(), collections.Counter()
    for r in read_aec(RAW / "HouseFirstPrefsByCandidateByVoteTypeDownload-31496.csv"):
        if r["StateAb"] != "NSW" or r["Surname"] == "Informal":
            continue
        for t, col in DECL.items():
            v = int(r[col] or 0)
            decl_tot[(r["DivisionNm"], t)] += v
            if r["PartyAb"] == "ON":
                decl_on[(r["DivisionNm"], t)] += v
    state_on = sum(booth_on.values()) + sum(decl_on.values())
    state_tot = sum(booth_tot.values()) + sum(decl_tot.values())

    # 1 + 3. SA1 ON votes
    sa1_on, sa1_tot = collections.Counter(), collections.Counter()
    unmatched = collections.Counter()
    with open(RAW / "2025-federal-election-votes-sa1-nsw.csv", newline="") as fh:
        for r in csv.DictReader(fh):
            if not r.get("votes") or not r.get("ccd_id"):
                continue
            v = int(r["votes"])
            if r["pp_id"] == "0" or r["pp_nm"] in DECL:
                key = (r["div_nm"], r["pp_nm"])
                share = decl_on[key] / decl_tot[key] if decl_tot[key] else None
            else:
                share = booth_on[r["pp_id"]] / booth_tot[r["pp_id"]] if booth_tot[r["pp_id"]] else None
            if share is None:
                unmatched[(r["div_nm"], r["pp_nm"])] += v
                continue
            sa1_on[r["ccd_id"]] += v * share
            sa1_tot[r["ccd_id"]] += v

    # 4. SA1 -> SED weights by Mesh Block area
    mb_sa1 = {}
    ws = openpyxl.load_workbook(RAW / "MB_2021_AUST.xlsx", read_only=True).worksheets[0]
    it = ws.iter_rows(values_only=True); h = next(it); ix = {k: i for i, k in enumerate(h)}
    for r in it:
        if r and str(r[ix["STATE_CODE_2021"]]) == "1":
            mb_sa1[str(r[ix["MB_CODE_2021"]])] = str(r[ix["SA1_CODE_2021"]])
    sa1_sed_area = collections.defaultdict(collections.Counter)
    ws = openpyxl.load_workbook(RAW / "SED_2025_AUST.xlsx", read_only=True).worksheets[0]
    it = ws.iter_rows(values_only=True); h = next(it); ix = {k: i for i, k in enumerate(h)}
    for r in it:
        if not r or str(r[ix["STATE_CODE_2021"]]) != "1":
            continue
        sa1 = mb_sa1.get(str(r[ix["MB_CODE_2021"]]))
        if sa1:
            sa1_sed_area[sa1][r[ix["SED_NAME_2025"]]] += float(r[ix["AREA_ALBERS_SQKM"]] or 0)
    # AEC 7-digit SA1 id = state digit + last six digits of the 11-digit 2021 code
    seven = collections.defaultdict(list)
    for sa1 in sa1_sed_area:
        seven[sa1[0] + sa1[-6:]].append(sa1)
    clash = {k: v for k, v in seven.items() if len(v) > 1}
    if clash:
        sys.exit(f"7-digit SA1 id not unique: {list(clash.items())[:3]}")

    d_on, d_tot = collections.Counter(), collections.Counter()
    no_map = 0.0
    for ccd, tot in sa1_tot.items():
        full = seven.get(ccd)
        if not full:
            no_map += tot
            unmatched[("SA1 not in ABS mapping", ccd)] += tot
            continue
        areas = sa1_sed_area[full[0]]
        a_sum = sum(areas.values())
        for sed, a in areas.items():
            w = a / a_sum if a_sum > 0 else 1 / len(areas)
            d_on[sed] += sa1_on[ccd] * w
            d_tot[sed] += tot * w

    nsw_share = state_on / state_tot
    rows = []
    for sed in sorted(d_tot):
        if d_tot[sed] <= 0:
            continue
        share = d_on[sed] / d_tot[sed]
        rows.append({"district": sed, "fed2025_votes": round(d_tot[sed]), "fed2025_on_votes": round(d_on[sed]),
                     "fed2025_on_share": round(share, 6), "ON_strength_fed2025": round(share / nsw_share, 6)})
    with open(OUT / "nsw_on_strength_fed2025.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    with open(OUT / "nsw_on_strength_fed2025_unmatched.csv", "w", newline="") as fh:
        w = csv.writer(fh); w.writerow(["division_or_note", "source", "votes"])
        for (a, b), v in unmatched.most_common():
            w.writerow([a, b, v])
    print(f"NSW federal ON share {100*nsw_share:.2f}% ({state_on}/{state_tot}); "
          f"SA1 votes allocated {sum(sa1_tot.values())}; unmatched votes {sum(unmatched.values())}; "
          f"districts {len(rows)}")


if __name__ == "__main__":
    main()
