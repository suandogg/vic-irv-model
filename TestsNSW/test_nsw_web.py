import unittest

from SRC.constants import PARTIES
from SRC.nsw_model import default_targets, run_scenario
from SRC.nsw_web import calculate, check_payload, nearest


class NswWebTests(unittest.TestCase):
    def test_rejects_bad_payloads(self):
        t = default_targets()
        with self.assertRaises(ValueError):
            check_payload({"targets": {**t, "ALP": t["ALP"] + 5}, "draws": 0})
        with self.assertRaises(ValueError):
            check_payload({"targets": t, "draws": 201})

    def test_central_matches_run_scenario(self):
        t = default_targets()
        r = calculate({"targets": t, "draws": 0})
        res, _ = run_scenario(t)
        self.assertEqual(len(r["central"]), 93)
        self.assertEqual([x["winner"] for x in r["central"]], list(res["winner"]))
        self.assertNotIn("counts", r)

    def test_forecast_shape(self):
        r = calculate({"targets": default_targets(), "draws": 3})
        self.assertEqual(len(r["counts"]), 3)
        self.assertTrue(all(sum(c[p] for p in PARTIES) == 93 for c in r["counts"]))
        self.assertEqual(len(r["seats"]), 93)
        self.assertEqual(set(r["national_forecast"]["pairs"]), {"alp_lnp", "alp_on"})

    def test_nearest_ties_to_even(self):
        self.assertEqual(nearest([1, 2, 3, 4], .5), 3)
        self.assertEqual(nearest([1, 2, 3], .5), 2)


if __name__ == "__main__":
    unittest.main()
