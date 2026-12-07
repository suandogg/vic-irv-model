"""Count actual 2023 NSW primaries (six categories) through the NSW OPV engine
and compare with the official NSWEC results.

Modes:
  district  - district ballots shrunk to pooled (k=NSW_OPV_DISTRICT_SHRINKAGE_K); in-sample
  pooled    - pooled statewide evidence only (all 93 districts, incl. this one)
  loo       - leave-one-out: pooled evidence excluding the district counted
"""
import csv, sys, statistics
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from SRC.nsw_opv import BallotEvidence, run_district, DEFAULT_SHRINKAGE_K
import pandas as pd

# 2023 candidate splits (rule adopted 8 Dec 2026): split LNP and IND whenever a
# category had 2+ candidates, and OTH when its top candidate polled >= 10%.
_c = pd.read_csv(ROOT.parent / "nsw_2027_ground_work/data/raw/nsw2023_la_candidates.csv")
SPLITS = {}
for (d, cat), g in _c.groupby(["district", "category"]):
    if len(g) > 1 and (cat in ("LNP", "IND") or (cat == "OTH" and g.primary_share.astype(float).max() >= 0.10)):
        v = g.primary_votes.astype(float).sort_values(ascending=False).tolist()
        SPLITS.setdefault(d, {})[cat] = [x / sum(v) for x in v]
from SRC.constants import PARTIES

rows = list(csv.DictReader(open(ROOT / "data/nsw/nsw2023_la_results_by_district.csv")))
out_dir = ROOT / "reports/nsw_backtest_2023"; out_dir.mkdir(parents=True, exist_ok=True)
summary = []
for mode in ("district", "pooled", "loo", "loo_split"):
    base = BallotEvidence(shrinkage_k=DEFAULT_SHRINKAGE_K if mode == "district" else 1e18)
    res = []
    for r in rows:
        formal = float(r["formal_votes"])
        votes = {p: float(r[f"{p}_primary"]) * formal for p in PARTIES}
        ev = BallotEvidence(shrinkage_k=1e18, exclude_districts=[r["district"]]) if mode.startswith("loo") else base
        m = run_district(r["district"], votes, ev, SPLITS.get(r["district"]) if mode == "loo_split" else None)
        off_pair = {r["winner_cat"], r["runner_up_cat"]}
        res.append(dict(
            district=r["district"], off_winner=r["winner_cat"], model_winner=m["winner"],
            winner_ok=m["winner"] == r["winner_cat"],
            pair_ok={m["winner"], m["runner_up"]} == off_pair,
            off_w2cp=float(r["winner_2cp_share"]),
            model_w2cp=(m["winner_pct"] if m["winner"] == r["winner_cat"] else m["runner_up_pct"]) if {m["winner"], m["runner_up"]} == off_pair else "",
            off_exh=float(r["final_exhaust_rate"]), model_exh=round(m["exhaust_rate"], 4),
            off_alp2pp=float(r["ALP_2pp_vs_LNP"] or 0), model_alp2pp=round(m["ALP_2PP"], 4),
            off_tpp_exh=float(r["tpp_exhaust_rate"] or 0), model_tpp_exh=round(m["tpp_exhaust_rate"], 4),
            classic=r["classic_alp_lnp_final"],
        ))
    with open(out_dir / f"seats_{mode}.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(res[0])); w.writeheader(); w.writerows(res)
    pair = [x for x in res if x["pair_ok"]]
    e2cp = [x["model_w2cp"] - x["off_w2cp"] for x in pair]
    classic = [x for x in res if x["classic"] == "TRUE"]
    e2pp = [x["model_alp2pp"] - x["off_alp2pp"] for x in classic]
    eexh = [x["model_exh"] - x["off_exh"] for x in res]
    s = dict(mode=mode, winners_correct=sum(x["winner_ok"] for x in res), seats=len(res),
             final_pair_correct=len(pair),
             w2cp_mae_pp=round(100 * statistics.mean(abs(e) for e in e2cp), 2),
             w2cp_max_abs_pp=round(100 * max(abs(e) for e in e2cp), 2),
             alp2pp_mae_pp_classic=round(100 * statistics.mean(abs(e) for e in e2pp), 2),
             alp2pp_bias_pp_classic=round(100 * statistics.mean(e2pp), 2),
             exhaust_mae_pp=round(100 * statistics.mean(abs(e) for e in eexh), 2),
             exhaust_bias_pp=round(100 * statistics.mean(eexh), 2),
             wrong=";".join(f"{x['district']}({x['off_winner']}->{x['model_winner']})" for x in res if not x["winner_ok"]))
    summary.append(s); print(s, flush=True)
with open(out_dir / "summary.csv", "w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=list(summary[0])); w.writeheader(); w.writerows(summary)
