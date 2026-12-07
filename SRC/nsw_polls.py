"""NSW poll aggregate: port of the Victorian website method 'weighted-primary-v2-inclusive'
(election-website/scripts/polling.py) to NSW poll rows.

Same rules: 21-day half-life on fieldwork midpoint, sqrt(sample) weights,
shares normalised over reported categories, ON + IND/OTH treated as one
remainder (so polls that did not prompt ON still count), ON estimated only
from polls that report it.  NSW eligibility mirrors the Victorian federal
rule: ALP, LNP and GRN reported, total within 98-102, a usable sample size,
and fieldwork ending on or before the as-of date.  No house effects.
Model targets split the IND/OTH remainder by the poll-weighted IND share of
that remainder, from polls reporting IND and OTH separately, using the same
recency x sqrt(n) weights (decision 8 Dec 2026).  Polls that report neither
residual get it derived as 100 minus the reported parties (decision 8 Dec
2026, NSW-OPEN-4 closed); polls reporting only one of IND/OTH contribute to
the remainder but not to the split.
"""
from __future__ import annotations

import math
from datetime import date

import pandas as pd

from SRC.nsw_sheet_sync import nsw_path

METHOD = {"version": "weighted-primary-v2-inclusive (NSW port)", "half_life_days": 21,
          "residual_split": "equal IND/OTH"}


def load_polls(path=None) -> pd.DataFrame:
    return pd.read_csv(path or nsw_path("NSW_POLLS.csv"), dtype={"poll_id": str})


def _num(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def eligibility(row, asof: date) -> list[str]:
    reasons = []
    if not isinstance(row["end"], str) or not row["end"]:
        reasons.append("No usable poll date")
    elif date.fromisoformat(row["end"]) > asof:
        reasons.append("Not available at selected date")
    if not (_num(row["sample"]) or 0) > 0:
        reasons.append("No usable sample size")
    vals = [_num(row[k]) for k in ("ALP", "LNP", "GRN")]
    if any(v is None for v in vals):
        reasons.append("ALP, LNP or GRN not reported")
    resid = _residual(row)
    total = sum(v for v in vals if v is not None) + (_num(row["ON"]) or 0) + (resid or 0)
    if not 98 <= total <= 102:
        reasons.append("Primary total outside 98-102%")
    return reasons


def _residual(row):
    """IND+OTH remainder.  When neither IND, OTH nor a combined figure is given
    (the sheet leaves them blank), derive it as 100 minus the reported parties
    (decision 8 Dec 2026), provided ALP, LNP and GRN are all reported."""
    ind, oth, comb = _num(row["IND"]), _num(row["OTH"]), _num(row["IND_OTH_combined"])
    if comb is not None:
        return comb
    if ind is None and oth is None:
        major = [_num(row[k]) for k in ("ALP", "LNP", "GRN")]
        if any(v is None for v in major):
            return None
        derived = 100 - sum(major) - (_num(row["ON"]) or 0)
        return derived if derived >= 0 else None
    return (ind or 0) + (oth or 0)


def aggregate(polls: pd.DataFrame, asof: date, half_life_days: float = METHOD["half_life_days"]):
    weighted, review = [], []
    for _, p in polls.iterrows():
        reasons = eligibility(p, asof)
        review.append({"poll_id": p["poll_id"], "pollster": p["pollster"], "end": p["end"],
                       "eligible": not reasons, "reasons": "; ".join(reasons)})
        if reasons:
            continue
        end = date.fromisoformat(p["end"])
        start = date.fromisoformat(p["start"]) if isinstance(p["start"], str) and p["start"] else end
        mid = min(start, end) + (max(start, end) - min(start, end)) / 2
        age = max(0, (asof - mid).days)
        w = math.sqrt(_num(p["sample"])) * 2 ** (-age / half_life_days)
        raw = {"ALP": _num(p["ALP"]), "LNP": _num(p["LNP"]), "GRN": _num(p["GRN"]),
               "ON": _num(p["ON"]), "RES": _residual(p)}
        tot = sum(v for v in raw.values() if v is not None)
        norm = {k: (v / tot * 100 if v is not None else None) for k, v in raw.items()}
        norm["REMAINDER"] = sum(v for k, v in norm.items() if k in ("ON", "RES") and v is not None)
        weighted.append((p, w, norm))
    if not weighted:
        return {"values": None, "review": pd.DataFrame(review)}

    def mean(k):
        obs = [(w, v[k]) for _, w, v in weighted if v.get(k) is not None]
        den = sum(w for w, _ in obs)
        return sum(w * x for w, x in obs) / den if den else None

    values = {k: mean(k) for k in ("ALP", "LNP", "GRN")}
    remainder, on = mean("REMAINDER"), mean("ON")
    values["ON"] = on if on is not None and on <= remainder else None
    values["RES"] = remainder - (values["ON"] or 0)
    two = {}
    for col in ("alp_2pp_v_lnp", "alp_2pp_v_on"):
        obs = [(w, _num(p[col])) for p, w, _ in weighted if _num(p[col]) is not None]
        den = sum(w for w, _ in obs)
        two[col] = sum(w * x for w, x in obs) / den if den else None
    split_obs = [(w, _num(p["IND"]) / (_num(p["IND"]) + _num(p["OTH"])))
                 for p, w, _ in weighted
                 if _num(p["IND"]) is not None and _num(p["OTH"]) is not None
                 and (_num(p["IND"]) + _num(p["OTH"])) > 0 and _num(p["IND_OTH_combined"]) is None]
    sden = sum(w for w, _ in split_obs)
    ind_share = sum(w * x for w, x in split_obs) / sden if sden else None
    tw = sum(w for _, w, _ in weighted)
    weights = pd.DataFrame([{"poll_id": p["poll_id"], "pollster": p["pollster"], "end": p["end"],
                             "weight_share": w / tw} for p, w, _ in weighted]).sort_values("weight_share", ascending=False)
    return {"as_of": asof.isoformat(), "values": values, "two_party": two, "weights": weights,
            "review": pd.DataFrame(review), "poll_count": len(weighted),
            "ind_share_of_residual": ind_share, "split_poll_count": len(split_obs),
            "latest_fieldwork": max(p["end"] for p, _, _ in weighted)}


def model_targets(values: dict, ind_share: float | None = None) -> dict[str, float]:
    """Six model categories from the aggregate, summing to 100.

    The IND/OTH remainder is split by `ind_share` (the poll-weighted IND share
    of the remainder from aggregate()['ind_share_of_residual']); equal split
    only if no poll reports IND and OTH separately.
    """
    share = 0.5 if ind_share is None else float(ind_share)
    t = {"ALP": values["ALP"], "LNP": values["LNP"], "GRN": values["GRN"], "ON": values["ON"] or 0.0,
         "IND": values["RES"] * share, "OTH": values["RES"] * (1 - share)}
    tot = sum(t.values())
    return {k: v / tot * 100 for k, v in t.items()}
