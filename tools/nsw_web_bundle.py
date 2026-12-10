"""Build the NSW website model folder from a frozen NSW release.

Writes, into --out:
  model.zip                 traced NSW engine source + frozen inputs + bridge.py (for Pyodide)
  aggregate.json            the saved release in the website calculator's result shape
  election-baselines.json   2023 primaries and final-pair shares by district
  manifest.json             provenance, hashes and the parity check

The bundle reads inputs from the release's own `inputs/` snapshot (via
NSW_SHEET_OVERLAY_DIR), so the browser calculator uses exactly the release's inputs.
Parity: the extracted bundle's central count must reproduce the release's
prism_seats.csv, and a short forecast from the bundle must equal the same forecast
run from the repository.
"""
from __future__ import annotations

import argparse
import builtins
import csv
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PARTIES = ["ALP", "LNP", "GRN", "ON", "IND", "OTH"]

BRIDGE = '''"""Pyodide adapter for the frozen NSW model (no network, no Sheets)."""
import os
os.environ["NSW_SHEET_OVERLAY_DIR"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "inputs")
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from SRC.nsw_web import calculate  # noqa: E402,F401
'''


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def read(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def trace(release: Path):
    """Run one scenario in-process and record every repository file it opens or imports."""
    os.environ["NSW_SHEET_OVERLAY_DIR"] = str(release / "inputs")
    sys.path.insert(0, str(ROOT))
    opened = set()
    real_open = builtins.open

    def spy(file, *a, **k):
        try:
            p = Path(file).resolve()
            if ROOT in p.parents:
                opened.add(p)
        except TypeError:
            pass
        return real_open(file, *a, **k)

    builtins.open = spy
    try:
        from SRC.nsw_web import calculate
        targets = json.loads((release / "manifest.json").read_text())["targets"]
        calculate({"targets": targets, "draws": 2})
    finally:
        builtins.open = real_open
    mods = {Path(m.__file__).resolve() for m in list(sys.modules.values())
            if getattr(m, "__file__", None) and ROOT in Path(m.__file__).resolve().parents}
    return sorted(mods | opened)


def build_zip(release: Path, files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        names = []
        for p in files:
            rel = p.relative_to(ROOT).as_posix()
            if rel.startswith("data/nsw/") or rel.startswith("SRC/") or rel == "SRC/__init__.py":
                info = zipfile.ZipInfo(rel, (2026, 1, 1, 0, 0, 0)); info.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(info, p.read_bytes()); names.append(rel)
        if "SRC/__init__.py" not in names and (ROOT / "SRC/__init__.py").exists():
            info = zipfile.ZipInfo("SRC/__init__.py", (2026, 1, 1, 0, 0, 0))
            z.writestr(info, (ROOT / "SRC/__init__.py").read_bytes()); names.append("SRC/__init__.py")
        for p in sorted((release / "inputs").iterdir()):
            info = zipfile.ZipInfo("inputs/" + p.name, (2026, 1, 1, 0, 0, 0)); info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, p.read_bytes()); names.append("inputs/" + p.name)
        info = zipfile.ZipInfo("bridge.py", (2026, 1, 1, 0, 0, 0))
        z.writestr(info, BRIDGE); names.append("bridge.py")
    return buf.getvalue(), sorted(names)


def aggregate(release: Path):
    m = json.loads((release / "manifest.json").read_text())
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
                        "alp_2pp": c["ALP_2PP"], "alp_on": c["ALP_ON_2CP"],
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
    return {"central": central, "targets": m["targets"], "draws": len(counts),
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


def parity(zip_bytes, release: Path, draws: int):
    """Run the extracted bundle in a clean subprocess; compare with the release and the repo."""
    targets = json.loads((release / "manifest.json").read_text())["targets"]
    code = ("import json,sys;sys.path.insert(0,'.');import bridge;"
            f"r=bridge.calculate({{'targets':{json.dumps(targets)},'draws':{draws}}});"
            "print(json.dumps(r))")
    with tempfile.TemporaryDirectory() as d:
        zipfile.ZipFile(io.BytesIO(zip_bytes)).extractall(d)
        env = {k: v for k, v in os.environ.items() if k != "NSW_SHEET_OVERLAY_DIR"}
        out = subprocess.run([sys.executable, "-I", "-c", code], cwd=d, env=env, capture_output=True, text=True,
                             check=True)
    bundle = json.loads(out.stdout.strip().splitlines()[-1])
    prism = {r["Seat"]: r for r in read(release / "prism_seats.csv")}
    mism = [r["division"] for r in bundle["central"]
            if r["winner"] != prism[r["division"]]["PRISM winner"]
            or r["runner_up"] != prism[r["division"]]["PRISM runner-up"]
            or abs(100 * r["winner_pct"] - float(prism[r["division"]]["PRISM winner vote (%)"])) > 1e-6]
    os.environ["NSW_SHEET_OVERLAY_DIR"] = str(release / "inputs")
    from SRC.nsw_web import calculate
    repo = calculate({"targets": targets, "draws": draws})
    same_draws = bundle.get("counts") == repo.get("counts") and bundle.get("seats") == repo.get("seats")
    return {"central_districts": len(bundle["central"]), "central_mismatches": mism,
            "forecast_draws_compared": draws, "forecast_identical_to_repository": same_draws,
            "passed": not mism and len(bundle["central"]) == 93 and same_draws}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--parity-draws", type=int, default=10)
    a = ap.parse_args()
    release, out = Path(a.release).resolve(), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    files = trace(release)
    zip_bytes, names = build_zip(release, files)
    check = parity(zip_bytes, release, a.parity_draws)
    if not check["passed"]:
        raise SystemExit(f"Parity failed: {check}")
    m = json.loads((release / "manifest.json").read_text())
    (out / "model.zip").write_bytes(zip_bytes)
    agg = aggregate(release)
    (out / "aggregate.json").write_text(json.dumps(agg, separators=(",", ":")) + "\n")
    (out / "election-baselines.json").write_text(json.dumps(baselines(release), indent=1) + "\n")
    manifest = {"release_id": release.name, "model_commit": m.get("model_commit"), "model_dirty": m.get("model_dirty"),
                "engine_hash": m.get("engine_hash"), "model_zip_sha256": sha(zip_bytes), "model_zip_files": names,
                "targets": m["targets"], "simulations": m["settings"]["SIMULATIONS"],
                "polling_origin": m.get("polling_origin"), "status": m.get("status"), "label": m.get("label"),
                "max_browser_draws": 200, "pyodide": "0.29.2", "parity": check,
                "release_manifest_sha256": sha((release / "manifest.json").read_bytes())}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps({"zip_bytes": len(zip_bytes), "files": len(names), "parity": check}, indent=1))


if __name__ == "__main__":
    main()
