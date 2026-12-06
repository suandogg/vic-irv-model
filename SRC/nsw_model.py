"""NSW deterministic scenario: statewide targets -> seat primaries -> OPV count.

Seat primaries reuse the unchanged Victorian `build_corrected_primary_table`
(additive PVI + ON strength index, raked to the 93-seat mean of targets).
Seat adjustments reuse the unchanged Victorian `apply_seat_primary_adjustments`
(retirement penalty / first re-election bonus, then re-calibration to targets).
Counting uses `SRC.nsw_opv`.  ON donor geography, candidate fields and LNP
pre-collapse are not wired for NSW yet.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from SRC.constants import PARTIES
from SRC.legacy_primary_model import apply_seat_primary_adjustments, build_corrected_primary_table
from SRC.seat_adjustments_loader import load_lower_seat_adjustments
from SRC.nsw_opv import BallotEvidence, DEFAULT_SHRINKAGE_K, run_count, run_district

ROOT = Path(__file__).resolve().parents[1]
NSW_DATA = ROOT / "data" / "nsw"
DEFAULT_ON_ALPHA = 0.8  # Victorian PARAMS value; NSW ON_strength source differs (LC 2023)
# Victorian PARAMS defaults (RETIRING_INCUMBENT_PENALTY_PP, SOPHOMORE_SURGE_BONUS_PP); provisional for NSW.
DEFAULT_RETIREMENT_PP = 1.0
DEFAULT_SOPHOMORE_PP = 1.0

# Seats where the 2023-based seat lean carries a personal vote that has moved
# or may be absent in 2027.  Flagged only: no numbers assumed.
FIELD_WARNINGS = {
    "Kiama": "2023 IND vote was Gareth Ward's (resigned 2025; ALP won the by-election). "
             "The 2023 lean still gives IND a large share unless a 2027 field adjustment is set.",
    "Pittwater": "Seat changed LIB to IND at the 2024 by-election (Jacqui Scruby). "
                 "The 2023 lean reflects her 2023 run as a challenger.",
}


def load_inputs() -> pd.DataFrame:
    return pd.read_csv(NSW_DATA / "NSW_PRIMARY_INPUTS.csv")


def default_targets() -> dict[str, float]:
    t = pd.read_csv(NSW_DATA / "NSW_DEFAULT_TARGETS.csv")
    return dict(zip(t["party"], t["target_pct"].astype(float)))


def load_adjustments() -> pd.DataFrame:
    return load_lower_seat_adjustments(str(NSW_DATA / "NSW_SEAT_ADJUSTMENTS.csv"))


def project_primaries(inputs: pd.DataFrame, targets: dict[str, float],
                      on_alpha: float = DEFAULT_ON_ALPHA, adjustments: pd.DataFrame | None = None,
                      retirement_pp: float = DEFAULT_RETIREMENT_PP,
                      sophomore_pp: float = DEFAULT_SOPHOMORE_PP, return_diagnostics: bool = False):
    seats = build_corrected_primary_table(primary_inputs=inputs, targets=targets, on_alpha=on_alpha)
    diag = pd.DataFrame()
    if adjustments is not None and not adjustments.empty:
        seats, diag = apply_seat_primary_adjustments(
            current=seats, adjustments=adjustments, targets=targets,
            retirement_penalty_pp=retirement_pp, sophomore_bonus_pp=sophomore_pp)
    return (seats, diag) if return_diagnostics else seats


def run_scenario(targets: dict[str, float], on_alpha: float = DEFAULT_ON_ALPHA,
                 shrinkage_k: float = DEFAULT_SHRINKAGE_K, evidence: BallotEvidence | None = None,
                 use_adjustments: bool = True, retirement_pp: float = DEFAULT_RETIREMENT_PP,
                 sophomore_pp: float = DEFAULT_SOPHOMORE_PP, return_diagnostics: bool = False):
    inputs = load_inputs()
    seats, diag = project_primaries(inputs, targets, on_alpha,
                                    adjustments=load_adjustments() if use_adjustments else None,
                                    retirement_pp=retirement_pp, sophomore_pp=sophomore_pp,
                                    return_diagnostics=True)
    ev = evidence or BallotEvidence(shrinkage_k=shrinkage_k)
    out = []
    for _, s in seats.iterrows():
        formal = float(s["formal_2023"])
        votes = {p: float(s[p]) * formal for p in PARTIES}
        r = run_district(s["district"], votes, ev)
        out.append({
            "district": s["district"], "region": s["region"], "seat_type": s["seat_type"],
            "held_by": s["held_by"], "retiring_2027": bool(s["retiring_2027"]),
            **{p: float(s[p]) for p in PARTIES},
            "winner": r["winner"], "runner_up": r["runner_up"],
            "winner_pct": r["winner_pct"], "margin": r["margin"],
            "matchup": r["matchup"], "elimination_order": r["elimination_order"],
            "exhaust_rate": r["exhaust_rate"], "ALP_2PP": r["ALP_2PP"],
            "tpp_exhaust_rate": r["tpp_exhaust_rate"], "formal_2023": formal,
            "change": r["winner"] != s["held_by"],
        })
    if return_diagnostics:
        return pd.DataFrame(out), ev, diag
    return pd.DataFrame(out), ev


def seat_trace(district: str, primaries: dict[str, float], formal: float, ev: BallotEvidence):
    votes = {p: primaries[p] * formal for p in PARTIES}
    return run_count(district, votes, ev, trace=True)


def statewide_summary(results: pd.DataFrame) -> dict:
    w = results["formal_2023"]
    return {
        "seats": results["winner"].value_counts().reindex(PARTIES, fill_value=0).to_dict(),
        "primary_formal_weighted": {p: float((results[p] * w).sum() / w.sum()) for p in PARTIES},
        "primary_seat_mean": {p: float(results[p].mean()) for p in PARTIES},
        "ALP_2PP_formal_weighted": float((results["ALP_2PP"] * w).sum() / w.sum()),
        "exhaust_rate_formal_weighted": float((results["exhaust_rate"] * w).sum() / w.sum()),
    }
