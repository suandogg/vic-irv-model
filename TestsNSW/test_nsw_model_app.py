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
        act = pd.read_csv(ROOT / "data/nsw/nsw2023_la_results_by_district.csv")
        m = self.res.merge(act[["district", "winner_cat"]], on="district")
        self.assertGreaterEqual(int((m.winner == m.winner_cat).sum()), 92)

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
