import unittest
from pathlib import Path

import pandas as pd

from SRC.constants import PARTIES
from SRC.nsw_model import default_targets, load_inputs, project_primaries, run_scenario, statewide_summary

ROOT = Path(__file__).resolve().parents[1]


class NswModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res, cls.ev = run_scenario(default_targets())

    def test_inputs_complete(self):
        inp = load_inputs()
        self.assertEqual(len(inp), 93)
        self.assertFalse(inp.isna().any().any())

    def test_primaries_calibrate_to_seat_mean(self):
        t = default_targets()
        seats = project_primaries(load_inputs(), t)
        tot = sum(t.values())
        for p in PARTIES:
            self.assertAlmostEqual(seats[p].mean(), t[p] / tot, places=9)

    def test_default_targets_reproduce_2023_winners(self):
        # 2023 replay: no 2027 seat adjustments or by-election blending.
        act = pd.read_csv(ROOT / "data/nsw/nsw2023_la_results_by_district.csv")
        # The replay needs the 2023 geography itself: 2023-only leans (NSW-D17 keeps them for this).
        import SRC.nsw_model as nsw_model
        original = nsw_model.load_inputs
        nsw_model.load_inputs = lambda: original("NSW_PRIMARY_INPUTS_2023_ONLY.csv")
        try:
            replay, _ = run_scenario(default_targets(), evidence=self.ev, use_adjustments=False, byelection_weight=0)
        finally:
            nsw_model.load_inputs = original
        m = replay.merge(act[["district", "winner_cat"]], on="district")
        self.assertGreaterEqual(int((m.winner == m.winner_cat).sum()), 92)

    def test_leans_blend_2023_and_2019_notional_75_25(self):
        new = load_inputs().set_index("district")
        only23 = load_inputs("NSW_PRIMARY_INPUTS_2023_ONLY.csv").set_index("district")
        n19 = pd.read_csv(ROOT / "data/nsw/nsw2019_notional_fp_2021_boundaries.psv", sep="|").set_index("district")
        n19["LNP"] = n19.LIB + n19.NAT
        for p in ["ALP", "LNP", "GRN"]:
            lean19 = n19[p] / 100 - (n19[p] / 100).mean()
            expected = 0.75 * only23[f"{p}_pvi"] + 0.25 * lean19.reindex(only23.index)
            self.assertLess(float((new[f"{p}_pvi"] - expected).abs().max()), 2e-6)
        for p in ["IND", "OTH"]:
            self.assertTrue(new[f"{p}_pvi"].equals(only23[f"{p}_pvi"]))

    def test_summary_seats_total_93(self):
        self.assertEqual(sum(statewide_summary(self.res)["seats"].values()), 93)

    def test_higher_alp_target_does_not_reduce_alp_seats(self):
        t = default_targets(); base = statewide_summary(self.res)["seats"]["ALP"]
        t["ALP"] += 3; t["LNP"] -= 3
        hi, _ = run_scenario(t, evidence=self.ev)
        self.assertGreaterEqual(statewide_summary(hi)["seats"]["ALP"], base)


class NswAppSmokeTest(unittest.TestCase):
    def test_app_runs(self):
        from streamlit.testing.v1 import AppTest
        at = AppTest.from_file(str(ROOT / "nsw_app.py"), default_timeout=120).run()
        self.assertEqual(len(at.exception), 0, [e.value for e in at.exception])
        self.assertTrue(any("ALP seats" in m.label for m in at.metric))


if __name__ == "__main__":
    unittest.main()


class NswAdjustmentTests(unittest.TestCase):
    def test_adjustment_table(self):
        from SRC.nsw_model import load_adjustments
        a = load_adjustments()
        self.assertEqual(int(a["retiring_incumbent"].sum()), 12)
        self.assertEqual(int(a["first_re_election"].sum()), 28)
        self.assertFalse((a["retiring_incumbent"] & a["first_re_election"]).any())

    def test_adjusted_primaries_still_calibrated(self):
        from SRC.nsw_model import load_adjustments
        t = default_targets(); tot = sum(t.values())
        seats, diag = project_primaries(load_inputs(), t, adjustments=load_adjustments(), return_diagnostics=True)
        self.assertEqual(len(diag), 40)
        for p in PARTIES:
            self.assertAlmostEqual(seats[p].mean(), t[p] / tot, places=6)

    def test_zero_effects_match_unadjusted(self):
        from SRC.nsw_model import load_adjustments
        t = default_targets()
        a = project_primaries(load_inputs(), t, adjustments=load_adjustments(), retirement_pp=0, sophomore_pp=0)
        b = project_primaries(load_inputs(), t)
        self.assertLess(float((a[PARTIES] - b[PARTIES]).abs().max().max()), 1e-9)


class NswByElectionTests(unittest.TestCase):
    def test_zero_weight_leaves_inputs_unchanged(self):
        from SRC.nsw_model import apply_byelection_blend
        inp = load_inputs()
        self.assertTrue(apply_byelection_blend(inp, 0).equals(inp))

    def test_full_weight_matches_rescaled_byelection_for_common_parties(self):
        from SRC.nsw_model import apply_byelection_blend, load_byelections
        inp = load_inputs(); out = apply_byelection_blend(inp, 1.0)
        by = load_byelections(); row = out[out.district == "Pittwater"].iloc[0]
        r23 = inp[inp.district == "Pittwater"].iloc[0]
        common = ["LNP", "IND", "OTH"]
        scale = sum(r23[f"{p}_2023"] for p in common)
        ind_by = float(by[(by.district == "Pittwater") & (by.category == "IND")].share.iloc[0])
        self.assertAlmostEqual(row["IND_pvi"] + inp["IND_2023"].mean(), ind_by * scale, places=6)  # PVIs are stored to 6 dp; the blend now adds to the stored PVI
        # ALP and GRN did not stand at the by-election: unchanged
        self.assertEqual(row["ALP_pvi"], r23["ALP_pvi"])
        self.assertEqual(row["GRN_pvi"], r23["GRN_pvi"])

    def test_other_seats_untouched(self):
        from SRC.nsw_model import apply_byelection_blend
        inp = load_inputs(); out = apply_byelection_blend(inp, 0.5)
        mask = ~inp.district.isin(["Kiama", "Pittwater"])
        self.assertTrue(out[mask].equals(inp[mask]))

    def test_default_holders_retained(self):
        res, _ = run_scenario(default_targets())
        w = dict(zip(res.district, res.winner))
        self.assertEqual(w["Kiama"], "ALP"); self.assertEqual(w["Pittwater"], "IND")


class NswOnDonorTests(unittest.TestCase):
    def test_matrix_rows_sum_to_one(self):
        from SRC.nsw_model import load_on_source_matrix
        m = load_on_source_matrix()
        self.assertEqual(set(m), set(load_inputs()["seat_type"]))
        for row in m.values():
            self.assertAlmostEqual(sum(row.values()), 1.0, places=9)

    def test_donor_geography_preserves_targets(self):
        t = {"ALP": 30, "LNP": 23.4, "GRN": 13.7, "ON": 24.4, "IND": 4.25, "OTH": 4.25}
        seats = project_primaries(load_inputs(), t, on_donor_strength=0.35)
        tot = sum(t.values())
        for p in PARTIES:
            self.assertAlmostEqual(seats[p].mean(), t[p] / tot, places=6)

    def test_zero_strength_is_proportional(self):
        t = default_targets()
        # Compare like with like: the raw builder applies no Greens persistence.
        a = project_primaries(load_inputs(), t, on_donor_strength=0, grn_persistence=1.0)
        from SRC.legacy_primary_model import build_corrected_primary_table
        from SRC.nsw_model import DEFAULT_ON_ALPHA
        b = build_corrected_primary_table(load_inputs(), t, on_alpha=DEFAULT_ON_ALPHA)
        self.assertLess(float((a[PARTIES] - b[PARTIES]).abs().max().max()), 1e-12)
