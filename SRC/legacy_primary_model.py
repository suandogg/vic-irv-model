from __future__ import annotations

import pandas as pd
import numpy as np

from SRC.constants import PARTIES
from SRC.low_base_taper import tapered_primary
from SRC.oth_scaling import scaled_primary


LEGACY_PVI_COLUMNS = {
    "ALP": "ALP_pvi",
    "LNP": "LNP_pvi",
    "GRN": "GRN_pvi",
    "IND": "IND_pvi",
    "OTH": "OTH_pvi",
}


def build_legacy_primary_table(
    primary_inputs: pd.DataFrame,
    targets: dict[str, float],
    on_alpha: float = 0.6,
    low_base_taper: dict | None = None,
    oth_scaling: dict | None = None,
) -> pd.DataFrame:
    """Reproduce the legacy Sheet's lower-house primary calculation.

    ``targets`` are statewide percentages (for example ``24.4`` for ON).
    PVI and ON-strength inputs are decimal proportions, matching the legacy
    workbook. The output party columns are decimal seat shares.
    """

    required = {
        "district",
        "region",
        "seat_type",
        "held_by",
        "ON_strength",
        *LEGACY_PVI_COLUMNS.values(),
    }
    missing = sorted(required.difference(primary_inputs.columns))
    if missing:
        raise ValueError(f"Legacy primary inputs missing columns: {missing}")

    missing_targets = sorted(set(PARTIES).difference(targets))
    if missing_targets:
        raise ValueError(f"Primary targets missing parties: {missing_targets}")

    out = primary_inputs.copy()

    for party, pvi_column in LEGACY_PVI_COLUMNS.items():
        target = float(targets[party]) / 100
        pvi = pd.to_numeric(out[pvi_column], errors="raise")
        if low_base_taper and party == low_base_taper["party"]:
            out[f"{party}_pre"] = tapered_primary(pvi, target, low_base_taper)
        elif oth_scaling and party == oth_scaling["party"]:
            out[f"{party}_pre"] = scaled_primary(pvi, target, oth_scaling)
        else:
            out[f"{party}_pre"] = target + pvi

    on_strength = pd.to_numeric(out["ON_strength"], errors="raise").clip(
        lower=0
    )
    out["ON_weight"] = on_strength.pow(float(on_alpha))

    mean_weight = out["ON_weight"].mean()
    if mean_weight <= 0:
        out["ON_index_multiplier"] = 0.0
    else:
        out["ON_index_multiplier"] = out["ON_weight"] / mean_weight

    out["ON_share"] = (
        float(targets["ON"]) / 100 * out["ON_index_multiplier"]
    )

    positive_components = pd.DataFrame(index=out.index)
    for party in ["ALP", "LNP", "GRN", "IND", "OTH"]:
        positive_components[party] = out[f"{party}_pre"].clip(lower=0)
    positive_components["ON"] = out["ON_share"].clip(lower=0)

    row_totals = positive_components.sum(axis=1)
    if (row_totals <= 0).any():
        districts = out.loc[row_totals <= 0, "district"].tolist()
        raise ValueError(f"Primary vote total is zero for districts: {districts}")

    for party in PARTIES:
        out[party] = positive_components[party] / row_totals

    return out


def build_corrected_primary_table(
    primary_inputs: pd.DataFrame,
    targets: dict[str, float],
    on_alpha: float = 0.6,
    pvi_strengths: dict[str, float] | None = None,
    iterations: int = 100,
    tolerance: float = 1e-12,
    low_base_taper: dict | None = None,
    oth_scaling: dict | None = None,
) -> pd.DataFrame:
    """Build legacy-style seat primaries calibrated to statewide targets.

    Unlike the former web port, calibration always begins with the raw PVI
    and SA1-derived ON inputs for the requested scenario. It never reuses a
    ``SEAT HELPER`` snapshot produced under a different statewide ON vote.
    """

    target_total = sum(float(targets[party]) for party in PARTIES)
    if target_total <= 0:
        raise ValueError("Primary targets must have a positive total")

    target_shares = {
        party: max(0.0, float(targets[party])) / target_total
        for party in PARTIES
    }

    adjusted_inputs = primary_inputs.copy()
    for party, strength in (pvi_strengths or {}).items():
        column = LEGACY_PVI_COLUMNS.get(party)
        if column is None:
            raise ValueError(f"Unknown PVI persistence party: {party}")
        strength = float(strength)
        if strength < 0:
            raise ValueError(f"PVI persistence cannot be negative: {party}={strength}")
        adjusted_inputs[column] = pd.to_numeric(
            adjusted_inputs[column], errors="raise"
        ) * strength

    legacy = build_legacy_primary_table(
        primary_inputs=adjusted_inputs,
        targets=targets,
        on_alpha=on_alpha,
        low_base_taper=low_base_taper,
        oth_scaling=oth_scaling,
    )
    components = legacy[PARTIES].copy()

    # A zero statewide target means the party is absent from the scenario.
    for party in PARTIES:
        if target_shares[party] == 0:
            components[party] = 0.0

    values = components.to_numpy(copy=True)
    for _ in range(iterations):
        row_totals = np.nansum(values, axis=1)
        if (row_totals <= 0).any():
            raise ValueError("Corrected primary calibration produced a zero row")

        shares = values / row_totals[:, None]
        current = np.nanmean(shares, axis=0)

        max_error = max(
            abs(float(current[j]) - target_shares[party])
            for j, party in enumerate(PARTIES)
        )
        if max_error <= tolerance:
            break

        for j, party in enumerate(PARTIES):
            target = target_shares[party]
            observed = float(current[j])
            if target == 0:
                values[:, j] = 0.0
            elif observed <= 0:
                raise ValueError(
                    f"Cannot calibrate {party}: no positive seat-level mass"
                )
            else:
                values[:, j] *= target / observed
    else:
        raise ValueError(
            "Corrected primary calibration did not converge within "
            f"{iterations} iterations"
        )

    row_totals = np.nansum(values, axis=1)
    calibrated = values / row_totals[:, None]
    out = legacy.copy()
    for j, party in enumerate(PARTIES):
        out[party] = calibrated[:, j]

    return out


def deplete_on_primary_source_matrix(
    source_matrix: dict,
    on_level: float,
    max_depletion: float = 0.75,
    start_level: float = 10.0,
    full_level: float = 30.0,
) -> dict:
    """Reduce OTH's primary donor role as ON grows.

    Released OTH weight is reassigned two-thirds to LNP and one-third to ALP,
    matching the development configuration tested before production.
    """
    from copy import deepcopy

    if full_level <= start_level:
        raise ValueError("ON primary donor depletion full level must exceed start level")
    progress = max(0.0, min(1.0, (float(on_level) - start_level) / (full_level - start_level)))
    depletion = max(0.0, min(1.0, float(max_depletion))) * progress
    result = deepcopy(source_matrix)
    for row in result.values():
        released = float(row.get("OTH", 0.0) or 0.0) * depletion
        row["OTH"] = float(row.get("OTH", 0.0) or 0.0) - released
        row["LNP"] = float(row.get("LNP", 0.0) or 0.0) + released * 2 / 3
        row["ALP"] = float(row.get("ALP", 0.0) or 0.0) + released / 3
    return result


def _calibrate_primary_components(
    components: pd.DataFrame,
    targets: dict[str, float],
    iterations: int = 300,
    tolerance: float = 1e-12,
) -> pd.DataFrame:
    out = components[PARTIES].clip(lower=1e-12).to_numpy(copy=True)
    total = sum(float(targets[p]) for p in PARTIES)
    target = {p: float(targets[p]) / total for p in PARTIES}
    for _ in range(iterations):
        shares = out / np.nansum(out, axis=1)[:, None]
        current = np.nanmean(shares, axis=0)
        if max(abs(float(current[j]) - target[p]) for j,p in enumerate(PARTIES)) <= tolerance:
            return pd.DataFrame(shares,index=components.index,columns=PARTIES)
        for j,party in enumerate(PARTIES):
            out[:, j] *= target[party] / float(current[j])
    raise ValueError("ON primary donor calibration did not converge")


def apply_seat_primary_adjustments(
    current: pd.DataFrame,
    adjustments: pd.DataFrame,
    targets: dict[str, float],
    retirement_penalty_pp: float = 1.0,
    sophomore_bonus_pp: float = 1.0,
    collect_diagnostics: bool = True,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Apply editable seat effects, then restore exact statewide targets.

    Effects are additive percentage points in the nominated party's primary.
    The opposite movement is shared proportionally across the other parties.
    A final calibration preserves the user's statewide polling inputs.
    """
    if adjustments is None or adjustments.empty:
        return current.copy(), pd.DataFrame()

    out = current.copy()
    diagnostics = []
    requested_by_district = {}
    district_index = {
        str(district).strip(): index
        for index, district in out["district"].items()
    }

    for _, row in adjustments.iterrows():
        if not bool(row.get("enabled", True)):
            continue
        district = str(row.get("district", "")).strip()
        party = str(row.get("party", "")).strip().upper()
        if district not in district_index or party not in PARTIES:
            continue

        retirement_value = row.get("retirement_penalty_pp")
        sophomore_value = row.get("sophomore_bonus_pp")
        retirement = (
            float(retirement_value)
            if pd.notna(retirement_value)
            else float(retirement_penalty_pp)
        ) if bool(row.get("retiring_incumbent", False)) else 0.0
        sophomore = (
            float(sophomore_value)
            if pd.notna(sophomore_value)
            else float(sophomore_bonus_pp)
        ) if bool(row.get("first_re_election", False)) else 0.0
        candidate = float(row.get("candidate_strength_pp") or 0.0) if pd.notna(
            row.get("candidate_strength_pp")
        ) else 0.0
        manual = float(row.get("manual_adjustment_pp") or 0.0) if pd.notna(
            row.get("manual_adjustment_pp")
        ) else 0.0
        requested_pp = -retirement + sophomore + candidate + manual
        if abs(requested_pp) <= 1e-12:
            continue

        requested_by_district.setdefault(
            district, {current_party: 0.0 for current_party in PARTIES}
        )[party] += requested_pp / 100
        diagnostics.append({
            "district": district,
            "party": party,
            "retirement_pp": -retirement,
            "sophomore_pp": sophomore,
            "candidate_strength_pp": candidate,
            "manual_adjustment_pp": manual,
            "requested_total_pp": requested_pp,
            "notes": row.get("notes", ""),
        })

    if not diagnostics:
        return current.copy(), pd.DataFrame()

    # Apply all effects in a district simultaneously. This prevents opposing
    # effects (for example a GRN retirement and LNP sophomore in Prahran)
    # from being amplified by sequential proportional redistribution.
    for district, requested in requested_by_district.items():
        index = district_index[district]
        adjusted_parties = {
            party for party, delta in requested.items() if abs(delta) > 1e-12
        }
        proposed = {
            party: max(1e-9, float(out.at[index, party]) + requested[party])
            for party in PARTIES
        }
        net_change = sum(proposed.values()) - 1.0
        balancing = [party for party in PARTIES if party not in adjusted_parties]
        if not balancing:
            balancing = list(PARTIES)
        balancing_total = sum(proposed[party] for party in balancing)
        if balancing_total <= net_change + 1e-12:
            raise ValueError(f"Seat adjustments exceed available vote in {district}")
        scale = (balancing_total - net_change) / balancing_total
        for party in balancing:
            proposed[party] *= scale
        for party in PARTIES:
            out.at[index, party] = proposed[party]

    if collect_diagnostics:
        for row in diagnostics:
            index = district_index[row["district"]]
            row["pre_calibration_change_pp"] = (
                float(out.at[index, row["party"]])
                - float(current.at[index, row["party"]])
            ) * 100

    calibrated = _calibrate_primary_components(out[PARTIES], targets)
    for party in PARTIES:
        out[party] = calibrated[party]
    if not collect_diagnostics:
        return out, pd.DataFrame()
    diagnostic_df = pd.DataFrame(diagnostics)
    for index, row in diagnostic_df.iterrows():
        district_mask = out["district"].eq(row["district"])
        original_mask = current["district"].eq(row["district"])
        diagnostic_df.at[index, "final_change_pp"] = (
            float(out.loc[district_mask, row["party"]].iloc[0])
            - float(current.loc[original_mask, row["party"]].iloc[0])
        ) * 100
    return out, diagnostic_df


def apply_on_primary_donor_geography(
    primary_inputs: pd.DataFrame,
    current: pd.DataFrame,
    targets: dict[str, float],
    source_matrix: dict,
    strength: float,
    on_alpha: float = 0.6,
    low_base_taper: dict | None = None,
    oth_scaling: dict | None = None,
) -> pd.DataFrame:
    """Blend toward explicit, seat-class ON primary donor allocation.

    ``strength=0`` reproduces the corrected proportional model and
    ``strength=1`` applies the explicit source construction in full. Both
    endpoints—and every blend between them—preserve statewide targets.
    """
    strength = max(0.0, min(1.0, float(strength)))
    if strength == 0:
        return current.copy()

    non_on = [p for p in PARTIES if p != "ON"]
    on = current["ON"].reset_index(drop=True)
    seat_types = primary_inputs["seat_type"].reset_index(drop=True)
    requested = pd.DataFrame(index=primary_inputs.index)
    for party in non_on:
        requested[party] = [
            float(on.iloc[i])
            * float(source_matrix.get(seat_types.iloc[i], {}).get(party, 0.0) or 0.0)
            for i in range(len(primary_inputs))
        ]

    pre_targets = {
        party: float(targets[party]) + requested[party].mean() * 100
        for party in non_on
    }
    pre_targets["ON"] = 0.0
    pre = build_corrected_primary_table(
        primary_inputs, pre_targets, on_alpha=on_alpha,
        low_base_taper=low_base_taper, oth_scaling=oth_scaling,
    )
    components = pre[PARTIES].copy()
    # Keep the allocation arithmetic/order unchanged, but avoid thousands of
    # scalar pandas lookups and assignments in every simulation draw.
    component_values = components.to_numpy(copy=True)
    party_columns = {party: PARTIES.index(party) for party in PARTIES}

    for row_number, i in enumerate(primary_inputs.index):
        remaining = float(on.iloc[i])
        available = {p: float(component_values[row_number, party_columns[p]]) for p in non_on}
        weights = {
            p: float(source_matrix.get(seat_types.iloc[i], {}).get(p, 0.0) or 0.0)
            for p in non_on
        }
        actual = {p: 0.0 for p in non_on}
        active = non_on.copy()  # Keep PARTIES order for floating-point accumulation.
        while remaining > 1e-12 and active:
            weight_total = sum(weights[p] for p in active)
            shares = (
                {p: weights[p] / weight_total for p in active}
                if weight_total > 0
                else {p: available[p] / sum(available[q] for q in active) for p in active}
            )
            moved = 0.0
            exhausted = []
            for party in active:
                take = min(remaining * shares[party], available[party])
                actual[party] += take
                available[party] -= take
                moved += take
                if available[party] <= 1e-12:
                    exhausted.append(party)
            remaining -= moved
            active = [p for p in active if p not in exhausted]
            if moved <= 1e-15:
                break
        for party in non_on:
            component_values[row_number, party_columns[party]] -= actual[party]
        component_values[row_number, party_columns["ON"]] = float(on.iloc[i]) - max(0.0, remaining)

    components.loc[:, PARTIES] = component_values
    explicit = _calibrate_primary_components(components, targets)
    result = current.copy()
    for party in PARTIES:
        result[party] = (1 - strength) * current[party] + strength * explicit[party]
    return result
