"""Build the NSW browser calculator and saved forecast from a frozen release."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import random
import subprocess
import sys
import tempfile
import zipfile
from datetime import date
from pathlib import Path

from nsw_browser_bundle import PYODIDE, PYTHON, build_browser_zip

ROOT = Path(__file__).resolve().parents[1]
PARTIES = ["ALP", "LNP", "GRN", "ON", "IND", "OTH"]

def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def read(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def aggregate(release: Path):
    from SRC.nsw_polls import aggregate as aggregate_polls, load_polls, model_targets

    m = json.loads((release / "manifest.json").read_text())
    poll_result = aggregate_polls(load_polls(release / "inputs" / "NSW_POLLS.csv"),
                                  date.fromisoformat(m["polling_origin"]["as_of"]))
    exact = model_targets(poll_result["values"], poll_result["ind_share_of_residual"])
    if {party: round(float(value), 6) for party, value in exact.items()} != m["targets"]:
        raise ValueError("Frozen poll inputs do not reproduce the release targets.")
    vd = json.loads((release / "seat-vote-details.json").read_text())["central_counts"]
    inputs = {r["district"]: r for r in read(release / "inputs" / "NSW_PRIMARY_INPUTS.csv")} \
        if (release / "inputs" / "NSW_PRIMARY_INPUTS.csv").exists() else \
        {r["district"]: r for r in read(ROOT / "data/nsw/NSW_PRIMARY_INPUTS.csv")}
    from SRC.nsw_opv import district_key
    central = []
    for name in sorted(vd):
        c, i = vd[name], inputs[name]
        central.append({"division": name, "division_key": district_key(name), "region": i["region"],
                        "seat_type": i["seat_type"], "held_by": i["held_by"], "winner": c["winner"],
                        "runner_up": c["runner_up"], "winner_pct": c["winner_pct"], "exhaust_rate": c["exhaust_rate"],
                        "three_candidate": c["three_candidate"], "alp_2pp": c["ALP_2PP"], "alp_on": c["ALP_ON_2CP"],
                        **{p: c["primary"][p] / 100 for p in PARTIES}})
    sw = json.loads((release / "statewide.json").read_text())
    w = {r["Seat"]: float(r["Formal vote weight"]) for r in read(release / "prism_seats.csv")}
    exh = sum(vd[k]["exhaust_rate"] * w[k] for k in vd) / sum(w.values())
    seats = [{"division_key": district_key(r["Seat"]), **{p + " win %": float(r[p + " win (%)"]) for p in PARTIES}}
             for r in read(release / "seats.csv")]
    counts = [{p: int(r[p]) for p in PARTIES} for r in read(release / "draws.csv")]
    fc = sw["forecast"]
    pairs = {k: {party: {q: v[party][q] for q in ("lower", "q25", "median", "q75", "upper")} for party in v}
             for k, v in fc["pairs"].items()}
    return {"central": central, "targets": m["targets"], "calculator_targets": exact, "draws": len(counts),
            "national": {"alp_lnp": sw["prism"]["alp_lnp"]["ALP"] / 100, "alp_on": sw["prism"]["alp_on"]["ALP"] / 100,
                         "exhaust_rate": exh},
            "national_forecast": {"draw_count": fc["draw_count"], "pairs": pairs},
            "seats": seats, "counts": counts}


def baselines(release: Path):
    src = release / "inputs" / "nsw2023_la_results_by_district.csv"
    if not src.exists():
        src = ROOT / "data/nsw/nsw2023_la_results_by_district.csv"
    seats = {}
    for r in read(src):
        win = 100 * float(r["winner_2cp_share"])
        seats[r["district"]] = {"primary": {p: 100 * float(r[f"{p}_primary"]) for p in PARTIES},
                                "tcp": {r["winner_cat"]: win, r["runner_up_cat"]: 100 - win}}
    return {"year": 2023, "seats": seats}


def equal_results(actual, expected):
    if isinstance(expected, float):
        return math.isclose(actual, expected, rel_tol=0, abs_tol=1e-12)
    if isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(
            equal_results(actual[key], value) for key, value in expected.items()
        )
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(
            equal_results(left, right) for left, right in zip(actual, expected)
        )
    return actual == expected


def parity(zip_bytes, release: Path, saved):
    """Verify all district and statewide results, including frozen release output."""
    targets = saved["calculator_targets"]
    rng = random.Random(2027)
    scenarios = [targets, dict(zip(PARTIES, [35, 28, 9, 21.29, 4, 2.71])),
                 dict(zip(PARTIES, [38, 33, 12, 1, 9, 7]))]
    for _ in range(6):
        weights = [rng.uniform(a, b) for a, b in ((28, 45), (20, 42), (7, 16),
                                                   (3, 26), (4, 13), (2, 9))]
        scenarios.append(dict(zip(PARTIES, [100 * weight / sum(weights) for weight in weights])))
    # Preserve the earlier stress cases and add the exact hash-seed regression cases.
    rng = random.Random(20270313)
    for _ in range(20):
        weights = [rng.uniform(.55, 1.45) * targets[p] for p in PARTIES]
        scenarios.append(dict(zip(PARTIES, [100 * x / sum(weights) for x in weights])))
    code = """import json, sys
sys.path.insert(0, '.')
import bridge
try:
    bridge.calculate({"draws": 1})
except ValueError:
    pass
else:
    raise AssertionError("Browser bundle accepted simulations")
print(json.dumps([bridge.calculate({"targets": targets}) for targets in json.load(sys.stdin)]))
"""
    with tempfile.TemporaryDirectory() as directory:
        zipfile.ZipFile(io.BytesIO(zip_bytes)).extractall(directory)
        result = subprocess.run(
            [sys.executable, "-I", "-c", code], cwd=directory, input=json.dumps(scenarios),
            capture_output=True, text=True,
        )
        if result.returncode:
            raise RuntimeError(result.stderr)
    output = json.loads(result.stdout)
    from SRC.nsw_web import calculate

    differences = [i for i, (actual, scenario) in enumerate(zip(output, scenarios, strict=True))
                   if actual != calculate({"targets": scenario})]
    default = {row["division"]: row for row in output[0]["central"]}
    prism = {row["Seat"]: row for row in read(release / "prism_seats.csv")}
    mismatches = sorted(default.keys() ^ prism.keys())
    mismatches += [
        name for name in sorted(default.keys() & prism.keys())
        if default[name]["winner"] != prism[name]["PRISM winner"]
        or default[name]["runner_up"] != prism[name]["PRISM runner-up"]
        or abs(100 * default[name]["winner_pct"] - float(prism[name]["PRISM winner vote (%)"])) > 1e-6
    ]
    saved_ok = (len(saved["counts"]) == saved["national_forecast"]["draw_count"]
                == len(read(release / "draws.csv"))
                and all(sum(draw.values()) == 93 for draw in saved["counts"])
                and len(saved["seats"]) == 93
                and equal_results(output[0]["central"], saved["central"])
                and equal_results(output[0]["national"], saved["national"]))
    return {"central_districts": len(default), "central_mismatches": mismatches,
            "scenarios_compared": len(scenarios), "scenario_mismatches": differences,
            "saved_forecast_checked": saved_ok,
            "passed": len(default) == 93 and not mismatches and not differences and saved_ok}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    release, out = Path(a.release).resolve(), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    m = json.loads((release / "manifest.json").read_text())
    for name, record in m["input_hashes"].items():
        if sha((release / "inputs" / name).read_bytes()) != record["sha256"]:
            raise SystemExit(f"Frozen NSW input checksum mismatch: {name}")
    for name, expected in m["files"].items():
        if sha((release / name).read_bytes()) != expected:
            raise SystemExit(f"Frozen NSW output checksum mismatch: {name}")
    os.environ["NSW_SHEET_OVERLAY_DIR"] = str(release / "inputs")
    sys.path.insert(0, str(ROOT))
    zip_bytes, names = build_browser_zip(ROOT)
    agg = aggregate(release)
    check = parity(zip_bytes, release, agg)
    if not check["passed"]:
        raise SystemExit(f"Parity failed: {check}")
    (out / "model.zip").write_bytes(zip_bytes)
    (out / "aggregate.json").write_text(json.dumps(agg, separators=(",", ":")) + "\n")
    (out / "election-baselines.json").write_text(json.dumps(baselines(release), indent=1) + "\n")
    manifest = {"browser_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
                "browser_packages": ["numpy"], "release_id": release.name, "model_commit": m.get("model_commit"), "model_dirty": m.get("model_dirty"),
                "engine_hash": m.get("engine_hash"), "model_zip_sha256": sha(zip_bytes), "model_zip_files": names,
                "targets": m["targets"], "simulations": m["settings"]["SIMULATIONS"],
                "polling_origin": m.get("polling_origin"), "status": m.get("status"), "label": m.get("label"),
                "max_browser_draws": 0, "pyodide": PYODIDE, "python": list(PYTHON), "parity": check,
                "release_manifest_sha256": sha((release / "manifest.json").read_bytes())}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps({"zip_bytes": len(zip_bytes), "files": len(names), "parity": check}, indent=1))


if __name__ == "__main__":
    main()
