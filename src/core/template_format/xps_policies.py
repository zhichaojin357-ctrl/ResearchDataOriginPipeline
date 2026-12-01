from __future__ import annotations

import math

from src.core.template_numeric import _finite_numeric_value
from src.core.template_numeric import _paired_numeric_row_bounds
from src.core.template_product_builder import _template_xps_sample_display_label
from src.core.template_product_builder import _xps_peak_annotations_from_processed_data
from src.core.template_product_common import ProductContext
from src.core.template_product_common import XPS_IN_SITU_REVIEWED_VERTICAL_OFFSETS
from src.origin import operations as _origin_operations_mod
from src.origin.operations import quote_labtalk
from src.origin.text_format import origin_bold_text
from src.origin.user_style import ResolvedPlotStyle
from src.core.template_format import legends_styles
from src.core.template_format import objects_io
from src.core.template_format.constants import (
    VERIFIED_XPS_IN_SITU_DESTINATION_Y_COLUMNS,
    VERIFIED_XPS_NON_IN_SITU_ROLE_SUFFIXES,
)

def _xps_in_situ_component_source_order(
    rows: list[list[object]],
    x_index: int,
    first_component_index: int,
    second_component_index: int,
    *,
    row_from: int,
    row_to: int,
) -> tuple[int, int] | None:
    peak_binding_energies: list[tuple[float, int]] = []
    for source_index in (first_component_index, second_component_index):
        points: list[tuple[float, float]] = []
        for row in rows[row_from - 1 : row_to]:
            x_value = _finite_numeric_value(
                row[x_index] if x_index < len(row) else None
            )
            y_value = _finite_numeric_value(
                row[source_index] if source_index < len(row) else None
            )
            if x_value is not None and y_value is not None:
                points.append((x_value, y_value))
        if not points:
            return None
        peak_x, _peak_y = max(points, key=lambda point: point[1])
        peak_binding_energies.append((peak_x, source_index))
    if peak_binding_energies[0][0] == peak_binding_energies[1][0]:
        return None
    ordered = sorted(peak_binding_energies, reverse=True)
    return ordered[0][1], ordered[1][1]


def _transform_verified_xps_in_situ_rows(
    headers: list[str],
    rows: list[list[object]],
    binding: dict[str, object],
) -> dict[str, object]:
    raw_workbooks = binding.get("workbooks")
    source_binding = binding.get("source_binding")
    if (
        len(headers) != 24
        or not isinstance(raw_workbooks, list)
        or len(raw_workbooks) != 3
        or not isinstance(source_binding, dict)
    ):
        return {
            "ok": False,
            "message": "XPS in-situ reviewed normalization received an incomplete fixed binding.",
        }
    raw_bounds = source_binding.get("row_bounds_by_sample")
    if not isinstance(raw_bounds, list) or len(raw_bounds) != 3:
        return {
            "ok": False,
            "message": "XPS in-situ reviewed normalization received invalid finite row bounds.",
        }
    transformed_rows = [list(row) for row in rows]
    transformations: list[dict[str, object]] = []
    for sample_index, raw_workbook in enumerate(raw_workbooks):
        if not isinstance(raw_workbook, dict):
            return {"ok": False, "message": "XPS in-situ normalization binding is malformed."}
        measured_index = int(raw_workbook.get("normalization_source_index") or 0)
        target_offset = _finite_numeric_value(raw_workbook.get("reviewed_vertical_offset"))
        expected_offset = XPS_IN_SITU_REVIEWED_VERTICAL_OFFSETS[sample_index]
        first_role_index = sample_index * 8 + 1
        if measured_index != first_role_index or target_offset != expected_offset:
            return {
                "ok": False,
                "message": "XPS in-situ normalization binding does not match the reviewed sample offsets.",
            }
        sample_bounds = raw_bounds[sample_index]
        if not isinstance(sample_bounds, list) or len(sample_bounds) != 2:
            return {
                "ok": False,
                "message": "XPS in-situ normalization binding has malformed sample row bounds.",
            }
        row_from, row_to = (int(sample_bounds[0]), int(sample_bounds[1]))
        if row_from < 1 or row_to < row_from or row_to > len(rows):
            return {
                "ok": False,
                "message": "XPS in-situ reviewed normalization received invalid sample row bounds.",
            }
        measured_values = [
            _finite_numeric_value(rows[row_index][measured_index])
            for row_index in range(row_from - 1, row_to)
        ]
        if any(value is None for value in measured_values):
            return {
                "ok": False,
                "message": f"XPS in-situ sample group {sample_index + 1} measured curve is incomplete.",
            }
        finite_measured = [float(value) for value in measured_values if value is not None]
        minimum = min(finite_measured)
        span = max(finite_measured) - minimum
        if not math.isfinite(span) or span <= 0:
            return {
                "ok": False,
                "message": f"XPS in-situ sample group {sample_index + 1} measured curve has no finite intensity span.",
            }
        if minimum == expected_offset and math.isclose(
            span,
            1.0,
            rel_tol=0.0,
            abs_tol=1e-12,
        ):
            transformations.append(
                {
                    "sample_identity": str(raw_workbook.get("sample_identity") or ""),
                    "source_measured_index": measured_index,
                    "source_minimum": minimum,
                    "source_span": span,
                    "reviewed_vertical_offset": expected_offset,
                    "method": "already_normalized_with_reviewed_offset",
                }
            )
            continue
        for row_index in range(row_from - 1, row_to):
            for source_index in range(first_role_index, first_role_index + 7):
                value = _finite_numeric_value(rows[row_index][source_index])
                if value is None:
                    return {
                        "ok": False,
                        "message": (
                            f"XPS in-situ sample group {sample_index + 1} role column "
                            f"{source_index + 1} is incomplete within the reviewed row range."
                        ),
                    }
                transformed_rows[row_index][source_index] = (
                    (value - minimum) / span + expected_offset
                )
        transformations.append(
            {
                "sample_identity": str(raw_workbook.get("sample_identity") or ""),
                "source_measured_index": measured_index,
                "source_minimum": minimum,
                "source_span": span,
                "reviewed_vertical_offset": expected_offset,
                "method": "minmax_normalized_with_reviewed_offset",
            }
        )
    return {
        "ok": True,
        "message": "XPS in-situ curves were min-max normalized with reviewed vertical offsets without interpolation, smoothing, or refitting.",
        "rows": transformed_rows,
        "transformations": transformations,
    }


def _xps_in_situ_current_data_matches_reference(
    product: ProductContext,
    reference_data: dict[str, object] | None,
) -> dict[str, object]:
    """Return true only when all 21 current XPS curves exactly match the review snapshot."""

    if not isinstance(reference_data, dict) or str(reference_data.get("status") or "") != "ready":
        return {"matches": False, "reason": "reference_data_snapshot_unavailable"}
    try:
        headers, rows = objects_io._read_processed_csv(product.processed_data)
    except (OSError, ValueError) as exc:
        return {"matches": False, "reason": f"processed_data_unavailable: {exc}"}
    if len(headers) != 24:
        return {
            "matches": False,
            "reason": "processed_column_count_differs",
            "current_column_count": len(headers),
            "reference_column_count": 24,
        }
    plots = sorted(
        [dict(value) for value in reference_data.get("plots", []) if isinstance(value, dict)],
        key=lambda value: (int(value.get("layer_index") or 0), int(value.get("plot_index") or 0)),
    )
    expected_keys = [(1, index) for index in range(1, 22)]
    actual_keys = [
        (int(plot.get("layer_index") or 0), int(plot.get("plot_index") or 0))
        for plot in plots
    ]
    if actual_keys != expected_keys:
        return {
            "matches": False,
            "reason": "reference_plot_topology_differs",
            "reference_plot_count": len(plots),
        }
    runtime_pairs: list[tuple[int, int]] = []
    for sample_index in range(3):
        x_index = sample_index * 8
        first = x_index + 1
        bounds = _paired_numeric_row_bounds(rows, x_index, first)
        if bounds is None:
            return {
                "matches": False,
                "reason": f"sample_{sample_index + 1}_row_bounds_unavailable",
            }
        row_from, row_to = bounds
        component_order = _xps_in_situ_component_source_order(
            rows,
            x_index,
            first + 1,
            first + 3,
            row_from=row_from,
            row_to=row_to,
        )
        if component_order is None:
            return {
                "matches": False,
                "reason": f"sample_{sample_index + 1}_component_order_ambiguous",
            }
        high_binding_component, low_binding_component = component_order
        runtime_pairs.extend(
            (x_index, source_y_index)
            for source_y_index in (
                first,
                high_binding_component,
                first + 2,
                low_binding_component,
                first + 4,
                first + 5,
                first + 6,
            )
        )
    for plot_index, ((source_x_index, source_y_index), plot) in enumerate(
        zip(runtime_pairs, plots),
        start=1,
    ):
        current_x: list[float] = []
        current_y: list[float] = []
        for row in rows:
            x_value = _finite_numeric_value(
                row[source_x_index] if source_x_index < len(row) else None
            )
            y_value = _finite_numeric_value(
                row[source_y_index] if source_y_index < len(row) else None
            )
            if x_value is None and y_value is None:
                continue
            if x_value is None or y_value is None:
                return {
                    "matches": False,
                    "reason": f"plot_{plot_index}_has_unpaired_values",
                }
            current_x.append(x_value)
            current_y.append(y_value)
        reference_x = [float(value) for value in list(plot.get("x_values") or [])]
        reference_y = [float(value) for value in list(plot.get("y_values") or [])]
        if current_x != reference_x or current_y != reference_y:
            return {
                "matches": False,
                "reason": f"plot_{plot_index}_values_differ",
            }
    return {
        "matches": True,
        "reason": "all_21_current_xy_values_match_reference_snapshot",
        "series_count": 21,
    }


def _update_verified_xps_in_situ_annotations(
    operations: object,
    graph_name: str,
    product: ProductContext,
) -> dict[str, object]:
    return _update_verified_xps_native_annotations(
        operations,
        graph_name,
        product,
        expected_sample_count=3,
        sample_objects=("Text1", "Text4", "Text7"),
        peak_objects=(("Text2", "Text3"), ("Text5", "Text6"), ("Text8", "Text9")),
        route_name="xps_in_situ",
    )


def _update_verified_xps_non_in_situ_annotations(
    operations: object,
    graph_name: str,
    product: ProductContext,
) -> dict[str, object]:
    return _update_verified_xps_native_annotations(
        operations,
        graph_name,
        product,
        expected_sample_count=2,
        sample_objects=("Text", "Text1"),
        peak_objects=(("Text2", "Text3"), ("Text4", "Text5")),
        route_name="xps_non_in_situ",
    )


def _show_xps_non_in_situ_x_tick_labels(operations: object, graph_name: str) -> dict[str, object]:
    """Number the binding-energy axis, which the reviewed template leaves blank.

    Journals expect a numbered energy axis.  The template's label font and size
    are kept; only visibility changes.  With attach=1 Origin sets the X title
    below the numbers itself, so it is re-centred under the current range here.
    """
    result = operations.run_labtalk(
        f'win -a "{quote_labtalk(graph_name)}"; layer -s 1; '
        "layer.x.showLabels=1; xb.x=(layer.x.from+layer.x.to)/2; xb.attach=1;"
    )
    return {"applied": bool(getattr(result, "ok", False)), "x_title_attach": 1}


# Reviewed XPS non-in-situ text objects and the stacked sample (0 = lower)
# each one describes; peak labels first, so sample names avoid them.
XPS_NON_IN_SITU_LABEL_SAMPLES = (
    ("Text2", 0), ("Text3", 0), ("Text4", 1), ("Text5", 1), ("Text", 0), ("Text1", 1),
)
XPS_NON_IN_SITU_PLOTS_PER_SAMPLE = 9


def _place_verified_xps_non_in_situ_labels(
    operations: object,
    graph_name: str,
    product: ProductContext,
) -> dict[str, object]:
    """Lift each sample name and peak label just clear of its own sample's traces.

    The reviewed objects sit at fixed axis coordinates that suit the reviewed
    data; with current data a label can land on its own trace or on the
    baseline of the sample above.  Each label keeps its X and moves to just
    above the highest point of its own sample's traces under it, and above any
    label already placed there.  A lower-sample label must also stay below the
    upper sample's traces; labels never leave the frame and the axes are not
    changed.  A label without clear space keeps its reviewed position and the
    case is reported.
    """

    from src.core import origin_style_assets as _origin_style_assets_mod

    graph = graph_name.replace('"', "")

    def read(expression: str) -> float | None:
        operations.run_labtalk(f'win -a "{graph}"; __rdop_v={expression};')
        return _finite_numeric_value(operations.get_labtalk_variable("__rdop_v").payload.get("value"))

    snapshot = _origin_style_assets_mod.read_graph_data_snapshot(
        operations,
        graph_name,
        source_label=product.origin_file.name,
    )
    plots = sorted(
        (plot for plot in snapshot.get("plots", []) if isinstance(plot, dict) and int(plot.get("layer_index") or 1) == 1),
        key=lambda plot: int(plot.get("plot_index") or 0),
    )
    y_to = read("layer.y.to")
    if y_to is None or len(plots) != 2 * XPS_NON_IN_SITU_PLOTS_PER_SAMPLE:
        return {"applied": False, "reason": "xps_traces_or_axis_unavailable", "plot_count": len(plots)}
    samples = (plots[:XPS_NON_IN_SITU_PLOTS_PER_SAMPLE], plots[XPS_NON_IN_SITU_PLOTS_PER_SAMPLE:])

    def values_under(sample_plots: list[dict[str, object]], low: float, high: float) -> list[float]:
        return [
            y_value
            for plot in sample_plots
            for x_raw, y_raw in zip(plot.get("x_values") or [], plot.get("y_values") or [])
            if (x_value := _finite_numeric_value(x_raw)) is not None
            and min(low, high) <= x_value <= max(low, high)
            and (y_value := _finite_numeric_value(y_raw)) is not None
        ]

    x_low, x_high = sorted((read("layer.x.from") or 0.0, read("layer.x.to") or 0.0))
    # Keep labels a little inside the frame.
    inset = 0.01 * (x_high - x_low)
    x_low, x_high = x_low + inset, x_high - inset

    def position(
        center_x: float,
        half_width: float,
        half_height: float,
        sample: int,
        gap: float,
        placed_boxes: list[tuple[float, float, float, float]],
    ) -> float | None:
        """Lowest clear centre Y for a label centred at ``center_x``, or None."""
        left, right = center_x - half_width, center_x + half_width
        if left < x_low or right > x_high:
            return None
        # A small side margin keeps thick traces next to the text clear of it.
        margin = 0.1 * half_width
        own = values_under(samples[sample], left - margin, right + margin)
        if not own:
            return None
        ceiling = y_to
        if sample == 0:
            upper = values_under(samples[1], left - margin, right + margin)
            if upper:
                ceiling = min(ceiling, min(upper))
        candidate = max(own) + half_height + gap
        # Step above any already placed label this position would overlap.
        moved = True
        while moved:
            moved = False
            for box_left, box_right, box_bottom, box_top in placed_boxes:
                if (
                    box_left < right and left < box_right
                    and box_bottom < candidate + half_height + gap
                    and candidate - half_height - gap < box_top
                ):
                    candidate = box_top + half_height + gap
                    moved = True
        return candidate if candidate + half_height + gap <= ceiling else None

    placed_boxes: list[tuple[float, float, float, float]] = []
    placed: list[dict[str, object]] = []
    for name, sample in XPS_NON_IN_SITU_LABEL_SAMPLES:
        x, y, x1, y1 = (read(f"{name}.{prop}") for prop in ("x", "y", "x1", "y1"))
        if None in (x, y, x1, y1):
            return {"applied": False, "reason": f"{name}_geometry_unavailable"}
        half_width, half_height = abs(x - x1), abs(y1 - y)
        if not values_under(samples[sample], x - half_width, x + half_width):
            placed.append({"label": name, "decision": "no_trace_under_label"})
            placed_boxes.append((x - half_width, x + half_width, y - half_height, y + half_height))
            continue
        # Keep the reviewed X where possible; otherwise slide sideways by up to
        # half the label's width (nearest first) to reach clear space.
        chosen: tuple[float, float] | None = None
        for gap_fraction in (0.5, 0.15):
            for shift in (0.0, 0.125, -0.125, 0.25, -0.25, 0.375, -0.375, 0.5, -0.5):
                center_x = x + shift * 2.0 * half_width
                center_y = position(center_x, half_width, half_height, sample, gap_fraction * half_height, placed_boxes)
                if center_y is not None:
                    chosen = (center_x, center_y)
                    break
            if chosen is not None:
                break
        if chosen is None:
            placed.append({"label": name, "decision": "kept_reviewed_position_no_clear_space"})
            placed_boxes.append((x - half_width, x + half_width, y - half_height, y + half_height))
            continue
        center_x, center_y = chosen
        operations.run_labtalk(f'win -a "{graph}"; {name}.x={center_x:.12g}; {name}.y={center_y:.12g};')
        placed_boxes.append((center_x - half_width, center_x + half_width, center_y - half_height, center_y + half_height))
        placed.append({
            "label": name,
            "decision": "above_own_traces",
            "x_shift": center_x - x,
            "y": center_y,
        })
    unresolved = [item["label"] for item in placed if item["decision"] == "kept_reviewed_position_no_clear_space"]
    return {
        "applied": True,
        "labels": placed,
        "unresolved_labels": unresolved,
        "manual_check_required": bool(unresolved),
    }


def _resolve_xps_sample_display_labels(
    product: ProductContext,
    source_samples: list[str],
    *,
    fallback_raw: bool = False,
) -> list[str]:
    """Prefer explicit per-sample pairing legend entries; fall back otherwise."""

    explicit = [
        str(value).strip()
        for value in (getattr(product, "legend_entries", ()) or ())
        if str(value).strip()
    ]
    if (
        len(explicit) == len(source_samples)
        and len({value.casefold() for value in explicit}) == len(source_samples)
    ):
        return explicit
    if fallback_raw:
        return list(source_samples)
    return [_template_xps_sample_display_label(value) for value in source_samples]


def _update_verified_xps_native_annotations(
    operations: object,
    graph_name: str,
    product: ProductContext,
    *,
    expected_sample_count: int,
    sample_objects: tuple[str, ...],
    peak_objects: tuple[tuple[str, str], ...],
    route_name: str,
) -> dict[str, object]:
    """Populate reviewed native XPS text objects from current candidate data."""

    try:
        headers, _rows = objects_io._read_processed_csv(product.processed_data)
    except (OSError, ValueError) as exc:
        return {"applied": False, "reason": f"processed_data_unavailable: {exc}"}
    source_samples = [
        str(header).strip()[: -len("_measured")]
        for header in headers
        if str(header).strip().casefold().endswith("_measured")
    ]
    labels = _resolve_xps_sample_display_labels(product, source_samples)
    if (
        len(labels) != expected_sample_count
        or len(sample_objects) != expected_sample_count
        or len(peak_objects) != expected_sample_count
        or any(not label for label in labels)
        or len({label.casefold() for label in labels}) != expected_sample_count
    ):
        return {
            "applied": False,
            "reason": f"{route_name}_requires_{expected_sample_count}_nonempty_unique_current_sample_labels",
            "labels": labels,
        }
    try:
        annotations = _xps_peak_annotations_from_processed_data(
            product.processed_data,
            product_title=product.graph_title,
        )
    except (OSError, ValueError) as exc:
        return {"applied": False, "reason": f"xps_peak_candidates_unavailable: {exc}"}
    annotations_by_sample: dict[str, list[dict[str, object]]] = {}
    for annotation in annotations:
        annotations_by_sample.setdefault(str(annotation.get("sample") or ""), []).append(
            dict(annotation)
        )
    if any(
        len(annotations_by_sample.get(sample, [])) != 2 for sample in source_samples
    ):
        return {
            "applied": False,
            "reason": f"{route_name}_requires_exactly_two_current_component_peak_candidates_per_sample",
            "sample_component_counts": {
                sample: len(annotations_by_sample.get(sample, [])) for sample in source_samples
            },
        }
    app = getattr(operations, "app", None)
    if app is None:
        return {"applied": False, "reason": "no_origin_app"}
    try:
        layer = (
            app.FindGraphLayer(f"[{graph_name}]Layer1")
            or app.FindGraphLayer(f"[{graph_name}]1")
            or app.FindGraphLayer(graph_name)
        )
    except Exception:
        layer = None
    if not layer:
        return {"applied": False, "reason": "graph_layer_unavailable"}

    text_by_object: dict[str, str] = {}
    for sample_index, (source_sample, display_label) in enumerate(
        zip(source_samples, labels),
    ):
        text_by_object[sample_objects[sample_index]] = origin_bold_text(
            legends_styles._reviewed_template_legend_rich_text(display_label)
        )
        candidates = sorted(
            annotations_by_sample[source_sample],
            key=lambda value: float(value["x"]),
            reverse=True,
        )
        for object_name, candidate in zip(peak_objects[sample_index], candidates):
            candidate_text = str(candidate.get("text") or "").strip()
            energy_text = f"{float(candidate['x']):.2f} eV"
            prefix = (
                candidate_text[: -len(energy_text)].strip()
                if candidate_text.endswith(energy_text)
                else candidate_text
            )
            if not prefix:
                prefix = str(candidate.get("region") or "Peak").strip() or "Peak"
            text_by_object[object_name] = (
                f"{origin_bold_text(prefix)}\r\n{origin_bold_text(energy_text)}"
            )

    readback: dict[str, str] = {}
    for object_name, expected_text in text_by_object.items():
        graph_object = objects_io._find_unique_origin_graph_object(layer, object_name)
        if graph_object is None:
            return {
                "applied": False,
                "reason": "required_xps_annotation_missing_or_not_unique",
                "object_name": object_name,
            }
        try:
            graph_object.Text = expected_text
            actual_text = str(getattr(graph_object, "Text", "") or "")
        except Exception:
            return {
                "applied": False,
                "reason": "xps_annotation_write_or_readback_failed",
                "object_name": object_name,
            }
        if actual_text != expected_text:
            return {
                "applied": False,
                "reason": "xps_annotation_readback_mismatch",
                "object_name": object_name,
                "expected": expected_text,
                "actual": actual_text,
            }
        readback[object_name] = actual_text
    return {
        "applied": True,
        "method": "reviewed_native_text_objects_with_current_sample_and_component_maximum_candidates",
        "sample_labels": labels,
        "peak_candidate_count": len(annotations),
        "objects": readback,
        "manual_check_required": True,
        "claim_policy": "Peak positions are current-data candidates; no chemical-state or valence assignment is asserted.",
    }


def _populate_adaptive_xps_in_situ_workbooks(
    operations: object,
    headers: list[str],
    rows: list[list[object]],
) -> dict[str, object]:
    if len(headers) < 8 or len(headers) % 8 != 0:
        return {"ok": False, "message": "Adaptive XPS source lacks complete sample groups."}
    sample_count = len(headers) // 8
    created_books: list[str] = []
    plot_sources: list[dict[str, object]] = []
    for sample_index in range(sample_count):
        x_index = sample_index * 8
        first = x_index + 1
        bounds = _paired_numeric_row_bounds(rows, x_index, first)
        if bounds is None:
            return {
                "ok": False,
                "message": f"Adaptive XPS sample group {sample_index + 1} has no finite X/Y range.",
            }
        row_from, row_to = bounds
        requested_book = f"Book{sample_index + 2}"
        sheet_name = "Sheet1"
        source_indices = [
            x_index,
            first,
            first + 1,
            first + 3,
            first + 5,
            first + 6,
        ]
        created = operations.create_worksheet(requested_book, sheet_name)
        if not getattr(created, "ok", False):
            return objects_io._verified_otpu_failure(
                created,
                f"Adaptive XPS workbook {requested_book} creation failed.",
            )
        actual_book = str(getattr(created, "payload", {}).get("book_name") or "")
        actual_sheet = str(
            getattr(created, "payload", {}).get("sheet_name") or sheet_name
        )
        if actual_book != requested_book:
            return {
                "ok": False,
                "message": f"Origin did not preserve adaptive XPS workbook identity {requested_book}.",
            }
        columns = [
            [
                float(value)
                if source_index < len(row)
                and (value := _finite_numeric_value(row[source_index])) is not None
                else math.nan
                for row in rows
            ]
            for source_index in source_indices
        ]
        written = operations.set_worksheet_data(actual_book, actual_sheet, columns)
        if not getattr(written, "ok", False):
            return objects_io._verified_otpu_failure(
                written,
                f"Adaptive XPS workbook {requested_book} data write failed.",
            )
        sample_identity = str(headers[x_index])[: -len("_binding_energy_eV")]
        metadata = [
            {
                "column_index": destination_index,
                "long_name": headers[source_index],
                "unit": "eV" if destination_index == 1 else "a.u.",
                "comment": sample_identity,
                "type": 4 if destination_index == 1 else 1,
            }
            for destination_index, source_index in enumerate(source_indices, start=1)
        ]
        metadata_write = operations.set_worksheet_column_metadata(actual_book, metadata)
        if not getattr(metadata_write, "ok", False):
            return objects_io._verified_otpu_failure(
                metadata_write,
                f"Adaptive XPS workbook {requested_book} metadata write failed.",
            )
        for y_column in VERIFIED_XPS_IN_SITU_DESTINATION_Y_COLUMNS:
            plot_sources.append(
                {
                    "book_name": actual_book,
                    "sheet_name": actual_sheet,
                    "x_col": 1,
                    "y_col": y_column,
                    "row_from": row_from,
                    "row_to": row_to,
                }
            )
        created_books.append(actual_book)
    return {
        "ok": True,
        "method": "xps_in_situ_adaptive_native_workbook_per_sample_with_shared_fill_baseline",
        "book_name": created_books[0],
        "book_names": created_books,
        "sheet_count": sample_count,
        "destination_columns_per_book": 6,
        "plot_sources": plot_sources,
    }


def _restore_adaptive_xps_native_graph_objects(
    operations: object,
    graph_name: str,
    style_snapshot: dict[str, object],
    *,
    expected_names: list[str],
    restore_names: set[str] | None = None,
) -> dict[str, object]:
    records = style_snapshot.get("adaptive_native_graph_objects")
    if not isinstance(records, list):
        return {"applied": False, "reason": "adaptive_native_graph_objects_missing"}
    if [str(value.get("name") or "") for value in records if isinstance(value, dict)] != expected_names:
        return {"applied": False, "reason": "adaptive_native_graph_objects_incomplete"}
    if any(not isinstance(record, dict) for record in records):
        return {"applied": False, "reason": "adaptive_native_graph_object_malformed"}
    if restore_names is not None:
        records = [record for record in records if record["name"] in restore_names]
    graph = quote_labtalk(graph_name)
    restored: list[str] = []
    for record in records:
        object_name = str(record["name"])
        operations.run_labtalk(f'win -a "{graph}"; label -r {object_name};')
        created = operations.run_labtalk(
            f'win -a "{graph}"; label -n {object_name} "x";'
        )
        if not getattr(created, "ok", False):
            return {
                "applied": False,
                "reason": "native_graph_object_creation_failed",
                "object_name": object_name,
            }
        app = getattr(operations, "app", None)
        try:
            layer = app.FindGraphLayer(f"[{graph_name}]Layer1") or app.FindGraphLayer(graph_name)
        except Exception:
            layer = None
        graph_object = objects_io._find_origin_graph_object(layer, object_name) if layer else None
        if graph_object is None:
            return {
                "applied": False,
                "reason": "native_graph_object_readback_failed",
                "object_name": object_name,
            }
        try:
            graph_object.Text = str(record.get("text") or "")
        except Exception:
            return {
                "applied": False,
                "reason": "native_graph_object_text_failed",
                "object_name": object_name,
            }
        styled = objects_io._style_graph_object(
            operations,
            graph_name,
            object_name,
            font_name=str(record.get("font_name") or "Arial"),
            font_size=int(record.get("font_size") or 16),
            color=int(record.get("color") or 1),
            left=int(record.get("left") or 0),
            top=int(record.get("top") or 0),
            width=int(record.get("width") or 0),
            height=int(record.get("height") or 0),
            bold=0,
            background=0,
            border=0,
            frame=0,
            fill=0,
        )
        if not styled:
            return {
                "applied": False,
                "reason": "native_graph_object_style_failed",
                "object_name": object_name,
            }
        restored.append(object_name)
    return {
        "applied": len(restored) == len(records),
        "method": "project_local_json_to_native_origin_graph_objects",
        "object_names": restored,
    }


def _apply_adaptive_xps_in_situ_text_policy(
    operations: object,
    graph_name: str,
    product: ProductContext,
    style: ResolvedPlotStyle,
    style_snapshot: dict[str, object],
    data_snapshot: dict[str, object],
) -> dict[str, object]:
    """Keep native XPS annotations for three samples; use a native legend otherwise."""

    try:
        headers, _rows = objects_io._read_processed_csv(product.processed_data)
    except (OSError, ValueError) as exc:
        return {"applied": False, "reason": f"processed_data_unavailable: {exc}"}
    if len(headers) < 8 or len(headers) % 8 != 0:
        return {"applied": False, "reason": "incomplete_xps_sample_groups"}
    sample_count = len(headers) // 8
    x_suffix = "_binding_energy_eV"
    raw_samples = [
        str(headers[sample_index * 8])[: -len(x_suffix)]
        for sample_index in range(sample_count)
    ]
    sample_labels = _resolve_xps_sample_display_labels(product, raw_samples, fallback_raw=True)
    graph = quote_labtalk(graph_name)
    native_objects = _restore_adaptive_xps_native_graph_objects(
        operations,
        graph_name,
        style_snapshot,
        expected_names=["Text", *(f"Text{index}" for index in range(1, 10))],
        restore_names=None if sample_count == 3 else {"Text"},
    )
    if not native_objects.get("applied"):
        return {
            "applied": False,
            "reason": "adaptive_native_graph_object_restore_failed",
            "native_graph_objects": native_objects,
        }
    if sample_count == 3:
        hidden = operations.run_labtalk(f'win -a "{graph}"; label -r Legend;')
        annotation_policy = _update_verified_xps_in_situ_annotations(
            operations,
            graph_name,
            product,
        )
        same_data = _xps_in_situ_current_data_matches_reference(
            product,
            data_snapshot,
        )
        return {
            "applied": bool(getattr(hidden, "ok", False))
            and bool(annotation_policy.get("applied")),
            "method": "native_xps_three_sample_annotations_without_legend",
            "sample_count": sample_count,
            "sample_labels": sample_labels,
            "same_data_reference_match": same_data,
            "annotation_policy": annotation_policy,
            "native_graph_objects": native_objects,
            "stale_reference_annotations_removed": False,
        }

    removed: list[str] = []
    for object_name in (f"Text{index}" for index in range(1, 10)):
        result = operations.run_labtalk(
            f'win -a "{graph}"; label -r {object_name};'
        )
        if getattr(result, "ok", False):
            removed.append(object_name)
    measured_plot_indices = [1 + sample_index * 7 for sample_index in range(sample_count)]
    legend_font_size = legends_styles._reviewed_template_legend_font_size(style_snapshot, style)
    native_legend = _origin_operations_mod.update_native_legend(
        operations, graph_name, sample_labels, plot_indices=measured_plot_indices,
    )
    objects_io._style_graph_object(
        operations,
        graph_name,
        "Legend",
        font_name=style.font_family or "Arial",
        font_size=legend_font_size,
        color=1,
    )
    return {
        "applied": native_legend.ok,
        "native_legend": native_legend.payload,
        "native_legend_message": native_legend.message,
        "method": "native_xps_variable_sample_legend",
        "sample_count": sample_count,
        "sample_labels": sample_labels,
        "measured_plot_indices": measured_plot_indices,
        "stale_reference_annotations_removed": len(removed) == 9,
        "removed_annotation_objects": removed,
        "native_graph_objects": native_objects,
        "legend_font_size": legend_font_size,
    }


def _apply_adaptive_xps_non_in_situ_text_policy(
    operations: object,
    graph_name: str,
    product: ProductContext,
    style: ResolvedPlotStyle,
    style_snapshot: dict[str, object],
    data_snapshot: dict[str, object],
) -> dict[str, object]:
    """Keep the reviewed two-sample native annotations; use a native legend otherwise."""

    try:
        headers, _rows = objects_io._read_processed_csv(product.processed_data)
    except (OSError, ValueError) as exc:
        return {"applied": False, "reason": f"processed_data_unavailable: {exc}"}
    if len(headers) < 10 or (len(headers) - 1) % 9 != 0:
        return {"applied": False, "reason": "incomplete_xps_non_in_situ_sample_groups"}
    sample_count = (len(headers) - 1) // 9
    raw_samples = [
        str(headers[1 + sample_index * 9])[
            : -len(VERIFIED_XPS_NON_IN_SITU_ROLE_SUFFIXES[0])
        ]
        for sample_index in range(sample_count)
    ]
    sample_labels = _resolve_xps_sample_display_labels(product, raw_samples, fallback_raw=True)
    graph = quote_labtalk(graph_name)
    object_names = ["Text", "Text1", "Text2", "Text3", "Text4", "Text5"]
    native_objects = _restore_adaptive_xps_native_graph_objects(
        operations,
        graph_name,
        style_snapshot,
        expected_names=object_names,
        restore_names=None if sample_count == 2 else set(),
    )
    if not native_objects.get("applied"):
        return {
            "applied": False,
            "reason": "adaptive_native_graph_object_restore_failed",
            "native_graph_objects": native_objects,
        }
    if sample_count == 2:
        hidden = operations.run_labtalk(f'win -a "{graph}"; label -r Legend;')
        annotation_policy = _update_verified_xps_non_in_situ_annotations(
            operations,
            graph_name,
            product,
        )
        if annotation_policy.get("applied"):
            # Same reviewed objects as the fixed route: lift them clear of the traces.
            placement = _place_verified_xps_non_in_situ_labels(operations, graph_name, product)
            annotation_policy = {
                **annotation_policy,
                "applied": bool(placement.get("applied")),
                "label_placement": placement,
            }
        same_data = objects_io._uvvis_current_data_matches_reference(product, data_snapshot)
        return {
            "applied": bool(getattr(hidden, "ok", False))
            and bool(annotation_policy.get("applied")),
            "method": "native_xps_non_in_situ_two_sample_annotations_without_legend",
            "sample_count": sample_count,
            "sample_labels": sample_labels,
            "same_data_reference_match": same_data,
            "annotation_policy": annotation_policy,
            "native_graph_objects": native_objects,
            "stale_reference_annotations_removed": False,
        }

    removed: list[str] = []
    for object_name in object_names:
        result = operations.run_labtalk(
            f'win -a "{graph}"; label -r {object_name};'
        )
        if getattr(result, "ok", False):
            removed.append(object_name)
    measured_plot_indices = [7 + sample_index * 9 for sample_index in range(sample_count)]
    legend_font_size = legends_styles._reviewed_template_legend_font_size(style_snapshot, style)
    native_legend = _origin_operations_mod.update_native_legend(
        operations, graph_name, sample_labels, plot_indices=measured_plot_indices,
    )
    objects_io._style_graph_object(
        operations,
        graph_name,
        "Legend",
        font_name=style.font_family or "Arial",
        font_size=legend_font_size,
        color=1,
    )
    return {
        "applied": native_legend.ok,
        "native_legend": native_legend.payload,
        "native_legend_message": native_legend.message,
        "method": "native_xps_non_in_situ_variable_sample_legend",
        "sample_count": sample_count,
        "sample_labels": sample_labels,
        "measured_plot_indices": measured_plot_indices,
        "stale_reference_annotations_removed": len(removed) == len(object_names),
        "removed_annotation_objects": removed,
        "native_graph_objects": native_objects,
        "legend_font_size": legend_font_size,
    }
