"""Sheet sync: grids laid out like the NSW sheet tabs, built from the repo CSVs,
must convert back to the repo inputs and give the same model results."""
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path

import pandas as pd

from SRC import nsw_sheet_sync as ss

D = ss.REPO_DATA


def grid(df: pd.DataFrame) -> list[list]:
    df = df.fillna("")
    return [list(df.columns)] + [[("TRUE" if v else "FALSE") if isinstance(v, bool) else v for v in r]
                                 for r in df.itertuples(index=False)]


def sheet_like() -> dict:
    inputs = pd.read_csv(D / "NSW_PRIMARY_INPUTS.csv")
    lower = inputs[["district", "region", "seat_type", "held_by", "ALP_pvi", "LNP_pvi", "GRN_pvi", "IND_pvi",
                    "OTH_pvi", "ON_strength"]].copy()
    lower["Notes"] = ""
    helper = inputs[["district", "region", "seat_type", "held_by", "current_party", "retiring_2027"]].copy()
    adj = pd.read_csv(D / "NSW_SEAT_ADJUSTMENTS.csv")
    party = dict(zip(inputs["district"], inputs["current_party"]))
    full = pd.DataFrame({"district": inputs["district"], "party": inputs["district"].map(party)})
    full = full.merge(adj.drop(columns="party"), on="district", how="left")
    for c in ("retiring_incumbent", "first_re_election"):
        full[c] = full[c].fillna(False).astype(bool)
    full["enabled"] = True
    polls = pd.read_csv(D / "NSW_POLLS.csv", dtype=str).fillna("")
    derived = polls["notes"].str.contains("derived", case=False) & (polls["IND"] == "") & (polls["OTH"] == "")
    polls.loc[derived, "IND_OTH_combined"] = ""  # sheet leaves derived residuals blank
    pdb = pd.DataFrame({"Poll ID": polls["poll_id"], "Status": "Draft", "Election": "NSW 2027",
                        "Pollster": polls["pollster"], "Sponsor": polls["client"],
                        "Fieldwork start": polls["start"], "Fieldwork end": polls["end"],
                        "Publication date": polls["published"], "Sample size": polls["sample"],
                        "ALP": polls["ALP"], "LNP": polls["LNP"], "GRN": polls["GRN"], "ONP": polls["ON"],
                        "IND": polls["IND"], "OTH": polls["OTH"], "IND + OTH combined": polls["IND_OTH_combined"],
                        "Published ALP 2PP (v LNP)": polls["alp_2pp_v_lnp"],
                        "Published ALP 2PP (v ONP)": polls["alp_2pp_v_on"], "Source URL": polls["source"],
                        "Notes": polls["notes"]})
    m = pd.read_csv(D / "NSW_ON_SOURCE_MATRIX.csv")
    pp = pd.read_csv(D / "NSW_PRIMARY_PARAMS.csv")
    mgrid = [["seat_type", "victorian_class", "ALP", "LNP", "GRN", "IND", "OTH", "total"]]
    mgrid += [[r.seat_type, r.victorian_class, r.ALP, r.LNP, r.GRN, r.IND, r.OTH, 1] for r in m.itertuples()]
    mgrid += [[], ["Parameter", "Value", "Source"]] + [[r.Parameter, r.Value, r.Source] for r in pp.itertuples()]
    mgrid += [["Note", "repo snapshot"]]
    return {"LOWER_PRIMARY_INPUTS": grid(lower), "SEAT HELPER": grid(helper),
            "LOWER_SEAT_ADJUSTMENTS": grid(full), "POLL DATABASE": grid(pdb), "LOWER_ON_SOURCE_MATRIX": mgrid,
            "FORECAST PARAMS": grid(pd.read_csv(D / "NSW_FORECAST_PARAMS.csv")),
            "LOWER_CANDIDATE_SPLITS": grid(pd.read_csv(D / "NSW_CANDIDATE_SPLITS.csv")),
            "LOWER_ON_FINAL_PAIR_PRIORS": grid(pd.read_csv(D / "NSW_ON_FINAL_PAIR_PRIORS.csv"))}


class SheetSyncTests(unittest.TestCase):
    def setUp(self):
        self._env = os.environ.pop(ss.OVERLAY_ENV, None)

    def tearDown(self):
        os.environ.pop(ss.OVERLAY_ENV, None)
        if self._env:
            os.environ[ss.OVERLAY_ENV] = self._env

    def test_all_tabs_convert(self):
        out, diags = ss.build_outputs(sheet_like())
        self.assertTrue(all(d["status"] == "sheet" for d in diags), diags)
        self.assertEqual(len(out), 8)

    def test_round_trip_matches_repo(self):
        out, _ = ss.build_outputs(sheet_like())
        pd.testing.assert_frame_equal(out["NSW_PRIMARY_INPUTS.csv"], pd.read_csv(D / "NSW_PRIMARY_INPUTS.csv"),
                                      check_dtype=False)
        a = out["NSW_SEAT_ADJUSTMENTS.csv"].sort_values("district").reset_index(drop=True)
        b = pd.read_csv(D / "NSW_SEAT_ADJUSTMENTS.csv").sort_values("district").reset_index(drop=True)
        cols = ["district", "party", "retiring_incumbent", "first_re_election"]
        pd.testing.assert_frame_equal(a[cols], b[cols], check_dtype=False)
        m = out["NSW_ON_SOURCE_MATRIX.csv"].set_index("seat_type")[ss.MATRIX_PARTIES]
        pd.testing.assert_frame_equal(m, pd.read_csv(D / "NSW_ON_SOURCE_MATRIX.csv").set_index("seat_type")[ss.MATRIX_PARTIES],
                                      check_dtype=False)

    def test_poll_aggregate_unchanged_with_blank_residuals(self):
        from SRC.nsw_polls import aggregate, load_polls
        out, _ = ss.build_outputs(sheet_like())
        with tempfile.TemporaryDirectory() as td:
            out["NSW_POLLS.csv"].to_csv(Path(td) / "p.csv", index=False)
            a = aggregate(load_polls(Path(td) / "p.csv"), date(2026, 12, 6))
        b = aggregate(load_polls(), date(2026, 12, 6))
        self.assertEqual(a["poll_count"], b["poll_count"])
        for k, v in b["values"].items():
            self.assertAlmostEqual(a["values"][k], v, places=9)
        self.assertAlmostEqual(a["ind_share_of_residual"], b["ind_share_of_residual"], places=9)

    def test_bad_tab_falls_back_alone(self):
        tabs = sheet_like()
        tabs["FORECAST PARAMS"] = [["Parameter", "Value"], ["SEED", "abc"]]
        del tabs["LOWER_CANDIDATE_SPLITS"]
        out, diags = ss.build_outputs(tabs)
        st = {d["tab"]: d["status"] for d in diags}
        self.assertEqual(st["FORECAST PARAMS"], "repo CSV")
        self.assertEqual(st["LOWER_CANDIDATE_SPLITS"], "repo CSV")
        self.assertEqual(st["POLL DATABASE"], "sheet")
        self.assertNotIn("NSW_FORECAST_PARAMS.csv", out)

    def test_excluded_status_dropped(self):
        tabs = sheet_like()
        tabs["POLL DATABASE"][1][1] = "Exclude"
        out, _ = ss.build_outputs(tabs)
        self.assertNotIn(tabs["POLL DATABASE"][1][0], set(out["NSW_POLLS.csv"]["poll_id"]))

    def test_matrix_row_must_sum_to_one(self):
        tabs = sheet_like()
        tabs["LOWER_ON_SOURCE_MATRIX"][1][2] = 0.9
        _, diags = ss.build_outputs(tabs)
        self.assertEqual({d["tab"]: d["status"] for d in diags}["LOWER_ON_SOURCE_MATRIX"], "repo CSV")

    def test_sync_overlay_and_model_results(self):
        from SRC.constants import PARTIES
        from SRC.nsw_model import default_targets, run_scenario
        base, _ = run_scenario(default_targets())
        with tempfile.TemporaryDirectory() as td:
            r = ss.sync(out_dir=Path(td), fetch=sheet_like)
            self.assertTrue(r["ok"])
            self.assertEqual(ss.nsw_path("NSW_POLLS.csv"), Path(td) / "NSW_POLLS.csv")
            self.assertEqual(ss.nsw_path("nsw_byelection_primaries.csv").parent, D)
            synced, _ = run_scenario(default_targets())
        self.assertEqual(list(base["winner"]), list(synced["winner"]))
        pd.testing.assert_frame_equal(base[PARTIES], synced[PARTIES])

    def test_fetch_failure_uses_repo(self):
        def boom():
            raise OSError("network down")
        with tempfile.TemporaryDirectory() as td:
            r = ss.sync(out_dir=Path(td), fetch=boom)
            self.assertFalse(r["ok"])
            self.assertEqual(ss.nsw_path("NSW_POLLS.csv").parent, D)


if __name__ == "__main__":
    unittest.main()
