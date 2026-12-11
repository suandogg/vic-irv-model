"""Compile the central NSW count and derive its inputs from the frozen release."""
import ast
import importlib.util
import io
import itertools
from functools import cache
import json
import marshal
import struct
import sys
import zipfile

PYODIDE = "0.29.2"
PYTHON = (3, 13)

# Select the shared deterministic functions at build time. The native model
# retains its full loaders, trial options and forecast entry points.
MODEL = """
from __future__ import annotations
from SRC import nsw_browser_columns as pd
from SRC.constants import PARTIES
from SRC.legacy_primary_model import (apply_on_primary_donor_geography,
    apply_seat_primary_adjustments, build_corrected_primary_table,
    deplete_on_primary_source_matrix)
from SRC.nsw_opv import run_district

def load_primary_params():
    from bridge import TABLES
    return TABLES["parameters"]

def load_on_source_matrix():
    from bridge import TABLES
    return TABLES["donors"]

def run_scenario(targets, evidence):
    from bridge import INPUTS, ADJUSTMENTS, TABLES
    seats = project_primaries(INPUTS, targets, adjustments=ADJUSTMENTS)
    return count_projected_seats(seats, evidence, TABLES["splits"]), evidence
"""

WEB = """
import math
import numpy as np
from SRC.constants import PARTIES
from SRC.nsw_model import run_scenario
from SRC.nsw_opv import district_key, run_count

MAX_DRAWS = 0
_EVIDENCE = None

def evidence():
    from bridge import PreferenceFlows
    global _EVIDENCE
    if _EVIDENCE is None:
        _EVIDENCE = PreferenceFlows()
    return _EVIDENCE
"""


def selected(source, names):
    wanted = set(names)
    nodes = []
    for node in ast.parse(source).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            name = node.name
        elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
        else:
            continue
        if name in wanted:
            nodes.append(node)
            wanted.remove(name)
    if wanted:
        raise ValueError(f"Missing browser engine symbols: {sorted(wanted)}")
    return nodes


def bytecode(name, nodes):
    source = ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[]))
    code = compile(source, name, "exec", dont_inherit=True, optimize=2)
    # CPython's sourceless import header: magic, flags, timestamp, source size.
    return importlib.util.MAGIC_NUMBER + struct.pack("<III", 0, 0, 0) + marshal.dumps(code)


def preference_table(evidence, districts, split_districts, parties):
    states = [
        (holder, after)
        for size in range(1, len(parties))
        for after in itertools.combinations(sorted(parties), size)
        for holder in parties if holder not in after
    ]
    class CachedEvidence(type(evidence)):
        @cache
        def counts(self, districts, origin, alive):
            return super()._counts(districts, origin, alive)

        def _counts(self, districts, origin, alive):
            return self.counts(tuple(districts), origin, frozenset(alive))

    # Pooled evidence repeats across districts and both states of a transfer.
    cached = CachedEvidence.__new__(CachedEvidence)
    cached.__dict__.update(evidence.__dict__)
    table = {}
    for district in districts:
        flows = {}
        # A merged count stops at two parties and cannot move a parcel
        # away from its origin while that party is still alive.
        split_count = district in split_districts
        for holder, after in states:
            if not split_count and len(after) == 1:
                continue
            for origin in parties:
                if not split_count and origin in after:
                    continue
                shares, *_ = cached.conditional_flow(district, origin, holder, after)
                flows["+".join((origin, holder, *after))] = [shares[p] for p in (*after, "EXH")]
        table[district.strip().upper()] = flows
        cached._cache.clear()
    cached.counts.cache_clear()
    return table


def build_browser_zip(root):
    from SRC import nsw_model as model
    from SRC.constants import PARTIES

    if sys.version_info[:2] != PYTHON:
        raise SystemExit(f"Pyodide {PYODIDE} requires CPython {'.'.join(map(str, PYTHON))} bytecode.")
    src = root / "SRC"
    inputs = model.apply_byelection_blend(model.load_inputs())
    columns = ["district", "region", "seat_type", "held_by", "formal_2023", "retiring_2027",
               "ON_strength", *(f"{p}_pvi" for p in model.PVI_PARTIES)]
    adjustments = model.load_adjustments().drop(columns=["notes"], errors="ignore")
    adjustments = adjustments[adjustments["enabled"]]
    adjustment_columns = ["district", "party", "retiring_incumbent", "first_re_election",
                          "retirement_penalty_pp", "sophomore_bonus_pp",
                          "candidate_strength_pp", "manual_adjustment_pp"]
    params = {key: value for key, value in model.load_primary_params().items()
              if key.startswith("ON_PRIMARY_OTH_DEPLETION_")}
    projection = {
        "districts": inputs[columns].to_dict("records"),
        "adjustments": adjustments.reindex(columns=adjustment_columns).astype(object)
        .where(lambda values: values.notna(), None).to_dict("records"),
        "parameters": params,
        "donors": model.load_on_source_matrix(),
        "splits": model.load_splits(),
    }
    constants = ("DEFAULT_ON_ALPHA", "DEFAULT_ON_DONOR_STRENGTH", "DEFAULT_GRN_PERSISTENCE",
                 "DEFAULT_RETIREMENT_PP", "DEFAULT_SOPHOMORE_PP")
    model_nodes = ast.parse(MODEL).body + ast.parse(
        "\n".join(f"{key} = {getattr(model, key)!r}" for key in constants)
    ).body + selected((src / "nsw_model.py").read_text(), ["project_primaries", "count_projected_seats"])
    # The browser never returns sheet diagnostics.
    for node in ast.walk(ast.Module(body=model_nodes, type_ignores=[])):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "apply_seat_primary_adjustments":
            node.keywords.append(ast.keyword(arg="collect_diagnostics", value=ast.Constant(False)))
    # Type annotations are postponed, so the omitted raw evidence loader is
    # unnecessary in the shipped count module.
    opv_nodes = ast.parse("from __future__ import annotations\nfrom SRC.constants import PARTIES\ndef shock_flows(flows, origin, shocks): return flows").body
    opv_nodes += selected((src / "nsw_opv.py").read_text(), [
        "EXH", "DEFAULT_SIBLING_SHARE", "district_key", "three_candidate_stage", "run_count",
        "run_district", "run_count_split",
    ])
    web_nodes = ast.parse(WEB).body + selected((src / "nsw_web.py").read_text(),
                                               ["check_payload", "central"])
    modules = {
        "bridge": ast.parse((root / "tools/nsw_browser_runtime.py").read_text()).body,
        "SRC/__init__": [],
        "SRC/constants": ast.parse(f"PARTIES = {PARTIES!r}").body,
        "SRC/nsw_model": model_nodes,
        "SRC/nsw_opv": opv_nodes,
        "SRC/nsw_web": web_nodes,
    }
    modules["SRC/nsw_browser_columns"] = ast.parse((root / "tools/nsw_browser_columns.py").read_text()).body
    legacy = (src / "legacy_primary_model.py").read_text().replace(
        "import pandas as pd", "from SRC import nsw_browser_columns as pd")
    modules["SRC/legacy_primary_model"] = ast.parse(legacy).body
    for module, function in (("low_base_taper", "tapered_primary"), ("oth_scaling", "scaled_primary")):
        modules[f"SRC/{module}"] = ast.parse("import numpy as np").body + selected(
            (src / f"{module}.py").read_text(), [function]
        )
    tables = {
        "projection.json": projection,
        "preferences.json": preference_table(model.make_evidence(), inputs["district"], projection["splits"], PARTIES),
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, nodes in modules.items():
            entry = zipfile.ZipInfo(f"{name}.pyc")
            archive.writestr(entry, bytecode(entry.filename, nodes), zipfile.ZIP_DEFLATED)
        for name, table in tables.items():
            archive.writestr(zipfile.ZipInfo(name), json.dumps(table, separators=(",", ":"), allow_nan=False),
                             zipfile.ZIP_DEFLATED)
        names = sorted(archive.namelist())
    return buffer.getvalue(), names
