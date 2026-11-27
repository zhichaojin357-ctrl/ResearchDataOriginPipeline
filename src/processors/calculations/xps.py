from __future__ import annotations

from .common import _resolved_numeric, local_peak_positions, matching_key, safe_column_name, trapezoid_area


def xps_export_results(rows: list[dict[str, str]]) -> dict:
    components = xps_component_columns(rows)
    adapter = xps_package_results(rows)
    if adapter.get("ok") and adapter.get("component_labels"):
        components = [str(label) for label in adapter["component_labels"]]
    result = {
        "xps_background_preserved": bool(rows and matching_key(rows[0], ["background", "backgnd"])),
        "xps_envelope_preserved": bool(rows and matching_key(rows[0], ["envelope", "fit"])),
    }
    if components:
        result["xps_component_columns"] = components
        result["xps_component_count"] = len(components)
        component_areas = xps_component_area_candidates(rows, components)
        if component_areas:
            result["xps_component_area_candidates"] = component_areas
    if adapter.get("ok"):
        result["adapter_results"] = {"XPS": adapter}
    return result


def xps_package_results(rows: list[dict[str, str]]) -> dict:
    if not rows:
        return {}
    from src.adapters import xps_lmfitxps_adapter

    result = xps_lmfitxps_adapter.summarize_curve_labels(xps_numeric_curve_labels(rows))
    return result if result.get("ok") else {}


def xps_numeric_curve_labels(rows: list[dict[str, str]]) -> list[str]:
    """Find the nonempty numeric curves without materializing their values."""
    if not rows:
        return []
    binding_key = matching_key(rows[0], ["binding energy", "bindingenergy"])
    return [
        key for key in rows[0]
        if key != binding_key
        and any(_resolved_numeric(row, key) is not None for row in rows)
    ]


def xps_numeric_curves(rows: list[dict[str, str]]) -> dict[str, list[float]]:
    if not rows:
        return {}
    binding_key = matching_key(rows[0], ["binding energy", "bindingenergy"])
    curves: dict[str, list[float]] = {}
    for key in rows[0]:
        if key == binding_key:
            continue
        values = []
        for row in rows:
            value = _resolved_numeric(row, key)
            if value is not None:
                values.append(float(value))
        if values:
            curves[key] = values
    return curves


def xps_processed_table(
    numeric: list[tuple[float, float]],
    rows: list[dict[str, str]],
    *,
    peak_positions: list[float] | None = None,
) -> tuple[list[str], list[list[float | str | None]]]:
    peaks = set(peak_positions if peak_positions is not None else local_peak_positions(numeric))
    if not rows:
        return (
            ["binding_energy_eV", "raw_intensity", "peak_candidate_flag"],
            [[binding_energy, intensity, 1 if binding_energy in peaks else 0] for binding_energy, intensity in numeric],
        )
    binding_key = matching_key(rows[0], ["binding energy", "bindingenergy"])
    raw_key = matching_key(rows[0], ["raw intensity", "intensity", "counts"])
    background_key = matching_key(rows[0], ["background"])
    envelope_key = matching_key(rows[0], ["envelope", "fit"])
    components = xps_component_columns(rows)
    headers = ["binding_energy_eV", "raw_intensity", "peak_candidate_flag"]
    if background_key:
        headers.append("background_optional")
    if envelope_key:
        headers.append("envelope_optional")
    headers.extend(f"{safe_column_name(column)}_optional" for column in components)

    output = []
    for row in rows:
        binding = _resolved_numeric(row, binding_key) if binding_key else None
        raw = _resolved_numeric(row, raw_key) if raw_key else None
        if binding is None or raw is None:
            continue
        record: list[float | str | None] = [binding, raw, 1 if binding in peaks else 0]
        if background_key:
            record.append(_resolved_numeric(row, background_key))
        if envelope_key:
            record.append(_resolved_numeric(row, envelope_key))
        for component in components:
            record.append(_resolved_numeric(row, component))
        output.append(record)
    if not output and numeric:
        return (
            ["binding_energy_eV", "raw_intensity", "peak_candidate_flag"],
            [[binding_energy, intensity, 1 if binding_energy in peaks else 0] for binding_energy, intensity in numeric],
        )
    return headers, output


def xps_component_columns(rows: list[dict[str, str]]) -> list[str]:
    if not rows:
        return []
    excluded = {"binding", "energy", "raw", "intensity", "counts", "background", "envelope", "fit", "residual", "residuals", "difference", "error"}
    components = []
    for key in rows[0]:
        normalized = key.lower().replace(" ", "")
        if "component" in normalized and any(_resolved_numeric(row, key) is not None for row in rows):
            components.append(key)
            continue
        if any(token in normalized for token in excluded):
            continue
        if any(_resolved_numeric(row, key) is not None for row in rows):
            components.append(key)
    return components


def xps_component_area_candidates(rows: list[dict[str, str]], components: list[str]) -> dict[str, float]:
    if not rows or not components:
        return {}
    binding_key = matching_key(rows[0], ["binding energy", "bindingenergy"])
    if binding_key is None:
        return {}
    result = {}
    for component in components:
        numeric = []
        for row in rows:
            binding = _resolved_numeric(row, binding_key)
            intensity = _resolved_numeric(row, component)
            if binding is not None and intensity is not None:
                numeric.append((binding, intensity))
        area = trapezoid_area(numeric)
        if area is not None:
            result[component] = abs(area)
    return result
