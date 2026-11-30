from __future__ import annotations

from statistics import median
import heapq
import math
import re

from src.core.template_numeric import _finite_float
from src.core.template_numeric import _finite_numeric_value
from src.core.template_numeric import _mott_schottky_candidate_guides
from src.core.template_numeric import _padded_axis_bounds
from src.core.template_numeric import _photocurrent_axis_series_match
from src.core.template_numeric import _photocurrent_reference_xy_series
from src.core.template_numeric import _photocurrent_xy_series
from src.core.template_numeric import _shared_x_contiguous_y_series
from src.core.template_product_builder import _csv_bounds_for_columns
from src.core.template_product_builder import is_template_xrd_reference_stick_header
from src.core.template_product_common import ProductContext
from src.origin.operations import quote_labtalk
from src.origin.text_format import origin_bold_text
from src.origin.user_style import ResolvedPlotStyle
from src.core.template_format import legends_styles
from src.core.template_format import objects_io
from src.core.template_format import xrd_policies


def _photocurrent_y_bounds(
    y_min: float,
    y_max: float,
    *,
    template_y_from: float,
    template_y_to: float,
    reference_series: list[tuple[list[float], list[float]]],
    current_series_count: int,
) -> tuple[float, float]:
    """Compute Y bounds for changed photocurrent data preserving exemplar top headroom."""
    ref_y_values = [value for series in reference_series for value in series[1]]
    if ref_y_values and y_max > y_min and template_y_to > template_y_from:
        ref_y_max = max(ref_y_values)
        exemplar_top_fraction = (template_y_to - ref_y_max) / (template_y_to - template_y_from)
        if template_y_from < ref_y_max < template_y_to and exemplar_top_fraction > 0.08:
            extra_series = max(0, int(current_series_count) - len(reference_series))
            target_top_fraction = min(0.55, max(0.32, exemplar_top_fraction) + 0.08 * extra_series)
            span = y_max - y_min
            y_from = y_min - 0.08 * span
            y_to = y_max + (target_top_fraction / (1.0 - target_top_fraction)) * (y_max - y_from)
            return (y_from, y_to)
    return _padded_axis_bounds(y_min, y_max)


def _nice_axis_increment(span: float, *, target_ticks: int = 6) -> float:
    """A 1/2/5 x 10^k major-tick step giving about ``target_ticks`` intervals."""
    raw = abs(span) / max(target_ticks, 1)
    if raw <= 0 or not math.isfinite(raw):
        return 1.0
    magnitude = 10 ** math.floor(math.log10(raw))
    for factor in (1.0, 2.0, 5.0, 10.0):
        if raw <= factor * magnitude:
            return factor * magnitude
    return 10.0 * magnitude


def _apply_mott_schottky_data_axis_range(
    operations: object,
    graph_name: str,
    product: ProductContext,
    *,
    set_axis_range: object,
    reference_style_snapshot: dict[str, object] | None,
) -> dict[str, object]:
    """Keep the reviewed axes while every visible point fits; otherwise widen.

    Rows with negative potential are masked by the reviewed display policy, so
    only the remaining points are visible and decide the range.  An axis is
    rescaled only when visible data leave it, with a 1/2/5 tick step so a much
    larger range does not crowd the fixed reviewed increment.
    """

    try:
        headers, rows = objects_io._read_processed_csv(product.processed_data)
    except (OSError, ValueError) as exc:
        return {"applied": False, "reason": f"mott_processed_data_unavailable: {exc}"}
    pairs = objects_io._processed_csv_plot_pairs(product, headers)
    x_values: list[float] = []
    y_values: list[float] = []
    for x_col, y_col in pairs:
        for row in rows:
            if x_col - 1 >= len(row) or y_col - 1 >= len(row):
                continue
            x_value = _finite_numeric_value(row[x_col - 1])
            y_value = _finite_numeric_value(row[y_col - 1])
            if x_value is None or y_value is None or x_value < -1.0e-8:
                continue
            x_values.append(x_value)
            y_values.append(y_value)
    if not pairs or not x_values:
        return {"applied": False, "reason": "mott_visible_points_unavailable"}
    # Candidate tangent guides run down to the potential axis; keep where each
    # one meets it inside the frame too.
    guides = _mott_schottky_candidate_guides(headers, rows, series_count=len(pairs)).get("guides", [])
    for guide in guides:
        x_values.append(float(guide["x_start"]))
        y_values.append(0.0)
    layout = reference_style_snapshot.get("layout_values") if isinstance(reference_style_snapshot, dict) else None
    template = {
        axis: (
            objects_io._snapshot_axis_value(layout, f"layer.{axis}.from"),
            objects_io._snapshot_axis_value(layout, f"layer.{axis}.to"),
        )
        for axis in ("x", "y")
    }
    if any(low is None or high is None or high <= low for low, high in template.values()):
        return {"applied": False, "reason": "mott_reference_axis_range_unavailable"}
    extent = {"x": (min(x_values), max(x_values)), "y": (min(y_values), max(y_values))}
    inside = {
        axis: template[axis][0] <= extent[axis][0] and extent[axis][1] <= template[axis][1]
        for axis in ("x", "y")
    }
    record: dict[str, object] = {
        "applied": True,
        "visible_point_count": len(x_values) - len(guides),
        "guide_axis_intercepts": [float(guide["x_start"]) for guide in guides],
        "source_x_min": extent["x"][0],
        "source_x_max": extent["x"][1],
        "source_y_min": extent["y"][0],
        "source_y_max": extent["y"][1],
    }
    if inside["x"] and inside["y"]:
        return {
            **record,
            "method": "mott_visible_data_inside_reviewed_axis_bounds",
            "decision": "template_preserved",
            "range_changed": False,
            "x_title_on_page": _keep_mott_x_title_on_page(operations, graph_name),
        }
    bounds = {
        axis: (
            (None, None)
            if inside[axis]
            else _padded_axis_bounds(extent[axis][0], extent[axis][1], zero_floor=extent[axis][0] >= 0)
        )
        for axis in ("x", "y")
    }
    # The reviewed X title is attached to the axis scales, so a new range would
    # move it.  Pin it to the layer frame first: the frame does not change, and
    # the reviewed title is already centred under it.  (Page attachment is not
    # used: Origin then draws the title about 86 page units lower than its
    # reported box, below the page edge on this template.)
    pinned = operations.run_labtalk(f'win -a "{quote_labtalk(graph_name)}"; layer -s 1; xb.attach=0;')
    if not getattr(pinned, "ok", False):
        return {"applied": False, "reason": "mott_x_title_pin_failed"}
    result = set_axis_range(
        graph_name,
        x_min=bounds["x"][0],
        x_max=bounds["x"][1],
        y_min=bounds["y"][0],
        y_max=bounds["y"][1],
    )
    if not getattr(result, "ok", False):
        return {"applied": False, "reason": getattr(result, "message", "set_axis_range_failed")}
    commands: list[str] = []
    increments: dict[str, float] = {}
    for axis in ("x", "y"):
        if inside[axis]:
            continue
        low, high = bounds[axis]
        increments[axis] = _nice_axis_increment(high - low)
        commands.append(f"layer.{axis}.inc={increments[axis]:.12g};")
        if axis == "y":
            commands.append("yl.y=(layer.y.from+layer.y.to)/2; yl.attach=1;")
    centered = operations.run_labtalk(f'win -a "{quote_labtalk(graph_name)}"; ' + " ".join(commands))
    if not getattr(centered, "ok", False):
        return {"applied": False, "reason": "mott_axis_increment_or_title_recentering_failed"}
    record["x_title_on_page"] = _keep_mott_x_title_on_page(operations, graph_name)
    return {
        **record,
        "method": "mott_visible_data_bounds_after_reviewed_style",
        "decision": "adaptive_xy" if not inside["x"] and not inside["y"] else ("adaptive_x" if not inside["x"] else "adaptive_y"),
        "range_changed": True,
        "x_min": template["x"][0] if inside["x"] else bounds["x"][0],
        "x_max": template["x"][1] if inside["x"] else bounds["x"][1],
        "y_min": template["y"][0] if inside["y"] else bounds["y"][0],
        "y_max": template["y"][1] if inside["y"] else bounds["y"][1],
        "major_increments": increments,
        "axis_titles_recentered": True,
    }


_MOTT_X_TITLE_PAGE_MARGIN = 40


def _keep_mott_x_title_on_page(operations: object, graph_name: str) -> dict[str, object]:
    """Lift the X-axis title so its box ends inside the page.

    The reviewed Mott-Schottky reference already places the title box 38 page
    units (0.001 in) below the page edge, which cuts the descenders.  Only the
    vertical position changes, and only when the box crosses the edge.
    """

    margin = _MOTT_X_TITLE_PAGE_MARGIN
    command = (
        f'win -a "{quote_labtalk(graph_name)}"; layer -s 1; '
        f"if(xb.top+xb.height>page.height-{margin}) xb.top=page.height-xb.height-{margin};"
    )
    applied = operations.run_labtalk(command)
    return {"applied": bool(getattr(applied, "ok", False)), "page_margin": margin}


def _validate_adaptive_epr_direct_labels(
    operations: object,
    graph_name: str,
    product: ProductContext,
    product_style: dict[str, object],
) -> dict[str, object]:
    entries = legends_styles._plain_text_legend_entries(product)
    names = [f"DL{index}" for index in range(1, len(entries) + 1)]
    reader = getattr(operations, "read_graph_text_objects", None)
    if not entries or not callable(reader):
        return {
            "ok": False,
            "status": "blocked",
            "message": "Adaptive EPR current labels or native object readback are unavailable.",
        }
    readback = reader(graph_name, names)
    if not getattr(readback, "ok", False):
        return {
            "ok": False,
            "status": "mismatch",
            "message": getattr(readback, "message", "EPR native label readback failed"),
        }
    objects = [
        dict(value)
        for value in getattr(readback, "payload", {}).get("objects", [])
        if isinstance(value, dict)
    ]
    expected_text = {
        name: origin_bold_text(entry)
        for name, entry in zip(names, entries)
    }
    failures: list[str] = []
    actual_text = {str(value.get("name") or ""): str(value.get("text") or "") for value in objects}
    if actual_text != expected_text:
        failures.append("native direct-label text does not match the current EPR input labels")

    layout = product_style.get("layout_values") if isinstance(product_style, dict) else None
    page_width = objects_io._snapshot_axis_value(layout, "page.width")
    page_height = objects_io._snapshot_axis_value(layout, "page.height")
    positions = product_style.get("graph_object_positions")
    position_names = {
        str(name)
        for name in positions
        if isinstance(positions, dict) and re.fullmatch(r"DL\d+", str(name), flags=re.IGNORECASE)
    }
    if {name.casefold() for name in position_names} != {name.casefold() for name in names}:
        failures.append("stale or missing EPR direct-label objects remain after save/reopen")
    if page_width is None or page_height is None or page_width <= 0 or page_height <= 0:
        failures.append("page bounds are unavailable for EPR label validation")
    else:
        for value in objects:
            geometry = {
                key: _finite_float(value.get(key))
                for key in ("left", "top", "width", "height")
            }
            name = str(value.get("name") or "")
            if any(number is None for number in geometry.values()):
                failures.append(f"{name}: incomplete page geometry")
                continue
            left = float(geometry["left"])
            top = float(geometry["top"])
            width = float(geometry["width"])
            height = float(geometry["height"])
            if left < 0 or top < 0 or width <= 0 or height <= 0:
                failures.append(f"{name}: invalid page geometry")
            elif left + width > page_width + 1 or top + height > page_height + 1:
                failures.append(f"{name}: outside the Origin page")
    legend_show = objects_io._snapshot_axis_value(layout, "legend.show")
    if legend_show is None or abs(legend_show) > 1e-9:
        failures.append("EPR legend is visible even though native direct labels own the sample names")
    return {
        "ok": not failures,
        "status": "matched" if not failures else "mismatch",
        "message": (
            "Adaptive EPR native direct labels contain only current sample names and remain inside the page."
            if not failures
            else "; ".join(failures)
        ),
        "entries": entries,
        "object_names": names,
        "objects": objects,
        "failures": failures,
    }


def _validate_adaptive_epr_axis_bounds(
    product_style: dict[str, object],
    rows: list[list[object]],
    plot_pairs: list[tuple[int, int]],
    reference_style_snapshot: dict[str, object],
) -> dict[str, object]:
    series = _photocurrent_xy_series(rows, plot_pairs)
    layout = product_style.get("layout_values") if isinstance(product_style, dict) else None
    x_from = objects_io._snapshot_axis_value(layout, "layer.x.from")
    x_to = objects_io._snapshot_axis_value(layout, "layer.x.to")
    y_from = objects_io._snapshot_axis_value(layout, "layer.y.from")
    y_to = objects_io._snapshot_axis_value(layout, "layer.y.to")
    failures: list[str] = []
    if len(series) != len(plot_pairs) or not series:
        failures.append("current EPR X/Y series are unavailable")
    if None in {x_from, x_to, y_from, y_to}:
        failures.append("reopened EPR axis bounds are unavailable")
    if not failures:
        x_values = [value for values, _ in series for value in values]
        y_values = [value for _, values in series for value in values]
        x_low, x_high = sorted((float(x_from), float(x_to)))
        y_low, y_high = sorted((float(y_from), float(y_to)))
        x_tolerance = max((x_high - x_low) * 1e-9, 1e-12)
        y_tolerance = max((y_high - y_low) * 1e-9, 1e-9)
        if min(x_values) < x_low - x_tolerance or max(x_values) > x_high + x_tolerance:
            failures.append("current EPR magnetic-field data are clipped by the reopened X axis")
        if min(y_values) < y_low - y_tolerance or max(y_values) > y_high + y_tolerance:
            failures.append("current EPR processed traces are clipped by the reopened Y axis")
    if objects_io._snapshot_axis_value(layout, "layer.y.showLabels") != 0.0:
        failures.append("reviewed EPR hidden Y tick-value style changed")
    if objects_io._snapshot_axis_value(layout, "layer.x.showLabels") != 1.0:
        failures.append("reviewed EPR visible X tick-value style changed")
    page_bounds = xrd_policies._validate_xrd_axis_title_page_bounds(product_style)
    if not page_bounds.get("ok"):
        failures.append(str(page_bounds.get("message") or "EPR axis titles are outside the page"))
    reference_positions = reference_style_snapshot.get("graph_object_positions")
    current_positions = product_style.get("graph_object_positions")
    for object_name in ("XB", "YL"):
        expected = reference_positions.get(object_name) if isinstance(reference_positions, dict) else None
        actual = current_positions.get(object_name) if isinstance(current_positions, dict) else None
        if not isinstance(expected, dict) or not isinstance(actual, dict):
            failures.append(f"reviewed EPR axis-title geometry is unavailable: {object_name}")
            continue
        mismatches = [
            field
            for field in ("left", "top", "width", "height")
            if _finite_float(expected.get(field)) is None
            or _finite_float(actual.get(field)) is None
            or not math.isclose(
                float(actual[field]),
                float(expected[field]),
                rel_tol=0.0,
                abs_tol=1.0,
            )
        ]
        if mismatches:
            failures.append(
                f"reviewed EPR axis-title page geometry changed for {object_name}: {', '.join(mismatches)}"
            )
    return {
        "ok": not failures,
        "status": "matched" if not failures else "mismatch",
        "message": (
            "Adaptive EPR axes contain every current processed point and preserve tick-label visibility."
            if not failures
            else "; ".join(failures)
        ),
        "axis_bounds": {
            "x_from": x_from,
            "x_to": x_to,
            "y_from": y_from,
            "y_to": y_to,
        },
        "axis_title_page_bounds": page_bounds,
        "failures": failures,
    }


def _apply_adaptive_epr_data_axis_range(
    operations: object,
    graph_name: str,
    product: ProductContext,
    *,
    reference_style_snapshot: dict[str, object],
    style: ResolvedPlotStyle,
) -> dict[str, object]:
    set_axis_range = getattr(operations, "set_axis_range", None)
    if not callable(set_axis_range):
        return {"applied": False, "reason": "set_axis_range_unavailable"}
    try:
        headers, rows = objects_io._read_processed_csv(product.processed_data)
    except (OSError, ValueError) as exc:
        return {"applied": False, "reason": f"epr_processed_data_unavailable: {exc}"}
    pairs = objects_io._processed_csv_plot_pairs(product, headers)
    series = _photocurrent_xy_series(rows, pairs)
    if not pairs or len(series) != len(pairs):
        return {"applied": False, "reason": "epr_current_xy_series_unavailable"}
    x_values = [value for x_series, _ in series for value in x_series]
    y_values = [value for _, y_series in series for value in y_series]
    x_data_min, x_data_max = min(x_values), max(x_values)
    y_data_min, y_data_max = min(y_values), max(y_values)
    if x_data_max <= x_data_min or y_data_max <= y_data_min:
        return {"applied": False, "reason": "epr_current_xy_bounds_invalid"}

    layout = reference_style_snapshot.get("layout_values")
    template_x_from = objects_io._snapshot_axis_value(layout, "layer.x.from")
    template_x_to = objects_io._snapshot_axis_value(layout, "layer.x.to")
    template_y_from = objects_io._snapshot_axis_value(layout, "layer.y.from")
    template_y_to = objects_io._snapshot_axis_value(layout, "layer.y.to")
    if None in {template_x_from, template_x_to, template_y_from, template_y_to}:
        return {"applied": False, "reason": "epr_reference_axis_contract_unavailable"}
    if template_x_to <= template_x_from or template_y_to <= template_y_from:
        return {"applied": False, "reason": "epr_reference_axis_contract_invalid"}

    x_span = x_data_max - x_data_min
    x_padding = max(x_span * 0.02, 1e-9)
    x_from = x_data_min - x_padding
    x_to = x_data_max + x_padding
    y_contract_contains_current = (
        y_data_min >= float(template_y_from)
        and y_data_max <= float(template_y_to)
    )
    if y_contract_contains_current:
        y_from, y_to = float(template_y_from), float(template_y_to)
        y_decision = "reviewed_range_preserved"
    else:
        y_span = y_data_max - y_data_min
        y_padding = max(y_span * 0.08, 1.0)
        y_from, y_to = y_data_min - y_padding, y_data_max + y_padding
        y_decision = "current_data_padded"

    result = set_axis_range(
        graph_name,
        x_min=x_from,
        x_max=x_to,
        y_min=y_from,
        y_max=y_to,
    )
    if not getattr(result, "ok", False):
        return {"applied": False, "reason": getattr(result, "message", "set_axis_range_failed")}

    title_position = _position_adaptive_epr_axis_titles(
        operations,
        graph_name,
        product.x_label,
        product.y_label,
        reference_style_snapshot,
        style,
    )
    if not title_position.get("applied"):
        return {
            "applied": False,
            "reason": "epr_axis_title_page_geometry_restore_failed",
            "axis_title_policy": title_position,
        }
    return {
        "applied": True,
        "method": "current_epr_bounds_with_reviewed_y_range_when_nonclipping",
        "range_changed": True,
        "x_min": x_from,
        "x_max": x_to,
        "y_min": y_from,
        "y_max": y_to,
        "current_x_min": x_data_min,
        "current_x_max": x_data_max,
        "current_y_min": y_data_min,
        "current_y_max": y_data_max,
        "y_range_decision": y_decision,
        "axis_title_policy": title_position,
    }


def _position_adaptive_epr_axis_titles(
    operations: object,
    graph_name: str,
    x_label: str,
    y_label: str,
    style_snapshot: dict[str, object],
    style: ResolvedPlotStyle,
) -> dict[str, object]:
    positioned = xrd_policies._position_adaptive_xrd_axis_titles(
        operations,
        graph_name,
        x_label,
        y_label,
        style_snapshot,
        style,
    )
    if not positioned.get("applied"):
        return positioned
    saved_positions = style_snapshot.get("graph_object_positions")
    if not isinstance(saved_positions, dict):
        return {"applied": False, "reason": "epr_reviewed_axis_title_geometry_missing"}
    restored: dict[str, object] = {}
    for object_name in ("XB", "YL"):
        geometry = saved_positions.get(object_name)
        if not isinstance(geometry, dict):
            return {
                "applied": False,
                "reason": "epr_reviewed_axis_title_geometry_missing",
                "object_name": object_name,
            }
        result = objects_io._restore_graph_object_geometry(
            operations,
            graph_name,
            object_name,
            geometry,
        )
        if not result.get("applied"):
            return {
                "applied": False,
                "reason": "epr_reviewed_axis_title_geometry_restore_failed",
                "object_name": object_name,
                "geometry_restore": result,
            }
        restored[object_name] = result
    refreshed = operations.run_labtalk(
        f'win -a "{quote_labtalk(graph_name)}"; doc -uw;'
    )
    if not getattr(refreshed, "ok", False):
        return {"applied": False, "reason": "epr_axis_title_geometry_refresh_failed"}
    return {
        **positioned,
        "method": "origin_native_axis_titles_with_exact_reviewed_epr_page_geometry",
        "reviewed_geometry_restored": restored,
    }


def _apply_adaptive_epr_direct_labels(
    operations: object,
    graph_name: str,
    product: ProductContext,
    snapshot: dict[str, object],
    rows: list[list[object]],
    plot_pairs: list[tuple[int, int]],
    axis_policy: dict[str, object],
) -> dict[str, object]:
    entries = [str(value).strip() for value in legends_styles._plain_text_legend_entries(product)]
    if not entries or any(not value for value in entries) or len(
        {value.casefold() for value in entries}
    ) != len(entries):
        return {"applied": False, "reason": "epr_current_labels_must_be_nonempty_and_unique"}
    if len(entries) != len(plot_pairs):
        return {
            "applied": False,
            "reason": "epr_current_label_plot_count_mismatch",
            "label_count": len(entries),
            "plot_count": len(plot_pairs),
        }
    series = _photocurrent_xy_series(rows, plot_pairs)
    if len(series) != len(plot_pairs):
        return {"applied": False, "reason": "epr_current_xy_series_unavailable"}
    contract = snapshot.get("adaptive_direct_label_contract")
    if not isinstance(contract, dict):
        return {"applied": False, "reason": "epr_direct_label_contract_missing"}
    font_name = str(contract.get("font_name") or "Arial")
    font_size = int(_finite_float(contract.get("font_size")) or 28)
    specs: list[dict[str, object]] = []
    positioning = ""
    if len(entries) == int(contract.get("fixed_reference_count") or 0):
        fixed_positions = contract.get("fixed_page_positions")
        if not isinstance(fixed_positions, dict):
            return {"applied": False, "reason": "epr_fixed_direct_label_positions_missing"}
        for index, entry in enumerate(entries, start=1):
            name = f"DL{index}"
            geometry = fixed_positions.get(name)
            if not isinstance(geometry, dict):
                return {"applied": False, "reason": f"epr_fixed_direct_label_position_missing:{name}"}
            left = _finite_float(geometry.get("left"))
            top = _finite_float(geometry.get("top"))
            if left is None or top is None:
                return {"applied": False, "reason": f"epr_fixed_direct_label_position_invalid:{name}"}
            specs.append(
                {
                    "name": name,
                    "text": origin_bold_text(entry),
                    "left": left,
                    "top": top,
                    "font_name": font_name,
                    "font_size": font_size,
                }
            )
        positioning = "reviewed_page_geometry_for_three_reference_roles"
    else:
        x_from = _finite_float(axis_policy.get("x_min"))
        x_to = _finite_float(axis_policy.get("x_max"))
        y_from = _finite_float(axis_policy.get("y_min"))
        y_to = _finite_float(axis_policy.get("y_max"))
        if None in {x_from, x_to, y_from, y_to} or x_to <= x_from or y_to <= y_from:
            return {"applied": False, "reason": "epr_adaptive_axis_bounds_unavailable_for_labels"}
        x_fraction = _finite_float(contract.get("variable_x_fraction")) or 0.82
        y_offset_fraction = _finite_float(contract.get("variable_y_offset_fraction")) or 0.025
        x_anchor = x_from + min(0.92, max(0.60, x_fraction)) * (x_to - x_from)
        y_span = y_to - y_from
        for index, (entry, (x_values, y_values)) in enumerate(zip(entries, series), start=1):
            nearest_count = max(16, min(96, len(x_values) // 20))
            nearest_indices = heapq.nsmallest(
                nearest_count,
                range(len(x_values)),
                key=lambda item: (abs(x_values[item] - x_anchor), item),
            )
            label_y = median(y_values[item] for item in nearest_indices) + y_offset_fraction * y_span
            label_y = min(y_to - 0.06 * y_span, max(y_from + 0.06 * y_span, label_y))
            specs.append(
                {
                    "name": f"DL{index}",
                    "text": origin_bold_text(entry),
                    "x": x_anchor,
                    "y": label_y,
                    "font_name": font_name,
                    "font_size": font_size,
                }
            )
        positioning = "current_curve_nearest_x_median_layer_scale_anchor"
    visibility_results = []
    for index in range(1, len(entries) + 1):
        result = operations.run_labtalk(
            f'win -a "{quote_labtalk(graph_name)}"; layer.plot{index}.show=1;'
        )
        if not getattr(result, "ok", False):
            return {"applied": False, "reason": f"epr_current_plot_visibility_failed:{index}"}
        visibility_results.append(index)
    replaced = operations.replace_graph_direct_labels(
        graph_name,
        specs,
        remove_names=[f"DL{index}" for index in range(1, max(32, len(entries)) + 1)],
        hide_legend=True,
    )
    if not getattr(replaced, "ok", False):
        return {
            "applied": False,
            "reason": getattr(replaced, "message", "epr_native_direct_label_replace_failed"),
        }
    removed_auto_legend = operations.run_labtalk(
        f'win -a "{quote_labtalk(graph_name)}"; '
        "label -r Legend;"
    )
    if not getattr(removed_auto_legend, "ok", False):
        return {"applied": False, "reason": "epr_auto_legend_remove_failed"}
    return {
        "applied": True,
        "method": "origin_native_current_data_direct_labels_without_legend",
        "positioning": positioning,
        "entries": entries,
        "object_names": [f"DL{index}" for index in range(1, len(entries) + 1)],
        "all_current_plots_visible": True,
        "visible_plot_indices": visibility_results,
        "legend_hidden": True,
        "auto_legend_removed_to_match_reviewed_epr_graph": True,
        "native_objects": getattr(replaced, "payload", {}).get("objects", []),
    }


def _apply_xps_non_in_situ_data_axis_range(
    operations: object,
    graph_name: str,
    product: ProductContext,
    *,
    reference_style_snapshot: dict[str, object] | None,
    reference_data_snapshot: dict[str, object] | None,
) -> dict[str, object]:
    set_axis_range = getattr(operations, "set_axis_range", None)
    if not callable(set_axis_range):
        return {"applied": False, "reason": "set_axis_range_unavailable"}
    same_data = objects_io._uvvis_current_data_matches_reference(
        product,
        reference_data_snapshot,
    )
    layout = (
        reference_style_snapshot.get("layout_values")
        if isinstance(reference_style_snapshot, dict)
        else None
    )
    if same_data.get("matches"):
        required = {
            key: objects_io._snapshot_axis_value(layout, key)
            for key in (
                "layer.x.from",
                "layer.x.to",
                "layer.y.from",
                "layer.y.to",
            )
        }
        if all(value is not None for value in required.values()):
            return {
                "applied": True,
                "method": "xps_non_in_situ_reference_data_match_preserves_template_axes",
                "decision": "template_preserved",
                "range_changed": False,
                "same_data_reference_match": same_data,
                **required,
            }
    try:
        headers, rows = objects_io._read_processed_csv(product.processed_data)
    except (OSError, ValueError) as exc:
        return {"applied": False, "reason": f"processed_data_unavailable: {exc}"}
    pairs = objects_io._processed_csv_plot_pairs(product, headers)
    x_values = [
        value
        for x_col, _y_col in pairs
        for row in rows
        if (value := _finite_numeric_value(row[x_col - 1])) is not None
    ]
    y_values = [
        value
        for _x_col, y_col in pairs
        for row in rows
        if (value := _finite_numeric_value(row[y_col - 1])) is not None
    ]
    if not x_values or not y_values:
        return {"applied": False, "reason": "xps_non_in_situ_csv_bounds_unavailable"}
    x_low, x_high = min(x_values), max(x_values)
    y_low, y_high = min(y_values), max(y_values)
    if x_high <= x_low or y_high <= y_low:
        return {"applied": False, "reason": "xps_non_in_situ_csv_bounds_invalid"}
    x_padding = (x_high - x_low) * 0.04
    y_padding = (y_high - y_low) * 0.16
    x_from, x_to = x_high + x_padding, x_low - x_padding
    y_from, y_to = y_low - y_padding, y_high + y_padding
    result = set_axis_range(
        graph_name,
        x_min=x_from,
        x_max=x_to,
        y_min=y_from,
        y_max=y_to,
    )
    if not getattr(result, "ok", False):
        return {"applied": False, "reason": getattr(result, "message", "set_axis_range_failed")}
    return {
        "applied": True,
        "method": "xps_non_in_situ_changed_data_bounds_with_descending_binding_energy_axis",
        "decision": "adaptive_xy",
        "range_changed": True,
        "same_data_reference_match": same_data,
        "x_min": x_from,
        "x_max": x_to,
        "y_min": y_from,
        "y_max": y_to,
        "sample_count": (len(headers) - 1) // 9,
    }


def _apply_xrd_data_axis_range(
    graph_name: str,
    product: ProductContext,
    *,
    set_axis_range: object,
) -> dict[str, object]:
    try:
        headers, _rows = objects_io._read_processed_csv(product.processed_data)
    except Exception:
        headers = []
    y_columns = tuple(
        index
        for index, header in objects_io._xrd_plotted_y_headers(product, headers)
        if not is_template_xrd_reference_stick_header(str(header))
    )
    has_reference_sticks = any(
        is_template_xrd_reference_stick_header(str(header))
        for _index, header in objects_io._xrd_plotted_y_headers(product, headers)
    )
    if not y_columns:
        return {"applied": False, "reason": "xrd_sample_columns_unavailable"}
    y_min, y_max = _csv_bounds_for_columns(product.processed_data, y_columns)
    if y_min is None or y_max is None:
        return {"applied": False, "reason": "csv_bounds_unavailable"}
    y_from, y_to = _padded_axis_bounds(y_min, y_max, zero_floor=True)
    if has_reference_sticks:
        span = max(y_max - y_min, 1.0)
        y_to = max(y_to, y_max + max(2.4, span * 0.54))
    result = set_axis_range(graph_name, y_min=y_from, y_max=y_to)
    if not getattr(result, "ok", False):
        return {"applied": False, "reason": getattr(result, "message", "set_axis_range_failed")}
    return {
        "applied": True,
        "method": "xrd_normalized_offset_bounds_after_embedded_template_style",
        "y_min": y_from,
        "y_max": y_to,
        "source_y_min": y_min,
        "source_y_max": y_max,
        "sample_column_count": len(y_columns),
        "reference_sticks_present": has_reference_sticks,
    }


def _apply_photocurrent_data_axis_range(
    operations: object,
    graph_name: str,
    product: ProductContext,
    *,
    set_axis_range: object,
    reference_style_snapshot: dict[str, object] | None,
    reference_data_snapshot: dict[str, object] | None,
) -> dict[str, object]:
    try:
        headers, rows = objects_io._read_processed_csv(product.processed_data)
    except (OSError, ValueError) as exc:
        return {
            "applied": False,
            "reason": f"photocurrent_processed_data_unavailable: {exc}",
        }
    pairs = objects_io._processed_csv_plot_pairs(product, headers)
    current_series = _photocurrent_xy_series(rows, pairs)
    if not pairs or len(current_series) != len(pairs):
        return {"applied": False, "reason": "photocurrent_xy_pairs_unavailable"}
    reference_series = _photocurrent_reference_xy_series(reference_data_snapshot)
    if not reference_series:
        return {
            "applied": False,
            "reason": "photocurrent_reference_data_snapshot_unavailable",
        }
    layout = (
        reference_style_snapshot.get("layout_values")
        if isinstance(reference_style_snapshot, dict)
        else None
    )
    template_x_from = objects_io._snapshot_axis_value(layout, "layer.x.from")
    template_x_to = objects_io._snapshot_axis_value(layout, "layer.x.to")
    template_y_from = objects_io._snapshot_axis_value(layout, "layer.y.from")
    template_y_to = objects_io._snapshot_axis_value(layout, "layer.y.to")
    if (
        template_x_from is None
        or template_x_to is None
        or template_y_from is None
        or template_y_to is None
        or template_x_to <= template_x_from
        or template_y_to <= template_y_from
    ):
        return {
            "applied": False,
            "reason": "photocurrent_reference_axis_range_unavailable",
        }

    same_x = _photocurrent_axis_series_match(current_series, reference_series, axis="x")
    same_y = _photocurrent_axis_series_match(current_series, reference_series, axis="y")
    current_x_values = [value for series in current_series for value in series[0]]
    current_y_values = [value for series in current_series for value in series[1]]
    x_min, x_max = min(current_x_values), max(current_x_values)
    y_min, y_max = min(current_y_values), max(current_y_values)

    if same_x and same_y:
        return {
            "applied": True,
            "method": "photocurrent_reference_data_match_preserves_template_axes",
            "decision": "template_preserved",
            "range_changed": False,
            "x_data_matches_reference": True,
            "y_data_matches_reference": True,
            "x_min": template_x_from,
            "x_max": template_x_to,
            "y_min": template_y_from,
            "y_max": template_y_to,
            "source_x_min": x_min,
            "source_x_max": x_max,
            "source_y_min": y_min,
            "source_y_max": y_max,
            "series_count": len(current_series),
            "axis_titles_recentered": False,
        }

    x_from: float | None = None
    x_to: float | None = None
    y_from: float | None = None
    y_to: float | None = None
    if not same_x:
        x_from, x_to = _padded_axis_bounds(x_min, x_max, zero_floor=x_min >= 0)
    if not same_y:
        y_from, y_to = _photocurrent_y_bounds(
            y_min,
            y_max,
            template_y_from=template_y_from,
            template_y_to=template_y_to,
            reference_series=reference_series,
            current_series_count=len(current_series),
        )
    result = set_axis_range(
        graph_name,
        x_min=x_from,
        x_max=x_to,
        y_min=y_from,
        y_max=y_to,
    )
    if not getattr(result, "ok", False):
        return {"applied": False, "reason": getattr(result, "message", "set_axis_range_failed")}
    title_centered = False
    if hasattr(operations, "run_labtalk"):
        recenter_commands: list[str] = []
        if not same_x:
            recenter_commands.append("xb.x=(layer.x.from+layer.x.to)/2; xb.attach=1;")
        if not same_y:
            recenter_commands.append("yl.y=(layer.y.from+layer.y.to)/2; yl.attach=1;")
        centered = operations.run_labtalk(
            f'win -a "{quote_labtalk(graph_name)}"; '
            + " ".join(recenter_commands)
        )
        title_centered = bool(getattr(centered, "ok", False))
    if not title_centered:
        return {
            "applied": False,
            "reason": "photocurrent_axis_title_recentering_failed",
        }
    return {
        "applied": True,
        "method": "photocurrent_changed_axes_use_current_data_bounds_after_reviewed_style",
        "decision": (
            "adaptive_xy"
            if not same_x and not same_y
            else "adaptive_x"
            if not same_x
            else "adaptive_y"
        ),
        "range_changed": True,
        "x_data_matches_reference": same_x,
        "y_data_matches_reference": same_y,
        "x_min": template_x_from if same_x else x_from,
        "x_max": template_x_to if same_x else x_to,
        "y_min": template_y_from if same_y else y_from,
        "y_max": template_y_to if same_y else y_to,
        "source_x_min": x_min,
        "source_x_max": x_max,
        "source_y_min": y_min,
        "source_y_max": y_max,
        "series_count": len(current_series),
        "axis_titles_recentered": True,
    }


def _apply_pl_data_axis_range(
    operations: object,
    graph_name: str,
    product: ProductContext,
    *,
    set_axis_range: object,
    reference_style_snapshot: dict[str, object] | None,
) -> dict[str, object]:
    try:
        headers, rows = objects_io._read_processed_csv(product.processed_data)
    except (OSError, ValueError) as exc:
        return {"applied": False, "reason": f"pl_processed_data_unavailable: {exc}"}
    pairs = objects_io._processed_csv_plot_pairs(product, headers)
    current_series = _shared_x_contiguous_y_series(rows, pairs)
    if not pairs or len(current_series) != len(pairs):
        return {"applied": False, "reason": "pl_xy_pairs_unavailable"}
    x_values = [value for series in current_series for value in series[0]]
    y_values = [value for series in current_series for value in series[1]]
    x_min, x_max = min(x_values), max(x_values)
    y_min, y_max = min(y_values), max(y_values)
    layout = (
        reference_style_snapshot.get("layout_values")
        if isinstance(reference_style_snapshot, dict)
        else None
    )
    template_x_from = objects_io._snapshot_axis_value(layout, "layer.x.from")
    template_x_to = objects_io._snapshot_axis_value(layout, "layer.x.to")
    template_y_from = objects_io._snapshot_axis_value(layout, "layer.y.from")
    template_y_to = objects_io._snapshot_axis_value(layout, "layer.y.to")
    template_valid = (
        template_x_from is not None
        and template_x_to is not None
        and template_y_from is not None
        and template_y_to is not None
        and template_x_from < template_x_to
        and template_y_from < template_y_to
    )
    x_inside = bool(
        template_valid
        and template_x_from <= x_min
        and x_max <= template_x_to
    )
    y_inside = bool(
        template_valid
        and template_y_from <= y_min
        and y_max <= template_y_to
    )
    if x_inside and y_inside:
        return {
            "applied": True,
            "method": "pl_current_data_inside_reviewed_axis_bounds",
            "decision": "template_preserved",
            "range_changed": False,
            "x_min": template_x_from,
            "x_max": template_x_to,
            "y_min": template_y_from,
            "y_max": template_y_to,
            "source_x_min": x_min,
            "source_x_max": x_max,
            "source_y_min": y_min,
            "source_y_max": y_max,
            "series_count": len(current_series),
        }
    x_from, x_to = (
        (None, None)
        if x_inside
        else _padded_axis_bounds(x_min, x_max)
    )
    y_from, y_to = (
        (None, None)
        if y_inside
        else _padded_axis_bounds(y_min, y_max, zero_floor=y_min >= 0)
    )
    result = set_axis_range(
        graph_name,
        x_min=x_from,
        x_max=x_to,
        y_min=y_from,
        y_max=y_to,
    )
    if not getattr(result, "ok", False):
        return {"applied": False, "reason": getattr(result, "message", "set_axis_range_failed")}
    commands: list[str] = []
    if not x_inside:
        commands.append("xb.x=(layer.x.from+layer.x.to)/2;")
    if not y_inside:
        commands.append("yl.y=(layer.y.from+layer.y.to)/2;")
    centered = operations.run_labtalk(
        f'win -a "{quote_labtalk(graph_name)}"; ' + " ".join(commands)
    )
    if not getattr(centered, "ok", False):
        return {"applied": False, "reason": "pl_axis_title_recentering_failed"}
    return {
        "applied": True,
        "method": "pl_current_data_bounds_after_reviewed_style",
        "decision": (
            "adaptive_xy"
            if not x_inside and not y_inside
            else "adaptive_x"
            if not x_inside
            else "adaptive_y"
        ),
        "range_changed": True,
        "x_min": template_x_from if x_inside else x_from,
        "x_max": template_x_to if x_inside else x_to,
        "y_min": template_y_from if y_inside else y_from,
        "y_max": template_y_to if y_inside else y_to,
        "source_x_min": x_min,
        "source_x_max": x_max,
        "source_y_min": y_min,
        "source_y_max": y_max,
        "series_count": len(current_series),
    }


def _apply_uvvis_epr_data_axis_range(
    graph_name: str,
    product: ProductContext,
    *,
    set_axis_range: object,
) -> dict[str, object]:
    try:
        headers, rows = objects_io._read_processed_csv(product.processed_data)
    except (OSError, ValueError) as exc:
        return {"applied": False, "reason": f"processed_data_unavailable: {exc}"}
    pairs = objects_io._processed_csv_plot_pairs(product, headers)
    x_values = [
        value
        for x_col, _y_col in pairs
        for row in rows
        if (value := _finite_numeric_value(row[x_col - 1] if x_col - 1 < len(row) else None)) is not None
    ]
    y_values = [
        value
        for _x_col, y_col in pairs
        for row in rows
        if (value := _finite_numeric_value(row[y_col - 1] if y_col - 1 < len(row) else None)) is not None
    ]
    if not x_values or not y_values:
        return {"applied": False, "reason": "csv_xy_bounds_unavailable"}
    x_min, x_max = min(x_values), max(x_values)
    if x_max <= x_min:
        return {"applied": False, "reason": "csv_x_bounds_invalid"}
    if product.product_key == "EPR":
        y_from = y_to = None
        result = set_axis_range(graph_name, x_min=x_min, x_max=x_max)
    else:
        y_from, y_to = _padded_axis_bounds(min(y_values), max(y_values), zero_floor=True)
        result = set_axis_range(
            graph_name,
            x_min=x_min,
            x_max=x_max,
            y_min=y_from,
            y_max=y_to,
        )
    if not getattr(result, "ok", False):
        return {"applied": False, "reason": getattr(result, "message", "set_axis_range_failed")}
    return {
        "applied": True,
        "method": (
            "uvvis_current_xy_bounds_after_reviewed_style"
            if product.product_key in {"UV-vis DRS", "Tauc"}
            else "epr_verified_field_bounds_after_legacy_style_geometry"
        ),
        "x_min": x_min,
        "x_max": x_max,
        "y_min": y_from,
        "y_max": y_to,
    }


def _apply_eis_data_axis_range(
    operations: object,
    graph_name: str,
    product: ProductContext,
    *,
    set_axis_range: object,
    reference_style_snapshot: dict[str, object] | None,
) -> dict[str, object]:
    try:
        headers, _rows = objects_io._read_processed_csv(product.processed_data)
    except Exception:
        headers = []
    x_columns = tuple(range(0, len(headers), 2))
    y_columns = tuple(range(1, len(headers), 2))
    x_min, x_max = _csv_bounds_for_columns(product.processed_data, x_columns)
    y_min, y_max = _csv_bounds_for_columns(product.processed_data, y_columns)
    if x_min is None or x_max is None or y_min is None or y_max is None:
        return {"applied": False, "reason": "csv_bounds_unavailable"}
    x_from, x_to = _padded_axis_bounds(x_min, x_max, zero_floor=True)
    y_from, y_to = _padded_axis_bounds(y_min, y_max, zero_floor=True)
    if y_max > 0:
        x_to = max(x_to, y_max * 1.75)
    # Keep the reviewed template's Nyquist frame proportions (reference
    # 0-35 x 0-22 kOhm) so the semicircles leave the template's legend corner
    # free; the range is only ever widened to the template ratio.
    reference_layout = (
        dict(reference_style_snapshot.get("layout_values") or {})
        if isinstance(reference_style_snapshot, dict)
        else {}
    )
    ref_x_span = ref_y_span = None
    ref_bounds = [
        objects_io._snapshot_axis_value(reference_layout, f"layer.{axis}.{end}")
        for axis in ("x", "y")
        for end in ("from", "to")
    ]
    if None not in ref_bounds and ref_bounds[1] > ref_bounds[0] and ref_bounds[3] > ref_bounds[2]:
        ref_x_span = ref_bounds[1] - ref_bounds[0]
        ref_y_span = ref_bounds[3] - ref_bounds[2]
    if ref_x_span and ref_y_span:
        y_to = max(y_to, y_from + (x_to - x_from) * ref_y_span / ref_x_span)
    result = set_axis_range(graph_name, x_min=x_from, x_max=x_to, y_min=y_from, y_max=y_to)
    if not getattr(result, "ok", False):
        return {"applied": False, "reason": getattr(result, "message", "set_axis_range_failed")}
    # The reviewed template stores ohms and divides tick labels by 1000 to
    # show kOhm; products write kOhm columns, so the ticks must not divide again.
    divisor = operations.run_labtalk(
        f'win -a "{quote_labtalk(graph_name)}"; layer.x.label.divideBy=1; layer.y.label.divideBy=1;'
    )
    if not getattr(divisor, "ok", False):
        return {"applied": False, "reason": "eis_kohm_tick_divisor_reset_failed"}
    return {
        "applied": True,
        "method": "eis_all_measured_overlay_bounds_after_embedded_template_style",
        "x_min": x_from,
        "x_max": x_to,
        "y_min": y_from,
        "y_max": y_to,
        "tick_label_divide_by": 1,
        "template_aspect_ratio_applied": bool(ref_x_span and ref_y_span),
    }


def _apply_embedded_snapshot_data_axis_range(
    operations: object,
    graph_name: str,
    product: ProductContext,
    *,
    reference_style_snapshot: dict[str, object] | None = None,
    reference_data_snapshot: dict[str, object] | None = None,
) -> dict[str, object]:
    set_axis_range = getattr(operations, "set_axis_range", None)
    if not callable(set_axis_range):
        return {"applied": False, "reason": "set_axis_range_unavailable"}
    if product.product_key == "XRD":
        return _apply_xrd_data_axis_range(graph_name, product, set_axis_range=set_axis_range)
    if product.product_key == "Mott-Schottky":
        return _apply_mott_schottky_data_axis_range(
            operations,
            graph_name,
            product,
            set_axis_range=set_axis_range,
            reference_style_snapshot=reference_style_snapshot,
        )
    if product.product_key == "BET":
        return _apply_bet_data_axis_range(
            operations,
            graph_name,
            product,
            set_axis_range=set_axis_range,
            reference_style_snapshot=reference_style_snapshot,
            reference_data_snapshot=reference_data_snapshot,
        )
    if product.product_key == "photocurrent":
        return _apply_photocurrent_data_axis_range(
            operations,
            graph_name,
            product,
            set_axis_range=set_axis_range,
            reference_style_snapshot=reference_style_snapshot,
            reference_data_snapshot=reference_data_snapshot,
        )
    if product.product_key == "PL":
        return _apply_pl_data_axis_range(
            operations,
            graph_name,
            product,
            set_axis_range=set_axis_range,
            reference_style_snapshot=reference_style_snapshot,
        )
    if product.product_key in {"UV-vis DRS", "Tauc", "EPR"}:
        return _apply_uvvis_epr_data_axis_range(graph_name, product, set_axis_range=set_axis_range)
    if product.product_key != "EIS":
        return {"applied": False, "reason": "not_required_for_product"}
    return _apply_eis_data_axis_range(
        operations,
        graph_name,
        product,
        set_axis_range=set_axis_range,
        reference_style_snapshot=reference_style_snapshot,
    )


def _apply_bet_data_axis_range(
    operations: object,
    graph_name: str,
    product: ProductContext,
    *,
    set_axis_range: object,
    reference_style_snapshot: dict[str, object] | None,
    reference_data_snapshot: dict[str, object] | None,
) -> dict[str, object]:
    try:
        headers, rows = objects_io._read_processed_csv(product.processed_data)
    except (OSError, ValueError) as exc:
        return {
            "applied": False,
            "reason": f"bet_processed_data_unavailable: {exc}",
        }
    pairs = objects_io._processed_csv_plot_pairs(product, headers)
    current_series = _photocurrent_xy_series(rows, pairs)
    if not pairs or len(current_series) != len(pairs):
        return {"applied": False, "reason": "bet_xy_pairs_unavailable"}
    reference_series = _photocurrent_reference_xy_series(reference_data_snapshot)
    layout = (
        reference_style_snapshot.get("layout_values")
        if isinstance(reference_style_snapshot, dict)
        else None
    )
    template_x_from = objects_io._snapshot_axis_value(layout, "layer.x.from")
    template_x_to = objects_io._snapshot_axis_value(layout, "layer.x.to")
    template_y_from = objects_io._snapshot_axis_value(layout, "layer.y.from")
    template_y_to = objects_io._snapshot_axis_value(layout, "layer.y.to")
    if (
        template_x_from is None
        or template_x_to is None
        or template_y_from is None
        or template_y_to is None
        or template_x_to <= template_x_from
        or template_y_to <= template_y_from
    ):
        return {"applied": False, "reason": "bet_reference_axis_range_unavailable"}

    same_x = bool(reference_series) and _photocurrent_axis_series_match(
        current_series,
        reference_series,
        axis="x",
    )
    same_y = bool(reference_series) and _photocurrent_axis_series_match(
        current_series,
        reference_series,
        axis="y",
    )
    current_x_values = [value for series in current_series for value in series[0]]
    current_y_values = [value for series in current_series for value in series[1]]
    x_min, x_max = min(current_x_values), max(current_x_values)
    y_min, y_max = min(current_y_values), max(current_y_values)
    reference_x_contains_current = (
        x_min >= template_x_from - 1e-12
        and x_max <= template_x_to + 1e-12
    )
    change_x = not (same_x or reference_x_contains_current)
    change_y = not same_y
    if not change_x and not change_y:
        return {
            "applied": True,
            "method": "bet_reference_data_match_preserves_template_axes",
            "decision": "template_preserved",
            "range_changed": False,
            "x_data_matches_reference": same_x,
            "y_data_matches_reference": same_y,
            "x_min": template_x_from,
            "x_max": template_x_to,
            "y_min": template_y_from,
            "y_max": template_y_to,
            "source_x_min": x_min,
            "source_x_max": x_max,
            "source_y_min": y_min,
            "source_y_max": y_max,
            "series_count": len(current_series),
            "axis_titles_recentered": False,
        }

    x_from: float | None = None
    x_to: float | None = None
    y_from: float | None = None
    y_to: float | None = None
    if change_x:
        x_from, x_to = _padded_axis_bounds(
            x_min,
            x_max,
            zero_floor=x_min >= 0,
        )
    if change_y:
        y_from, y_to = _padded_axis_bounds(y_min, y_max)
    result = set_axis_range(
        graph_name,
        x_min=x_from,
        x_max=x_to,
        y_min=y_from,
        y_max=y_to,
    )
    if not getattr(result, "ok", False):
        return {
            "applied": False,
            "reason": getattr(result, "message", "set_axis_range_failed"),
        }
    recenter_commands: list[str] = []
    if change_x:
        recenter_commands.append("xb.x=(layer.x.from+layer.x.to)/2;")
    if change_y:
        recenter_commands.append("yl.y=(layer.y.from+layer.y.to)/2;")
    centered = operations.run_labtalk(
        f'win -a "{quote_labtalk(graph_name)}"; '
        + " ".join(recenter_commands)
    )
    if not getattr(centered, "ok", False):
        return {
            "applied": False,
            "reason": "bet_axis_title_recentering_failed",
        }
    return {
        "applied": True,
        "method": "bet_current_data_bounds_after_reviewed_style",
        "decision": (
            "adaptive_xy"
            if change_x and change_y
            else "adaptive_x"
            if change_x
            else "adaptive_y"
        ),
        "range_changed": True,
        "x_data_matches_reference": same_x,
        "y_data_matches_reference": same_y,
        "reference_x_range_contains_current": reference_x_contains_current,
        "x_min": x_from if change_x else template_x_from,
        "x_max": x_to if change_x else template_x_to,
        "y_min": y_from if change_y else template_y_from,
        "y_max": y_to if change_y else template_y_to,
        "source_x_min": x_min,
        "source_x_max": x_max,
        "source_y_min": y_min,
        "source_y_max": y_max,
        "series_count": len(current_series),
        "axis_titles_recentered": True,
    }
