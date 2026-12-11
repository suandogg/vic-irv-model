"""Exercise the full native count in independent interpreters, including split seats."""
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import unittest

from SRC.constants import PARTIES

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = [30.78386271039122, 23.17699237848117, 12.016784507163468,
           25.508345350971318, 5.871768932365622, 2.6422461206272074]


def cases():
    rng = random.Random(20270313)
    yield dict(zip(PARTIES, DEFAULT))
    for _ in range(20):
        weights = [rng.uniform(.55, 1.45) * x for x in DEFAULT]
        yield dict(zip(PARTIES, [100 * x / sum(weights) for x in weights]))


class Determinism(unittest.TestCase):
    def test_hash_seeds(self):
        code = """
import json, sys
from SRC.nsw_web import calculate
for targets in json.load(sys.stdin):
    result = calculate({'targets': targets, 'draws': 0})
    assert len(result['central']) == 93
    print(json.dumps(result, allow_nan=False, sort_keys=True))
"""
        outputs = [subprocess.check_output(
            [sys.executable, '-B', '-c', code], cwd=ROOT,
            input=json.dumps(list(cases())).encode(),
            env=dict(os.environ, PYTHONHASHSEED=str(seed))
        ) for seed in (0, 1, 314159)]
        self.assertEqual(len(outputs[0].splitlines()), 21)
        self.assertTrue(outputs[0] == outputs[1] == outputs[2])
