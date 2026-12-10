"""Read-only sync of NSW app inputs from the NSW testing sheet.

The hosted app reads its editable inputs from the Google Sheet rather than
the committed CSVs.  At app start (and on "Refresh from Google Sheet") the
tabs below are read in one batch request, converted to the repo CSV schema
and written to an overlay directory.  `nsw_path(name)` (used by every NSW
loader) prefers an overlay file when one exists and falls back to the repo
copy in data/nsw otherwise, so each tab falls back on its own: a missing tab,
a failed conversion or no credentials leaves the committed CSV in use.

Never writes to the sheet.  Credentials follow the Victorian convention
(`SRC.live_sheet_sync.resolve_credentials`: Streamlit secret
`gcp_service_account`, env var, or a local credentials.json); the service
account needs view access to the NSW sheet.  Diagnostics never echo
credentials or API payloads (`safe_sync_error`).

Historical evidence stays in the repo: 2023 ballot sequences and results,
by-election primaries, members first elected, sibling transfers, default
targets (2023 seat means).
"""
from __future__ import annotations

import math
import os
import re
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
REPO_DATA = ROOT / "data" / "nsw"
DEFAULT_NSW_SHEET_ID = "1Te3Z83JjV3MxXvWZvH0OQ-2tWqcPwNPnhwSJLJdfang"
OVERLAY_ENV = "NSW_SHEET_OVERLAY_DIR"
CAT = {"LIB": "LNP", "NAT": "LNP", "LNP": "LNP", "ONP": "ON"}
TRUE = {"TRUE", "1", "YES", "Y", "ON"}
# POLL DATABASE statuses that keep a row out of the aggregate.  Every other
# status (currently all rows are "Draft") is passed through; the aggregate's
# own eligibility rules then apply, as for the repo CSV.
EXCLUDED_POLL_STATUSES = {"EXCLUDE", "EXCLUDED", "REJECTED", "SUPERSEDED", "DUPLICATE", "WITHDRAWN"}


def overlay_dir() -> Path | None:
    v = os.environ.get(OVERLAY_ENV)
    return Path(v) if v else None


def nsw_path(name: str) -> Path:
    """Overlay copy of an NSW input if the sheet sync wrote one, else the repo copy."""
    od = overlay_dir()
    if od is not None and (od / name).is_file():
        return od / name
    return REPO_DATA / name


# ---------------------------------------------------------------- helpers
def _grid(values) -> list[list[str]]:
    rows = [["" if c is None else (("TRUE" if c else "FALSE") if isinstance(c, bool) else str(c)).strip()
             for c in r] for r in (values or [])]
    width = max((len(r) for r in rows), default=0)
    return [r + [""] * (width - len(r)) for r in rows]


def _table(values, required: list[str]) -> pd.DataFrame:
    g = _grid(values)
    if not g:
        raise ValueError("tab is empty")
    head = g[0]
    missing = [c for c in required if c not in head]
    if missing:
        raise ValueError(f"missing columns: {missing}")
    df = pd.DataFrame(g[1:], columns=head)
    df = df.loc[:, [c for c in dict.fromkeys(head) if c]]
    return df[df.apply(lambda r: any(str(x).strip() for x in r), axis=1)].reset_index(drop=True)


def _num(v, field: str) -> float:
    s = str(v).strip().replace(",", "")
    if s.endswith("%"):
        s = s[:-1]
    x = float(s)
    if not math.isfinite(x):
        raise ValueError(f"{field}: not finite")
    return x


def _bool(v) -> bool:
    return str(v).strip().upper() in TRUE


def _iso(v) -> str:
    s = str(v).strip()
    if not s:
        return ""
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d/%m/%y", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    if re.fullmatch(r"\d+(\.\d+)?", s):  # Sheets serial date
        return (date(1899, 12, 30) + pd.Timedelta(days=int(float(s)))).isoformat()
    raise ValueError(f"unrecognised date {s!r}")


# ------------------------------------------------------------- converters
def convert_primary_inputs(lower_values, helper_values, base: pd.DataFrame) -> pd.DataFrame:
    """NSW_PRIMARY_INPUTS.csv: region, seat type, holder, PVIs and ON strength from
    LOWER_PRIMARY_INPUTS; current party and retiring flag from SEAT HELPER.  2023
    results and formal votes stay from the repo file."""
    pvi = ["ALP_pvi", "LNP_pvi", "GRN_pvi", "IND_pvi", "OTH_pvi"]
    lo = _table(lower_values, ["district", "region", "seat_type", "held_by", *pvi, "ON_strength"])
    out = base.copy().set_index("district")
    lo = lo.set_index("district")
    if set(lo.index) != set(out.index):
        raise ValueError(f"LOWER_PRIMARY_INPUTS districts differ from the 93 seats "
                         f"(missing {sorted(set(out.index) - set(lo.index))[:3]}, extra {sorted(set(lo.index) - set(out.index))[:3]})")
    for c in ("region", "seat_type", "held_by"):
        out[c] = lo[c].reindex(out.index)
    for c in pvi + ["ON_strength"]:
        out[c] = [_num(v, c) for v in lo[c].reindex(out.index)]
    if helper_values is not None:
        h = _table(helper_values, ["district", "current_party", "retiring_2027"]).set_index("district")
        if set(h.index) != set(out.index):
            raise ValueError("SEAT HELPER districts differ from the 93 seats")
        out["current_party"] = h["current_party"].reindex(out.index)
        out["retiring_2027"] = [_bool(v) for v in h["retiring_2027"].reindex(out.index)]
    bad = sorted(set(out["held_by"]) - {"ALP", "LNP", "GRN", "IND", "ON", "OTH"})
    if bad:
        raise ValueError(f"unexpected held_by values {bad}")
    return out.reset_index()[base.columns]


ADJ_COLUMNS = ["district", "party", "retiring_incumbent", "first_re_election", "retirement_penalty_pp",
               "sophomore_bonus_pp", "candidate_strength_pp", "manual_adjustment_pp", "enabled", "notes"]


def convert_adjustments(values, districts: set[str]) -> pd.DataFrame:
    """NSW_SEAT_ADJUSTMENTS.csv.  LIB/NAT -> LNP; rows with no flag and no
    numeric effect are dropped (they change nothing)."""
    t = _table(values, ADJ_COLUMNS[:-1])
    if "notes" not in t.columns:
        t["notes"] = ""
    unknown = sorted(set(t["district"]) - districts)
    if unknown:
        raise ValueError(f"unknown districts {unknown[:3]}")
    rows = []
    for r in t.to_dict("records"):
        nums = {c: ("" if str(r[c]).strip() == "" else _num(r[c], c)) for c in ADJ_COLUMNS[4:8]}
        ret, soph = _bool(r["retiring_incumbent"]), _bool(r["first_re_election"])
        if not (ret or soph or any(v != "" for v in nums.values())):
            continue
        party = str(r["party"]).strip().upper()
        rows.append({"district": r["district"], "party": CAT.get(party, party), "retiring_incumbent": ret,
                     "first_re_election": soph, **nums,
                     "enabled": True if str(r["enabled"]).strip() == "" else _bool(r["enabled"]),
                     "notes": r["notes"]})
    return pd.DataFrame(rows, columns=ADJ_COLUMNS)


POLL_COLUMNS = ["poll_id", "pollster", "client", "start", "end", "published", "sample", "ALP", "LNP", "GRN",
                "ON", "IND", "OTH", "IND_OTH_combined", "alp_2pp_v_lnp", "alp_2pp_v_on", "on_prompted",
                "source", "notes"]
_POLL_MAP = {"Poll ID": "poll_id", "Pollster": "pollster", "Sponsor": "client", "Fieldwork start": "start",
             "Fieldwork end": "end", "Publication date": "published", "Sample size": "sample", "ALP": "ALP",
             "LNP": "LNP", "GRN": "GRN", "ONP": "ON", "IND": "IND", "OTH": "OTH",
             "IND + OTH combined": "IND_OTH_combined", "Published ALP 2PP (v LNP)": "alp_2pp_v_lnp",
             "Published ALP 2PP (v ONP)": "alp_2pp_v_on", "Source URL": "source", "Notes": "notes"}


def convert_polls(values) -> pd.DataFrame:
    """NSW_POLLS.csv from POLL DATABASE.  Blank IND/OTH stays blank: the aggregate
    derives the residual as 100 minus the reported parties (decision 8 Dec 2026)."""
    t = _table(values, list(_POLL_MAP) + ["Status", "Election"])
    keep = t[~t["Status"].str.upper().isin(EXCLUDED_POLL_STATUSES)
             & t["Election"].str.upper().str.contains("NSW", na=False)]
    rows = []
    for r in keep.to_dict("records"):
        o = {}
        for src, dst in _POLL_MAP.items():
            v = r.get(src, "")
            if dst in ("start", "end", "published"):
                o[dst] = _iso(v)
            elif dst in ("sample", "ALP", "LNP", "GRN", "ON", "IND", "OTH", "IND_OTH_combined",
                         "alp_2pp_v_lnp", "alp_2pp_v_on"):
                o[dst] = "" if str(v).strip() == "" else _num(v, dst)
            else:
                o[dst] = v
        o["on_prompted"] = "yes" if o["ON"] != "" else "no"
        rows.append(o)
    if not rows:
        raise ValueError("no NSW poll rows")
    return pd.DataFrame(rows, columns=POLL_COLUMNS)


MATRIX_PARTIES = ["ALP", "LNP", "GRN", "IND", "OTH"]
PRIMARY_PARAM_KEYS = ["ON alpha", "ON_PRIMARY_DONOR_STRENGTH", "ON_PRIMARY_OTH_DEPLETION_STRENGTH",
                      "ON_PRIMARY_OTH_DEPLETION_START", "ON_PRIMARY_OTH_DEPLETION_FULL",
                      "ON_FINAL_PAIR_PRIOR_WEIGHT"]


def convert_on_matrix_and_params(values, seat_types: set[str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """LOWER_ON_SOURCE_MATRIX holds the donor matrix (top block) and the primary
    parameters (block headed 'Parameter')."""
    g = _grid(values)
    head = g[0]
    need = ["seat_type", "victorian_class", *MATRIX_PARTIES]
    if any(c not in head for c in need):
        raise ValueError("matrix block missing columns")
    ix = {c: head.index(c) for c in need}
    mrows, i = [], 1
    while i < len(g) and g[i][0] and g[i][0] != "Parameter":
        r = g[i]
        shares = {p: _num(r[ix[p]], p) for p in MATRIX_PARTIES}
        if abs(sum(shares.values()) - 1) > 1e-6:
            raise ValueError(f"{r[0]} matrix row sums to {sum(shares.values()):.4f}, not 1")
        mrows.append({"seat_type": r[ix["seat_type"]], "victorian_class": r[ix["victorian_class"]], **shares,
                      "source": "Google Sheet LOWER_ON_SOURCE_MATRIX"})
        i += 1
    matrix = pd.DataFrame(mrows)
    if set(matrix["seat_type"]) != seat_types:
        raise ValueError("matrix seat types differ from NSW seat types")
    p = next((k for k in range(i, len(g)) if g[k][0] == "Parameter"), None)
    if p is None:
        raise ValueError("no Parameter block")
    prows = []
    for r in g[p + 1:]:
        if not r[0] or r[0] == "Note":
            continue
        prows.append({"Parameter": r[0], "Value": _num(r[1], r[0]), "Source": r[2] if len(r) > 2 else "",
                      "Explanation": "Google Sheet LOWER_ON_SOURCE_MATRIX"})
    params = pd.DataFrame(prows)
    missing = [k for k in PRIMARY_PARAM_KEYS if k not in set(params["Parameter"])]
    if missing:
        raise ValueError(f"missing parameters {missing}")
    return matrix, params


def convert_param_table(values, required_keys: list[str]) -> pd.DataFrame:
    t = _table(values, ["Parameter", "Value"])
    t = t[t["Parameter"].str.strip() != ""].copy()
    t["Value"] = [_num(v, k) for k, v in zip(t["Parameter"], t["Value"])]
    missing = [k for k in required_keys if k not in set(t["Parameter"])]
    if missing:
        raise ValueError(f"missing parameters {missing}")
    return t


def convert_splits(values, districts: set[str]) -> pd.DataFrame:
    cols = ["district", "category", "candidate", "share_of_category", "enabled", "notes"]
    t = _table(values, cols[:5])
    if "notes" not in t.columns:
        t["notes"] = ""
    unknown = sorted(set(t["district"]) - districts)
    if unknown:
        raise ValueError(f"unknown districts {unknown[:3]}")
    t["share_of_category"] = [_num(v, "share_of_category") for v in t["share_of_category"]]
    t["category"] = t["category"].str.upper().map(lambda c: CAT.get(c, c))
    t["enabled"] = ["TRUE" if _bool(v) else "FALSE" for v in t["enabled"]]
    return t[cols]


def convert_priors(values) -> pd.DataFrame:
    cols = ["alive_set", "origin", "seat_type", "victorian_class", "ALP", "LNP", "ON", "source"]
    t = _table(values, cols[:7])
    if "source" not in t.columns:
        t["source"] = ""
    for c in ("ALP", "LNP", "ON"):
        t[c] = ["" if str(v).strip() == "" else _num(v, c) for v in t[c]]
    for r in t.itertuples(index=False):
        tot = sum(float(getattr(r, c)) for c in ("ALP", "LNP", "ON") if getattr(r, c) != "")
        if abs(tot - 1) > 1e-6:
            raise ValueError(f"prior {r.alive_set}/{r.origin}/{r.seat_type} sums to {tot:.4f}")
    return t[cols]


# ------------------------------------------------------------------- sync
TABS = ["LOWER_PRIMARY_INPUTS", "SEAT HELPER", "LOWER_SEAT_ADJUSTMENTS", "POLL DATABASE",
        "LOWER_ON_SOURCE_MATRIX", "FORECAST PARAMS", "LOWER_CANDIDATE_SPLITS", "LOWER_ON_FINAL_PAIR_PRIORS"]


def build_outputs(tabs: Mapping[str, Any]) -> tuple[dict[str, pd.DataFrame], list[dict]]:
    """Convert sheet grids (tab -> list of rows) into repo-schema tables.

    Returns ({filename: DataFrame}, diagnostics).  A tab that is absent or fails
    to convert is reported and its file is left out, so the repo copy is used.
    """
    base = pd.read_csv(REPO_DATA / "NSW_PRIMARY_INPUTS.csv")
    districts = set(base["district"])
    seat_types = set(base["seat_type"])
    forecast_keys = list(pd.read_csv(REPO_DATA / "NSW_FORECAST_PARAMS.csv")["Parameter"])
    jobs: list[tuple[str, str | tuple, Callable]] = [
        ("LOWER_PRIMARY_INPUTS", "NSW_PRIMARY_INPUTS.csv",
         lambda: convert_primary_inputs(tabs["LOWER_PRIMARY_INPUTS"], tabs.get("SEAT HELPER"), base)),
        ("LOWER_SEAT_ADJUSTMENTS", "NSW_SEAT_ADJUSTMENTS.csv",
         lambda: convert_adjustments(tabs["LOWER_SEAT_ADJUSTMENTS"], districts)),
        ("POLL DATABASE", "NSW_POLLS.csv", lambda: convert_polls(tabs["POLL DATABASE"])),
        ("LOWER_ON_SOURCE_MATRIX", ("NSW_ON_SOURCE_MATRIX.csv", "NSW_PRIMARY_PARAMS.csv"),
         lambda: convert_on_matrix_and_params(tabs["LOWER_ON_SOURCE_MATRIX"], seat_types)),
        ("FORECAST PARAMS", "NSW_FORECAST_PARAMS.csv",
         lambda: convert_param_table(tabs["FORECAST PARAMS"], forecast_keys)),
        ("LOWER_CANDIDATE_SPLITS", "NSW_CANDIDATE_SPLITS.csv",
         lambda: convert_splits(tabs["LOWER_CANDIDATE_SPLITS"], districts)),
        ("LOWER_ON_FINAL_PAIR_PRIORS", "NSW_ON_FINAL_PAIR_PRIORS.csv",
         lambda: convert_priors(tabs["LOWER_ON_FINAL_PAIR_PRIORS"])),
    ]
    outputs, diags = {}, []
    for tab, files, fn in jobs:
        names = files if isinstance(files, tuple) else (files,)
        label = ", ".join(names)
        if tab not in tabs:
            diags.append({"tab": tab, "file": label, "status": "repo CSV", "reason": "tab not found in sheet"})
            continue
        try:
            res = fn()
        except Exception as exc:  # noqa: BLE001 - per-tab fallback
            diags.append({"tab": tab, "file": label, "status": "repo CSV",
                          "reason": f"could not convert: {_safe(exc)}"})
            continue
        res = res if isinstance(res, tuple) else (res,)
        for name, df in zip(names, res):
            outputs[name] = df
        diags.append({"tab": tab, "file": label, "status": "sheet",
                      "reason": f"{sum(len(d) for d in res)} rows"})
    if "SEAT HELPER" not in tabs and "NSW_PRIMARY_INPUTS.csv" in outputs:
        diags.append({"tab": "SEAT HELPER", "file": "NSW_PRIMARY_INPUTS.csv", "status": "repo CSV",
                      "reason": "tab not found; current party and retirements kept from repo"})
    return outputs, diags


def _safe(exc: Exception) -> str:
    if isinstance(exc, (ValueError, KeyError, TypeError)):
        return str(exc)[:200]
    try:
        from SRC.live_sheet_sync import safe_sync_error
        return safe_sync_error(exc)
    except Exception:  # noqa: BLE001
        return type(exc).__name__


def resolve_nsw_sheet_id(secrets: Mapping[str, Any] | None = None) -> str:
    for key in ("NSW_SHEET_ID", "nsw_sheet_id"):
        v = os.environ.get(key)
        if not v and secrets is not None:
            try:
                v = secrets.get(key)
            except Exception:  # noqa: BLE001
                v = None
        if v:
            return str(v).strip()
    return DEFAULT_NSW_SHEET_ID


def fetch_tabs(credentials, sheet_id: str) -> dict[str, list]:
    import gspread
    client = gspread.authorize(credentials)
    sh = client.open_by_key(sheet_id)
    present = [w.title for w in sh.worksheets()]
    wanted = [t for t in TABS if t in present]
    resp = sh.values_batch_get([f"'{t}'" for t in wanted],
                               params={"valueRenderOption": "UNFORMATTED_VALUE",
                                       "dateTimeRenderOption": "FORMATTED_STRING"})
    return {t: vr.get("values", []) for t, vr in zip(wanted, resp.get("valueRanges", []))}


def sync(secrets: Mapping[str, Any] | None = None, out_dir: Path | None = None,
         fetch: Callable | None = None) -> dict:
    """Sync sheet tabs into the overlay directory and point nsw_path at it.

    Returns {'ok', 'message', 'diagnostics', 'synced_at'}.  On any connection
    failure the overlay is cleared, so every input comes from the repo CSVs.
    """
    out_dir = Path(out_dir or Path(tempfile.gettempdir()) / "nsw_sheet_overlay")
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.csv"):
        old.unlink()
    os.environ[OVERLAY_ENV] = str(out_dir)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    try:
        if fetch is None:
            from SRC.live_sheet_sync import resolve_credentials
            creds = resolve_credentials(secrets)
            if creds is None:
                return {"ok": False, "synced_at": stamp, "diagnostics": [],
                        "message": "No Google service-account credentials: using the committed CSVs."}
            tabs = fetch_tabs(creds, resolve_nsw_sheet_id(secrets))
        else:
            tabs = fetch()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "synced_at": stamp, "diagnostics": [],
                "message": "Google Sheet read failed (" + _safe(exc) + "): using the committed CSVs."}
    outputs, diags = build_outputs(tabs)
    for name, df in outputs.items():
        df.to_csv(out_dir / name, index=False)
    n_sheet = sum(d["status"] == "sheet" for d in diags)
    return {"ok": True, "synced_at": stamp, "diagnostics": diags,
            "message": f"Read {n_sheet} of {len(diags)} input tabs from the Google Sheet; others use the committed CSVs."
            if n_sheet < len(diags) else "All inputs read from the Google Sheet."}
