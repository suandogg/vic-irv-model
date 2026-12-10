import csv
import unittest
from pathlib import Path

from SRC.constants import PARTIES
from SRC.nsw_opv import EXH, BallotEvidence, run_count, run_district

ROOT = Path(__file__).resolve().parents[1]
RESULTS = {r["district"]: r for r in csv.DictReader(open(ROOT / "data/nsw/nsw2023_la_results_by_district.csv"))}


def votes(name):
    r = RESULTS[name]
    f = float(r["formal_votes"])
    return {p: float(r[f"{p}_primary"]) * f for p in PARTIES}


class NswOpvTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.exact = BallotEvidence(shrinkage_k=0)
        cls.default = BallotEvidence()

    def test_evidence_covers_every_ballot(self):
        total = sum(b for d in self.exact.seqs.values() for rows in d.values() for _, b in rows)
        self.assertEqual(total, 4_701_930)

    def test_pooled_matches_published_scenario_table(self):
        ds = self.exact.districts_covering({"GRN", "ALP", "LNP"})
        n, c = self.exact._counts(ds, "GRN", {"ALP", "LNP"})
        self.assertAlmostEqual(c["ALP"] / n, 0.5944, places=4)
        self.assertAlmostEqual(c[EXH] / n, 0.3318, places=4)

    def test_conditional_flows_are_valid_shares(self):
        for origin in PARTIES:
            for holder in ("OTH", "GRN", "ON", "IND"):
                alive = [p for p in ("ALP", "LNP", "GRN", "IND") if p != holder]
                flows, *_ = self.default.conditional_flow("Ballina", origin, holder, alive)
                self.assertAlmostEqual(sum(flows.values()), 1.0, places=9)
                self.assertTrue(all(v >= 0 for v in flows.values()))

    def test_votes_are_conserved(self):
        v = votes("Ballina")
        m = run_count("Ballina", v, self.default)
        self.assertAlmostEqual(sum(m["final_votes"].values()) + m["exhausted"], sum(v.values()), places=6)

    def test_exact_district_evidence_reproduces_official_count(self):
        # Single-candidate-per-category seats: no category merging.
        for name in ("Albury", "Ballina", "Balmain", "Newcastle", "Wollondilly"):
            r = RESULTS[name]
            m = run_count(name, votes(name), self.exact)
            self.assertEqual(m["winner"], r["winner_cat"], name)
            self.assertAlmostEqual(m["winner_pct"], float(r["winner_2cp_share"]), delta=0.002, msg=name)
            self.assertAlmostEqual(m["exhausted"], float(r["final_exhausted"]), delta=50, msg=name)

    def test_forced_pairs_sum_to_one(self):
        m = run_district("Balmain", votes("Balmain"), self.default)
        self.assertAlmostEqual(m["ALP_2PP"] + m["LNP_2PP"], 1.0, places=9)
        self.assertGreater(m["tpp_exhaust_rate"], 0)

    def test_new_category_in_district_uses_pooled_evidence(self):
        v = votes("Albury"); v["ON"] = 5000.0  # ON did not stand in Albury in 2023
        flows, basis, nb_p, nb_d = self.default.conditional_flow("Albury", "ON", "ON", ["ALP", "LNP"])
        self.assertEqual(basis, "pooled")
        self.assertGreater(flows[EXH], 0.5)


if __name__ == "__main__":
    unittest.main()


class OnFinalPairPriorTests(unittest.TestCase):
    def test_prior_blends_split_but_keeps_exhaustion(self):
        from SRC.nsw_model import make_evidence
        pure = BallotEvidence()
        blended = make_evidence(on_prior_weight=0.5)
        # Penrith is Outer Metro; LNP-origin parcel when ALP+ON are the final pair
        f0, *_ = pure.conditional_flow("Penrith", "LNP", "LNP", ["ALP", "ON"])
        f1, basis, *_ = blended.conditional_flow("Penrith", "LNP", "LNP", ["ALP", "ON"])
        self.assertIn("ON final-pair prior", basis)
        self.assertAlmostEqual(f0[EXH], f1[EXH], places=12)
        self.assertAlmostEqual(sum(f1.values()), 1.0, places=12)
        split0 = f0["ON"] / (f0["ON"] + f0["ALP"]); split1 = f1["ON"] / (f1["ON"] + f1["ALP"])
        self.assertAlmostEqual(split1, 0.5 * split0 + 0.5 * 0.63, places=9)

    def test_prior_ignored_outside_final_pairs(self):
        from SRC.nsw_model import make_evidence
        f0, *_ = BallotEvidence().conditional_flow("Penrith", "GRN", "GRN", ["ALP", "LNP"])
        f1, *_ = make_evidence(on_prior_weight=1.0).conditional_flow("Penrith", "GRN", "GRN", ["ALP", "LNP"])
        self.assertEqual(f0, f1)


class SplitCountTests(unittest.TestCase):
    def test_wagga_split_fixes_lib_nat_compression(self):
        from SRC.nsw_opv import run_count_split
        ev = BallotEvidence(shrinkage_k=0)
        r = RESULTS["Wagga Wagga"]
        merged = run_count("Wagga Wagga", votes("Wagga Wagga"), ev)
        # 2023: NAT 7267, LIB 6526 within the Coalition
        split = run_count_split("Wagga Wagga", votes("Wagga Wagga"), ev, {"LNP": [7267 / 13793, 6526 / 13793]})
        off = float(r["winner_2cp_share"])
        self.assertLess(abs(split["winner_pct"] - off), abs(merged["winner_pct"] - off))
        self.assertLess(abs(split["winner_pct"] - off), 0.02)

    def test_split_conserves_votes(self):
        from SRC.nsw_opv import run_count_split
        v = votes("Barwon")
        m = run_count_split("Barwon", v, BallotEvidence(), {"IND": [0.8, 0.2]})
        self.assertAlmostEqual(sum(m["final_votes"].values()) + m["exhausted"], sum(v.values()), places=6)

    def test_single_share_equals_merged(self):
        from SRC.nsw_opv import run_count_split
        ev = BallotEvidence()
        a = run_count("Ballina", votes("Ballina"), ev)
        b = run_count_split("Ballina", votes("Ballina"), ev, {})
        self.assertEqual(a["winner"], b["winner"])
        self.assertAlmostEqual(a["winner_pct"], b["winner_pct"], places=9)
        self.assertAlmostEqual(a["exhausted"], b["exhausted"], places=6)

    def test_enabled_splits_loaded(self):
        import tempfile, pandas as pd
        from SRC.nsw_model import load_splits
        self.assertEqual(load_splits()["Port Stephens"]["LNP"], [0.6, 0.4])
        t = pd.read_csv(ROOT / "data/nsw/NSW_CANDIDATE_SPLITS.csv")
        t["enabled"] = "FALSE"
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False) as fh:
            t.to_csv(fh.name, index=False)
        self.assertNotIn("Port Stephens", load_splits(fh.name))
