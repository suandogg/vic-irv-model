"""Runtime entry point compiled into the NSW central-count archive."""
import json
from pathlib import Path

from SRC import nsw_browser_columns as pd

from SRC.constants import PARTIES
from SRC.nsw_opv import district_key
from SRC.nsw_web import central, check_payload

ROOT = Path(__file__).resolve().parent
TABLES = json.loads((ROOT / "projection.json").read_bytes())
INPUTS = pd.DataFrame(TABLES["districts"])
ADJUSTMENTS = pd.DataFrame(TABLES["adjustments"])


class PreferenceFlows:
    def __init__(self):
        self.table = json.loads((ROOT / "preferences.json").read_bytes())

    def conditional_flow(self, district, origin, holder, alive_after):
        destinations = sorted(alive_after)
        key = "+".join((origin, holder, *destinations))
        shares = dict(zip([*destinations, "EXH"], self.table[district_key(district)][key], strict=True))
        return {party: shares[party] for party in [*sorted(alive_after, key=PARTIES.index), "EXH"]}, "", 0, 0


def calculate(payload):
    if payload.get("draws", 0) != 0:
        raise ValueError("Only a central count is available.")
    targets, draws = check_payload(payload)
    rows, statewide = central(targets)
    return {"central": rows, "targets": targets, "draws": draws, "national": statewide}
