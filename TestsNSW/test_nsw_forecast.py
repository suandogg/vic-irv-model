import unittest

from SRC.constants import PARTIES
from SRC.nsw_forecast import load_settings, simulate, summarise
from SRC.nsw_model import default_targets, run_scenario
from SRC.nsw_opv import BallotEvidence


class NswForecastTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ev = BallotEvidence()

    def test_reproducible_with_seed(self):
        a, _ = simulate(default_targets(), n=5, seed=7, evidence=self.ev)
        b, _ = simulate(default_targets(), n=5, seed=7, evidence=self.ev)
        self.assertTrue(a.equals(b))

    def test_every_draw_fills_93_seats(self):
        d, s = simulate(default_targets(), n=5, seed=1, evidence=self.ev)
        self.assertTrue((d[PARTIES].sum(axis=1) == 93).all())
        self.assertEqual(len(s), 5 * 93)

    def test_zero_uncertainty_matches_central_count(self):
        settings = {k: (0.0 if ("SD" in k) else v) for k, v in load_settings().items()}
        d, s = simulate(default_targets(), settings, n=2, seed=3, evidence=self.ev)
        central, _ = run_scenario(default_targets(), evidence=self.ev)
        want = central["winner"].value_counts().reindex(PARTIES, fill_value=0)
        for p in PARTIES:
            self.assertEqual(int(d[p].iloc[0]), int(want[p]))

    def test_summary_probabilities(self):
        d, s = simulate(default_targets(), n=10, seed=2, evidence=self.ev)
        party, events, seat = summarise(d, s)
        self.assertEqual(len(seat), 93)
        self.assertTrue(((seat[PARTIES].sum(axis=1) - 1).abs() < 1e-9).all())
        hung = float(events.set_index("event").loc["Hung parliament", "probability"])
        maj = float(events.set_index("event").loc["Any single-party majority", "probability"])
        self.assertAlmostEqual(hung + maj, 1.0)

    def test_small_party_zero_draw_is_handled(self):
        settings = load_settings(); settings["STATEWIDE_SD_ON_PP"] = 8.0
        d, _ = simulate(default_targets(), settings, n=10, seed=11, evidence=self.ev)
        self.assertEqual(len(d), 10)


if __name__ == "__main__":
    unittest.main()
