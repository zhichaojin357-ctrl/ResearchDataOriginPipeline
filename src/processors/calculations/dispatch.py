from __future__ import annotations

from math import sqrt

from .bet import bet_isotherm_rows, bet_package_results, bet_pore_distribution_rows, bet_processed_table, bet_summary_results
from .common import _cached_calculation, first_numeric, local_peak_positions, local_valley_positions, safe_column_name, trapezoid_area, x_at_min_abs_y
from .condition_screening import condition_screening_records
from .epr import epr_extrema_results, epr_frequency_for_field, epr_frequency_lookup, epr_g_candidate, epr_magnetic_field_unit, epr_package_results
from .hplc_lc import lc_processed_table, lc_results
from .impedance import eis_results
from .mott_schottky import mott_schottky_frequency_groups, mott_schottky_linear_results, mott_schottky_numeric, mott_schottky_processed_rows
from .photocurrent import photocurrent_processed_table, photocurrent_results
from .spectral import spectral_auxiliary_columns, spectral_auxiliary_results, spectral_auxiliary_values, spectral_package_baseline_records, spectral_package_results
from .uvvis import uvvis_processed_table, uvvis_results
from .xps import xps_export_results, xps_processed_table
from .xrd import xrd_peak_positions


def type_specific_results(
    data_type: str,
    numeric: list[tuple[float, float]],
    rows: list[dict[str, str]],
    *,
    xrd_peak_parameters: tuple[float, float] | None = None,
    calculation_cache: dict[str, object] | None = None,
) -> dict:
    y_values = [y for _, y in numeric]
    if data_type == "XRD":
        # Preserve the long-standing default XRD candidate-flag behaviour.
        # Parameterised prominence/distance detection is reserved for the
        # explicit Jade phase-screening workflow.
        if xrd_peak_parameters is None:
            peak_positions = _cached_calculation(
                calculation_cache,
                "xrd_peak_positions_default",
                lambda: local_peak_positions(numeric),
            )
            return {"peak_position_candidates": peak_positions}
        peak_positions, peak_detection = _cached_calculation(
            calculation_cache,
            "xrd_peak_positions_parameterized",
            lambda: xrd_peak_positions(numeric, xrd_peak_parameters=xrd_peak_parameters),
        )
        return {
            "peak_position_candidates": peak_positions,
            "peak_detection": peak_detection,
        }
    if data_type == "UV-vis DRS":
        return uvvis_results(numeric, rows)
    if data_type == "EIS":
        return eis_results(numeric, rows)
    if data_type in {"PL", "FTIR", "Raman"}:
        peak_positions = _cached_calculation(
            calculation_cache,
            "spectral_peak_positions",
            lambda: local_peak_positions(numeric),
        )
        result = {
            "peak_position_candidates": peak_positions,
            "peak_intensity_candidate": max(y_values) if y_values else None,
            "integral_area_candidate": trapezoid_area(numeric),
            **spectral_auxiliary_results(rows),
            **spectral_package_results(numeric, calculation_cache=calculation_cache),
        }
        if data_type == "FTIR":
            result["valley_position_candidates"] = _cached_calculation(
                calculation_cache,
                "spectral_valley_positions",
                lambda: local_valley_positions(numeric),
            )
        return result
    if data_type in {"photocurrent", "photocurrent_response"}:
        tail = y_values[-3:] if len(y_values) >= 3 else y_values
        return {
            "peak_current_candidate": max(y_values) if y_values else None,
            "steady_current_candidate": sum(tail) / len(tail) if tail else None,
            **photocurrent_results(rows, y_values),
        }
    if data_type == "XPS":
        peak_positions = _cached_calculation(
            calculation_cache,
            "xps_peak_positions",
            lambda: local_peak_positions(numeric),
        )
        return {
            "peak_position_candidates": peak_positions,
            "area_candidate": trapezoid_area(numeric),
            "binding_energy_display": "descending",
            **xps_export_results(rows),
        }
    if data_type == "HPLC/LC exported data":
        return lc_results(numeric, rows)
    if data_type == "reaction_condition_screening":
        records = condition_screening_records(rows)
        values = [record[1] for record in records] if records else y_values
        return {"best_condition_value_candidate": max(values) if values else None}
    if data_type == "BET":
        isotherm = _cached_calculation(
            calculation_cache,
            "bet_isotherm_rows",
            lambda: bet_isotherm_rows(rows),
        )
        pore_distribution = _cached_calculation(
            calculation_cache,
            "bet_pore_distribution_rows",
            lambda: bet_pore_distribution_rows(rows),
        )
        summary = _cached_calculation(
            calculation_cache,
            "bet_summary_results",
            lambda: bet_summary_results(rows),
        )
        result = {**summary}
        if isotherm:
            adapter = _cached_calculation(
                calculation_cache,
                "bet_package_results",
                lambda: bet_package_results(isotherm),
            )
            result["isotherm_points"] = int(adapter.get("isotherm_point_count") or len(isotherm))
            result["bet_table_kind_candidate"] = "isotherm"
            if adapter.get("pygaps_pointisotherm_constructed"):
                result["pygaps_relative_pressure_range"] = adapter.get("relative_pressure_range", [])
                result["pygaps_loading_range"] = adapter.get("loading_range", [])
                result["adapter_results"] = {"BET": adapter}
        elif pore_distribution:
            result["pore_distribution_points"] = len(pore_distribution)
            result["bet_table_kind_candidate"] = "pore_distribution"
        elif summary:
            result["bet_table_kind_candidate"] = "summary_only"
        if pore_distribution:
            result["pore_distribution_points"] = len(pore_distribution)
        return result
    if data_type == "EPR":
        result = {
            "peak_position_candidates": local_peak_positions(numeric),
            "peak_intensity_candidate": max(y_values) if y_values else None,
        }
        adapter = epr_package_results(numeric, rows)
        if adapter.get("ok"):
            result.update(
                {
                    key: value
                    for key, value in adapter.items()
                    if key
                    in {
                        "peak_to_peak_intensity_candidate",
                        "minimum_intensity_field",
                        "maximum_intensity_field",
                        "magnetic_field_unit",
                        "g_candidate_at_max_intensity",
                        "g_candidate_blocked_reason",
                    }
                }
            )
            result["adapter_results"] = {"EPR": adapter}
        else:
            result.update(
                {
                    "peak_to_peak_intensity_candidate": (max(y_values) - min(y_values)) if y_values else None,
                    **epr_extrema_results(numeric, rows),
                }
            )
        return result
    if data_type == "Mott-Schottky":
        mott_numeric = mott_schottky_numeric(rows, numeric)
        linear = mott_schottky_linear_results(mott_numeric)
        flat_band = linear.get("linear_x_intercept_candidate", x_at_min_abs_y(mott_numeric))
        result = {
            "flat_band_potential_candidate": flat_band,
            **linear,
        }
        frequency_groups = mott_schottky_frequency_groups(rows)
        if frequency_groups:
            result["mott_schottky_frequency_groups"] = frequency_groups
        return result
    return {}


def build_processed_table(
    data_type: str,
    numeric: list[tuple[float, float]],
    rows: list[dict[str, str]],
    *,
    xrd_peak_parameters: tuple[float, float] | None = None,
    calculation_cache: dict[str, object] | None = None,
) -> tuple[list[str], list[list[float | str | None]]]:
    if data_type == "XRD":
        if xrd_peak_parameters is None:
            peak_positions = _cached_calculation(
                calculation_cache,
                "xrd_peak_positions_default",
                lambda: local_peak_positions(numeric),
            )
        else:
            peak_positions, _peak_detection = _cached_calculation(
                calculation_cache,
                "xrd_peak_positions_parameterized",
                lambda: xrd_peak_positions(
                    numeric,
                    xrd_peak_parameters=xrd_peak_parameters,
                ),
            )
        peaks = set(peak_positions)
        max_y = max((y for _, y in numeric), default=None)
        output = []
        for two_theta, intensity in numeric:
            normalized = intensity / max_y if max_y else None
            output.append([two_theta, intensity, normalized, 1 if two_theta in peaks else 0])
        return ["two_theta_deg", "intensity", "normalized_intensity", "peak_candidate_flag"], output

    if data_type == "UV-vis DRS":
        return uvvis_processed_table(numeric, rows)

    if data_type == "EIS":
        output = []
        for row in rows:
            frequency = first_numeric(row, ["frequency", "freq", "hz"])
            real = first_numeric(row, ["re(z)", "real", "zreal", "z'", "z’", "z′", "zre"])
            neg_imag = first_numeric(row, ["-im", "-im(z)", "negative imaginary", "-z\"", "-z''", "-z”", "zimag"])
            if neg_imag is None:
                imag = first_numeric(row, ["im(z)", "imaginary", "z\"", "z''", "z”", "zimag"])
                neg_imag = abs(imag) if imag is not None else None
            magnitude = first_numeric(row, ["|z|", "zmod", "modulus", "magnitude"])
            phase = first_numeric(row, ["phase"])
            if frequency is not None and real is not None and neg_imag is not None:
                if magnitude is None:
                    magnitude = sqrt(real * real + neg_imag * neg_imag)
                output.append([frequency, real, neg_imag, magnitude, phase])
        if output:
            return ["frequency", "real_impedance", "neg_imag_impedance", "impedance_magnitude", "phase"], output

    if data_type in {"PL", "FTIR", "Raman"}:
        max_y = max((y for _, y in numeric), default=None)
        valleys = set(
            _cached_calculation(
                calculation_cache,
                "spectral_valley_positions",
                lambda: local_valley_positions(numeric),
            )
        )
        auxiliary_columns = spectral_auxiliary_columns(rows)
        auxiliary_headers = [f"{safe_column_name(key)}_optional" for key in auxiliary_columns]
        baseline_records = _cached_calculation(
            calculation_cache,
            "spectral_baseline_records",
            lambda: spectral_package_baseline_records(numeric),
        )
        baseline_headers = ["pybaselines_baseline_optional", "pybaselines_corrected_intensity_optional"] if baseline_records else []
        output = []
        for index, (x_value, y_value) in enumerate(numeric):
            normalized = y_value / max_y if max_y else None
            optional_values = spectral_auxiliary_values(rows, auxiliary_columns, index)
            baseline_values: list[float | None] = []
            if baseline_records:
                baseline_values = [baseline_records[index][0], baseline_records[index][1]]
            if data_type == "FTIR":
                output.append([x_value, y_value, normalized, 1 if x_value in valleys else 0, *optional_values, *baseline_values])
            else:
                output.append([x_value, y_value, normalized, *optional_values, *baseline_values])
        if data_type == "FTIR":
            return ["x", "intensity", "normalized_intensity", "valley_candidate_flag", *auxiliary_headers, *baseline_headers], output
        return ["x", "intensity", "normalized_intensity", *auxiliary_headers, *baseline_headers], output

    if data_type in {"photocurrent", "photocurrent_response"}:
        return photocurrent_processed_table(numeric, rows)

    if data_type == "XPS":
        peak_positions = _cached_calculation(
            calculation_cache,
            "xps_peak_positions",
            lambda: local_peak_positions(numeric),
        )
        return xps_processed_table(numeric, rows, peak_positions=peak_positions)

    if data_type == "reaction_condition_screening":
        records = condition_screening_records(rows)
        if records:
            best = max((value for _, value in records), default=None)
            return (
                ["condition", "response_value", "best_condition_candidate_flag"],
                [[condition, value, 1 if best is not None and value == best else 0] for condition, value in records],
            )
        best = max((y for _, y in numeric), default=None)
        return (
            ["condition", "response_value", "best_condition_candidate_flag"],
            [[condition, value, 1 if best is not None and value == best else 0] for condition, value in numeric],
        )

    if data_type == "HPLC/LC exported data":
        return lc_processed_table(rows)

    if data_type == "BET":
        return bet_processed_table(rows, calculation_cache=calculation_cache)

    if data_type == "EPR":
        max_abs = max((abs(y) for _, y in numeric), default=None)
        frequency_lookup = epr_frequency_lookup(rows)
        magnetic_field_unit = epr_magnetic_field_unit(rows)
        output = []
        for field, intensity in numeric:
            normalized = intensity / max_abs if max_abs else None
            frequency = epr_frequency_for_field(rows, field, frequency_lookup)
            output.append(
                [
                    field,
                    intensity,
                    normalized,
                    epr_g_candidate(field, frequency, magnetic_field_unit),
                ]
            )
        if any(row[3] is not None for row in output):
            return ["magnetic_field", "intensity", "normalized_intensity", "g_candidate_optional"], output
        return ["magnetic_field", "intensity", "normalized_intensity"], [row[:3] for row in output]

    if data_type == "Mott-Schottky":
        row_output = mott_schottky_processed_rows(rows)
        if row_output:
            if any(record[2] is not None for record in row_output):
                return ["potential", "one_over_c_squared", "frequency_optional"], row_output
            return ["potential", "one_over_c_squared"], [record[:2] for record in row_output]
        if rows:
            return ["potential", "one_over_c_squared"], []
        output = [[potential, one_over_c2] for potential, one_over_c2 in mott_schottky_numeric(rows, numeric)]
        return ["potential", "one_over_c_squared"], output

    return ["x", "y"], [[x_value, y_value] for x_value, y_value in numeric]
