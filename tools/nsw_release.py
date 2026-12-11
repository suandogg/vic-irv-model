"""Frozen NSW 2027 website release: central count + simulations in the website's release layout.

Writes the files the website reads for a forecast (same columns as the Victorian releases,
with 93 seats and a 47-seat majority):
  manifest.json, seats.csv, parties.csv, government.csv, draws.csv, primary_draws.csv,
  prism_seats.csv, statewide.json, statewide_draws.csv, seat-vote-details.json, inputs/ (snapshot)

Inputs are whatever nsw_path() resolves (the sheet overlay when NSW_SHEET_OVERLAY_DIR is set,
else the committed CSVs); every input file is copied into inputs/ with its SHA-256.

Usage:
  python tools/nsw_release.py --out DIR [--draws 10000] [--seed 20270313] [--as-of YYYY-MM-DD]
        [--label "Interim forecast, 11 December"] [--status interim|final|test]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import shutil
import subprocess
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from SRC.constants import PARTIES  # noqa: E402
from SRC.nsw_forecast import load_settings, simulate  # noqa: E402
from SRC.nsw_model import (DEFAULT_BYELECTION_WEIGHT, DEFAULT_GRN_PERSISTENCE, DEFAULT_RETIREMENT_PP,  # noqa: E402
                           DEFAULT_SOPHOMORE_PP, load_primary_params, make_evidence, run_scenario)
from SRC.nsw_opv import run_count  # noqa: E402
from SRC.nsw_polls import aggregate, load_polls, model_targets  # noqa: E402
from SRC.nsw_sheet_sync import nsw_path  # noqa: E402

SEATS, MAJORITY = 93, 47
INPUT_FILES = ["NSW_PRIMARY_INPUTS.csv", "NSW_SEAT_ADJUSTMENTS.csv", "NSW_POLLS.csv", "NSW_ON_SOURCE_MATRIX.csv",
               "NSW_PRIMARY_PARAMS.csv", "NSW_FORECAST_PARAMS.csv", "NSW_CANDIDATE_SPLITS.csv",
               "NSW_ON_FINAL_PAIR_PRIORS.csv", "NSW_DEFAULT_TARGETS.csv", "nsw_byelection_primaries.csv",
               "nsw2023_ballot_origin_sequences.csv", "nsw2023_la_results_by_district.csv"]
ENGINE_FILES = ["SRC/nsw_opv.py", "SRC/nsw_model.py", "SRC/nsw_forecast.py", "SRC/nsw_polls.py",
                "SRC/nsw_sheet_sync.py", "SRC/legacy_primary_model.py", "SRC/constants.py",
                "SRC/seat_adjustments_loader.py"]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def git(*args):
    try:
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()
    except Exception:  # noqa: BLE001
        return None


def quant(values, q):
    v = sorted(values)
    return v[round(q * (len(v) - 1))]


def government(draws: pd.DataFrame):
    """Exclusive support arithmetic, as the Victorian site, with a 47-seat majority."""
    order = ["labor_majority", "labor_minority", "coalition_majority", "right_majority_lnp", "right_majority_on",
             "on_majority", "greens_majority", "deadlock", "other"]
    labels = {"labor_majority": "Labor majority", "labor_minority": "Labor minority",
              "coalition_majority": "Coalition majority", "right_majority_lnp": "Coalition–One Nation (Coalition-led)",
              "right_majority_on": "One Nation–Coalition (One Nation-led)", "on_majority": "One Nation majority",
              "greens_majority": "Greens majority", "deadlock": "Deadlock", "other": "Other / unresolved"}

    def classify(d):
        if d["ALP"] >= MAJORITY: return "labor_majority"
        if d["LNP"] >= MAJORITY: return "coalition_majority"
        if d["ON"] >= MAJORITY: return "on_majority"
        if d["GRN"] >= MAJORITY: return "greens_majority"
        left, right = d["ALP"] + d["GRN"] + d["IND"], d["LNP"] + d["ON"]
        if left >= MAJORITY: return "labor_minority"
        if right >= MAJORITY: return "right_majority_lnp" if d["LNP"] >= d["ON"] else "right_majority_on"
        if left == right: return "deadlock"
        return "other"

    rows = [classify({p: int(r[p]) for p in PARTIES}) for _, r in draws.iterrows()]
    n = len(rows)
    counts = {k: rows.count(k) for k in order}
    maj = int((draws[["ALP", "LNP", "GRN", "ON"]].max(axis=1) >= MAJORITY).sum())
    return {"draw_count": n, "rules_version": "exclusive-support-arithmetic-v1-nsw47",
            "assumptions": {"labor_support": f"ALP + GRN + IND; minority only if ALP itself has fewer than {MAJORITY} seats",
                            "right_support": f"LNP + ON; minority only if neither reaches {MAJORITY}; leader is the larger party",
                            "deadlock": f"ALP + GRN + IND equals LNP + ON, neither bloc reaches {MAJORITY}",
                            "majority": f"Any of ALP, LNP, GRN or ON reaches {MAJORITY}; LNP is the Coalition grouping. IND and OTH are not single parties.",
                            "other": "Unresolved support arrangements are retained as a separate category"},
            "formation": [{"key": k, "label": labels[k], "count": counts[k], "probability": 100 * counts[k] / n}
                          for k in order if counts[k] > 0],
            "majority": [{"key": "majority", "label": "Single-party majority", "count": maj, "probability": 100 * maj / n},
                         {"key": "no_majority", "label": "No single-party majority", "count": n - maj,
                          "probability": 100 * (n - maj) / n}]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--draws", type=int, default=10000)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--as-of", default=date.today().isoformat())
    ap.add_argument("--label", default=None)
    ap.add_argument("--status", default="test")
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=False)
    started = time.time(); started_at = datetime.now(timezone.utc).isoformat()

    # Inputs snapshot (sheet overlay or repo CSVs).
    (out / "inputs").mkdir()
    input_hashes = {}
    for name in INPUT_FILES:
        src = nsw_path(name); shutil.copyfile(src, out / "inputs" / name)
        input_hashes[name] = {"sha256": sha(src), "source": "sheet" if src.parent.name != "nsw" else "repo"}
    engine = {f: sha(ROOT / f) for f in ENGINE_FILES}
    engine_hash = hashlib.sha256(json.dumps(engine, sort_keys=True).encode()).hexdigest()

    settings = load_settings(); settings["SIMULATIONS"] = a.draws
    if a.seed is not None: settings["SEED"] = a.seed
    asof = date.fromisoformat(a.as_of)
    agg = aggregate(load_polls(), asof)
    targets = model_targets(agg["values"], agg["ind_share_of_residual"])
    pp = load_primary_params()

    # Central count.
    ev = make_evidence()
    res, _ = run_scenario(targets, evidence=ev)
    prism, central = [], {}
    w = res["formal_2023"].astype(float)
    for r in res.itertuples(index=False):
        votes = {p: getattr(r, p) * r.formal_2023 for p in PARTIES}
        aon = run_count(r.district, votes, ev, keep=("ALP", "ON"))
        aon_pct = aon["winner_pct"] if aon["winner"] == "ALP" else aon["runner_up_pct"]
        prism.append({"Seat": r.district, "PRISM winner": r.winner, "PRISM runner-up": r.runner_up,
                      "PRISM winner vote (%)": 100 * r.winner_pct, "PRISM runner-up vote (%)": 100 * (1 - r.winner_pct),
                      "ALP-LNP 2PP (%)": 100 * r.ALP_2PP, "ALP-ONP 2CP (%)": 100 * aon_pct,
                      "Formal vote weight": int(r.formal_2023)})
        central[r.district] = {"three_candidate": r.three_candidate, "winner": r.winner, "runner_up": r.runner_up, "winner_pct": r.winner_pct,
                               "runner_up_pct": 1 - r.winner_pct, "ALP_2PP": r.ALP_2PP, "ALP_ON_2CP": aon_pct,
                               "exhaust_rate": r.exhaust_rate, "matchup": r.matchup,
                               "primary": {p: 100 * getattr(r, p) for p in PARTIES}}
    prism_df = pd.DataFrame(prism)
    p_alp_lnp = float((prism_df["ALP-LNP 2PP (%)"] * w.values).sum() / w.sum())
    p_alp_on = float((prism_df["ALP-ONP 2CP (%)"] * w.values).sum() / w.sum())

    # Simulations.
    draws, seats = simulate(targets, settings, n=a.draws, seed=settings["SEED"], evidence=ev, alp_on=True)
    n = len(draws)
    d_out = pd.DataFrame({"Draw": range(1, n + 1), **{p: draws[p].astype(int) for p in PARTIES}})
    assert (d_out[PARTIES].sum(axis=1) == SEATS).all()
    prim = pd.DataFrame({"Draw": range(1, n + 1), **{p: draws[f"target_{p}"] for p in PARTIES}})
    sw = pd.DataFrame({"Draw": range(1, n + 1), "ALP-LNP 2PP (%)": 100 * draws["ALP_2PP"],
                       "LNP-ALP 2PP (%)": 100 - 100 * draws["ALP_2PP"],
                       "ALP-ONP 2CP (%)": 100 * draws["ALP_ON_2CP"], "ONP-ALP 2CP (%)": 100 - 100 * draws["ALP_ON_2CP"]})

    lq, uq = 0.05, 0.95
    seat_rows = []
    for dist, g in seats.groupby("district", sort=True):
        wins = g["winner"].value_counts()
        probs = {p: 100 * wins.get(p, 0) / n for p in PARTIES}
        seat_rows.append({"Seat": dist, **{f"{p} win (%)": probs[p] for p in PARTIES},
                          "Median winner margin (pp above 50)": float(np.median(100 * g["margin"])),
                          "Median forced ALP–LNP 2PP (%)": float(np.median(100 * g["ALP_2PP"])),
                          "Largest MC standard error (pp)": 100 * max(math.sqrt((v / 100) * (1 - v / 100) / n)
                                                                      for v in probs.values())})
    seats_df = pd.DataFrame(seat_rows)
    assert len(seats_df) == SEATS
    party_rows = []
    for p in PARTIES:
        v = d_out[p].tolist()
        party_rows.append({"Party": p, "Lower seats": quant(v, lq), "25th percentile": quant(v, .25),
                           "Median seats": quant(v, .5), "Average seats": float(np.mean(v)),
                           "75th percentile": quant(v, .75), "Upper seats": quant(v, uq),
                           "Majority (%)": 100 * sum(x >= MAJORITY for x in v) / n})
    gov = government(d_out)
    events = []
    for k in gov["formation"]:
        pr = k["probability"]; events.append({"Event": k["label"], "Probability (%)": pr,
                                              "MC standard error (pp)": 100 * math.sqrt((pr / 100) * (1 - pr / 100) / n)})
    for k in gov["majority"]:
        pr = k["probability"]; events.append({"Event": k["label"], "Probability (%)": pr,
                                              "MC standard error (pp)": 100 * math.sqrt((pr / 100) * (1 - pr / 100) / n)})

    def pair(col_a, a_name, b_name):
        vals = sw[col_a].tolist()
        A = {"lower": quant(vals, lq), "q25": quant(vals, .25), "median": quant(vals, .5), "q75": quant(vals, .75),
             "upper": quant(vals, uq), "mean": float(np.mean(vals))}
        B = {"lower": 100 - A["upper"], "q25": 100 - A["q75"], "median": 100 - A["median"], "q75": 100 - A["q25"],
             "upper": 100 - A["lower"], "mean": 100 - A["mean"]}
        return {a_name: A, b_name: B}

    statewide = {"prism": {"alp_lnp": {"ALP": p_alp_lnp, "LNP": 100 - p_alp_lnp}, "alp_on": {"ALP": p_alp_on, "ON": 100 - p_alp_on}},
                 "weight_basis": "2023 district formal votes", "weight_total": float(w.sum()), "seat_count": SEATS,
                 "forecast": {"draw_count": n, "lower_quantile": lq, "upper_quantile": uq,
                              "quantile_method": "nearest ALP quantiles; opposite-party quantiles mirrored by complement",
                              "pairs": {"alp_lnp": pair("ALP-LNP 2PP (%)", "ALP", "LNP"),
                                        "alp_on": pair("ALP-ONP 2CP (%)", "ALP", "ON")}}}

    # Seat vote details: central primaries and swings against 2023.
    act = pd.read_csv(out / "inputs" / "nsw2023_la_results_by_district.csv").set_index("district")
    details = {}
    for dist, c in central.items():
        a23 = act.loc[dist]
        hist_primary = {p: 100 * float(a23[f"{p}_primary"]) for p in PARTIES}
        hist_tcp = {a23["winner_cat"]: 100 * float(a23["winner_2cp_share"]),
                    a23["runner_up_cat"]: 100 - 100 * float(a23["winner_2cp_share"])}
        comparable = {c["winner"], c["runner_up"]} == set(hist_tcp)
        sw_w = c["winner_pct"] * 100 - hist_tcp[c["winner"]] if comparable else None
        details[dist] = {"three_candidate": c["three_candidate"], "baseline_year": 2023, "primary": c["primary"],
                         "primary_swings": {p: c["primary"][p] - hist_primary[p] for p in PARTIES},
                         "tcp_swings": {c["winner"]: sw_w, c["runner_up"]: (-sw_w if sw_w is not None else None)},
                         "tcp_comparable": comparable,
                         "tcp_reason": None if comparable else "Different final pair from 2023"}

    release_id = out.name
    vote_details = {"release_id": release_id, "source": "saved-run-central-count", "central_counts": central,
                    "seats": details}

    def write_csv(df, name):
        df.to_csv(out / name, index=False)
    write_csv(seats_df, "seats.csv"); write_csv(pd.DataFrame(party_rows), "parties.csv")
    write_csv(pd.DataFrame(events), "government.csv"); write_csv(d_out, "draws.csv")
    write_csv(prim, "primary_draws.csv"); write_csv(prism_df, "prism_seats.csv"); write_csv(sw, "statewide_draws.csv")
    (out / "statewide.json").write_text(json.dumps(statewide, indent=2) + "\n")
    (out / "government_display.json").write_text(json.dumps(gov, indent=2) + "\n")
    (out / "seat-vote-details.json").write_text(json.dumps(vote_details, indent=1) + "\n")

    files = {f: sha(out / f) for f in ["seats.csv", "parties.csv", "government.csv", "draws.csv", "primary_draws.csv",
                                       "prism_seats.csv", "statewide_draws.csv", "statewide.json",
                                       "government_display.json", "seat-vote-details.json"]}
    manifest = {
        "schema_version": "nsw-release-v1", "jurisdiction": "nsw", "run_id": release_id, "status": a.status,
        "label": a.label or f"NSW forecast, {asof.isoformat()}", "started_at": started_at,
        "completed_at": datetime.now(timezone.utc).isoformat(), "runtime_seconds": round(time.time() - started, 1),
        "seat_count": SEATS, "majority": MAJORITY,
        "settings": {**{k: (int(v) if k in ("SIMULATIONS", "SEED") else v) for k, v in settings.items()},
                     "LOWER_QUANTILE": lq, "UPPER_QUANTILE": uq},
        "targets": {p: round(float(targets[p]), 6) for p in PARTIES},
        "model_defaults": {"ON alpha": pp["ON alpha"], "ON_PRIMARY_DONOR_STRENGTH": pp["ON_PRIMARY_DONOR_STRENGTH"],
                           "ON_FINAL_PAIR_PRIOR_WEIGHT": pp["ON_FINAL_PAIR_PRIOR_WEIGHT"],
                           "retirement_pp": DEFAULT_RETIREMENT_PP, "sophomore_pp": DEFAULT_SOPHOMORE_PP,
                           "byelection_weight": DEFAULT_BYELECTION_WEIGHT, "grn_persistence": DEFAULT_GRN_PERSISTENCE},
        "polling_origin": {"as_of": asof.isoformat(), "poll_count": agg["poll_count"],
                           "latest_fieldwork": agg["latest_fieldwork"],
                           "ind_share_of_residual": agg["ind_share_of_residual"],
                           "method": "weighted-primary-v2-inclusive (NSW port)"},
        "model_commit": git("rev-parse", "HEAD"), "model_dirty": bool(git("status", "--porcelain")),
        "engine_files": engine, "engine_hash": engine_hash, "input_hashes": input_hashes,
        "environment": {"python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__},
        "files": files,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps({"release": release_id, "draws": n, "runtime_s": manifest["runtime_seconds"],
                      "targets": manifest["targets"],
                      "median_seats": {r["Party"]: r["Median seats"] for r in party_rows},
                      "majority": {r["Party"]: round(r["Majority (%)"], 2) for r in party_rows}}, indent=1))


if __name__ == "__main__":
    main()
