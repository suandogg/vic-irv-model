"""NSW deterministic scenario: statewide targets -> seat primaries -> OPV count.

Seat primaries reuse the unchanged Victorian `build_corrected_primary_table`
(additive PVI + ON strength index, raked to the 93-seat mean of targets).
ON donor geography reuses the unchanged Victorian `apply_on_primary_donor_geography`
and `deplete_on_primary_source_matrix` (D-013) with data/nsw/NSW_ON_SOURCE_MATRIX.csv.
Seat adjustments reuse the unchanged Victorian `apply_seat_primary_adjustments`
(retirement penalty / first re-election bonus, then re-calibration to targets).
Counting uses `SRC.nsw_opv`.  Candidate fields and LNP pre-collapse are not
wired for NSW yet.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from SRC.constants import PARTIES
from SRC.legacy_primary_model import (apply_on_primary_donor_geography, apply_seat_primary_adjustments,
                                     build_corrected_primary_table, deplete_on_primary_source_matrix)
from SRC.seat_adjustments_loader import load_lower_seat_adjustments
from SRC.nsw_sheet_sync import nsw_path
from SRC.nsw_opv import BallotEvidence, DEFAULT_SHRINKAGE_K, OnFinalPairPrior, run_count, run_district

ROOT = Path(__file__).resolve().parents[1]
NSW_DATA = ROOT / "data" / "nsw"  # repo copies; loaders go through nsw_path (sheet overlay first)


def load_primary_params() -> dict:
    t = pd.read_csv(nsw_path("NSW_PRIMARY_PARAMS.csv"))
    return dict(zip(t["Parameter"], t["Value"].astype(float)))


def load_on_source_matrix() -> dict:
    """NSW seat type -> donor shares (Victorian D-013 matrix, mapped by class)."""
    t = pd.read_csv(nsw_path("NSW_ON_SOURCE_MATRIX.csv"))
    return {r.seat_type: {p: float(getattr(r, p)) for p in ("ALP", "LNP", "GRN", "IND", "OTH")}
            for r in t.itertuples()}


_PP = load_primary_params()
DEFAULT_ON_ALPHA = _PP["ON alpha"]  # Victorian PARAMS value
DEFAULT_ON_DONOR_STRENGTH = _PP["ON_PRIMARY_DONOR_STRENGTH"]
DEFAULT_ON_PRIOR_WEIGHT = _PP["ON_FINAL_PAIR_PRIOR_WEIGHT"]


def make_evidence(shrinkage_k: float = DEFAULT_SHRINKAGE_K,
                  on_prior_weight: float | None = None) -> BallotEvidence:
    """Model evidence: 2023 ballot flows blended with ON final-pair priors."""
    if on_prior_weight is None:
        on_prior_weight = load_primary_params()["ON_FINAL_PAIR_PRIOR_WEIGHT"]
    seats = pd.read_csv(nsw_path("NSW_PRIMARY_INPUTS.csv"))
    prior = OnFinalPairPrior(nsw_path("NSW_ON_FINAL_PAIR_PRIORS.csv"),
                             dict(zip(seats["district"], seats["seat_type"])), on_prior_weight)
    return BallotEvidence(nsw_path("nsw2023_ballot_origin_sequences.csv"),
                          shrinkage_k=shrinkage_k, prior=prior)
# NSW-D21 (10 Dec 2026): raised from the Victorian 1.0/1.0. The 2019->2023 out-of-sample backtest
# (tools/nsw_backtest_2019_2023.py) found the retiring party ~2.9 pp below and first-term MPs ~4.0 pp
# above the unadjusted projection; 2.0 is a deliberately partial move (one election, noisy).
DEFAULT_RETIREMENT_PP = 2.0
DEFAULT_SOPHOMORE_PP = 2.0

# By-election seat changes (decision NSW-D5): blend the by-election result into
# the 2023 seat baseline with a discount for by-election effects.
BYELECTION_SEATS = ("Kiama", "Pittwater")
DEFAULT_BYELECTION_WEIGHT = 0.75  # NSW-D21 (10 Dec 2026): five 2019-23 by-elections favoured 1.0; 0.75 allows for personal votes

# Geography settings. Both pass Callum's two-of-three-elections rule.
# - GRN persistence 0.90 (NSW-D17, 9 Dec 2026; was 0.88 under NSW-D16). NSW leans are now 75/25 of 2023 and the 2019
#   notional (D-005), so persistence is measured on the same blended prior: Vic 2026 0.90, federal 2025 0.89-0.90,
#   SA 2026 ~1.00 (2018 name-matched, approximate).
# - ON education term: a trial, OFF by default.
# - ON education term: log ON index = 0.6*log(ON_strength) - 0.01*bachelor+%. ON_strength is Senate-adjusted (NSW-D14),
#   and on a Senate-based prior this is the setting that helped across Vic 2026 and SA 2026 (federal flat). Stacking the
#   earlier House-prior setting (0.4, -0.02) on the Senate prior double-counts. NSW bachelor+ is estimated from the
#   NSWPL tertiary column (tools/nsw_build_bachelor_estimate.py).
DEFAULT_GRN_PERSISTENCE = 0.90  # NSW-D17 (9 Dec 2026): re-measured on the 75/25 prior; NSW-D16 set 0.88
TRIAL_GRN_PERSISTENCE = DEFAULT_GRN_PERSISTENCE  # kept for imports
TRIAL_ON_EDU_PRIOR_EXPONENT = 0.6
TRIAL_ON_EDU_SLOPE_PER_PP = -0.01


def apply_on_edu_trial(inputs: pd.DataFrame, on_alpha: float) -> pd.DataFrame:
    """Return inputs with ON_strength replaced so that ON_strength**on_alpha follows the education trial index."""
    import numpy as np
    b = pd.read_csv(nsw_path("nsw_bachelor_plus_estimate.csv")).set_index("district")["bachelor_plus_est_pct"]
    out = inputs.copy()
    missing = set(out["district"]) - set(b.index)
    if missing:
        raise ValueError(f"No bachelor+ estimate for: {sorted(missing)}")
    log_idx = (TRIAL_ON_EDU_PRIOR_EXPONENT * np.log(out["ON_strength"].astype(float))
               + TRIAL_ON_EDU_SLOPE_PER_PP * out["district"].map(b).astype(float))
    out["ON_strength"] = np.exp(log_idx / float(on_alpha))
    return out
PVI_PARTIES = ["ALP", "LNP", "GRN", "IND", "OTH"]

FIELD_WARNINGS = {
    "Kiama": "Seat baseline blends 2023 (Ward IND 38.8%) with the 2025 by-election (ALP gain). "
             "Some of Ward's personal vote remains in the IND lean at weights below 1.",
    "Pittwater": "Seat baseline blends 2023 with the 2024 by-election (IND gain). ALP and GRN did not "
                 "stand at the by-election, so their 2023 shares are kept unchanged.",
}


def load_splits(path=None) -> dict:
    """Enabled candidate splits: {district: {category: [shares...]}} (shares normalised).

    Only categories with two or more enabled candidates in a district split
    the count (data/nsw/NSW_CANDIDATE_SPLITS.csv; sheet tab LOWER_CANDIDATE_SPLITS).
    """
    t = pd.read_csv(path or nsw_path("NSW_CANDIDATE_SPLITS.csv"))
    t = t[t["enabled"].astype(str).str.upper().isin(["TRUE", "1", "YES"])]
    out = {}
    for (d, c), g in t.groupby(["district", "category"]):
        shares = [float(x) for x in g["share_of_category"] if float(x) > 0]
        if len(shares) >= 2:
            tot = sum(shares)
            out.setdefault(d, {})[c] = sorted((x / tot for x in shares), reverse=True)
    return out


def load_byelections() -> pd.DataFrame:
    b = pd.read_csv(nsw_path("nsw_byelection_primaries.csv"))
    return (b.groupby(["district", "category"])["votes"].sum()
             / b.groupby("district")["votes"].sum()).rename("share").reset_index()


def apply_byelection_blend(inputs: pd.DataFrame, weight: float = DEFAULT_BYELECTION_WEIGHT,
                           byelections: pd.DataFrame | None = None) -> pd.DataFrame:
    """Blend by-election primaries into the 2023 baseline of the seat-change seats.

    Only parties that stood at both elections are blended.  By-election shares
    are first rescaled to those parties' combined 2023 share, so votes of
    parties absent from the by-election (e.g. ALP and GRN in Pittwater) are not
    reallocated.  ON is not blended (its seat geography comes from the LC).
    The by-election movement is added to the seat's existing PVI (identical to
    recomputing against the 2023 93-seat means when the PVI is 2023-only, and it
    keeps the 75/25 blend of NSW-D17 for the other component).
    """
    weight = max(0.0, min(1.0, float(weight)))
    out = inputs.copy()
    if weight == 0:
        return out
    by = byelections if byelections is not None else load_byelections()
    for seat in BYELECTION_SEATS:
        idx = out.index[out["district"] == seat]
        if len(idx) == 0:
            continue
        i = idx[0]
        sby = dict(zip(by.loc[by.district == seat, "category"], by.loc[by.district == seat, "share"]))
        s23 = {p: float(out.at[i, f"{p}_2023"]) for p in PVI_PARTIES}
        common = [p for p in PVI_PARTIES if s23[p] > 0 and sby.get(p, 0) > 0]
        scale = sum(s23[p] for p in common) / sum(sby[p] for p in common)
        for p in common:
            out.at[i, f"{p}_pvi"] = float(inputs.at[i, f"{p}_pvi"]) + weight * (sby[p] * scale - s23[p])
    return out


def load_inputs(filename: str = "NSW_PRIMARY_INPUTS.csv") -> pd.DataFrame:
    """75/25 leans by default (NSW-D17); the 2023 replay uses NSW_PRIMARY_INPUTS_2023_ONLY.csv."""
    return pd.read_csv(nsw_path(filename))


def default_targets() -> dict[str, float]:
    t = pd.read_csv(nsw_path("NSW_DEFAULT_TARGETS.csv"))
    return dict(zip(t["party"], t["target_pct"].astype(float)))


def load_adjustments() -> pd.DataFrame:
    return load_lower_seat_adjustments(str(nsw_path("NSW_SEAT_ADJUSTMENTS.csv")))


def project_primaries(inputs: pd.DataFrame, targets: dict[str, float],
                      on_alpha: float = DEFAULT_ON_ALPHA, adjustments: pd.DataFrame | None = None,
                      retirement_pp: float = DEFAULT_RETIREMENT_PP,
                      sophomore_pp: float = DEFAULT_SOPHOMORE_PP, return_diagnostics: bool = False,
                      on_donor_strength: float = DEFAULT_ON_DONOR_STRENGTH,
                      grn_persistence: float = DEFAULT_GRN_PERSISTENCE):
    seats = build_corrected_primary_table(
        primary_inputs=inputs, targets=targets, on_alpha=on_alpha,
        pvi_strengths=None if grn_persistence == 1.0 else {"GRN": float(grn_persistence)})
    if on_donor_strength > 0:
        # Same order as the Victorian primary_pipeline: OTH depletion of the source
        # matrix at the scenario ON level, then donor geography, then seat adjustments.
        tot = sum(float(targets[p]) for p in PARTIES)
        on_level = float(targets["ON"]) / tot * 100 if tot else 0.0
        pp = load_primary_params()  # read per call so a sheet refresh takes effect
        matrix = deplete_on_primary_source_matrix(
            load_on_source_matrix(), on_level=on_level,
            max_depletion=pp["ON_PRIMARY_OTH_DEPLETION_STRENGTH"],
            start_level=pp["ON_PRIMARY_OTH_DEPLETION_START"],
            full_level=pp["ON_PRIMARY_OTH_DEPLETION_FULL"])
        seats = apply_on_primary_donor_geography(
            primary_inputs=inputs, current=seats, targets=targets, source_matrix=matrix,
            strength=on_donor_strength, on_alpha=on_alpha)
    diag = pd.DataFrame()
    if adjustments is not None and not adjustments.empty:
        seats, diag = apply_seat_primary_adjustments(
            current=seats, adjustments=adjustments, targets=targets,
            retirement_penalty_pp=retirement_pp, sophomore_bonus_pp=sophomore_pp)
    return (seats, diag) if return_diagnostics else seats


def run_scenario(targets: dict[str, float], on_alpha: float = DEFAULT_ON_ALPHA,
                 shrinkage_k: float = DEFAULT_SHRINKAGE_K, evidence: BallotEvidence | None = None,
                 use_adjustments: bool = True, retirement_pp: float = DEFAULT_RETIREMENT_PP,
                 sophomore_pp: float = DEFAULT_SOPHOMORE_PP, return_diagnostics: bool = False,
                 byelection_weight: float = DEFAULT_BYELECTION_WEIGHT,
                 on_donor_strength: float = DEFAULT_ON_DONOR_STRENGTH,
                 grn_persistence: float = DEFAULT_GRN_PERSISTENCE, on_edu_trial: bool = False):
    inputs = apply_byelection_blend(load_inputs(), byelection_weight)
    if on_edu_trial:
        inputs = apply_on_edu_trial(inputs, on_alpha)
    seats, diag = project_primaries(inputs, targets, on_alpha,
                                    adjustments=load_adjustments() if use_adjustments else None,
                                    retirement_pp=retirement_pp, sophomore_pp=sophomore_pp,
                                    return_diagnostics=True, on_donor_strength=on_donor_strength,
                                    grn_persistence=grn_persistence)
    ev = evidence or make_evidence(shrinkage_k)
    results = count_projected_seats(seats, ev, load_splits())
    if return_diagnostics:
        return results, ev, diag
    return results, ev


def count_projected_seats(seats, ev, splits):
    out = []
    for _, s in seats.iterrows():
        formal = float(s["formal_2023"])
        votes = {p: float(s[p]) * formal for p in PARTIES}
        r = run_district(s["district"], votes, ev, splits.get(s["district"]))
        out.append({
            "district": s["district"], "region": s["region"], "seat_type": s["seat_type"],
            "held_by": s["held_by"], "retiring_2027": bool(s["retiring_2027"]),
            **{p: float(s[p]) for p in PARTIES},
            "winner": r["winner"], "runner_up": r["runner_up"],
            "winner_pct": r["winner_pct"], "margin": r["margin"],
            "three_candidate": r["three_candidate"], "matchup": r["matchup"], "elimination_order": r["elimination_order"],
            "exhaust_rate": r["exhaust_rate"], "ALP_2PP": r["ALP_2PP"],
            "tpp_exhaust_rate": r["tpp_exhaust_rate"], "formal_2023": formal,
            "change": r["winner"] != s["held_by"],
        })
    return pd.DataFrame(out)


def seat_trace(district: str, primaries: dict[str, float], formal: float, ev: BallotEvidence):
    from SRC.nsw_opv import run_count_split
    votes = {p: primaries[p] * formal for p in PARTIES}
    sp = load_splits().get(district)
    return run_count_split(district, votes, ev, sp, trace=True) if sp else run_count(district, votes, ev, trace=True)


def statewide_summary(results: pd.DataFrame) -> dict:
    w = results["formal_2023"]
    return {
        "seats": results["winner"].value_counts().reindex(PARTIES, fill_value=0).to_dict(),
        "primary_formal_weighted": {p: float((results[p] * w).sum() / w.sum()) for p in PARTIES},
        "primary_seat_mean": {p: float(results[p].mean()) for p in PARTIES},
        "ALP_2PP_formal_weighted": float((results["ALP_2PP"] * w).sum() / w.sum()),
        "exhaust_rate_formal_weighted": float((results["exhaust_rate"] * w).sum() / w.sum()),
    }
