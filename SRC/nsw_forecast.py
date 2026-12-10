"""NSW Monte Carlo scenario simulation around the deterministic NSW count.

Reuses unchanged Victorian helpers (draw_targets, perturb_local_primaries,
binomial_interval).  All uncertainty settings are provisional copies of
Victorian values (data/nsw/NSW_FORECAST_PARAMS.csv).  No polling is fitted:
probabilities are conditional on the central primaries entered.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from SRC.constants import PARTIES
from SRC.forecast_engine import binomial_interval, draw_targets, perturb_local_primaries, simplex
from SRC.nsw_sheet_sync import nsw_path
from SRC.nsw_model import (DEFAULT_BYELECTION_WEIGHT, DEFAULT_ON_ALPHA, DEFAULT_ON_DONOR_STRENGTH, DEFAULT_RETIREMENT_PP,
                           DEFAULT_GRN_PERSISTENCE, DEFAULT_SOPHOMORE_PP, apply_byelection_blend, apply_on_edu_trial,
                           load_adjustments,
                           load_inputs, project_primaries)
from SRC.nsw_opv import EXH, BallotEvidence, run_count, run_count_split

MAJORITY = 47


def load_settings(path=None) -> dict:
    t = pd.read_csv(path or nsw_path("NSW_FORECAST_PARAMS.csv"))
    out = dict(zip(t["Parameter"], t["Value"].astype(float)))
    out["SIMULATIONS"] = int(out["SIMULATIONS"]); out["SEED"] = int(out["SEED"])
    return out


def draw_targets_nsw(targets, settings, rng):
    """Statewide draw (NSW-D18). Without the NSW-D18 keys this is the Victorian draw_targets.

    Adds an ALP-LNP error correlation (STATEWIDE_ALP_LNP_CORR) and one variance-preserving
    Student-t multiplier per draw (STATEWIDE_TAIL_DF) for occasional large polling misses.
    """
    if "STATEWIDE_ALP_LNP_CORR" not in settings:
        return draw_targets(targets, settings, rng)
    centre = np.array([float(targets[p]) for p in PARTIES]); centre = centre / centre.sum() * 100
    sd = np.array([settings[f"STATEWIDE_SD_{p}_PP"] for p in PARTIES])
    z = rng.normal(size=len(PARTIES))
    rho = float(settings["STATEWIDE_ALP_LNP_CORR"]); a, l = PARTIES.index("ALP"), PARTIES.index("LNP")
    z[l] = rho * z[a] + np.sqrt(1 - rho ** 2) * z[l]
    df = float(settings.get("STATEWIDE_TAIL_DF", 0))
    if df > 2:
        z *= np.sqrt((df - 2) / rng.chisquare(df))
    return dict(zip(PARTIES, simplex(centre + z * sd)))


def perturb_nsw(seats, settings, rng):
    """Local primary noise (NSW-D18). Without the NSW-D18 keys this is perturb_local_primaries.

    Three layers, then the same raking as the Victorian engine (keeps each seat total and the
    drawn statewide equal-seat means): a region shock (REGION_PRIMARY_SD_PP), a seat-type shock
    by party (SEATTYPE_SD_<P>_PP) and an independent seat shock by party (SEAT_SD_<P>_PP).
    """
    if "SEATTYPE_SD_LNP_PP" not in settings:
        return perturb_local_primaries(seats, settings, rng)
    base = seats[PARTIES].to_numpy(dtype=float)
    rows, columns = base.sum(axis=1), base.sum(axis=0)
    reg = {r: rng.normal(0, settings["REGION_PRIMARY_SD_PP"], len(PARTIES)) for r in sorted(seats.region.unique())}
    typ_sd = np.array([settings[f"SEATTYPE_SD_{p}_PP"] for p in PARTIES])
    typ = {t: rng.normal(size=len(PARTIES)) * typ_sd for t in sorted(seats.seat_type.unique())}
    seat_sd = np.array([settings.get(f"SEAT_SD_{p}_PP", settings["SEAT_PRIMARY_SD_PP"]) for p in PARTIES])
    shock = (np.array([reg[r] for r in seats.region]) + np.array([typ[t] for t in seats.seat_type])
             + rng.normal(size=base.shape) * seat_sd) / 100
    perturbed = np.where(base > 0, np.maximum(base + shock, 1e-12), 0)
    for _ in range(2000):
        perturbed *= np.divide(columns, perturbed.sum(axis=0), out=np.zeros_like(columns), where=columns > 0)
        perturbed *= (rows / perturbed.sum(axis=1))[:, None]
        if np.max(np.abs(perturbed.sum(axis=0) - columns)) < 1e-9:
            break
    else:
        raise ValueError("Local primary balancing did not converge")
    out = seats.copy(); out[PARTIES] = perturbed
    return out


def simulate(targets, settings=None, n=None, seed=None, evidence: BallotEvidence | None = None,
             use_adjustments=True, on_alpha=DEFAULT_ON_ALPHA, retirement_pp=DEFAULT_RETIREMENT_PP,
             sophomore_pp=DEFAULT_SOPHOMORE_PP, byelection_weight=DEFAULT_BYELECTION_WEIGHT,
             progress=None, on_donor_strength=DEFAULT_ON_DONOR_STRENGTH,
             grn_persistence=DEFAULT_GRN_PERSISTENCE, on_edu_trial=False, alp_on=False):
    """alp_on=True also records each seat's forced ALP-v-ON 2CP (website releases)."""
    settings = dict(settings or load_settings())
    n = int(n or settings["SIMULATIONS"]); seed = int(settings["SEED"] if seed is None else seed)
    rng = np.random.default_rng(seed)
    from SRC.nsw_model import make_evidence
    ev = evidence or make_evidence()
    inputs = apply_byelection_blend(load_inputs(), byelection_weight)
    adjustments = load_adjustments() if use_adjustments else None
    formal = dict(zip(inputs["district"], inputs["formal_2023"].astype(float)))
    from SRC.nsw_model import load_splits
    splits = load_splits()
    seat_rows, draw_rows = [], []
    for d in range(n):
        t = draw_targets_nsw(targets, settings, rng)
        # The simplex projection can return exactly 0 for a small party (e.g. ON at
        # 1.8 +/- 2.1).  Keep any party with a positive central target at a 0.01 pp
        # floor so seat calibration stays defined (the Victorian calibration divides by it).
        t = {p: (max(v, 0.01) if float(targets[p]) > 0 else 0.0) for p, v in t.items()}
        tot = sum(t.values()); t = {p: v / tot * 100 for p, v in t.items()}
        alpha = float(np.clip(on_alpha + rng.normal(0, settings["ON_ALPHA_SD"]), .01, 2))
        ret = float(np.clip(retirement_pp + rng.normal(0, settings["RETIREMENT_EFFECT_SD_PP"]), 0, 10))
        soph = float(np.clip(sophomore_pp + rng.normal(0, settings["SOPHOMORE_EFFECT_SD_PP"]), 0, 10))
        donor = float(np.clip(on_donor_strength + rng.normal(0, settings.get("ON_DONOR_STRENGTH_SD", 0.0)), 0, 1)) \
            if on_donor_strength > 0 else 0.0
        # The education trial index is defined on ON_strength**alpha, so it is rebuilt for each drawn alpha.
        draw_inputs = apply_on_edu_trial(inputs, alpha) if on_edu_trial else inputs
        seats = project_primaries(draw_inputs, t, alpha, adjustments=adjustments,
                                  retirement_pp=ret, sophomore_pp=soph, on_donor_strength=donor,
                                  grn_persistence=grn_persistence)
        seats = perturb_nsw(seats, settings, rng)
        shocks = {"sd": settings["NSW_PREF_LOG_SD"],
                  "z": {o: dict(zip(PARTIES + [EXH], rng.normal(size=len(PARTIES) + 1))) for o in PARTIES}}
        counts = dict.fromkeys(PARTIES, 0)
        w_alp, w_exh, w_tot, w_aon = 0.0, 0.0, 0.0, 0.0
        for s in seats.itertuples(index=False):
            f = formal[s.district]
            votes = {p: getattr(s, p) * f for p in PARTIES}
            sp = splits.get(s.district)
            r = (run_count_split(s.district, votes, ev, sp, shocks=shocks) if sp
                 else run_count(s.district, votes, ev, shocks=shocks))
            tpp = run_count(s.district, votes, ev, keep=("ALP", "LNP"), shocks=shocks)
            alp = tpp["winner_pct"] if tpp["winner"] == "ALP" else tpp["runner_up_pct"]
            counts[r["winner"]] += 1
            w_alp += alp * f; w_exh += r["exhaust_rate"] * f; w_tot += f
            row = (d, s.district, r["winner"], r["margin"], alp)
            if alp_on:
                aon = run_count(s.district, votes, ev, keep=("ALP", "ON"), shocks=shocks)
                aon = aon["winner_pct"] if aon["winner"] == "ALP" else aon["runner_up_pct"]
                w_aon += aon * f
                row += (aon,)
            seat_rows.append(row)
        draw_rows.append({"draw": d, **counts, "ALP_2PP": w_alp / w_tot, "exhaust_rate": w_exh / w_tot,
                          **({"ALP_ON_2CP": w_aon / w_tot} if alp_on else {}),
                          **{f"target_{p}": t[p] for p in PARTIES}})
        if progress:
            progress((d + 1) / n)
    draws = pd.DataFrame(draw_rows)
    seats = pd.DataFrame(seat_rows, columns=["draw", "district", "winner", "margin", "ALP_2PP"]
                         + (["ALP_ON_2CP"] if alp_on else []))
    return draws, seats


def summarise(draws: pd.DataFrame, seats: pd.DataFrame, lower=.05, upper=.95):
    n = len(draws)
    party = pd.DataFrame({
        "party": PARTIES,
        "mean": [draws[p].mean() for p in PARTIES],
        "median": [draws[p].median() for p in PARTIES],
        "low": [draws[p].quantile(lower) for p in PARTIES],
        "high": [draws[p].quantile(upper) for p in PARTIES],
        "P(majority)": [(draws[p] >= MAJORITY).mean() for p in PARTIES],
        "P(most seats)": [(draws[p] > draws[[q for q in PARTIES if q != p]].max(axis=1)).mean() for p in PARTIES],
    })
    events = {
        "Any single-party majority": (draws[PARTIES].max(axis=1) >= MAJORITY).mean(),
        "Hung parliament": (draws[PARTIES].max(axis=1) < MAJORITY).mean(),
        "Tie for most seats": (draws[PARTIES].apply(lambda r: (r == r.max()).sum() > 1, axis=1)).mean(),
    }
    events = pd.DataFrame([{"event": k, "probability": v,
                            "MC 95% low": binomial_interval(v, n)[0], "MC 95% high": binomial_interval(v, n)[1]}
                           for k, v in events.items()])
    win = (seats.groupby(["district", "winner"]).size().unstack(fill_value=0)
           .reindex(columns=PARTIES, fill_value=0) / n)
    seat = win.copy()
    seat["favourite"] = win.idxmax(axis=1)
    seat["P(favourite)"] = win.max(axis=1)
    seat["median ALP 2PP"] = seats.groupby("district")["ALP_2PP"].median()
    seat = seat.reset_index()
    return party, events, seat
