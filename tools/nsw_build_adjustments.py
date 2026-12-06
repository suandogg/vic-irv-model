"""Build data/nsw/NSW_SEAT_ADJUSTMENTS.csv (Victorian LOWER_SEAT_ADJUSTMENTS columns).

- retiring_incumbent: SEAT HELPER retiring_2027 (12 seats, RETIREMENTS_2027 tab).
- first_re_election: current member first elected in 2023 or at a 2024-25
  by-election (data/nsw/nsw_members_first_elected.csv, from Wikipedia's
  2023-2027 members list). The Victorian convention is any first-term member,
  not only seat-gainers. Retiring first-term members get the retirement only.
- pp values are left blank, so the scalar defaults apply.
"""
import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
D = ROOT / "data" / "nsw"
CAT = {"LIB": "LNP", "NAT": "LNP"}
COLS = ["district", "party", "retiring_incumbent", "first_re_election", "retirement_penalty_pp",
        "sophomore_bonus_pp", "candidate_strength_pp", "manual_adjustment_pp", "enabled", "notes"]


def build():
    seats = list(csv.DictReader(open(D / "nsw_seat_helper_snapshot.csv")))
    first = {r["district"]: r for r in csv.DictReader(open(D / "nsw_members_first_elected.csv"))
             if r["status"] == "current" and int(r["first_elected"]) >= 2023}
    rows = []
    for s in seats:
        retiring = s["retiring_2027"] == "True"
        f = first.get(s["district"])
        if f:
            assert CAT.get(f["party"], f["party"]) == s["held_by"], s["district"]
        soph = bool(f) and not retiring
        if not (retiring or soph):
            continue
        note = []
        if retiring:
            note.append("retiring 2027")
        if soph:
            note.append(f"first re-election ({f['member']}, elected {f['first_elected']}{' ' + f['notes'] if f['notes'] else ''})")
        rows.append(dict(district=s["district"], party=s["held_by"], retiring_incumbent=retiring,
                         first_re_election=soph, retirement_penalty_pp="", sophomore_bonus_pp="",
                         candidate_strength_pp="", manual_adjustment_pp="", enabled=True,
                         notes="; ".join(note)))
    with open(D / "NSW_SEAT_ADJUSTMENTS.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLS); w.writeheader(); w.writerows(rows)
    return rows


if __name__ == "__main__":
    rows = build()
    print(len(rows), "rows;", sum(r["retiring_incumbent"] for r in rows), "retiring;",
          sum(r["first_re_election"] for r in rows), "first re-election")
