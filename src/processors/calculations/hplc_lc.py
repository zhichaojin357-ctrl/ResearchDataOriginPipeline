from __future__ import annotations

from .common import column_values, first_numeric, linear_r_squared, linear_regression, matching_key


def lc_results(numeric: list[tuple[float, float]], rows: list[dict[str, str]]) -> dict:
    # Processor rows are already normalized by the table reader. Public table
    # adapters retain their DataFrame/iterable conversion at their boundary.
    mode = lc_export_mode(rows)
    result = {
        "lc_export_mode": mode,
    }
    if mode == "ambiguous":
        result.update(
            {
                "lc_manual_review_required": True,
                "lc_missing_fields": lc_missing_fields(rows),
                "lc_plot_intent": build_hplc_lc_plot_intent(mode),
            }
        )
        return result

    if mode == "calibration_curve":
        candidate = lc_calibration_candidate(rows)
        result.update(
            {
                "lc_plot_intent": build_hplc_lc_plot_intent(mode),
                "lc_calibration_candidate": {
                    **candidate,
                    "forbidden_claims": hplc_lc_forbidden_candidate_claims(),
                },
            }
        )
        return result

    result["retention_time_range"] = [numeric[0][0], numeric[-1][0]] if numeric else []
    if mode == "peak_table":
        areas = column_values(rows, ["area", "peak area"])
        result.update(
            {
                "peak_area_total_candidate": sum(areas) if areas else None,
                "lc_candidate_peaks": lc_candidate_peak_rows(rows),
                "lc_requires_manual_calibration": True,
                "lc_quantification_boundary": "requires_manual_calibration",
                "lc_plot_intent": build_hplc_lc_plot_intent(mode),
            }
        )
    else:
        result["lc_plot_intent"] = build_hplc_lc_plot_intent(mode)
    blocked_reason = lc_quantification_blocked_reason(rows)
    if blocked_reason:
        result["lc_quantification_blocked_reason"] = blocked_reason
    return result


def lc_processed_table(rows: list[dict[str, str]]) -> tuple[list[str], list[list[float | str | None]]]:
    mode = lc_export_mode(rows)
    if mode == "ambiguous":
        return (
            ["manual_review_reason", "missing_fields"],
            [["ambiguous_exported_table", ";".join(lc_missing_fields(rows))]],
        )
    if mode == "calibration_curve":
        output = []
        analyte_key = lc_analyte_key(rows)
        for row in rows:
            concentration = first_numeric(row, ["concentration", "standard concentration"])
            response = first_numeric(row, ["response", "peak area", "area"])
            if concentration is None or response is None:
                continue
            analyte = str(row.get(analyte_key, "")).strip() if analyte_key else ""
            output.append([concentration, response, analyte or None, True])
        return ["concentration", "response", "analyte_optional", "manual_check_required"], output

    peak_name_key = lc_peak_name_key(rows) if mode == "peak_table" else None
    output = []
    for row in rows:
        retention_time = first_numeric(row, ["retention", "rt", "time"])
        signal = first_numeric(row, ["intensity", "absorbance", "signal", "mau"])
        area = first_numeric(row, ["area", "peak area"])
        height = first_numeric(row, ["height", "peak height"])
        if retention_time is None:
            continue
        if mode == "peak_table":
            record: list[float | str | None] = [retention_time, signal, area, height]
            if peak_name_key:
                record.append(str(row.get(peak_name_key, "")).strip() or None)
            output.append(record)
        else:
            output.append([retention_time, signal])
    if mode == "peak_table":
        headers = ["retention_time_min", "signal", "peak_area_optional", "peak_height_optional"]
        if peak_name_key:
            headers.append("peak_name_optional")
        return headers, output
    return ["retention_time_min", "signal"], output


def lc_export_mode(rows: list[dict[str, str]]) -> str:
    if not rows:
        return "ambiguous"
    if lc_has_calibration_table(rows):
        return "calibration_curve"
    if matching_key(rows[0], ["area", "peak area", "height", "peak height"]):
        return "peak_table"
    if matching_key(rows[0], ["retention", "rt", "time"]) and matching_key(rows[0], ["intensity", "absorbance", "signal", "mau"]):
        return "chromatogram"
    return "ambiguous"


def classify_hplc_lc_exported_table(table: object) -> str:
    return lc_export_mode(hplc_lc_table_rows(table))


def extract_hplc_lc_chromatogram_candidate(table: object) -> dict[str, object]:
    rows = hplc_lc_table_rows(table)
    points = hplc_lc_chromatogram_points(rows)
    return {
        "candidate": True,
        "mode": "chromatogram",
        "point_count": len(points),
        "retention_time_range": [points[0][0], points[-1][0]] if points else [],
        "x_axis": "retention_time_min",
        "y_axis": "signal",
        "manual_check_required": True,
        "forbidden_claims": hplc_lc_forbidden_candidate_claims(),
        "plot_intent": build_hplc_lc_plot_intent("chromatogram"),
    }


def extract_hplc_lc_peak_table_candidate(table: object) -> dict[str, object]:
    rows = hplc_lc_table_rows(table)
    peaks = lc_candidate_peak_rows(rows)
    areas = [float(peak["area"]) for peak in peaks if peak.get("area") is not None]
    return {
        "candidate": True,
        "mode": "peak_table",
        "peaks": peaks,
        "peak_count": len(peaks),
        "peak_area_total_candidate": sum(areas) if areas else None,
        "requires_manual_calibration": True,
        "requires_manual_mapping": True,
        "manual_check_required": True,
        "forbidden_claims": hplc_lc_forbidden_candidate_claims(),
        "plot_intent": build_hplc_lc_plot_intent("peak_table"),
    }


def extract_hplc_lc_calibration_candidate(table: object) -> dict[str, object]:
    rows = hplc_lc_table_rows(table)
    candidate = lc_calibration_candidate(rows)
    return {
        "candidate": True,
        "mode": "calibration_curve",
        **candidate,
        "requires_manual_mapping": True,
        "forbidden_claims": hplc_lc_forbidden_candidate_claims(),
        "plot_intent": build_hplc_lc_plot_intent("calibration_curve"),
    }


def build_hplc_lc_manual_review_reason(table: object) -> dict[str, object]:
    rows = hplc_lc_table_rows(table)
    return {
        "manual_review_required": True,
        "reason": "ambiguous_exported_table",
        "missing_fields": lc_missing_fields(rows),
    }


def build_hplc_lc_plot_intent(mode: str) -> dict[str, object]:
    if mode == "chromatogram":
        return {
            "candidate": True,
            "plot_type": "chromatogram",
            "x_axis": "retention_time_min",
            "y_axis": "signal",
            "manual_check_required": True,
        }
    if mode == "peak_table":
        return {
            "candidate": True,
            "plot_type": "peak_table_summary",
            "x_axis": "retention_time_min",
            "y_axis": "peak_area_optional",
            "manual_check_required": True,
        }
    if mode == "calibration_curve":
        return {
            "candidate": True,
            "plot_type": "calibration_curve",
            "x_axis": "concentration",
            "y_axis": "response",
            "manual_check_required": True,
        }
    return {
        "candidate": False,
        "reason": "ambiguous_exported_table",
    }


def hplc_lc_table_rows(table: object) -> list[dict[str, str]]:
    if table is None:
        return []
    if isinstance(table, list):
        raw_rows = table
    elif hasattr(table, "to_dict"):
        raw_rows = table.to_dict(orient="records")  # type: ignore[call-arg]
    else:
        raw_rows = list(table) if not isinstance(table, (str, bytes)) else []
    rows: list[dict[str, str]] = []
    for row in raw_rows:
        if not isinstance(row, dict):
            continue
        rows.append({str(key): "" if value is None else str(value) for key, value in row.items()})
    return rows


def hplc_lc_chromatogram_points(rows: list[dict[str, str]]) -> list[tuple[float, float]]:
    points = []
    for row in rows:
        retention_time = first_numeric(row, ["retention", "rt", "time"])
        signal = first_numeric(row, ["intensity", "absorbance", "signal", "mau"])
        if retention_time is not None and signal is not None:
            points.append((retention_time, signal))
    return points


def hplc_lc_forbidden_candidate_claims() -> list[str]:
    return [
        "no_peak_identity_assignment",
        "no_product_identity_assignment",
        "no_conversion_selectivity_yield_without_calibration_mapping",
    ]


def lc_quantification_blocked_reason(rows: list[dict[str, str]]) -> str | None:
    if not rows:
        return None
    has_quantification_or_identity = matching_key(
        rows[0],
        ["concentration", "amount", "conversion", "selectivity", "yield", "product", "identity"],
    )
    has_calibration_evidence = matching_key(
        rows[0],
        ["calibration", "standard curve", "response factor", "external standard", "internal standard"],
    )
    if has_quantification_or_identity and not has_calibration_evidence:
        return "LC quantification/product-identity fields require calibration evidence and manual confirmation; no conversion/selectivity/product candidates were computed."
    return None


def lc_has_calibration_table(rows: list[dict[str, str]]) -> bool:
    if not rows:
        return False
    first = rows[0]
    return bool(
        matching_key(first, ["concentration", "standard concentration"])
        and matching_key(first, ["response", "peak area", "area"])
        and lc_analyte_key(rows)
    )


def lc_analyte_key(rows: list[dict[str, str]]) -> str | None:
    if not rows:
        return None
    return matching_key(rows[0], ["analyte", "manual mapping", "compound", "standard name"])


def lc_peak_name_key(rows: list[dict[str, str]]) -> str | None:
    if not rows:
        return None
    return matching_key(rows[0], ["peak name"])


def lc_missing_fields(rows: list[dict[str, str]]) -> list[str]:
    if not rows:
        return ["time_or_retention_time", "signal_or_peak_area_or_calibration_response"]
    first = rows[0]
    missing = []
    if not matching_key(first, ["retention", "rt", "time"]) and not matching_key(first, ["concentration", "standard concentration"]):
        missing.append("time_or_retention_time")
    if not (
        matching_key(first, ["intensity", "absorbance", "signal", "mau"])
        or matching_key(first, ["area", "peak area", "height", "peak height", "response"])
    ):
        missing.append("signal_or_peak_area_or_calibration_response")
    if matching_key(first, ["concentration", "standard concentration"]) and not lc_analyte_key(rows):
        missing.append("analyte_or_manual_mapping")
    return missing or ["unrecognized_hplc_lc_export_shape"]


def lc_candidate_peak_rows(rows: list[dict[str, str]]) -> list[dict[str, float | str | None]]:
    peak_name_key = lc_peak_name_key(rows)
    candidates = []
    for row in rows:
        retention_time = first_numeric(row, ["retention", "rt", "time"])
        area = first_numeric(row, ["area", "peak area"])
        height = first_numeric(row, ["height", "peak height"])
        if retention_time is None:
            continue
        peak_name = str(row.get(peak_name_key, "")).strip() if peak_name_key else None
        candidates.append(
            {
                "retention_time": retention_time,
                "area": area,
                "height": height,
                "peak_name": peak_name or None,
                "identity_assignment": "unassigned_manual_mapping_required",
            }
        )
    return candidates


def lc_calibration_candidate(rows: list[dict[str, str]]) -> dict[str, float | int | str | bool | None]:
    points = []
    for row in rows:
        concentration = first_numeric(row, ["concentration", "standard concentration"])
        response = first_numeric(row, ["response", "peak area", "area"])
        if concentration is not None and response is not None:
            points.append((concentration, response))

    analyte = None
    analyte_key = lc_analyte_key(rows)
    if analyte_key:
        for row in rows:
            value = str(row.get(analyte_key, "")).strip()
            if value:
                analyte = value
                break

    candidate: dict[str, float | int | str | bool | None] = {
        "fit_method": "ordinary_least_squares_candidate",
        "point_count": len(points),
        "analyte": analyte,
        "manual_check_required": True,
    }
    if len(points) >= 2:
        slope, intercept = linear_regression(points)
        candidate.update(
            {
                "slope": slope,
                "intercept": intercept,
                "r_squared": linear_r_squared(points, slope, intercept),
            }
        )
    else:
        candidate.update({"slope": None, "intercept": None, "r_squared": None})
    return candidate
