"""Out-of-sample NSW backtest: forecast the 2023 election from the 2019 result.

Seat leans come only from 2019 (Antony Green's notional 2019 first preferences on
the 2021 boundaries, data/nsw/nsw2019_notional_fp_2021_boundaries.psv). Statewide
targets are the actual 2023 seat means, so polling error is removed: what is
tested is the seat geography, persistence, seat adjustments, by-election blend
and the OPV count.

Two variants:
  conditional    ON, IND and OTH seat shares are the actual 2023 values (the minor
                 field is treated as known, as the website's candidate fields would
                 supply it); ALP, LNP and GRN come from 2019 leans through the
                 production projection (build_corrected_primary_table + raking).
  unconditional  IND/OTH come from the 2019 OTHERS lean: OTHERS lean goes to IND
                 in seats where a sitting IND/SFF member recontested (Sydney, Lake
                 Macquarie, Wagga Wagga, Barwon, Murray, Orange), else to OTH;
                 categories with no 2023 nominee are zeroed (nominations are known
                 before polling day); ON gets a flat index where ON nominated.

Preferences: pooled 2023 ballots excluding the district counted (leave-one-out),
and, as a fully out-of-sample check, pooled 2019 ballots (data/nsw/
nsw2019_ballot_origin_sequences.csv, built 10 Dec 2026 from the NSWEC SG1901 ballot
files; first preferences match the official count in all 93 districts). Candidate splits use the 2023 rule (LNP/IND with
2+ candidates; OTH when its top candidate polled >= 10%).

Seat adjustments (2019 -> 2023): see RETIRING / SOPHOMORE below (checked 10 Dec 2026).

Run: python tools/nsw_backtest_2019_2023.py  -> reports/nsw_backtest_2019_2023/
"""
from __future__ import annotations

import csv
import statistics
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from SRC.constants import PARTIES  # noqa: E402
from SRC.legacy_primary_model import apply_seat_primary_adjustments, build_corrected_primary_table  # noqa: E402
from SRC.nsw_opv import BallotEvidence, run_district  # noqa: E402

D = ROOT / "data" / "nsw"
OUT = ROOT / "reports" / "nsw_backtest_2019_2023"

# Seats where the 2019 party's incumbent did not recontest for that party at 2023 (2021-boundary
# names). Checked 10 Dec 2026 against Wikipedia (2023 election "retiring MPs"; Members of the NSW
# Legislative Assembly 2019-2023) and the 2023 candidate list:
#   - Holsworthy: Gibbons lost Liberal preselection to Ayyad (Nov 2022).
#   - Castle Hill: Ray Williams moved to the new seat of Kellyville (Elliott's Baulkham Hills was abolished).
#   - Drummoyne (Sidoti) and Kiama (Ward) left the Liberals during the term; Sidoti retired, Ward ran
#     as an IND, so the LNP contested both without its incumbent.
# Not counted: Bankstown (Mihailuk left Labor, but Labor MP Jihad Dib moved in from abolished Lakemba),
# Kellyville (Williams moved in), Leppington (new seat, no incumbent), renamed seats whose MP
# recontested (Winston Hills, Badgerys Creek, Wahroonga).
RETIRING = {
    "Fairfield": "ALP", "Liverpool": "ALP", "Cabramatta": "ALP",
    "South Coast": "LNP", "Vaucluse": "LNP", "Riverstone": "LNP", "Ryde": "LNP", "Parramatta": "LNP",
    "Davidson": "LNP", "Pittwater": "LNP", "Wakehurst": "LNP", "Myall Lakes": "LNP", "Clarence": "LNP",
    "Oxley": "LNP", "Drummoyne": "LNP", "Holsworthy": "LNP", "Castle Hill": "LNP", "Kiama": "LNP",
    "Balmain": "GRN",
}
# First re-election at 2023: first elected in 2019 or at a 2019-23 by-election, same seat, and
# recontested in 2023 (all 16 did). Matches Wikipedia's 2019-23 members list (13 new members in 2019,
# of whom Dalton and Butler were SFF and are in SOPHOMORE_IND; five by-elections). Perrottet (Epping,
# moved seats in 2019) is not counted.
SOPHOMORE = {
    "Albury": "LNP", "Goulburn": "LNP", "Coffs Harbour": "LNP", "Hawkesbury": "LNP", "Dubbo": "LNP",
    "Wollondilly": "LNP", "Camden": "LNP", "East Hills": "LNP", "Willoughby": "LNP", "Upper Hunter": "LNP",
    "Monaro": "LNP", "Lismore": "ALP", "Coogee": "ALP", "Auburn": "ALP", "Bega": "ALP", "Strathfield": "ALP",
}
SOPHOMORE_IND = {"Barwon": "IND", "Murray": "IND"}  # SFF 2019 -> IND 2023 (unconditional variant only)
SITTING_IND = {"Sydney", "Lake Macquarie", "Wagga Wagga", "Barwon", "Murray", "Orange"}

# 2019-23 by-elections (Wikipedia result tables, fetched 10 Dec 2026). Shares of formal.
BYELECTIONS = {
    "Bega": {"ALP": .4316, "LNP": .3872, "GRN": .0698, "OTH": .0671, "IND": .0443},
    "Monaro": {"LNP": .4596, "ALP": .3195, "GRN": .0884, "IND": .0632, "OTH": .0694},
    "Strathfield": {"ALP": .4105, "LNP": .3624, "IND": .0985, "GRN": .0667, "OTH": .0618},
    "Willoughby": {"LNP": .4350, "IND": .2966, "GRN": .1353, "OTH": .1331},
    "Upper Hunter": {"LNP": .3120, "ALP": .2119, "ON": .1232, "OTH": .1506, "IND": .1676, "GRN": .0347},
}
MAJOR = ["ALP", "LNP", "GRN"]


def load_base():
    act = pd.read_csv(D / "nsw2023_la_results_by_district.csv").set_index("district")
    n19 = pd.read_csv(D / "nsw2019_notional_fp_2021_boundaries.psv", sep="|").set_index("district") / 100
    n19["LNP"] = n19["LIB"] + n19["NAT"]
    n19 = n19.rename(columns={"OTHERS": "OTHERS19"})
    meta = pd.read_csv(D / "NSW_PRIMARY_INPUTS.csv").set_index("district")[["region", "seat_type", "held_by", "formal_2023"]]
    cand = pd.read_csv(ROOT.parent / "nsw_2027_ground_work/data/raw/nsw2023_la_candidates.csv")
    return act, n19.reindex(act.index), meta.reindex(act.index), cand


def splits_2023(cand):
    out = {}
    for (d, cat), g in cand.groupby(["district", "category"]):
        if len(g) > 1 and (cat in ("LNP", "IND") or (cat == "OTH" and g.primary_share.astype(float).max() >= 0.10)):
            v = g.primary_votes.astype(float).sort_values(ascending=False).tolist()
            out.setdefault(d, {})[cat] = [x / sum(v) for x in v]
    return out


def byelection_blend(n19, means, weight):
    """Same rule as SRC.nsw_model.apply_byelection_blend, on the 2019 baseline."""
    s = n19[["ALP", "LNP", "GRN", "OTHERS19"]].copy()
    if weight == 0:
        return s
    for seat, by in BYELECTIONS.items():
        base = {"ALP": s.at[seat, "ALP"], "LNP": s.at[seat, "LNP"], "GRN": s.at[seat, "GRN"]}
        common = [p for p in MAJOR if base[p] > 0 and by.get(p, 0) > 0]
        scale = sum(base[p] for p in common) / sum(by[p] for p in common)
        for p in common:
            s.at[seat, p] = base[p] + weight * (by[p] * scale - base[p])
    return s


def build_inputs(act, n19, meta, cand, variant, by_weight):
    means = {p: float(n19[p].mean()) for p in MAJOR}
    s = byelection_blend(n19, means, by_weight)
    inp = meta.copy()
    for p in MAJOR:
        inp[f"{p}_pvi"] = s[p] - means[p]
    stood = cand.groupby("district")["category"].agg(set).reindex(act.index)
    if variant == "conditional":
        for p in ("IND", "OTH"):
            inp[f"{p}_pvi"] = act[f"{p}_primary"] - act[f"{p}_primary"].mean()
        on = act["ON_primary"]
        inp["ON_strength"] = on / on.mean()
    else:
        oth_mean = float(s["OTHERS19"].mean())
        lean = s["OTHERS19"] - oth_mean
        sit = act.index.isin(list(SITTING_IND))
        inp["IND_pvi"] = np.where(sit, lean + oth_mean, 0.0)
        inp["OTH_pvi"] = np.where(sit, 0.0, lean)
        for p in ("IND", "OTH"):
            has = stood.apply(lambda c: p in c)
            inp.loc[~has.values, f"{p}_pvi"] = -1.0
        inp["ON_strength"] = stood.apply(lambda c: 1.0 if "ON" in c else 0.0).values
    return inp.reset_index()


def adjustments(variant, use_ret=True, use_soph=True):
    rows = []
    if use_ret:
        rows += [dict(district=d, party=p, retiring_incumbent=True, first_re_election=False) for d, p in RETIRING.items()]
    if use_soph:
        rows += [dict(district=d, party=p, retiring_incumbent=False, first_re_election=True) for d, p in SOPHOMORE.items()]
        if variant == "unconditional":
            rows += [dict(district=d, party=p, retiring_incumbent=False, first_re_election=True) for d, p in SOPHOMORE_IND.items()]
    a = pd.DataFrame(rows, columns=["district", "party", "retiring_incumbent", "first_re_election"])
    for c in ("retirement_penalty_pp", "sophomore_bonus_pp", "candidate_strength_pp", "manual_adjustment_pp"):
        a[c] = np.nan
    a["enabled"] = True
    a["notes"] = ""
    return a


_EV = {}


def evidence(district, flows="2023_loo"):
    """2023_loo: pooled 2023 ballots without the district (count layer partly in-sample).
    2019: pooled 2019 ballots (NSWEC SG1901 ballot files; fully out-of-sample, but on the
    2015 boundaries and with ON standing in only a few seats)."""
    if flows == "2019":
        if "2019" not in _EV:
            _EV["2019"] = BallotEvidence(path=D / "nsw2019_ballot_origin_sequences.csv", shrinkage_k=1e18)
        return _EV["2019"]
    if district not in _EV:
        _EV[district] = BallotEvidence(shrinkage_k=1e18, exclude_districts=[district])
    return _EV[district]


def run(variant="conditional", grn_persistence=0.90, ret_pp=2.0, soph_pp=2.0, by_weight=0.75,
        use_adjustments=True, count=True, label=None, base=None, flows="2023_loo"):
    act, n19, meta, cand = base or load_base()
    targets = {p: float(act[f"{p}_primary"].mean()) * 100 for p in PARTIES}
    inp = build_inputs(act, n19, meta, cand, variant, by_weight)
    on_alpha = 1.0 if variant == "conditional" else 0.8
    seats = build_corrected_primary_table(primary_inputs=inp, targets=targets, on_alpha=on_alpha,
                                          pvi_strengths={"GRN": grn_persistence})
    if use_adjustments:
        seats, _ = apply_seat_primary_adjustments(current=seats, adjustments=adjustments(variant),
                                                  targets=targets, retirement_penalty_pp=ret_pp,
                                                  sophomore_bonus_pp=soph_pp)
    seats = seats.set_index("district")
    rows = []
    sp = splits_2023(cand)
    for d in act.index:
        a = act.loc[d]
        r = dict(district=d, **{f"{p}_err": float(seats.at[d, p] - a[f"{p}_primary"]) for p in PARTIES})
        if count:
            formal = float(a["formal_votes"])
            votes = {p: float(seats.at[d, p]) * formal for p in PARTIES}
            m = run_district(d, votes, evidence(d, flows), sp.get(d))
            pair = {a["winner_cat"], a["runner_up_cat"]}
            r.update(winner=m["winner"], actual=a["winner_cat"], winner_ok=m["winner"] == a["winner_cat"],
                     pair_ok={m["winner"], m["runner_up"]} == pair,
                     w2cp_err=((m["winner_pct"] if m["winner"] == a["winner_cat"] else m["runner_up_pct"])
                               - a["winner_2cp_share"]) if {m["winner"], m["runner_up"]} == pair else np.nan,
                     alp2pp_err=(m["ALP_2PP"] - a["ALP_2pp_vs_LNP"]) if a["classic_alp_lnp_final"] else np.nan,
                     exh_err=m["exhaust_rate"] - a["final_exhaust_rate"])
        rows.append(r)
    res = pd.DataFrame(rows)
    s = dict(label=label or variant, variant=variant, flows=flows, grn_persistence=grn_persistence, ret_pp=ret_pp,
             soph_pp=soph_pp, by_weight=by_weight, adjustments=use_adjustments)
    for p in ("ALP", "LNP", "GRN"):
        s[f"{p}_mae_pp"] = round(100 * res[f"{p}_err"].abs().mean(), 2)
    s["major_mae_pp"] = round(100 * res[[f"{p}_err" for p in MAJOR]].abs().stack().mean(), 3)
    if count:
        s.update(winners=int(res.winner_ok.sum()), pairs=int(res.pair_ok.sum()),
                 w2cp_mae_pp=round(100 * res.w2cp_err.abs().mean(), 2),
                 alp2pp_mae_pp=round(100 * res.alp2pp_err.abs().mean(), 2),
                 exh_mae_pp=round(100 * res.exh_err.abs().mean(), 2))
    return s, res


def subset_mae(res, seats, cols=("ALP_err", "LNP_err", "GRN_err")):
    sub = res[res.district.isin(list(seats))]
    return round(100 * sub[list(cols)].abs().stack().mean(), 3)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    base = load_base()
    summary = []
    main_s, main_res = run("conditional", base=base, label="conditional (production defaults)")
    main_res.to_csv(OUT / "seats_conditional.csv", index=False)
    summary.append(main_s)
    s, r = run("conditional", base=base, flows="2019", label="conditional, 2019 ballot flows")
    r.to_csv(OUT / "seats_conditional_2019flows.csv", index=False)
    summary.append(s)
    s, r = run("unconditional", base=base, label="unconditional (production defaults)")
    r.to_csv(OUT / "seats_unconditional.csv", index=False)
    summary.append(s)
    summary.append(run("conditional", ret_pp=1.0, soph_pp=1.0, by_weight=0.5, base=base,
                       label="previous defaults (1.0 / 1.0 / 0.5)")[0])
    summary.append(run("conditional", use_adjustments=False, base=base, label="no seat adjustments")[0])
    for g in (1.0, 0.95, 0.85, 0.80):
        summary.append(run("conditional", grn_persistence=g, count=False, base=base, label=f"GRN persistence {g}")[0])
    # Seat-adjustment and by-election grids: primary errors on the affected seats only.
    grid = []
    for ret in (0.0, 0.5, 1.0, 1.5, 2.0, 3.0):
        _, r = run("conditional", ret_pp=ret, soph_pp=0.0, by_weight=0.5, count=False, base=base)
        grid.append(dict(setting="retirement_pp", value=ret, seats=len(RETIRING),
                         mae_pp=subset_mae(r, RETIRING), mean_party_err_pp=round(100 * np.mean(
                             [r.set_index("district").at[d, f"{p}_err"] for d, p in RETIRING.items()]), 2)))
    for soph in (0.0, 0.5, 1.0, 1.5, 2.0, 3.0):
        _, r = run("conditional", ret_pp=0.0, soph_pp=soph, by_weight=0.5, count=False, base=base)
        grid.append(dict(setting="sophomore_pp", value=soph, seats=len(SOPHOMORE),
                         mae_pp=subset_mae(r, SOPHOMORE), mean_party_err_pp=round(100 * np.mean(
                             [r.set_index("district").at[d, f"{p}_err"] for d, p in SOPHOMORE.items()]), 2)))
    for w in (0.0, 0.25, 0.5, 0.75, 1.0):
        _, r = run("conditional", by_weight=w, count=False, base=base)
        grid.append(dict(setting="byelection_weight", value=w, seats=len(BYELECTIONS),
                         mae_pp=subset_mae(r, BYELECTIONS), mean_party_err_pp=np.nan))
    pd.DataFrame(grid).to_csv(OUT / "adjustment_grids.csv", index=False)
    pd.DataFrame(summary).to_csv(OUT / "summary.csv", index=False)
    print(pd.DataFrame(summary).to_string(index=False))
    print(pd.DataFrame(grid).to_string(index=False))
    wrong = main_res[~main_res.winner_ok][["district", "actual", "winner"]]
    print("conditional misses:\n", wrong.to_string(index=False))


if __name__ == "__main__":
    main()
