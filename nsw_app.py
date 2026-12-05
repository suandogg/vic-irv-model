"""NSW 2027 PRISM testing app (decision NSW-D2). Run: streamlit run nsw_app.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd
import streamlit as st

from SRC.constants import PARTIES
from SRC.nsw_model import DEFAULT_ON_ALPHA, default_targets, run_scenario, seat_trace, statewide_summary
from SRC.nsw_opv import DEFAULT_SHRINKAGE_K

NSW_SHEET_ID = "1Te3Z83JjV3MxXvWZvH0OQ-2tWqcPwNPnhwSJLJdfang"
MAJORITY = 47

st.set_page_config(page_title="NSW 2027 · PRISM testing", layout="wide")
st.title("NSW 2027 · PRISM testing")
st.caption(
    "Development build. Deterministic central count only: no simulations, seat adjustments, "
    "candidate fields or polling. Optional preferential count with exhaustion from 2023 NSWEC ballot data."
)

with st.sidebar:
    st.header("Statewide primaries (%)")
    st.caption("Calibrated as the 93-seat mean, as in the Victorian model. Defaults are 2023 seat means.")
    defaults = default_targets()
    targets = {p: st.number_input(p, 0.0, 100.0, float(defaults[p]), 0.1, key=f"t_{p}") for p in PARTIES}
    total = sum(targets.values())
    st.write(f"Total: **{total:.1f}%**" + ("" if abs(total - 100) < 0.05 else " (rescaled to 100)"))
    with st.expander("Provisional settings"):
        on_alpha = st.number_input("ON alpha", 0.0, 3.0, DEFAULT_ON_ALPHA, 0.05)
        shrink_k = st.number_input("District flow shrinkage k (ballots)", 0.0, 1e6, DEFAULT_SHRINKAGE_K, 500.0)
    st.link_button("Open NSW testing sheet", f"https://docs.google.com/spreadsheets/d/{NSW_SHEET_ID}/edit")


@st.cache_data(show_spinner="Counting 93 districts…")
def cached(targets_items, on_alpha, shrink_k):
    res, _ = run_scenario(dict(targets_items), on_alpha=on_alpha, shrinkage_k=shrink_k)
    return res


@st.cache_resource
def evidence(shrink_k):
    from SRC.nsw_opv import BallotEvidence
    return BallotEvidence(shrinkage_k=shrink_k)


if total <= 0:
    st.error("Enter at least one positive primary.")
    st.stop()

res = cached(tuple(sorted(targets.items())), on_alpha, shrink_k)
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

tab_seats, tab_regions, tab_seat = st.tabs(["Seats", "Regions", "Seat count"])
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
    t = seat_trace(name, {p: row[p] for p in PARTIES}, row["formal_2023"], evidence(shrink_k))
    st.write(f"**{t['winner']}** defeats {t['runner_up']} {100 * t['winner_pct']:.1f}–{100 * (1 - t['winner_pct']):.1f} "
             f"(exhausted {100 * t['exhaust_rate']:.1f}% of formal).")
    tr = pd.DataFrame(t["trace"])
    if not tr.empty:
        st.dataframe(tr.round(4), hide_index=True, width="stretch")
