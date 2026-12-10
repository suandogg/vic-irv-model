import unittest
from datetime import date

from SRC.nsw_polls import aggregate, load_polls, model_targets


class NswPollTests(unittest.TestCase):
    def test_aggregate_6_dec_2026(self):
        a = aggregate(load_polls(), date(2026, 12, 6))
        v = a["values"]
        self.assertAlmostEqual(sum(v.values()), 100, places=6)
        self.assertEqual(a["poll_count"], 30)
        self.assertAlmostEqual(v["ALP"], 30.78, delta=0.1)
        self.assertAlmostEqual(v["ON"], 25.51, delta=0.1)

    def test_future_polls_excluded(self):
        a = aggregate(load_polls(), date(2026, 1, 1))
        self.assertTrue(all(e <= "2026-01-01" for e in a["weights"]["end"]))

    def test_incomplete_and_unsampled_polls_ineligible(self):
        r = aggregate(load_polls(), date(2026, 12, 6))["review"].set_index("poll_id")
        self.assertFalse(r.loc["nsw27-redbridge-300625", "eligible"])
        self.assertFalse(r.loc["nsw27-spectre-141225", "eligible"])

    def test_model_targets_poll_split(self):
        a = aggregate(load_polls(), date(2026, 12, 6))
        self.assertGreater(a["split_poll_count"], 0)
        t = model_targets(a["values"], a["ind_share_of_residual"])
        self.assertAlmostEqual(sum(t.values()), 100, places=9)
        self.assertAlmostEqual(t["IND"] / (t["IND"] + t["OTH"]), a["ind_share_of_residual"], places=9)

    def test_equal_split_fallback(self):
        t = model_targets(aggregate(load_polls(), date(2026, 12, 6))["values"], None)
        self.assertAlmostEqual(t["IND"], t["OTH"])


if __name__ == "__main__":
    unittest.main()
