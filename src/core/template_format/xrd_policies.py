from __future__ import annotations

import math
import re

from src.core.template_numeric import _finite_float
from src.core.template_product_builder import _csv_bounds_for_columns
from src.core.template_product_builder import is_template_xrd_reference_stick_header
from src.core.template_product_common import ProductContext
from src.origin import operations as _origin_operations_mod
from src.origin.operations import quote_labtalk
from src.origin.text_format import origin_bold_text
from src.origin.user_style import ResolvedPlotStyle
from src.core.template_format import objects_io
from src.core.template_format.constants import (
    XRD_STANDARD_CARD_ADAPTIVE_CARD_COLOR,
    XRD_STANDARD_CARD_ADAPTIVE_SAMPLE_COLORS,
    XRD_STANDARD_CARD_ADAPTIVE_STICK_COLOR,
    XRD_STANDARD_CARD_SAMPLE_COLOR_SEQUENCE,
    XRD_STANDARD_CARD_STICK_COLOR_EXPR,
    XRD_STANDARD_CARD_STICK_WIDTH,
    XRD_STANDARD_CARD_STICK_WIDTH_PT,
)

def _position_adaptive_xrd_axis_titles(
    operations: object,
    graph_name: str,
    x_label: str,
    y_label: str,
    style_snapshot: dict[str, object],
    style: ResolvedPlotStyle,
) -> dict[str, object]:
    """Place native XRD axis-title objects from reviewed page/layer geometry."""

    layout = style_snapshot.get("layout_values") if isinstance(style_snapshot, dict) else None
    required = {
        key: objects_io._snapshot_axis_value(layout, key)
        for key in (
            "page.width",
            "page.height",
            "layer.left",
            "layer.top",
            "layer.width",
            "layer.height",
        )
    }
    missing = [key for key, value in required.items() if value is None]
    if missing:
        return {
            "applied": False,
            "reason": "reviewed_page_layer_geometry_unavailable",
            "missing": missing,
        }
    page_width = float(required["page.width"])
    page_height = float(required["page.height"])
    layer_left = float(required["layer.left"])
    layer_top = float(required["layer.top"])
    layer_width = float(required["layer.width"])
    layer_height = float(required["layer.height"])
    if page_width <= 0 or page_height <= 0 or layer_width <= 0 or layer_height <= 0:
        return {"applied": False, "reason": "reviewed_page_layer_geometry_invalid"}

    app = getattr(operations, "app", None)
    if app is None:
        return {"applied": False, "reason": "origin_app_unavailable"}
    try:
        layer = (
            app.FindGraphLayer(f"[{graph_name}]Layer1")
            or app.FindGraphLayer(f"[{graph_name}]1")
            or app.FindGraphLayer(graph_name)
        )
    except Exception as exc:
        return {
            "applied": False,
            "reason": "graph_layer_unavailable",
            "error": f"{type(exc).__name__}: {exc}",
        }
    if not layer:
        return {"applied": False, "reason": "graph_layer_unavailable"}

    objects: dict[str, object] = {}
    for object_name in ("XB", "YL"):
        graph_object = objects_io._find_origin_graph_object(layer, object_name)
        if graph_object is None:
            return {
                "applied": False,
                "reason": "axis_title_object_unavailable",
                "object_name": object_name,
            }
        objects[object_name] = graph_object

    attach_result = operations.run_labtalk(
        f'win -a "{quote_labtalk(graph_name)}"; xb.attach=1; yl.attach=1;'
    )
    if not getattr(attach_result, "ok", False):
        return {"applied": False, "reason": "axis_title_page_attachment_failed"}
    for graph_object in objects.values():
        try:
            graph_object.Attach = 1
        except Exception:
            # LabTalk is the authoritative write for special Origin axis-title
            # objects; some COM wrappers do not expose Attach directly.
            pass

    font_code = objects_io._origin_font_code(app, style.font_family)
    for object_name, plain_text in (("XB", x_label), ("YL", y_label)):
        graph_object = objects[object_name]
        try:
            graph_object.Text = origin_bold_text(plain_text)
            for prop, value in (
                ("font", font_code),
                ("fsize", int(style.axis_title_font_size)),
                ("bold", 1 if style.font_bold else 0),
                ("color", 1),
                ("show", 1),
                ("background", 0),
                ("border", 0),
                ("frame", 0),
                ("fill", 0),
            ):
                graph_object.SetNumProp(prop, value)
        except Exception as exc:
            return {
                "applied": False,
                "reason": "axis_title_native_style_write_failed",
                "object_name": object_name,
                "error": f"{type(exc).__name__}: {exc}",
            }

    show_result = operations.run_labtalk(
        f'win -a "{quote_labtalk(graph_name)}"; xb.show=1; yl.show=1; doc -uw;'
    )
    if not getattr(show_result, "ok", False):
        return {"applied": False, "reason": "axis_title_native_refresh_failed"}

    try:
        xb_width = float(getattr(objects["XB"], "Width"))
        xb_height = float(getattr(objects["XB"], "Height"))
        yl_width = float(getattr(objects["YL"], "Width"))
        yl_height = float(getattr(objects["YL"], "Height"))
    except Exception as exc:
        return {
            "applied": False,
            "reason": "axis_title_native_size_readback_failed",
            "error": f"{type(exc).__name__}: {exc}",
        }
    if min(xb_width, xb_height, yl_width, yl_height) <= 0:
        return {"applied": False, "reason": "axis_title_native_size_invalid"}

    layer_center_x = page_width * (layer_left + layer_width / 2.0) / 100.0
    layer_center_y = page_height * (layer_top + layer_height / 2.0) / 100.0
    positions = {
        "XB": {
            "left": int(round(layer_center_x - xb_width / 2.0)),
            "top": int(round(page_height * (layer_top + layer_height + 7.7) / 100.0)),
            "width": int(round(xb_width)),
            "height": int(round(xb_height)),
        },
        "YL": {
            "left": int(round(page_width * layer_left / 100.0 - yl_width - page_width * 0.017)),
            "top": int(round(layer_center_y - yl_height / 2.0)),
            "width": int(round(yl_width)),
            "height": int(round(yl_height)),
        },
    }
    try:
        for object_name, geometry in positions.items():
            graph_object = objects[object_name]
            graph_object.Left = geometry["left"]
            graph_object.Top = geometry["top"]
    except Exception as exc:
        return {
            "applied": False,
            "reason": "axis_title_native_position_write_failed",
            "error": f"{type(exc).__name__}: {exc}",
        }

    position_refresh = operations.run_labtalk(
        f'win -a "{quote_labtalk(graph_name)}"; doc -uw;'
    )
    if not getattr(position_refresh, "ok", False):
        return {"applied": False, "reason": "axis_title_position_refresh_failed"}

    actual_positions: dict[str, dict[str, int]] = {}
    failures: list[str] = []
    for object_name, graph_object in objects.items():
        try:
            geometry = {
                "left": int(round(float(getattr(graph_object, "Left")))),
                "top": int(round(float(getattr(graph_object, "Top")))),
                "width": int(round(float(getattr(graph_object, "Width")))),
                "height": int(round(float(getattr(graph_object, "Height")))),
            }
        except Exception as exc:
            failures.append(f"{object_name}: geometry readback failed ({type(exc).__name__})")
            continue
        actual_positions[object_name] = geometry
        if geometry["left"] < 0 or geometry["top"] < 0:
            failures.append(f"{object_name}: negative page coordinate")
        if geometry["left"] + geometry["width"] > page_width + 1:
            failures.append(f"{object_name}: exceeds page width")
        if geometry["top"] + geometry["height"] > page_height + 1:
            failures.append(f"{object_name}: exceeds page height")
    return {
        "applied": not failures,
        "method": "origin_native_axis_title_page_geometry_from_reviewed_layout",
        "attachment": "page",
        "page_width": page_width,
        "page_height": page_height,
        "positions": actual_positions,
        "failures": failures,
    }


def _validate_xrd_axis_title_page_bounds(product_style: dict[str, object]) -> dict[str, object]:
    layout = product_style.get("layout_values") if isinstance(product_style, dict) else None
    page_width = objects_io._snapshot_axis_value(layout, "page.width")
    page_height = objects_io._snapshot_axis_value(layout, "page.height")
    positions = product_style.get("graph_object_positions") if isinstance(product_style, dict) else None
    if page_width is None or page_height is None or page_width <= 0 or page_height <= 0:
        return {"ok": False, "status": "mismatch", "reason": "page_geometry_unavailable"}
    if not isinstance(positions, dict):
        return {"ok": False, "status": "mismatch", "reason": "graph_object_positions_unavailable"}
    by_name = {str(name).casefold(): value for name, value in positions.items()}
    checked: dict[str, dict[str, float]] = {}
    failures: list[str] = []
    for object_name in ("XB", "YL"):
        raw = by_name.get(object_name.casefold())
        if not isinstance(raw, dict):
            failures.append(f"{object_name}: missing after save/reopen")
            continue
        geometry = {key: _finite_float(raw.get(key)) for key in ("left", "top", "width", "height")}
        if any(value is None for value in geometry.values()):
            failures.append(f"{object_name}: incomplete geometry after save/reopen")
            continue
        numeric = {key: float(value) for key, value in geometry.items() if value is not None}
        checked[object_name] = numeric
        if numeric["left"] < 0 or numeric["top"] < 0:
            failures.append(f"{object_name}: outside page at negative coordinate")
        if numeric["width"] <= 0 or numeric["height"] <= 0:
            failures.append(f"{object_name}: invalid size")
        if numeric["left"] + numeric["width"] > page_width + 1:
            failures.append(f"{object_name}: outside page width")
        if numeric["top"] + numeric["height"] > page_height + 1:
            failures.append(f"{object_name}: outside page height")
    return {
        "ok": not failures,
        "status": "matched" if not failures else "mismatch",
        "message": (
            "Adaptive native axis-title objects remain inside the page after save/reopen."
            if not failures
            else "; ".join(failures)
        ),
        "page_width": page_width,
        "page_height": page_height,
        "objects": checked,
    }


def _xrd_standard_card_sample_color_sequence(colors: list[int]) -> tuple[int, ...]:
    sequence: list[int] = []
    for index, fallback_color in enumerate(XRD_STANDARD_CARD_SAMPLE_COLOR_SEQUENCE):
        color = colors[index] if index < len(colors) and colors[index] not in (0, 1) else fallback_color
        sequence.append(color)
    return tuple(sequence)


def _validate_adaptive_xrd_standard_card_headers(
    headers: list[str],
    plot_pairs: list[tuple[int, int]],
) -> dict[str, object]:
    """Validate the one-layer shared-X XRD+card adaptive input contract."""

    failures: list[str] = []
    if not headers or str(headers[0]).strip().casefold() != "two_theta_deg":
        failures.append("adaptive XRD shared X header must be 'two_theta_deg'")
    y_headers = [str(header).strip() for header in headers[1:]]
    if not y_headers or any(not header for header in y_headers):
        failures.append("adaptive XRD requires nonempty sample and reference-card headers")
    expected_pairs = [(1, index) for index in range(2, len(headers) + 1)]
    if plot_pairs != expected_pairs:
        failures.append("adaptive XRD must plot every shared-X Y column in CSV order")
    card_indices = [
        index
        for index, header in enumerate(y_headers, start=1)
        if is_template_xrd_reference_stick_header(header)
    ]
    if len(card_indices) != 1:
        failures.append(
            "adaptive XRD requires exactly one reference-card header; "
            "use XRD_no_card when no standard card is supplied"
        )
    elif card_indices[0] != len(y_headers):
        failures.append("adaptive XRD reference-card header must be the final Y column")
    sample_headers = [
        header for header in y_headers if not is_template_xrd_reference_stick_header(header)
    ]
    if not sample_headers:
        failures.append("adaptive XRD requires at least one sample column before the card")
    if len({header.casefold() for header in sample_headers}) != len(sample_headers):
        failures.append("adaptive XRD sample headers must be unique")
    ok = not failures
    return {
        "ok": ok,
        "status": "ready" if ok else "blocked",
        "message": (
            "Adaptive XRD has one final reference-card column and all current sample columns."
            if ok
            else "; ".join(failures)
        ),
        "failures": failures,
        "sample_headers": sample_headers,
        "reference_card_header": (
            y_headers[card_indices[0] - 1] if len(card_indices) == 1 else ""
        ),
        "reference_card_count": len(card_indices),
        "expected_plot_count": len(y_headers),
    }


def _apply_adaptive_xrd_standard_card_plot_styles(
    operations: object,
    graph_name: str,
    headers: list[str],
) -> dict[str, object]:
    """Apply native sample-line/card-drop roles to the adaptive one-layer graph."""

    validation = _validate_adaptive_xrd_standard_card_headers(
        headers,
        [(1, index) for index in range(2, len(headers) + 1)],
    )
    if not validation.get("ok"):
        return {"applied": False, "reason": validation.get("message"), "validation": validation}
    plot_names = operations._plot_names(graph_name) if hasattr(operations, "_plot_names") else []
    styles = _adaptive_xrd_plot_style_specs(int(validation["expected_plot_count"]))
    if len(plot_names) != len(styles):
        return {
            "applied": False,
            "reason": "current_plot_count_does_not_match_xrd_card_role_mapping",
            "expected_plot_count": len(styles),
            "actual_plot_count": len(plot_names),
        }
    graph = quote_labtalk(graph_name)
    for plot_name, spec in zip(plot_names, styles):
        commands = " ".join(
            f"set {plot_name} -{option} {objects_io._origin_number(value)};"
            for option, value in dict(spec["style"]).items()
        )
        result = operations.run_labtalk(f'win -a "{graph}"; {commands}')
        if not getattr(result, "ok", False):
            return {
                "applied": False,
                "reason": "origin_xrd_adaptive_native_style_write_failed",
                "plot_index": spec["plot_index"],
                "plot_name": plot_name,
            }
    readback = _validate_adaptive_xrd_plot_styles(operations, graph_name, len(styles))
    return {
        **readback,
        "applied": bool(readback.get("ok")),
        "method": "adaptive_xrd_one_layer_native_sample_lines_and_reference_card_column_sticks",
    }


def _adaptive_xrd_plot_style_specs(plot_count: int) -> list[dict[str, object]]:
    sample_count = max(0, plot_count - 1)
    colors = [
        XRD_STANDARD_CARD_ADAPTIVE_SAMPLE_COLORS[
            (sample_count - index - 1) % len(XRD_STANDARD_CARD_ADAPTIVE_SAMPLE_COLORS)
        ]
        for index in range(sample_count)
    ]
    specs = [
        {
            "plot_index": index + 1,
            "role": "sample_pattern",
            "style": {"c": color, "cl": color, "w": 1500, "d": 0, "l": 1, "k": 0, "z": 9, "lh": 0, "lv": 0, "s": 1},
        }
        for index, color in enumerate(colors)
    ]
    if plot_count > 0:
        specs.append(
            {
                "plot_index": plot_count,
                "role": "reference_card_sticks",
                "style": {
                    "c": XRD_STANDARD_CARD_ADAPTIVE_CARD_COLOR,
                    "cl": XRD_STANDARD_CARD_ADAPTIVE_CARD_COLOR,
                    "w": 250,
                    "d": 0,
                    "l": 0,
                    "k": 0,
                    "z": 9,
                    "lh": 0,
                    "lv": 0,
                    "pbc": XRD_STANDARD_CARD_ADAPTIVE_STICK_COLOR,
                    "pfb": XRD_STANDARD_CARD_ADAPTIVE_STICK_COLOR,
                    "pfc": XRD_STANDARD_CARD_ADAPTIVE_STICK_COLOR,
                    "pbs": 0,
                    "pbw": 0.5,
                    "s": 1,
                },
            }
        )
    return specs


def _validate_adaptive_xrd_plot_styles(
    operations: object,
    graph_name: str,
    plot_count: int,
) -> dict[str, object]:
    plot_names = operations._plot_names(graph_name) if hasattr(operations, "_plot_names") else []
    specs = _adaptive_xrd_plot_style_specs(plot_count)
    if len(plot_names) != len(specs):
        return {
            "ok": False,
            "status": "mismatch",
            "message": "adaptive XRD plot count changed before native style readback",
            "expected_plot_count": len(specs),
            "actual_plot_count": len(plot_names),
        }
    plots: list[dict[str, object]] = []
    failures: list[str] = []
    for plot_name, spec in zip(plot_names, specs):
        expected = dict(spec["style"])
        values = objects_io._read_plot_style_options(
            operations,
            plot_name,
            tuple(f"-{option}" for option in expected),
        )
        mismatches: list[str] = []
        for option, expected_value in expected.items():
            value = _finite_float(values.get(option))
            if value is None:
                mismatches.append(option)
                continue
            if not math.isclose(value, float(expected_value), rel_tol=0.0, abs_tol=1e-6):
                mismatches.append(option)
        if mismatches:
            failures.append(f"plot {spec['plot_index']}: {', '.join(mismatches)}")
        plots.append({**spec, "plot_name": plot_name, "readback": values, "mismatches": mismatches})
    return {
        "ok": not failures,
        "status": "matched" if not failures else "mismatch",
        "message": (
            "Adaptive XRD native sample-line and reference-card column-stick styles match."
            if not failures
            else "; ".join(failures)
        ),
        "plot_count": len(plots),
        "sample_count": max(0, len(plots) - 1),
        "reference_card_plot_index": len(plots),
        "plots": plots,
    }


def _adaptive_xrd_standard_card_conformance_reference(
    style_snapshot: dict[str, object],
    plot_count: int,
    product_style: dict[str, object],
) -> dict[str, object]:
    """Create the explicit one-layer semantic comparison target for adaptive XRD."""

    result = dict(style_snapshot)
    sample_count = max(0, plot_count - 1)
    specs = _adaptive_xrd_plot_style_specs(plot_count)
    sample_colors = [int(dict(spec["style"])["c"]) for spec in specs[:-1]]
    result.update(
        {
            "layer_count": 1,
            "plot_count": plot_count,
            "plot_colors": sample_colors + [XRD_STANDARD_CARD_ADAPTIVE_CARD_COLOR],
            "plot_line_colors": sample_colors + [XRD_STANDARD_CARD_ADAPTIVE_CARD_COLOR],
            "plot_line_widths": [
                XRD_STANDARD_CARD_STICK_WIDTH
            ] * sample_count + [250],
            "marker_shapes": [0] * plot_count,
            "marker_sizes": [9] * plot_count,
            "plot_visibility": [1.0] * plot_count,
        }
    )
    layout_values = dict(result.get("layout_values") or {})
    current_layout = dict(product_style.get("layout_values") or {})
    for field in (
        "layer.y.from",
        "layer.y.to",
        "xb.x",
        "xb.y",
        "yl.x",
        "yl.y",
        "legend.x",
        "legend.y",
    ):
        if field in current_layout:
            layout_values[field] = current_layout[field]
    layout_values["page.nlayers"] = 1.0
    result["layout_values"] = layout_values
    audit = dict(result.get("audit_numeric_values") or {})
    current_audit = dict(product_style.get("audit_numeric_values") or {})
    for field in ("legend.x", "legend.y"):
        if field in current_audit:
            audit[field] = current_audit[field]
        elif field in current_layout:
            audit[field] = current_layout[field]
    audit["page.nlayers"] = 1.0
    result["audit_numeric_values"] = audit
    return result


def _apply_xrd_template_plain_legend_labels(
    operations: object,
    graph_name: str,
    product: ProductContext,
    entries: list[str],
    style: ResolvedPlotStyle,
) -> dict[str, object]:
    if product.product_key != "XRD" or not entries or not hasattr(operations, "run_labtalk"):
        return {"applied": False, "reason": "not_xrd_or_no_entries"}
    labels: list[str] = []
    seen: set[str] = set()
    for entry in entries:
        label = _xrd_plain_label_text(entry)
        key = re.sub(r"\\[A-Za-z]+\(|\)|\s+", "", label).casefold()
        if not label or key in seen:
            continue
        seen.add(key)
        labels.append(label)
    if not labels:
        return {"applied": False, "reason": "no_clean_labels"}
    font_name = style.font_family or "Arial"
    font_size = int(style.legend_font_size or 26)
    graph = quote_labtalk(graph_name)
    label_names: list[str] = []
    label_positions = _xrd_direct_label_positions(product, labels)
    operations.run_labtalk(f'win -a "{graph}"; legend.show=0;')
    for index, (label, x_value, y_value) in enumerate(label_positions, start=1):
        name = f"rdop_xrd_plain_legend_{index}"
        label_names.append(name)
        operations.run_labtalk(f'win -a "{graph}"; label -r {name}; label -n {name} "x";')
        operations.run_labtalk(
            f'win -a "{graph}"; '
            f"{name}.x={x_value:g}; {name}.y={y_value:g}; "
            f'{name}.font$="{quote_labtalk(font_name)}"; {name}.font=font({quote_labtalk(font_name)}); '
            f"{name}.fsize={font_size}; {name}.bold=1; {name}.color=color(black); "
            f"{name}.background=0; {name}.border=0; {name}.frame=0; {name}.fill=0; {name}.show=1;"
        )
    positioned = _position_xrd_plain_legend_objects(
        operations,
        graph_name,
        label_names,
        labels[:6],
        font_name=font_name,
        font_size=font_size,
    )
    return {
        "applied": True,
        "method": "xrd_no_card_curve_direct_labels",
        "label_count": len(label_positions),
        "labels": [label for label, _x_value, _y_value in label_positions],
        "label_positions": [
            {"label": label, "x": x_value, "y": y_value}
            for label, x_value, y_value in label_positions
        ],
        "positioned_with_com": positioned,
        "font_name": font_name,
        "font_size": font_size,
    }


def _xrd_direct_label_positions(product: ProductContext, labels: list[str]) -> list[tuple[str, float, float]]:
    max_label_len = max((len(_plain_label_for_length(label)) for label in labels), default=0)
    label_x = max(52.0, 65.6 - max(0, max_label_len - 6) * 1.8)
    try:
        headers, rows = objects_io._read_processed_csv(product.processed_data)
    except Exception:
        headers, rows = [], []
    sample_columns = [
        index
        for index, header in enumerate(headers[1:], start=1)
        if not is_template_xrd_reference_stick_header(str(header))
    ]
    y_values: list[float] = []
    for column_index in sample_columns[: len(labels)]:
        values: list[float] = []
        for row in rows:
            if column_index >= len(row):
                continue
            try:
                value = float(row[column_index])
            except (TypeError, ValueError):
                continue
            if math.isfinite(value):
                values.append(value)
        if values:
            y_low, y_high = min(values), max(values)
            y_values.append(y_low + (y_high - y_low) * 0.45)
    if len(y_values) < len(labels):
        y_values.extend(max(0.38, 0.80 - index * 0.085) for index in range(len(y_values), len(labels)))
    return [(label, label_x, y_values[index]) for index, label in enumerate(labels[:6])]


def _plain_label_for_length(label: object) -> str:
    text = str(label or "")
    text = re.sub(r"(?:\\|/)b\((.*?)\)", r"\1", text)
    text = re.sub(r"(?:\\|/)-\((.*?)\)", r"\1", text)
    return re.sub(r"\\[A-Za-z]+\(|\)|/|\\", "", text)


def _resolved_xrd_legend_font_size(
    snapshot: dict[str, object] | None,
    style: ResolvedPlotStyle,
) -> int:
    layout = snapshot.get("layout_values") if isinstance(snapshot, dict) else None
    saved_size = objects_io._snapshot_axis_value(layout, "legend.fsize")
    if saved_size is not None and saved_size > 0:
        return int(round(saved_size))
    return int(style.legend_font_size or 26)


def _apply_xrd_standard_card_legend_and_label(
    operations: object,
    graph_name: str,
    product: ProductContext,
    entries: list[str],
    style: ResolvedPlotStyle,
    *,
    apply_reference_plot_style: bool = True,
    snapshot: dict[str, object] | None = None,
) -> dict[str, object]:
    try:
        headers, _rows = objects_io._read_processed_csv(product.processed_data)
    except Exception:
        headers = []
    plotted_headers = objects_io._xrd_plotted_y_headers(product, headers)
    sample_headers = [
        header
        for _csv_index, header in plotted_headers
        if not is_template_xrd_reference_stick_header(header)
    ]
    card_headers = [
        header
        for _csv_index, header in plotted_headers
        if is_template_xrd_reference_stick_header(header)
    ]
    labels = entries[: len(sample_headers)] if entries else [header.replace("_", " ") for header in sample_headers]
    labels = [_xrd_plain_label_text(label) for label in labels]
    graph = quote_labtalk(graph_name)
    max_label_len = max((_plain_label_for_length(label) for label in labels), key=len, default="")
    legend_x = max(58.0, 66.0 - max(0, len(max_label_len) - 8) * 1.2)
    legend_y = _xrd_standard_card_legend_y(product)
    sample_plot_indices = [
        index for index, (_csv_index, header) in enumerate(plotted_headers, start=1)
        if not is_template_xrd_reference_stick_header(header)
    ]
    legend_font_size = _resolved_xrd_legend_font_size(snapshot, style)
    snapshot_layout = snapshot.get("layout_values") if isinstance(snapshot, dict) else None
    saved_legend_bold = objects_io._snapshot_axis_value(snapshot_layout, "legend.bold")
    legend_bold = 1 if (saved_legend_bold is not None and saved_legend_bold > 0.5) else 0
    native_legend = _origin_operations_mod.update_native_legend(
        operations, graph_name, labels, plot_indices=sample_plot_indices,
    )
    linked_text = str(getattr(native_legend, "payload", {}).get("text") or "")
    bold_rows = [origin_bold_text(row) for row in linked_text.splitlines() if row.strip()]
    multiline_bold = "\r\n".join(bold_rows)
    legend_com_text_applied = False
    if multiline_bold:
        app = getattr(operations, "app", None)
        find_layer = getattr(app, "FindGraphLayer", None) if app is not None else None
        if callable(find_layer):
            try:
                layer = find_layer(f"[{graph_name}]Layer1") or find_layer(graph_name)
                legend_obj = objects_io._find_origin_graph_object(layer, "Legend") if layer else None
                if legend_obj is not None:
                    legend_obj.Text = multiline_bold
                    legend_com_text_applied = True
            except Exception:
                legend_com_text_applied = False
    commands = [
        f'win -a "{graph}"; legend.show=1;',
        *(
            [f'legend.text$="{multiline_bold.replace(chr(34), chr(92) + chr(34))}";']
            if multiline_bold and not legend_com_text_applied
            else []
        ),
        f"legend.x={legend_x:g}; legend.y={legend_y:g};",
        f'legend.font$="{quote_labtalk(style.font_family or "Arial")}"; legend.fsize={legend_font_size}; legend.bold={legend_bold};',
        "legend.background=0; legend.border=0; legend.frame=0; legend.fill=0; legend.fillColor=-4; legend.borderColor=1; legend.lineWidth=0;",
    ]
    results = [operations.run_labtalk(f'win -a "{graph}"; {command}' if not command.startswith("win -a") else command) for command in commands]
    legend_com_applied = objects_io._style_graph_object(
        operations,
        graph_name,
        "Legend",
        font_name=style.font_family or "Arial",
        font_size=legend_font_size,
        color=1,
    )
    operations.run_labtalk(f'win -a "{graph}"; legend.x={legend_x:g}; legend.y={legend_y:g};')
    plot_names = operations._plot_names(graph_name) if hasattr(operations, "_plot_names") else []
    reference_plot_indices = [
        index
        for index, (_csv_index, header) in enumerate(plotted_headers, start=1)
        if is_template_xrd_reference_stick_header(header)
    ]
    reference_plot_style_results: list[dict[str, object]] = []
    for plot_index in reference_plot_indices if apply_reference_plot_style else []:
        if 1 <= plot_index <= len(plot_names):
            plot_name = plot_names[plot_index - 1]
            commands = [
                f"layer.plot{plot_index}.color={XRD_STANDARD_CARD_STICK_COLOR_EXPR};",
                f"set {plot_name} -c {XRD_STANDARD_CARD_STICK_COLOR_EXPR};",
                f"set {plot_name} -cl {XRD_STANDARD_CARD_STICK_COLOR_EXPR};",
                "set {plot_name} -pfb 1;".format(plot_name=plot_name),
                f"set {plot_name} -pfc {XRD_STANDARD_CARD_STICK_COLOR_EXPR};",
                f"set {plot_name} -pbc {XRD_STANDARD_CARD_STICK_COLOR_EXPR};",
                "set {plot_name} -pbw 0.5;".format(plot_name=plot_name),
                f"set {plot_name} -w {XRD_STANDARD_CARD_STICK_WIDTH};",
                f"set {plot_name} -wp {XRD_STANDARD_CARD_STICK_WIDTH_PT};",
                f"set {plot_name} -l 1;",
            ]
            command_results: list[dict[str, object]] = []
            for command in commands:
                result = operations.run_labtalk(f'win -a "{graph}"; {command}')
                command_results.append({"command": command, "ok": bool(getattr(result, "ok", False))})
            readback = objects_io._read_plot_style_options(
                operations,
                plot_name,
                ("-c", "-cl", "-pfb", "-pfc", "-pbc", "-pbw", "-w", "-wp", "-l"),
            )
            reference_plot_style_results.append(
                {
                    "plot_index": plot_index,
                    "plot_name": plot_name,
                    "commands": command_results,
                    "readback": readback,
                }
            )
    card_label = _xrd_card_label_from_header(card_headers[0]) if card_headers else ""
    card_label_applied = False
    card_label_source = ""
    existing_card_label_policy: dict[str, object] = {"applied": False}
    if card_label:
        existing_card_label_policy = _update_existing_xrd_card_label_object(
            operations,
            graph_name,
            card_label,
            style,
            font_size=legend_font_size,
        )
        if existing_card_label_policy.get("applied"):
            card_label_applied = True
            card_label_source = "template_graph_object"
        else:
            card_y = _xrd_standard_card_label_y(product)
            operations.run_labtalk(
                f'win -a "{graph}"; '
                f'label -r rdop_xrd_card_label; label -n rdop_xrd_card_label "{objects_io._quote_origin_rich_text(card_label)}";'
            )
            label_result = operations.run_labtalk(
                f'win -a "{graph}"; '
                f"rdop_xrd_card_label.x=32; rdop_xrd_card_label.y={card_y:g}; "
                f'rdop_xrd_card_label.font$="{quote_labtalk(style.font_family or "Arial")}"; '
                f"rdop_xrd_card_label.font=font({quote_labtalk(style.font_family or 'Arial')}); "
                f"rdop_xrd_card_label.fsize={legend_font_size}; "
                "rdop_xrd_card_label.bold=1; rdop_xrd_card_label.color=color(181,91,0); "
                "rdop_xrd_card_label.background=0; rdop_xrd_card_label.border=0; "
                "rdop_xrd_card_label.frame=0; rdop_xrd_card_label.fill=0; rdop_xrd_card_label.show=1;"
            )
            card_label_com_applied = objects_io._style_graph_object(
                operations,
                graph_name,
                "rdop_xrd_card_label",
                font_name=style.font_family or "Arial",
                font_size=legend_font_size,
                color=18128807,
                width=2700,
                height=260,
            )
            card_label_applied = bool(getattr(label_result, "ok", False)) or card_label_com_applied
            card_label_source = "created_graph_object"
            operations.run_labtalk(f'win -a "{graph}"; rdop_xrd_card_label.color=color(181,91,0);')
    return {
        "applied": bool(native_legend.ok and legend_com_applied and (not card_label or card_label_applied)),
        "native_legend": native_legend.payload,
        "native_legend_message": native_legend.message,
        "method": "xrd_standard_card_sample_legend_plus_card_label",
        "sample_legend_entries": labels,
        "reference_card_headers": card_headers,
        "legend_x": legend_x,
        "legend_y": legend_y,
        "card_label": card_label,
        "card_label_applied": card_label_applied,
        "card_label_source": card_label_source,
        "existing_card_label_object": existing_card_label_policy,
        "legend_com_applied": legend_com_applied,
        "reference_plot_style_applied": apply_reference_plot_style,
        "reference_plot_style": reference_plot_style_results,
    }


def _update_existing_xrd_card_label_object(
    operations: object,
    graph_name: str,
    card_label: str,
    style: ResolvedPlotStyle,
    *,
    font_size: int | None = None,
) -> dict[str, object]:
    app = getattr(operations, "app", None)
    if app is None:
        return {"applied": False, "reason": "no_origin_app"}
    updated: list[dict[str, object]] = []
    font_code = objects_io._origin_font_code(app, style.font_family or "Arial")
    for layer_index in range(1, 25):
        try:
            layer = app.FindGraphLayer(f"[{graph_name}]{layer_index}")
        except Exception:
            layer = None
        if not layer:
            if updated:
                break
            continue
        collection = getattr(layer, "GraphObjects", None)
        if collection is None:
            continue
        try:
            count = int(getattr(collection, "Count", 0))
        except Exception:
            continue
        for base in (0, 1):
            layer_updated = False
            for index in range(count):
                try:
                    graph_object = collection.Item(index + base)
                except Exception:
                    continue
                original_text = str(getattr(graph_object, "Text", "") or "")
                if "JCPDS" not in original_text:
                    continue
                try:
                    graph_object.Text = card_label
                except Exception:
                    continue
                for prop, value in (
                    ("font", font_code),
                    ("fsize", int(font_size or style.legend_font_size or 26)),
                    ("bold", 1),
                    ("color", 18128807),
                    ("background", 0),
                    ("border", 0),
                    ("frame", 0),
                    ("fill", 0),
                ):
                    try:
                        graph_object.SetNumProp(prop, value)
                    except Exception:
                        pass
                updated.append(
                    {
                        "layer_index": layer_index,
                        "object_name": str(getattr(graph_object, "Name", "") or ""),
                        "previous_text": original_text,
                    }
                )
                layer_updated = True
            if layer_updated:
                break
    return {
        "applied": bool(updated),
        "updated_count": len(updated),
        "updated_objects": updated,
    }


def _xrd_standard_card_legend_y(product: ProductContext) -> float:
    try:
        headers, _rows = objects_io._read_processed_csv(product.processed_data)
    except Exception:
        headers = []
    sample_columns = tuple(
        index
        for index, header in objects_io._xrd_plotted_y_headers(product, headers)
        if not is_template_xrd_reference_stick_header(header)
    )
    y_min, y_max = _csv_bounds_for_columns(product.processed_data, sample_columns or tuple(range(1, 16)))
    if y_min is None or y_max is None:
        return 6.6
    span = max(y_max - y_min, 1.0)
    return y_max + max(0.95, span * 0.21)


def _xrd_standard_card_label_y(product: ProductContext) -> float:
    try:
        headers, _rows = objects_io._read_processed_csv(product.processed_data)
    except Exception:
        headers = []
    card_columns = tuple(
        index
        for index, header in objects_io._xrd_plotted_y_headers(product, headers)
        if is_template_xrd_reference_stick_header(str(header))
    )
    if not card_columns:
        return 0.95
    y_min, y_max = _csv_bounds_for_columns(product.processed_data, card_columns)
    if y_min is None or y_max is None:
        return 0.95
    return y_max + max(0.18, (y_max - y_min) * 0.18)


def _xrd_card_label_from_header(header: str) -> str:
    text = str(header or "")
    material = text.split("_PDF", 1)[0].replace("_", " ").strip() or "Reference"
    if material.casefold() == "cwo":
        material = r"CuWO\-(4)"
    match = re.search(r"(\d{2}-\d{3}-\d{4})", text)
    if match:
        if "candidate" in text.casefold():
            return rf"\b({material} reference {match.group(1)} (candidate))"
        return rf"\b({material} JCPDS card No.{match.group(1)})"
    return rf"\b({material} JCPDS card)"


def _xrd_standard_card_keeps_line_sample_legend(product: ProductContext) -> bool:
    if product.product_key != "XRD":
        return False
    try:
        headers, _rows = objects_io._read_processed_csv(product.processed_data)
    except Exception:
        headers = []
    return any(is_template_xrd_reference_stick_header(str(header)) for header in headers)


def _position_xrd_plain_legend_objects(
    operations: object,
    graph_name: str,
    names: list[str],
    labels: list[str],
    *,
    font_name: str,
    font_size: int,
) -> bool:
    app = getattr(operations, "app", None)
    if app is None:
        return False
    try:
        layer = app.FindGraphLayer(f"[{graph_name}]Layer1") or app.FindGraphLayer(graph_name)
    except Exception:
        return False
    if not layer:
        return False
    font_code = objects_io._origin_font_code(app, font_name)
    width = 1900
    height = 236
    positioned = False
    for index, (name, label) in enumerate(zip(names, labels), start=1):
        graph_object = objects_io._find_origin_graph_object(layer, name)
        if graph_object is None:
            continue
        try:
            graph_object.Text = label
            graph_object.Width = width
            graph_object.Height = height
        except Exception:
            continue
        for prop, value in (
            ("font", font_code),
            ("fsize", int(font_size)),
            ("bold", 1),
            ("color", 1),
            ("background", 0),
            ("border", 0),
            ("frame", 0),
            ("fill", 0),
        ):
            try:
                graph_object.SetNumProp(prop, value)
            except Exception:
                pass
        positioned = True
    return positioned


def _xrd_plain_label_text(entry: object) -> str:
    text = objects_io._origin_rich_text_for_labtalk(entry)
    text = re.sub(r"^\\l\(\d+\)\s*", "", text).strip()
    if not text:
        return ""
    if "\\b(" not in text:
        text = origin_bold_text(text)
    return text.replace(";", ",")
