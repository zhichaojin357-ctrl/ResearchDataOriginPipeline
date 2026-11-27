from __future__ import annotations

from math import isfinite

from .common import _cached_calculation, _dedupe_points, _interpolated_y, first_numeric, matching_key, to_float


def bet_numeric(
    rows: list[dict[str, str]],
    fallback: list[tuple[float, float]],
    *,
    calculation_cache: dict[str, object] | None = None,
) -> list[tuple[float, float]]:
    isotherm = _cached_calculation(
        calculation_cache,
        "bet_isotherm_rows",
        lambda: bet_isotherm_rows(rows),
    )
    if isotherm:
        return [(float(row[0]), float(row[1])) for row in isotherm if row[0] is not None and row[1] is not None]
    pore_distribution = _cached_calculation(
        calculation_cache,
        "bet_pore_distribution_rows",
        lambda: bet_pore_distribution_rows(rows),
    )
    if pore_distribution:
        return [(float(row[0]), float(row[1])) for row in pore_distribution if row[0] is not None and row[1] is not None]
    summary = _cached_calculation(
        calculation_cache,
        "bet_summary_results",
        lambda: bet_summary_results(rows),
    )
    if summary and not fallback:
        return [(float(index + 1), value) for index, value in enumerate(summary.values())]
    return fallback


def bet_summary_results(rows: list[dict[str, str]]) -> dict:
    if not rows:
        return {}
    metric_key = matching_key(rows[0], ["metric", "parameter", "item"])
    value_key = matching_key(rows[0], ["value", "reported"])
    if metric_key and value_key:
        return bet_metric_summary_results(rows, metric_key, value_key)
    first = rows[0]
    result = {}
    surface = first_numeric(first, ["bet surface area", "surface area"])
    pore_volume = first_numeric(first, ["total pore volume", "pore volume"])
    pore_diameter = first_numeric(first, ["average pore diameter", "pore diameter"])
    if surface is not None:
        result["bet_surface_area_m2_g_candidate"] = surface
    if pore_volume is not None:
        result["pore_volume_cm3_g_candidate"] = pore_volume
    if pore_diameter is not None:
        result["average_pore_diameter_nm_candidate"] = pore_diameter
    return result


def bet_metric_summary_results(rows: list[dict[str, str]], metric_key: str, value_key: str) -> dict:
    result = {}
    for row in rows:
        metric = str(row.get(metric_key, "")).lower()
        value = to_float(row.get(value_key, ""))
        if value is None:
            continue
        if "surface" in metric and "area" in metric:
            result["bet_surface_area_m2_g_candidate"] = value
        elif "pore" in metric and "volume" in metric:
            result["pore_volume_cm3_g_candidate"] = value
        elif "pore" in metric and ("diameter" in metric or "size" in metric):
            result["average_pore_diameter_nm_candidate"] = value
    return result


def bet_processed_table(
    rows: list[dict[str, str]],
    *,
    calculation_cache: dict[str, object] | None = None,
) -> tuple[list[str], list[list[float | str | None]]]:
    isotherm = _cached_calculation(
        calculation_cache,
        "bet_isotherm_rows",
        lambda: bet_isotherm_rows(rows),
    )
    if isotherm:
        return ["relative_pressure_p_p0", "adsorbed_volume", "desorption_volume_optional"], isotherm

    pore_distribution = _cached_calculation(
        calculation_cache,
        "bet_pore_distribution_rows",
        lambda: bet_pore_distribution_rows(rows),
    )
    if pore_distribution:
        return ["pore_size_nm", "pore_volume_cm3_g"], pore_distribution

    summary = _cached_calculation(
        calculation_cache,
        "bet_summary_results",
        lambda: bet_summary_results(rows),
    )
    if summary and not any(matching_key(row, ["relative pressure", "p/p0", "p/p"]) for row in rows):
        headers = [
            "bet_surface_area_m2_g_candidate",
            "pore_volume_cm3_g_candidate",
            "average_pore_diameter_nm_candidate",
        ]
        return headers, [[summary.get(header) for header in headers]]

    return ["bet_surface_area_m2_g_candidate", "pore_volume_cm3_g_candidate", "average_pore_diameter_nm_candidate"], []


def bet_isotherm_rows(rows: list[dict[str, str]]) -> list[list[float | str | None]]:
    vendor_isotherm = bet_vendor_isotherm_rows(rows)
    if vendor_isotherm:
        return vendor_isotherm

    output = []
    for row in rows:
        pressure = first_numeric(row, ["relative pressure", "p/p0", "p/p"])
        adsorbed = first_numeric(row, ["quantity adsorbed", "adsorbed", "adsorption"])
        desorption = first_numeric(row, ["desorption"])
        if pressure is not None and adsorbed is not None:
            output.append([pressure, adsorbed, desorption])
    return output if len(output) >= 2 else []


def bet_pore_distribution_rows(rows: list[dict[str, str]]) -> list[list[float | str | None]]:
    output: list[list[float | str | None]] = []
    for row in rows:
        pore_size = first_numeric(row, ["pore size", "pore diameter", "pore width", "diameter/nm", "width/nm"])
        pore_volume = first_numeric(
            row,
            [
                "dV/dlog",
                "dV",
                "differential pore volume",
                "pore volume distribution",
                "differential volume",
            ],
        )
        if pore_size is None or pore_volume is None:
            continue
        if pore_size > 0 and isfinite(pore_volume):
            output.append([pore_size, pore_volume])
    return output if len(output) >= 2 else []


def bet_package_results(isotherm_rows: list[list[float | str | None]]) -> dict:
    if not isotherm_rows:
        return {}
    from src.adapters import bet_pygaps_adapter

    relative_pressure = []
    loading = []
    for row in isotherm_rows:
        if len(row) < 2:
            continue
        try:
            pressure = float(row[0])
            amount = float(row[1])
        except (TypeError, ValueError):
            continue
        relative_pressure.append(pressure)
        loading.append(amount)
    if not relative_pressure:
        return {}
    result = bet_pygaps_adapter.process_or_analyze(relative_pressure, loading)
    return result if result.get("ok") else {}


def bet_vendor_isotherm_rows(rows: list[dict[str, str]]) -> list[list[float | str | None]]:
    """Extract adsorption/desorption branches from wide vendor BET report sheets.

    Some instrument exports are a single wide Excel report with repeated
    subreports. The workbook header is metadata, while the real isotherm table is
    embedded later as adjacent "Relative Pressure (P/Po)" / "Quantity Adsorbed"
    column pairs. Prefer those pairs over summary-only candidate fields.
    """
    if not rows:
        return []
    row_values = [list(row.values()) for row in rows]
    for header_index, values in enumerate(row_values):
        pair_indices = []
        for index in range(len(values) - 1):
            left = str(values[index]).casefold()
            right = str(values[index + 1]).casefold()
            if _is_bet_relative_pressure_label(left) and _is_bet_quantity_adsorbed_label(right):
                pair_indices.append((index, index + 1))
        if len(pair_indices) < 2:
            continue

        branches: list[list[tuple[float, float]]] = []
        for x_index, y_index in pair_indices:
            branch: list[tuple[float, float]] = []
            for data_values in row_values[header_index + 1 :]:
                if x_index >= len(data_values) or y_index >= len(data_values):
                    continue
                pressure = to_float(data_values[x_index])
                quantity = to_float(data_values[y_index])
                if pressure is None or quantity is None:
                    continue
                if 0 <= pressure <= 1.05 and isfinite(quantity):
                    branch.append((pressure, quantity))
            if len(branch) >= 5:
                branches.append(branch)

        if len(branches) >= 2:
            adsorption = sorted(_dedupe_points(branches[0]), key=lambda item: item[0])
            desorption = sorted(_dedupe_points(branches[1]), key=lambda item: item[0])
            if len(adsorption) < 5 or len(desorption) < 5:
                continue
            return [
                [pressure, adsorbed, _interpolated_y(desorption, pressure)]
                for pressure, adsorbed in adsorption
            ]
    return []


def _is_bet_relative_pressure_label(value: str) -> bool:
    return "relative pressure" in value or "p/po" in value or "p/p0" in value


def _is_bet_quantity_adsorbed_label(value: str) -> bool:
    return "quantity adsorbed" in value or "adsorbed" in value
