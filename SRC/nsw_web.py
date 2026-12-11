"""Website scenario calculator for the NSW model (browser bundle and release parity checks).

Shapes results like the federal website calculator (`central`, `seats`, `counts`,
`national`, `national_forecast`) so the shared presentation code can render them.
No new modelling: the central count is `run_scenario`, the forecast is `simulate`
with the production defaults, and the ALP v ON column is the forced count already
used by `tools/nsw_release.py`.
"""
from __future__ import annotations

import math

import numpy as np

from SRC.constants import PARTIES
from SRC.nsw_forecast import load_settings, simulate
from SRC.nsw_model import make_evidence, run_scenario
from SRC.nsw_opv import district_key, run_count

MAX_DRAWS = 200
QUANTILES = dict(lower=.05, q25=.25, median=.5, q75=.75, upper=.95)
_EVIDENCE = None


def evidence():
    global _EVIDENCE
    if _EVIDENCE is None:
        _EVIDENCE = make_evidence()
    return _EVIDENCE


def nearest(values, q):
    """Nearest-rank quantile with ties to even, as the shared website charts use."""
    v = sorted(values)
    i = (len(v) - 1) * q
    lo = math.floor(i)
    if i - lo == .5:
        return v[lo if lo % 2 == 0 else lo + 1]
    return v[round(i)]


def check_payload(payload):
    targets = {p: float(payload["targets"][p]) for p in PARTIES}
    if any(not math.isfinite(v) or v < 0 or v > 100 for v in targets.values()):
        raise ValueError("Enter finite vote shares between 0 and 100.")
    if abs(sum(targets.values()) - 100) > 0.011:
        raise ValueError("Primary votes must total 100%.")
    draws = int(payload.get("draws", 0))
    if not 0 <= draws <= MAX_DRAWS:
        raise ValueError(f"Select between 0 and {MAX_DRAWS} simulations.")
    return targets, draws


def central(targets):
    ev = evidence()
    res, _ = run_scenario(targets, evidence=ev)
    rows, weights = [], []
    for r in res.itertuples(index=False):
        weights.append(float(r.formal_2023))
        votes = {p: getattr(r, p) * r.formal_2023 for p in PARTIES}
        aon = run_count(r.district, votes, ev, keep=("ALP", "ON"))
        alp_on = aon["winner_pct"] if aon["winner"] == "ALP" else aon["runner_up_pct"]
        rows.append({"division": r.district, "division_key": district_key(r.district), "region": r.region,
                     "seat_type": r.seat_type, "held_by": r.held_by, "winner": r.winner, "runner_up": r.runner_up,
                     "three_candidate": r.three_candidate, "winner_pct": float(r.winner_pct), "exhaust_rate": float(r.exhaust_rate),
                     "alp_2pp": float(r.ALP_2PP), "alp_on": float(alp_on),
                     **{p: float(getattr(r, p)) for p in PARTIES}})
    # BLAS dot products can accumulate in different orders on ARM and WebAssembly.
    total = math.fsum(weights)
    def weighted(field):
        return math.fsum(r[field] * w for r, w in zip(rows, weights, strict=True)) / total

    statewide = {"alp_lnp": weighted("alp_2pp"), "alp_on": weighted("alp_on"),
                 "exhaust_rate": weighted("exhaust_rate")}
    return rows, statewide


def pair_quantiles(values, other):
    alp = {k: nearest(values, q) for k, q in QUANTILES.items()}
    opp = {"lower": 100 - alp["upper"], "q25": 100 - alp["q75"], "median": 100 - alp["median"],
           "q75": 100 - alp["q25"], "upper": 100 - alp["lower"]}
    return {"ALP": alp, other: opp}


def forecast(targets, draws, progress=lambda done, total: None, seed=None):
    settings = load_settings()
    settings["SIMULATIONS"] = draws
    d, s = simulate(targets, settings, n=draws, seed=settings["SEED"] if seed is None else seed,
                    evidence=evidence(), alp_on=True, progress=lambda f: progress(round(f * draws), draws))
    wins = s.groupby(["district", "winner"]).size().unstack(fill_value=0).reindex(columns=PARTIES, fill_value=0)
    seats = [{"division_key": district_key(k), **{p + " win %": 100 * float(v[p]) / draws for p in PARTIES}}
             for k, v in wins.iterrows()]
    counts = [{p: int(r[p]) for p in PARTIES} for r in d.to_dict("records")]
    national = {"draw_count": draws, "pairs": {
        "alp_lnp": pair_quantiles((100 * d["ALP_2PP"]).tolist(), "LNP"),
        "alp_on": pair_quantiles((100 * d["ALP_ON_2CP"]).tolist(), "ON")}}
    return seats, counts, national


def calculate(payload, progress=lambda done, total: None):
    targets, draws = check_payload(payload)
    rows, statewide = central(targets)
    result = {"central": rows, "targets": targets, "draws": draws, "national": statewide}
    if draws:
        seats, counts, national = forecast(targets, draws, progress)
        result.update(seats=seats, counts=counts, national_forecast=national)
    return result
