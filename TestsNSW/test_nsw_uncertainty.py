import unittest
import numpy as np
from SRC.constants import PARTIES
from SRC.nsw_forecast import draw_targets_nsw, load_settings, perturb_nsw
from SRC.nsw_model import default_targets, load_inputs, project_primaries


class NswD18UncertaintyTests(unittest.TestCase):
    def test_alp_lnp_errors_are_anticorrelated_and_gap_sd_near_3_8(self):
        # A scenario with One Nation well above zero: at the 2023 means (ON 1.8) the simplex floor on ON
        # redistributes mass across parties and masks the ALP-LNP correlation.
        s = load_settings(); rng = np.random.default_rng(1); t = dict(ALP=34, LNP=30, GRN=11, ON=13, IND=6, OTH=6)
        draws = [draw_targets_nsw(t, s, rng) for _ in range(20000)]
        d = np.array([[x["ALP"], x["LNP"]] for x in draws])
        self.assertLess(np.corrcoef(d.T)[0, 1], -0.3)
        self.assertAlmostEqual(float(np.std(d[:, 0] - d[:, 1])), 3.8, delta=0.4)

    def test_local_noise_keeps_seat_and_statewide_totals(self):
        s = load_settings(); seats = project_primaries(load_inputs(), default_targets(), 0.8)
        out = perturb_nsw(seats, s, np.random.default_rng(2))
        np.testing.assert_allclose(out[PARTIES].sum(axis=1), seats[PARTIES].sum(axis=1), atol=1e-9)
        np.testing.assert_allclose(out[PARTIES].sum(axis=0), seats[PARTIES].sum(axis=0), atol=1e-8)

    def test_without_d18_keys_falls_back_to_victorian_draw(self):
        s = {k: v for k, v in load_settings().items() if not k.startswith(("SEATTYPE_", "SEAT_SD_", "STATEWIDE_ALP_LNP", "STATEWIDE_TAIL"))}
        t = default_targets()
        self.assertEqual(draw_targets_nsw(t, s, np.random.default_rng(3)).keys(), t.keys())


if __name__ == "__main__":
    unittest.main()
