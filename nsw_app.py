"""NSW 2027 PRISM testing app (decision NSW-D2). Run: streamlit run nsw_app.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd
import streamlit as st

from SRC.nsw_sheet_sync import nsw_path, resolve_nsw_sheet_id, sync as sync_sheet

st.set_page_config(page_title="NSW 2027 · PRISM testing", layout="wide")


@st.cache_resource(show_spinner="Reading the NSW Google Sheet…")
def sheet_inputs():
    """Once per server process (or on Refresh): sheet tabs -> overlay CSVs; per-tab repo fallback."""
    return sync_sheet(st.secrets)


SHEET = sheet_inputs()

from SRC.constants import PARTIES  # noqa: E402
from SRC.nsw_model import (DEFAULT_BYELECTION_WEIGHT, DEFAULT_RETIREMENT_PP, DEFAULT_SOPHOMORE_PP,  # noqa: E402
                           FIELD_WARNINGS, TRIAL_GRN_PERSISTENCE, default_targets, load_primary_params,
                           run_scenario, seat_trace, statewide_summary)
from SRC.nsw_opv import DEFAULT_SHRINKAGE_K  # noqa: E402

NSW_SHEET_ID = resolve_nsw_sheet_id(st.secrets)
MAJORITY = 47
PP = load_primary_params()
st.title("NSW 2027 · PRISM testing")
st.caption(
    "Development build (private). Central count plus simulations in the Forecast tab; 2027 candidate fields "
    "not yet modelled. Optional preferential count with exhaustion from 2023 NSWEC ballot data, blended with "
    "One Nation final-pair priors. All settings marked provisional are copies of Victorian values pending NSW review. "
    "Editable inputs are read from the NSW testing sheet (sidebar: Data source)."
)

with st.sidebar:
    st.header("Statewide primaries (%)")
    st.caption("Calibrated as the 93-seat mean, as in the Victorian model (polls are statewide formal-vote shares: R-06).")
    from datetime import date as _date
    from SRC.nsw_polls import aggregate, load_polls, model_targets
    source = st.radio("Starting primaries", ["NSW poll aggregate", "2023 result (seat means)"],  # poll aggregate is the default (decision 10 Dec)
                      help="Poll aggregate: Victorian website method ported to NSW (21-day half-life, "
                           "sqrt(n) weights, IND/OTH split as in the polls). Provisional; polls from the sheet's POLL DATABASE tab.")
    if source == "NSW poll aggregate":
        asof = st.date_input("Poll aggregate as of", _date.today())
        agg = aggregate(load_polls(), asof)
        if agg["values"] is None:
            st.error("No eligible polls at that date."); st.stop()
        defaults = {p: round(v, 1) for p, v in model_targets(agg["values"], agg["ind_share_of_residual"]).items()}
        sh = agg["ind_share_of_residual"]
        st.caption(f"{agg['poll_count']} eligible polls; latest fieldwork {agg['latest_fieldwork']}. IND/OTH split "
                   + (f"{100*sh:.0f}/{100-100*sh:.0f} from {agg['split_poll_count']} polls reporting both." if sh is not None else "equal (no poll reports both)."))
    else:
        defaults = default_targets()
    targets = {p: st.number_input(p, 0.0, 100.0, float(defaults[p]), 0.1, key=f"t_{p}_{source}") for p in PARTIES}
    total = sum(targets.values())
    st.write(f"Total: **{total:.1f}%**" + ("" if abs(total - 100) < 0.05 else " (rescaled to 100)"))
    st.header("Seat adjustments")
    use_adj = st.checkbox("Apply retirements and first re-elections", True)
    ret_pp = st.number_input("Retirement penalty (pp)", 0.0, 10.0, DEFAULT_RETIREMENT_PP, 0.25, disabled=not use_adj)
    soph_pp = st.number_input("First re-election bonus (pp)", 0.0, 10.0, DEFAULT_SOPHOMORE_PP, 0.25, disabled=not use_adj)
    st.caption("Defaults copied from the Victorian model; provisional for NSW.")
    by_w = st.slider("By-election weight (Kiama, Pittwater)", 0.0, 1.0, DEFAULT_BYELECTION_WEIGHT, 0.05,
                     help="Share of the by-election movement kept in the seat baseline; 1 = by-election result "
                          "as the baseline, 0 = 2023 only. Provisional judgement.")
    with st.expander("Provisional settings"):
        on_alpha = st.number_input("ON alpha", 0.0, 3.0, PP["ON alpha"], 0.05)
        on_donor = st.number_input("ON donor strength (0 = proportional)", 0.0, 1.0, PP["ON_PRIMARY_DONOR_STRENGTH"], 0.05,
                                   help="Victorian D-013 seat-class sourcing of ON votes (NSW_ON_SOURCE_MATRIX).")
        shrink_k = st.number_input("District flow shrinkage k (ballots)", 0.0, 1e6, DEFAULT_SHRINKAGE_K, 500.0)
        prior_w = st.number_input("ON final-pair prior weight", 0.0, 1.0, PP["ON_FINAL_PAIR_PRIOR_WEIGHT"], 0.05,
                                  help="Blend of Victorian ALP+ON / LNP+ON priors into the 2023 NSW ballot split (exhaustion unchanged).")
        st.caption("Geography settings. Each passes the two-of-three-elections rule (Vic 2026, SA 2026, federal 2025); "
                   "the education term is a trial, off by default.")
        grn_trial = st.checkbox(f"Greens persistence {TRIAL_GRN_PERSISTENCE} (default on)", True,
                                help="Shrinks Greens seat leans to this share of the 2023 lean before calibration. "
                                     "Observed shrinkage: Vic 0.91, SA 0.86, federal 0.84. Approved default (NSW-D16, "
                                     "9 Dec 2026); untick to use the full 2023 lean.")
        edu_trial = st.checkbox("Trial: ON education term", False,
                                help="ON index = 0.6 x log(ON_strength) - 0.01 x bachelor-or-higher % (estimated from the "
                                     "NSWPL tertiary column). Setting validated on the Senate-adjusted ON geography (Vic 2026, SA 2026).")
        grn_p = TRIAL_GRN_PERSISTENCE if grn_trial else 1.0
    st.header("Data source")
    (st.success if SHEET["ok"] and all(d["status"] == "sheet" for d in SHEET["diagnostics"])
     else st.warning)(SHEET["message"])
    st.caption(f"Read {SHEET['synced_at']}. 2023 ballots, results and by-elections always come from the repo.")
    if SHEET["diagnostics"]:
        with st.expander("Tab status"):
            st.dataframe(pd.DataFrame(SHEET["diagnostics"]), hide_index=True, width="stretch")
    if st.button("Refresh from Google Sheet"):
        st.cache_resource.clear()
        st.cache_data.clear()
        st.session_state.pop("nsw_fc", None)
        st.rerun()
    st.link_button("Open NSW testing sheet", f"https://docs.google.com/spreadsheets/d/{NSW_SHEET_ID}/edit")


@st.cache_data(show_spinner="Counting 93 districts…")
def cached(targets_items, on_alpha, shrink_k, use_adj, ret_pp, soph_pp, by_w, on_donor, prior_w,
           grn_p=TRIAL_GRN_PERSISTENCE, edu_trial=False):
    res, _, diag = run_scenario(dict(targets_items), on_alpha=on_alpha, evidence=evidence(shrink_k, prior_w),
                                use_adjustments=use_adj, retirement_pp=ret_pp, sophomore_pp=soph_pp,
                                return_diagnostics=True, byelection_weight=by_w, on_donor_strength=on_donor,
                                grn_persistence=grn_p, on_edu_trial=edu_trial)
    return res, diag


@st.cache_resource
def evidence(shrink_k, prior_w):
    from SRC.nsw_model import make_evidence
    return make_evidence(shrink_k, prior_w)


if total <= 0:
    st.error("Enter at least one positive primary.")
    st.stop()

res, adj_diag = cached(tuple(sorted(targets.items())), on_alpha, shrink_k, use_adj, ret_pp, soph_pp, by_w, on_donor, prior_w,
                       grn_p, edu_trial)
summ = statewide_summary(res)

cols = st.columns(len(PARTIES) + 2)
for c, p in zip(cols, PARTIES):
    c.metric(f"{p} seats", summ["seats"][p])
cols[-2].metric("ALP 2PP", f"{100 * summ['ALP_2PP_formal_weighted']:.1f}%")
cols[-1].metric("Exhausted", f"{100 * summ['exhaust_rate_formal_weighted']:.1f}%")
lead = max(summ["seats"], key=summ["seats"].get)
st.write(
    f"{MAJORITY} seats needed for a majority. Largest party: **{lead}** with {summ['seats'][lead]}."
    + (" Majority." if summ["seats"][lead] >= MAJORITY else " Hung parliament.")
)
st.caption(
    "ALP 2PP and exhaustion are 2023 formal-vote weighted. Formal-weighted primaries: "
    + ", ".join(f"{p} {100 * v:.1f}%" for p, v in summ["primary_formal_weighted"].items())
)

for seat, msg in FIELD_WARNINGS.items():
    st.info(f"**{seat}:** {msg}")

tab_seats, tab_regions, tab_seat, tab_adj, tab_fc = st.tabs(
    ["Seats", "Regions", "Seat count", "Seat adjustments", "Forecast (simulations)"])
with tab_seats:
    regions = ["All"] + sorted(res["region"].unique())
    pick = st.selectbox("Region", regions)
    view = res if pick == "All" else res[res["region"] == pick]
    show = view[["district", "region", "held_by", "winner", "runner_up", "winner_pct", "margin",
                 "ALP_2PP", "exhaust_rate", "change", "retiring_2027"] + PARTIES].copy()
    pct = ["winner_pct", "margin", "ALP_2PP", "exhaust_rate"] + PARTIES
    show[pct] = (show[pct] * 100).round(1)
    st.dataframe(show, hide_index=True, width="stretch")
    st.download_button("Download seat results (CSV)", res.to_csv(index=False), "nsw_scenario_seats.csv")
with tab_regions:
    reg = res.pivot_table(index="region", columns="winner", values="district", aggfunc="count", fill_value=0)
    st.dataframe(reg.reindex(columns=[p for p in PARTIES if p in reg.columns]), width="stretch")
with tab_seat:
    name = st.selectbox("District", res["district"].tolist())
    row = res[res["district"] == name].iloc[0]
    t = seat_trace(name, {p: row[p] for p in PARTIES}, row["formal_2023"], evidence(shrink_k, prior_w))
    st.write(f"**{t['winner']}** defeats {t['runner_up']} {100 * t['winner_pct']:.1f}–{100 * (1 - t['winner_pct']):.1f} "
             f"(exhausted {100 * t['exhaust_rate']:.1f}% of formal).")
    tr = pd.DataFrame(t["trace"])
    if not tr.empty:
        st.dataframe(tr.round(4), hide_index=True, width="stretch")
with tab_adj:
    if adj_diag.empty:
        st.write("No seat adjustments applied.")
    else:
        st.caption("Requested effects, and the change after re-calibrating to the statewide targets.")
        st.dataframe(adj_diag.round(3), hide_index=True, width="stretch")
with tab_fc:
    from SRC.nsw_forecast import load_settings, simulate, summarise
    settings = load_settings()
    st.caption("Simulated elections around the central primaries above. Uncertainty settings are provisional "
               "copies of Victorian values (sheet tab FORECAST PARAMS); no NSW polling is fitted, so "
               "probabilities are conditional on the primaries entered. About 0.1 s per draw.")
    c1, c2 = st.columns(2)
    n_draws = c1.number_input("Simulations", 10, 5000, int(settings["SIMULATIONS"]), 10)
    seed = c2.number_input("Seed", 0, 2**32 - 1, int(settings["SEED"]), 1)
    with st.expander("Uncertainty settings (provisional)"):
        st.dataframe(pd.read_csv(nsw_path("NSW_FORECAST_PARAMS.csv")),
                     hide_index=True, width="stretch")
    if st.button("Run simulations", type="primary"):
        bar = st.progress(0.0)
        draws, seat_draws = simulate(dict(targets), settings, n=int(n_draws), seed=int(seed),
                                     evidence=evidence(shrink_k, prior_w), use_adjustments=use_adj, on_alpha=on_alpha,
                                     retirement_pp=ret_pp, sophomore_pp=soph_pp, byelection_weight=by_w,
                                     progress=bar.progress, on_donor_strength=on_donor,
                                     grn_persistence=grn_p, on_edu_trial=edu_trial)
        st.session_state["nsw_fc"] = (draws, seat_draws, int(n_draws), int(seed))
    if "nsw_fc" in st.session_state:
        draws, seat_draws, n_used, seed_used = st.session_state["nsw_fc"]
        party_tbl, events, seat_tbl = summarise(draws, seat_draws)
        st.write(f"{n_used} simulations, seed {seed_used}. Seat ranges are 5th–95th percentiles; "
                 "MC intervals show simulation precision only.")
        pt = party_tbl.copy()
        pt[["P(majority)", "P(most seats)"]] = (pt[["P(majority)", "P(most seats)"]] * 100).round(1)
        st.dataframe(pt.round(1), hide_index=True, width="stretch")
        ev_tbl = events.copy(); ev_tbl[ev_tbl.columns[1:]] = (ev_tbl[ev_tbl.columns[1:]] * 100).round(1)
        st.dataframe(ev_tbl, hide_index=True, width="stretch")
        st.write("ALP seat distribution")
        st.bar_chart(draws["ALP"].value_counts().sort_index())
        q = draws["ALP_2PP"].quantile([.05, .5, .95]) * 100
        st.caption(f"ALP 2PP (formal-weighted) median {q[.5]:.1f}%, 90% range {q[.05]:.1f}–{q[.95]:.1f}%.")
        stbl = seat_tbl.copy()
        cols = PARTIES + ["P(favourite)", "median ALP 2PP"]
        stbl[cols] = (stbl[cols] * 100).round(1)
        st.dataframe(stbl.sort_values("P(favourite)"), hide_index=True, width="stretch")
        st.download_button("Download draws (CSV)", draws.to_csv(index=False), "nsw_forecast_draws.csv")
