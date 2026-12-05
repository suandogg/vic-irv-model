"""Read-only refresh of NSW app inputs from the NSW testing-lab Sheet.

Reads SEAT HELPER (A:K) and rewrites data/nsw/nsw_seat_helper_snapshot.csv,
then rebuilds NSW_PRIMARY_INPUTS.csv. Never writes to the Sheet. Uses the same
service-account credentials.json convention as sync_from_sheets.py; the
service account needs view access to the NSW sheet.
"""
import csv
import os

import gspread
from google.oauth2.service_account import Credentials

NSW_SHEET_ID = "1Te3Z83JjV3MxXvWZvH0OQ-2tWqcPwNPnhwSJLJdfang"
ROOT = os.path.dirname(os.path.abspath(__file__))
CREDENTIALS_FILE = os.path.join(ROOT, "credentials.json")
SCOPES = ["https://www.googleapis.com/auth/spreadsheets.readonly"]
CAT = {"LIB": "LNP", "NAT": "LNP"}


def main():
    gc = gspread.authorize(Credentials.from_service_account_file(CREDENTIALS_FILE, scopes=SCOPES))
    values = gc.open_by_key(NSW_SHEET_ID).worksheet("SEAT HELPER").get("A1:K94")
    head, rows = values[0], values[1:]
    idx = {h: i for i, h in enumerate(head)}
    out = os.path.join(ROOT, "data", "nsw", "nsw_seat_helper_snapshot.csv")
    with open(out, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["district", "region", "seat_type", "current_party", "held_by", "retiring_2027"])
        for r in rows:
            party = r[idx["current_party"]]
            w.writerow([r[idx["district"]], r[idx["region"]], r[idx["seat_type"]], party,
                        CAT.get(party, party), r[idx["retiring_2027"]].upper() == "TRUE"])
    import runpy
    runpy.run_path(os.path.join(ROOT, "tools", "nsw_build_inputs.py"), run_name="__main__")
    print(f"Refreshed {len(rows)} seats from SEAT HELPER (read-only).")


if __name__ == "__main__":
    main()
