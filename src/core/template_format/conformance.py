from __future__ import annotations

import re

from src.core.template_numeric import _finite_float
from src.core.template_numeric import _paired_numeric_row_bounds
from src.core.template_numeric import _photocurrent_xy_series
from src.core.template_numeric import _shared_x_contiguous_y_series
from src.core.template_product_builder import _style_snapshot_axis_title_bold_required
from src.core.template_product_common import ProductContext
from src.core.template_style_validation import REVIEWED_TEMPLATE_VISIBLE_PLOTS
from src.core.template_style_validation import _adaptive_eis_style_cycle_snapshot
from src.origin.user_style import ResolvedPlotStyle

def _verified_otpu_conformance_reference(
    product_key: str,
    reference_style: dict[str, object],
    product_style: dict[str, object],
) -> dict[str, object]:
    if product_key in {"BET", "photocurrent", "UV-vis DRS", "Tauc"}:
        adjusted = dict(reference_style)
        data_dependent_fields = {
            "layer.x.from",
            "layer.x.to",
            "layer.y.from",
            "layer.y.to",
            "xb.x",
            "xb.y",
            "yl.x",
            "yl.y",
            "legend.x",
            "legend.y",
        }
        for section in ("layout_values", "audit_numeric_values"):
            expected = dict(reference_style.get(section) or {})
            actual = dict(product_style.get(section) or {})
            expected.update(
                {
                    field: actual[field]
                    for field in data_dependent_fields
                    if field in actual
                }
            )
            adjusted[section] = expected
        expected_strings = dict(reference_style.get("audit_string_values") or {})
        actual_strings = dict(product_style.get("audit_string_values") or {})
        # Axis titles remain fixed reviewed content.  Axis ranges/coordinates
        # and the legend text are current-data dependent for adaptive products.
        if "legend.text$" in actual_strings:
            expected_strings["legend.text$"] = actual_strings["legend.text$"]
        if product_key in {"UV-vis DRS", "Tauc"}:
            for field in ("xb.text$", "yl.text$"):
                if field in actual_strings:
                    expected_strings[field] = actual_strings[field]
        adjusted["audit_string_values"] = expected_strings
        return adjusted
    if product_key in {"PL", "Raman", "Mott-Schottky"}:
        adjusted = dict(reference_style)
        expected_strings = dict(reference_style.get("audit_string_values") or {})
        actual_strings = dict(product_style.get("audit_string_values") or {})
        if "legend.text$" in actual_strings:
            expected_strings["legend.text$"] = actual_strings["legend.text$"]
        adjusted["audit_string_values"] = expected_strings
        return adjusted
    if product_key not in {"EIS", "EPR"}:
        return reference_style
    adjusted = dict(reference_style)
    if product_key == "EIS":
        fields = {
            "layer.x.from", "layer.x.to", "layer.y.from", "layer.y.to",
            "legend.x", "legend.y", "legend.show",
            # Origin automatically moves titles away from tick-label extents when
            # current data require a different numeric tick format.  Preserve the
            # centered/template text styling, then audit visibility and overlap
            # separately instead of treating these perpendicular offsets as fixed.
            "xb.y", "yl.x",
        }
    else:
        # EPR only permits the current magnetic-field range and the resulting
        # horizontal-axis title coordinate to differ from its exact template.
        fields = {"layer.x.from", "layer.x.to", "xb.x", "xb.y"}
    for section in ("layout_values", "audit_numeric_values"):
        expected = dict(reference_style.get(section) or {})
        actual = dict(product_style.get(section) or {})
        expected.update({field: actual[field] for field in fields if field in actual})
        adjusted[section] = expected
    return adjusted


def _verified_otpu_style_contract(product_key: str) -> str:
    return (
        "preserve_exemplar_exact"
        if product_key in {"EIS", "Raman", "photocurrent", "FTIR"}
        else "verified_detached_otpu"
    )


def _verified_otpu_required_line_width_pt(
    product_key: str,
    style: ResolvedPlotStyle,
) -> float | None:
    # EIS preserves a template-specific width. The reviewed photocurrent Graph2
    # and FTIR assets are explicitly audited at the current 3 pt product policy.
    # Raman's reviewed graph spans two layers. The flattened page-level style
    # snapshot cannot read the third plot width reliably; its per-layer data
    # snapshot is validated explicitly after reopen instead.
    return None if product_key in {"EIS", "Raman", "Mott-Schottky", "XPS_in_situ", "XPS_non_in_situ", "XRD"} else style.line_width_pt


def _verified_otpu_axis_title_bold_policy(
    product_key: str,
    reference_style: dict[str, object],
) -> bool:
    if product_key in {"photocurrent", "FTIR"}:
        return _style_snapshot_axis_title_bold_required(reference_style)
    return True


def _adaptive_oth_json_readback_validation(
    product: ProductContext,
    plot_pairs: list[tuple[int, int]],
    product_style: dict[str, object],
    decision: dict[str, object] | None,
    conformance: dict[str, object],
    *,
    current_data_validation: dict[str, object] | None = None,
) -> dict[str, object]:
    if str((decision or {}).get("selected_mode") or "") != "oth-json":
        return {"ok": True, "status": "not_required", "series_cardinality_relaxed": False}
    expected = len(plot_pairs)
    try:
        actual = int(product_style.get("plot_count") or 0)
    except (TypeError, ValueError):
        actual = 0
    contract_count = int((decision or {}).get("contract_series_count") or 0)
    relaxed = contract_count > 0 and expected != contract_count
    failures: list[str] = []
    if actual != expected:
        failures.append(
            f"reopened graph has {actual} curves; current CSV requires {expected}"
        )
    raw_visibility = product_style.get("plot_visibility")
    visibility = (
        [_finite_float(value) for value in raw_visibility]
        if isinstance(raw_visibility, list)
        else []
    )
    all_current_plots_visible = (
        len(visibility) == expected
        and all(value is not None and value > 0.5 for value in visibility)
    )
    requires_all_current_plots_visible = relaxed or product.product_key in {
        "EIS",
        "EPR",
        "PL",
        "UV-vis DRS",
        "Tauc",
        "XRD",
    }
    if requires_all_current_plots_visible and not all_current_plots_visible:
        failures.append(
            "not every current CSV curve is visible after adaptive save/reopen"
        )
    if not relaxed and str(conformance.get("status") or "").casefold() == "fail":
        failures.append("fixed-cardinality OTH+JSON style conformance failed")
    requires_current_data_match = product.product_key in {
        "BET",
        "EIS",
        "EPR",
        "PL",
        "Raman",
        "photocurrent",
        "Mott-Schottky",
        "UV-vis DRS",
        "Tauc",
        "XPS_in_situ",
        "XPS_non_in_situ",
        "XRD",
    }
    current_data_match = bool(
        isinstance(current_data_validation, dict)
        and current_data_validation.get("ok") is True
        and current_data_validation.get("status") == "matched"
    )
    if requires_current_data_match and not current_data_match:
        failures.append("reopened graph X/Y values do not match the current processed CSV")
    xrd_structure: dict[str, object] = {"ok": True, "status": "not_required"}
    if product.product_key == "XRD":
        try:
            layer_count = int(product_style.get("layer_count") or 0)
        except (TypeError, ValueError):
            layer_count = 0
        xrd_structure = {
            "ok": layer_count == 1 and actual == expected,
            "status": "matched" if layer_count == 1 and actual == expected else "mismatch",
            "expected_layer_count": 1,
            "actual_layer_count": layer_count,
            "expected_plot_count": expected,
            "actual_plot_count": actual,
        }
        if layer_count != 1:
            failures.append(
                f"adaptive XRD must reopen as one layer; found {layer_count}"
            )
    epr_structure: dict[str, object] = {"ok": True, "status": "not_required"}
    if product.product_key == "EPR":
        try:
            layer_count = int(product_style.get("layer_count") or 0)
        except (TypeError, ValueError):
            layer_count = 0
        epr_structure = {
            "ok": layer_count == 1 and actual == expected,
            "status": "matched" if layer_count == 1 and actual == expected else "mismatch",
            "expected_layer_count": 1,
            "actual_layer_count": layer_count,
            "expected_plot_count": expected,
            "actual_plot_count": actual,
        }
        if layer_count != 1:
            failures.append(f"adaptive EPR must reopen as one layer; found {layer_count}")
    eis_structure: dict[str, object] = {"ok": True, "status": "not_required"}
    if product.product_key == "EIS":
        try:
            layer_count = int(product_style.get("layer_count") or 0)
        except (TypeError, ValueError):
            layer_count = 0
        eis_structure = {
            "ok": layer_count == 1 and actual == expected,
            "status": "matched" if layer_count == 1 and actual == expected else "mismatch",
            "expected_layer_count": 1,
            "actual_layer_count": layer_count,
            "expected_plot_count": expected,
            "actual_plot_count": actual,
        }
        if layer_count != 1:
            failures.append(f"adaptive EIS must reopen as one layer; found {layer_count}")
    return {
        "ok": not failures,
        "product_key": product.product_key,
        "status": "accepted" if not failures else "blocked",
        "message": (
            "Adaptive OTH+JSON graph curve count matches the current CSV after save/reopen."
            if not failures
            else "; ".join(failures)
        ),
        "current_csv_pair_count": expected,
        "reopened_plot_count": actual,
        "contract_series_count": contract_count,
        "series_cardinality_relaxed": relaxed,
        "all_current_plots_visible": all_current_plots_visible,
        "all_current_plots_visible_required": requires_all_current_plots_visible,
        "one_to_one_claim_allowed": False,
        "saved_reopened": True,
        "native_tif_600dpi_required": True,
        "current_plot_values_match_csv": (
            current_data_match if requires_current_data_match else None
        ),
        "current_data_validation": dict(current_data_validation or {}),
        "xrd_adaptive_structure": xrd_structure,
        "epr_adaptive_structure": epr_structure,
        "eis_adaptive_structure": eis_structure,
    }


def _adaptive_photocurrent_validation_ranges(
    rows: list[list[object]],
    plot_pairs: list[tuple[int, int]],
    *,
    mask_negative_x: bool = False,
    shared_x_variable_y: bool = False,
) -> list[dict[str, object]]:
    series = (
        _shared_x_contiguous_y_series(rows, plot_pairs)
        if shared_x_variable_y
        else _photocurrent_xy_series(rows, plot_pairs)
    )
    if len(series) != len(plot_pairs):
        return []
    ranges: list[dict[str, object]] = []
    for (x_column, y_column), (x_values, _y_values) in zip(plot_pairs, series):
        bounds = (
            _paired_numeric_row_bounds(rows, x_column - 1, y_column - 1)
            if shared_x_variable_y
            else (1, len(x_values))
        )
        if bounds is None:
            return []
        row_from, row_to = bounds
        record: dict[str, int | list[int]] = {
            "x_col": x_column,
            "y_col": y_column,
            "row_from": row_from,
            "row_to": row_to,
            "source_x_index": x_column - 1,
            "source_y_index": y_column - 1,
            "source_row_from": row_from,
            "source_row_to": row_to,
        }
        if mask_negative_x:
            record["expected_y_masked_rows"] = [
                row_index
                for row_index, value in enumerate(x_values, start=1)
                if value < -1.0e-8
            ]
        ranges.append(record)
    return ranges


def _adaptive_series_count_conformance(
    conformance: dict[str, object],
    validation: dict[str, object],
) -> dict[str, object]:
    payload = dict(conformance)
    raw_issues = conformance.get("issues")
    issues = [dict(value) for value in raw_issues if isinstance(value, dict)] if isinstance(raw_issues, list) else []
    cardinality_fields = {
        "plot_count",
        "plot_colors",
        "plot_line_colors",
        "plot_line_widths",
        "plot_line_styles",
        "plot_symbol_shapes",
        "plot_symbol_sizes",
        "marker_shapes",
        "marker_sizes",
        "plot_visibility",
    }
    cardinality_changed = (
        int(validation.get("current_csv_pair_count") or 0)
        != int(validation.get("contract_series_count") or 0)
    )
    all_current_plots_visible = validation.get("all_current_plots_visible") is True

    def intentional_adaptive_difference(issue: dict[str, object]) -> bool:
        field = str(issue.get("field") or "")
        if field in cardinality_fields:
            return True
        if (
            field == "layer_count"
            and cardinality_changed
            and str(validation.get("product_key") or "") == "Raman"
        ):
            # The fixed Raman OTPU uses a second overlay layer for its middle
            # trace.  Variable-cardinality OTH+JSON instead builds one native
            # Origin layer containing exactly the current spectra.
            return all_current_plots_visible
        # A fixed template may intentionally hide surplus reference plots.  In
        # an adaptive graph every plot represents current input data, so those
        # plots must be visible.  Treat that indexed visibility difference as
        # part of the cardinality adaptation only after readback proves that
        # every current plot is visible; other indexed style differences remain
        # hard conformance issues.
        return (
            cardinality_changed
            and all_current_plots_visible
            and re.fullmatch(r"plot_visibility\[\d+\]", field) is not None
        )

    retained = [
        issue
        for issue in issues
        if not intentional_adaptive_difference(issue)
    ]
    payload["original_status"] = conformance.get("status", "")
    payload["original_issues"] = issues
    payload["issues"] = retained
    payload["status"] = (
        "fail"
        if any(str(item.get("severity") or "").casefold() == "fail" for item in retained)
        else "pass"
    )
    payload["adaptive_series_cardinality_relaxed"] = True
    payload["adaptive_validation"] = dict(validation)
    return payload


def _adaptive_uvvis_conformance_reference(
    product_key: str,
    style_snapshot: dict[str, object],
    data_snapshot: dict[str, object],
    series_count: int,
) -> dict[str, object]:
    raw_plots = data_snapshot.get("plots") if isinstance(data_snapshot, dict) else None
    if not isinstance(raw_plots, list) or series_count <= 0:
        return dict(style_snapshot)
    plots = [dict(value) for value in raw_plots if isinstance(value, dict)]
    visible_start = 3 if product_key == "UV-vis DRS" else 1
    visible_count = 3 if product_key == "UV-vis DRS" else 2
    visible_plots = plots[visible_start : visible_start + visible_count]
    if not visible_plots:
        return dict(style_snapshot)
    result = dict(style_snapshot)
    data_style_fields = {
        "plot_colors": "color",
        "plot_line_colors": "line_color",
        "plot_line_widths": "line_width_origin_units",
        "marker_shapes": "symbol_shape",
        "marker_sizes": "symbol_size",
    }
    for field, data_style_field in data_style_fields.items():
        values = [
            (plot.get("style") or {}).get(data_style_field)
            if isinstance(plot.get("style"), dict)
            else None
            for plot in visible_plots
        ]
        if any(value is None for value in values):
            continue
        result[field] = [values[index % len(values)] for index in range(series_count)]
    result["plot_visibility"] = [1.0] * series_count
    result["plot_count"] = series_count
    return result


def _adaptive_epr_conformance_reference(
    style_snapshot: dict[str, object],
    data_snapshot: dict[str, object],
    series_count: int,
    product_style: dict[str, object],
) -> dict[str, object]:
    """Compare invariant EPR style while separately gating current data geometry."""

    raw_plots = data_snapshot.get("plots") if isinstance(data_snapshot, dict) else None
    plots = [dict(value) for value in raw_plots if isinstance(value, dict)] if isinstance(raw_plots, list) else []
    if len(plots) != 3 or series_count <= 0:
        return dict(style_snapshot)
    plots.sort(
        key=lambda value: (
            int(value.get("layer_index") or 0),
            int(value.get("plot_index") or 0),
        )
    )
    result = dict(style_snapshot)
    style_fields = {
        "plot_colors": "color",
        "plot_line_colors": "line_color",
        "plot_line_widths": "line_width_origin_units",
        "marker_shapes": "symbol_shape",
        "marker_sizes": "symbol_size",
    }
    for field, style_field in style_fields.items():
        values = [
            (plot.get("style") or {}).get(style_field)
            if isinstance(plot.get("style"), dict)
            else None
            for plot in plots
        ]
        if any(value is None for value in values):
            continue
        result[field] = [values[index % 3] for index in range(series_count)]
    result["plot_count"] = series_count
    result["layer_count"] = 1
    result["plot_visibility"] = [1.0] * series_count

    current_layout = dict(product_style.get("layout_values") or {})
    layout = dict(result.get("layout_values") or {})
    for field in (
        "layer.x.from",
        "layer.x.to",
        "layer.y.from",
        "layer.y.to",
        "xb.x",
        "xb.y",
        "yl.x",
        "yl.y",
        "legend.x",
        "legend.y",
        "legend.fsize",
    ):
        if field in current_layout:
            layout[field] = current_layout[field]
    result["layout_values"] = layout
    audit = dict(result.get("audit_numeric_values") or {})
    for field in (
        "legend.x",
        "legend.y",
        "legend.fsize",
    ):
        if field in current_layout:
            audit[field] = current_layout[field]
    result["audit_numeric_values"] = audit
    return result


def _adaptive_eis_conformance_reference(
    style_snapshot: dict[str, object],
    data_snapshot: dict[str, object],
    series_count: int,
    product_style: dict[str, object],
) -> dict[str, object]:
    """Keep EIS geometry invariant while cycling the reviewed visible markers."""
    result = _verified_otpu_conformance_reference(
        "EIS",
        style_snapshot,
        product_style,
    )
    cycle_snapshot = _adaptive_eis_style_cycle_snapshot(data_snapshot)
    plots = [
        dict(value)
        for value in cycle_snapshot.get("plots", [])
        if isinstance(value, dict)
    ]
    if len(plots) != len(REVIEWED_TEMPLATE_VISIBLE_PLOTS["EIS"]) or series_count <= 0:
        return result
    style_fields = {
        "plot_colors": "color",
        "plot_line_colors": "line_color",
        "plot_line_widths": "line_width_origin_units",
        "marker_shapes": "symbol_shape",
        "marker_sizes": "symbol_size",
    }
    for field, style_field in style_fields.items():
        values = [
            (plot.get("style") or {}).get(style_field)
            if isinstance(plot.get("style"), dict)
            else None
            for plot in plots
        ]
        if any(value is None for value in values):
            continue
        result[field] = [values[index % len(values)] for index in range(series_count)]
    result["plot_count"] = series_count
    result["layer_count"] = 1
    result["plot_visibility"] = [1.0] * series_count
    expected_strings = dict(result.get("audit_string_values") or {})
    actual_strings = dict(product_style.get("audit_string_values") or {})
    if "legend.text$" in actual_strings:
        expected_strings["legend.text$"] = actual_strings["legend.text$"]
    result["audit_string_values"] = expected_strings
    return result


def _adaptive_pl_conformance_reference(
    style_snapshot: dict[str, object],
    product_style: dict[str, object],
) -> dict[str, object]:
    """Keep PL formatting invariant while allowing current-data geometry/text."""

    result = dict(style_snapshot)
    data_dependent_fields = {
        "layer.x.from",
        "layer.x.to",
        "layer.y.from",
        "layer.y.to",
        "xb.x",
        "xb.y",
        "yl.x",
        "yl.y",
        "legend.x",
        "legend.y",
    }
    for section in ("layout_values", "audit_numeric_values"):
        expected = dict(style_snapshot.get(section) or {})
        actual = dict(product_style.get(section) or {})
        expected.update(
            {
                field: actual[field]
                for field in data_dependent_fields
                if field in actual
            }
        )
        result[section] = expected
    expected_strings = dict(style_snapshot.get("audit_string_values") or {})
    actual_strings = dict(product_style.get("audit_string_values") or {})
    if "legend.text$" in actual_strings:
        expected_strings["legend.text$"] = actual_strings["legend.text$"]
    result["audit_string_values"] = expected_strings
    return result


def _adaptive_raman_conformance_reference(
    style_snapshot: dict[str, object],
    data_snapshot: dict[str, object],
    series_count: int,
) -> dict[str, object]:
    """Build the Raman adaptive style sequence in natural source-column order."""

    raw_plots = data_snapshot.get("plots") if isinstance(data_snapshot, dict) else None
    if not isinstance(raw_plots, list) or not raw_plots or series_count <= 0:
        return dict(style_snapshot)
    indexed_plots = [
        (index, value)
        for index, value in enumerate(raw_plots)
        if isinstance(value, dict)
    ]
    if len(indexed_plots) != len(raw_plots):
        return dict(style_snapshot)
    natural_plots = [
        value
        for _index, value in sorted(
            indexed_plots,
            key=lambda item: (
                str(item[1].get("book_name") or ""),
                int(item[1].get("sheet_index") or 0),
                int(item[1].get("x_col_index") or 0),
            ),
        )
    ]
    result = dict(style_snapshot)
    data_style_fields = {
        "plot_colors": "color",
        "plot_line_colors": "line_color",
        "plot_line_widths": "line_width_origin_units",
        "marker_shapes": "symbol_shape",
        "marker_sizes": "symbol_size",
    }
    for field, data_style_field in data_style_fields.items():
        natural_values = [
            (plot.get("style") or {}).get(data_style_field)
            if isinstance(plot.get("style"), dict)
            else None
            for plot in natural_plots
        ]
        if any(value is None for value in natural_values):
            continue
        result[field] = [
            natural_values[index % len(natural_values)]
            for index in range(series_count)
        ]
    visibility = style_snapshot.get("plot_visibility")
    if isinstance(visibility, list) and visibility:
        result["plot_visibility"] = [1.0] * series_count
    result["plot_count"] = series_count
    return result
