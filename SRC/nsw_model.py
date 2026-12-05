"""NSW deterministic scenario: statewide targets -> seat primaries -> OPV count.

Seat primaries reuse the unchanged Victorian `build_corrected_primary_table`
(additive PVI + ON strength index, raked to the 93-seat mean of targets).
Counting uses `SRC.nsw_opv`.  Seat adjustments, ON donor geography, candidate
fields and LNP pre-collapse are not wired for NSW yet.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from SRC.constants import PARTIES
from SRC.legacy_primary_model import build_corrected_primary_table
from SRC.nsw_opv import BallotEvidence, DEFAULT_SHRINKAGE_K, run_count, run_district

ROOT = Path(__file__).resolve().parents[1]
NSW_DATA = ROOT / "data" / "nsw"
DEFAULT_ON_ALPHA = 0.8  # Victorian PARAMS value; NSW ON_strength source differs (LC 2023)


def load_inputs() -> pd.DataFrame:
    return pd.read_csv(NSW_DATA / "NSW_PRIMARY_INPUTS.csv")


def default_targets() -> dict[str, float]:
    t = pd.read_csv(NSW_DATA / "NSW_DEFAULT_TARGETS.csv")
    return dict(zip(t["party"], t["target_pct"].astype(float)))


def project_primaries(inputs: pd.DataFrame, targets: dict[str, float],
                      on_alpha: float = DEFAULT_ON_ALPHA) -> pd.DataFrame:
    return build_corrected_primary_table(primary_inputs=inputs, targets=targets, on_alpha=on_alpha)


def run_scenario(targets: dict[str, float], on_alpha: float = DEFAULT_ON_ALPHA,
                 shrinkage_k: float = DEFAULT_SHRINKAGE_K, evidence: BallotEvidence | None = None):
    inputs = load_inputs()
    seats = project_primaries(inputs, targets, on_alpha)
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
