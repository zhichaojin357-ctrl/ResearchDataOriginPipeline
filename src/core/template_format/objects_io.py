from __future__ import annotations

from pathlib import Path
import csv
import json
import math
import re

from src.core.output_sanitizer import scrub_output_text
from src.core.template_inputs import current_template_inputs
from src.core.template_inputs import invalidate_processed_table
from src.core.template_numeric import _finite_float
from src.core.template_numeric import _finite_numeric_value
from src.core.template_product_common import ProductContext
from src.origin.embedded_template_snapshots import embedded_template_snapshot
from src.origin.operations import quote_labtalk
from src.origin.style_registry import read_origin_style_json
from src.origin.text_format import origin_bold_text
from src.origin.user_style import ResolvedPlotStyle

def _template_base_ordered_processed_table(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
) -> tuple[list[str], list[list[object]], dict[str, object]]:
    if product.product_key != "EPR":
        return headers, rows, {"applied": False, "method": "csv_header_order"}
    preferred_order = ["BOBC", "CWO", "BC"]
    header_map = {str(header).strip().casefold(): index for index, header in enumerate(headers)}
    if not headers or not all(name.casefold() in header_map for name in preferred_order):
        return headers, rows, {
            "applied": False,
            "method": "csv_header_order",
            "reason": "EPR preferred template-stack headers were not all present.",
            "preferred_order": preferred_order,
        }
    indices = [0] + [header_map[name.casefold()] for name in preferred_order]
    reordered_headers = [headers[index] for index in indices]
    reordered_rows = [[row[index] if index < len(row) else "" for index in indices] for row in rows]
    return reordered_headers, reordered_rows, {
        "applied": True,
        "method": "epr_template_bottom_to_top_plot_order",
        "preferred_order": preferred_order,
        "source_headers": headers,
        "output_headers": reordered_headers,
    }


def _processed_csv_template_source_pairs(
    product: ProductContext,
    headers: list[str],
) -> list[tuple[int, int]]:
    pairs = [
        (origin_x - 1, origin_y - 1)
        for origin_x, origin_y in _processed_csv_plot_pairs(product, headers)
    ]
    if product.product_key == "XPS_in_situ":
        pairs = [
            (x_index, y_index)
            for x_index, y_index in pairs
            if not str(headers[y_index]).strip().casefold().endswith("_fill_baseline")
        ]
    return pairs


def _read_template_plot_dataset_names(operations: object, graph_name: str, *, max_layers: int = 12) -> dict[str, object]:
    names: list[str] = []
    layers_read: list[int] = []
    first_failure = ""
    for layer_index in range(1, max_layers + 1):
        result = operations.get_graph_plot_dataset_names(graph_name, layer_index=layer_index)
        if not getattr(result, "ok", False):
            if layer_index == 1:
                first_failure = getattr(result, "message", "plot dataset read failed")
            if names:
                break
            continue
        layer_names = [str(name) for name in getattr(result, "payload", {}).get("plot_dataset_names", []) if str(name).strip()]
        if not layer_names and names:
            break
        if layer_names:
            layers_read.append(layer_index)
            names.extend(layer_names)
    if not names:
        return {"ok": False, "message": first_failure or "No plot datasets were found in template graph.", "plot_dataset_names": [], "layers_read": []}
    return {"ok": True, "plot_dataset_names": names, "layers_read": layers_read}


def _compact_graph_data_snapshot(snapshot: dict[str, object]) -> dict[str, object]:
    if not isinstance(snapshot, dict) or not snapshot:
        return {}
    plots = snapshot.get("plots")
    compact_plots = []
    if isinstance(plots, list):
        for raw in plots:
            if not isinstance(raw, dict):
                continue
            compact_plots.append(
                {
                    key: raw.get(key)
                    for key in (
                        "status",
                        "layer_index",
                        "plot_index",
                        "x_dataset",
                        "y_dataset",
                        "plot_row_from",
                        "plot_row_to",
                        "row_count",
                        "x_mapping_source",
                        "plot_row_range_source",
                        "x_data_sha256",
                        "y_data_sha256",
                        "xy_data_sha256",
                    )
                }
            )
    return {
        key: snapshot.get(key)
        for key in (
            "schema_version",
            "status",
            "source_opju",
            "graph_page",
            "layer_count_with_plots",
            "plot_count",
            "plot_values_sha256",
            "plot_mapping_sha256",
            "plot_data_sha256",
            "mapping_failure_count",
        )
    } | {"plots": compact_plots}


def _record_origin_runtime_cleanup_failure(
    product: ProductContext,
    *,
    close_result: object | None,
    close_exception: str = "",
    cleanup_result: dict[str, object],
) -> dict[str, object]:
    failure_path = product.type_root / "debug" / "origin_runtime_cleanup_failure.json"
    failure_path.parent.mkdir(parents=True, exist_ok=True)
    close_ok = not close_exception and (
        close_result is None or bool(getattr(close_result, "ok", False))
    )
    payload = {
        "status": "failed",
        "origin_close_ok": close_ok,
        "origin_close_message": scrub_output_text(
            close_exception
            or (getattr(close_result, "message", "") if close_result is not None else ""),
            output_root=product.type_root.parent,
        ),
        "runtime_cleanup": {
            "ok": bool(cleanup_result.get("ok")),
            "status": str(cleanup_result.get("status") or ""),
            "attempts": int(cleanup_result.get("attempts") or 0),
            "runtime_directory": str(cleanup_result.get("runtime_directory") or ""),
            "error": scrub_output_text(
                str(cleanup_result.get("error") or ""),
                output_root=product.type_root.parent,
            ),
        },
        "manual_check_required": (
            "Confirm the isolated Origin process has exited."
            + (
                " Remove the retained runtime directory only after its lock is released."
                if not bool(cleanup_result.get("ok"))
                else ""
            )
        ),
    }
    failure_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return payload


def _can_use_template_snapshot_fallback(product: ProductContext) -> bool:
    return embedded_template_snapshot(product.product_key) is not None


def _verified_otpu_failure(result: object, fallback: str) -> dict[str, object]:
    return {"ok": False, "message": getattr(result, "message", fallback)}


def _uvvis_current_data_matches_reference(
    product: ProductContext,
    reference_data: dict[str, object] | None,
) -> dict[str, object]:
    if not isinstance(reference_data, dict) or str(reference_data.get("status") or "") != "ready":
        return {"matches": False, "reason": "reference_data_snapshot_unavailable"}
    try:
        headers, rows = _read_processed_csv(product.processed_data)
    except (OSError, ValueError) as exc:
        return {"matches": False, "reason": f"processed_data_unavailable: {exc}"}
    pairs = _processed_csv_plot_pairs(product, headers)
    plots = sorted(
        [dict(value) for value in reference_data.get("plots", []) if isinstance(value, dict)],
        key=lambda value: (int(value.get("layer_index") or 0), int(value.get("plot_index") or 0)),
    )
    if len(pairs) != len(plots):
        return {
            "matches": False,
            "reason": "series_count_differs",
            "current_series_count": len(pairs),
            "reference_series_count": len(plots),
        }
    for series_index, ((x_col, y_col), plot) in enumerate(zip(pairs, plots), start=1):
        current_x: list[float] = []
        current_y: list[float] = []
        for row in rows:
            x_value = _finite_numeric_value(row[x_col - 1] if x_col - 1 < len(row) else None)
            y_value = _finite_numeric_value(row[y_col - 1] if y_col - 1 < len(row) else None)
            if x_value is None and y_value is None:
                continue
            if x_value is None or y_value is None:
                return {"matches": False, "reason": f"series_{series_index}_has_unpaired_values"}
            current_x.append(x_value)
            current_y.append(y_value)
        reference_x = [float(value) for value in list(plot.get("x_values") or [])]
        reference_y = [float(value) for value in list(plot.get("y_values") or [])]
        if current_x != reference_x or current_y != reference_y:
            return {"matches": False, "reason": f"series_{series_index}_values_differ"}
    return {
        "matches": True,
        "reason": "all_current_xy_values_match_reference_snapshot",
        "series_count": len(pairs),
    }


def _load_saved_style_snapshot(
    style_package_path: Path,
    *,
    explicit_path: str | Path | None = None,
) -> dict[str, object]:
    snapshot_path = (
        Path(explicit_path)
        if explicit_path is not None
        else style_package_path.parent.parent
        / "snapshots"
        / f"{style_package_path.stem}.json"
    )
    return _load_json_object(snapshot_path)


def _load_saved_data_snapshot(
    style_package_path: Path,
    *,
    explicit_path: str | Path | None = None,
) -> dict[str, object]:
    snapshot_path = (
        Path(explicit_path)
        if explicit_path is not None
        else style_package_path.parent.parent
        / "data_snapshots"
        / f"{style_package_path.stem}.json"
    )
    return _load_json_object(snapshot_path)


def _load_json_object(path: str | Path | None) -> dict[str, object]:
    if path is None:
        return {}
    source = Path(path)
    try:
        loaded = read_origin_style_json(source)
    except (OSError, json.JSONDecodeError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _refresh_graph_for_export(operations: object, graph_name: str) -> dict[str, object]:
    graph = quote_labtalk(graph_name)
    update = operations.run_labtalk(f'win -a "{graph}"; doc -uw;')
    repaint = operations.run_labtalk(f'win -a "{graph}"; draw -uwi;')
    return {
        "applied": bool(getattr(update, "ok", False)),
        "document_update": bool(getattr(update, "ok", False)),
        "immediate_repaint": bool(getattr(repaint, "ok", False)),
        "immediate_repaint_best_effort": True,
    }


def _to_int(value: object) -> int | None:
    try:
        number = int(float(str(value)))
    except (TypeError, ValueError):
        return None
    return number


def _saved_format_theme_xps_fill_intent(product: ProductContext) -> dict[str, object]:
    required = product.product_key.startswith("XPS")
    return {
        "required": required,
        "applied": required,
        "policy": "XPS component fill/gradient formatting is applied from the project-local Origin .oth format theme to the clean target graph.",
    }


def _snapshot_axis_value(layout: object, key: str) -> float | None:
    if not isinstance(layout, dict):
        return None
    return _finite_float(layout.get(key))


def _snapshot_axis_span(layout: object, prefix: str, *, fallback: float) -> float:
    start = _snapshot_axis_value(layout, f"{prefix}.from")
    stop = _snapshot_axis_value(layout, f"{prefix}.to")
    if start is not None and stop is not None and stop > start:
        return stop - start
    return max(fallback, 1.0)


def _origin_number(value: object) -> str:
    number = _finite_float(value)
    if number is None:
        raise ValueError(f"Origin numeric value must be finite: {value!r}")
    if float(number).is_integer():
        return str(int(number))
    return f"{number:.15g}"


def _processed_csv_plot_pairs(product: ProductContext, headers: list[str]) -> list[tuple[int, int]]:
    if len(headers) < 2:
        return []
    if product.product_key == "Raman":
        pairs = _adjacent_independent_xy_pairs(
            headers,
            x_suffix="_raman_shift_cm-1",
            y_suffix="_intensity",
        )
        if pairs:
            return pairs
        return _legacy_shared_x_pairs(
            headers,
            x_headers={"raman_shift_cm-1", "raman_shift"},
        )
    if product.product_key == "FTIR":
        pairs = _adjacent_independent_xy_pairs(
            headers,
            x_suffix="_wavenumber_cm-1",
            y_suffix="_transmittance",
        )
        if pairs:
            return pairs
        return _legacy_shared_x_pairs(headers, x_headers={"wavenumber_cm-1", "wavenumber"})
    if product.product_key == "photocurrent":
        pairs = _adjacent_independent_xy_pairs(
            headers,
            x_suffix="_time_s",
            y_suffix="_current_a",
        )
        if pairs:
            return pairs
        return _legacy_shared_x_pairs(headers, x_headers={"time_s"})
    if product.product_key == "UV-vis DRS":
        return _adjacent_independent_xy_pairs(
            headers,
            x_suffix="_wavelength_nm",
            y_suffix="_drs_signal",
        )
    if product.product_key == "Tauc":
        return _adjacent_independent_xy_pairs(
            headers,
            x_suffix="_photon_energy_eV",
            y_suffix="_tauc_y_direct_candidate",
        )
    if product.product_key.startswith("XPS"):
        x_columns = {
            str(header)[: -len("_binding_energy_eV")]: index + 1
            for index, header in enumerate(headers)
            if str(header).casefold().endswith("_binding_energy_ev")
        }
        if x_columns:
            pairs: list[tuple[int, int]] = []
            for index, header in enumerate(headers, start=1):
                text = str(header)
                if text.casefold().endswith("_binding_energy_ev"):
                    continue
                sample = next(
                    (
                        identity
                        for identity in x_columns
                        if text.startswith(identity + "_")
                    ),
                    "",
                )
                if sample:
                    pairs.append((x_columns[sample], index))
            if pairs:
                return pairs
        if str(headers[0]).strip().casefold() == "binding_energy_ev":
            return [(1, column) for column in range(2, len(headers) + 1)]
    if product.product_key == "BET":
        paired_x_suffix = "_relative_pressure_p_p0"
        paired_y_suffix = "_quantity_adsorbed_cm3_g_stp"
        if len(headers) % 2 == 0 and all(
            str(headers[index]).endswith(paired_x_suffix)
            and str(headers[index + 1]).endswith(paired_y_suffix)
            for index in range(0, len(headers), 2)
        ):
            return [
                (column, column + 1)
                for column in range(1, len(headers) + 1, 2)
                if column + 1 <= len(headers)
            ]
    if product.product_key == "EIS" and len(headers) >= 4:
        return [(column, column + 1) for column in range(1, len(headers), 2) if column + 1 <= len(headers)]
    if product.product_key == "XRD":
        return [(1, csv_index + 1) for csv_index, _header in _xrd_plotted_y_headers(product, headers)]
    return [(1, column) for column in range(2, len(headers) + 1)]


def _adjacent_independent_xy_pairs(
    headers: list[str],
    *,
    x_suffix: str,
    y_suffix: str,
) -> list[tuple[int, int]]:
    if len(headers) < 2 or len(headers) % 2 != 0:
        return []
    pairs: list[tuple[int, int]] = []
    identities: list[str] = []
    for index in range(0, len(headers), 2):
        x_header = str(headers[index]).strip()
        y_header = str(headers[index + 1]).strip()
        if not x_header.endswith(x_suffix) or not y_header.endswith(y_suffix):
            return []
        x_identity = x_header[: -len(x_suffix)].strip()
        y_identity = y_header[: -len(y_suffix)].strip()
        if not x_identity or x_identity != y_identity:
            return []
        identities.append(x_identity.casefold())
        pairs.append((index + 1, index + 2))
    if len(identities) != len(set(identities)):
        return []
    return pairs


def _legacy_shared_x_pairs(
    headers: list[str],
    *,
    x_headers: set[str],
) -> list[tuple[int, int]]:
    if len(headers) < 2 or str(headers[0]).strip().casefold() not in x_headers:
        return []
    y_headers = [str(value).strip() for value in headers[1:]]
    if any(not value for value in y_headers) or len(
        {value.casefold() for value in y_headers}
    ) != len(y_headers):
        return []
    return [(1, index) for index in range(2, len(headers) + 1)]


def _xrd_plotted_y_headers(product: ProductContext, headers: list[str]) -> list[tuple[int, str]]:
    return [
        (index, str(header).strip())
        for index, header in enumerate(headers[1:], start=1)
        if str(header).strip()
    ]


def _apply_saved_template_legend_anchor(
    operations: object,
    graph_name: str,
    snapshot: dict[str, object],
    *,
    regenerate: bool = True,
) -> dict[str, object]:
    if not hasattr(operations, "run_labtalk"):
        return {"applied": False, "reason": "run_labtalk_unavailable"}
    layout = snapshot.get("layout_values") if isinstance(snapshot, dict) else None
    audit = snapshot.get("audit_numeric_values") if isinstance(snapshot, dict) else None
    legend_show = _snapshot_axis_value(audit, "legend.show")
    if legend_show is None or abs(legend_show - 1.0) > 1e-9:
        return {"applied": False, "reason": "saved_template_legend_not_visible"}
    object_positions = (
        snapshot.get("graph_object_positions")
        if isinstance(snapshot, dict)
        else None
    )
    legend_geometry: dict[str, object] | None = None
    if isinstance(object_positions, dict):
        for object_name, raw_geometry in object_positions.items():
            if (
                str(object_name).casefold() == "legend"
                and isinstance(raw_geometry, dict)
            ):
                legend_geometry = raw_geometry
                break
    if legend_geometry is not None:
        # Position only: Origin rescales a text object's font to fit a
        # width/height it is given, so restoring the reference legend's box
        # around a legend with more entries would shrink its text.
        restored = _restore_graph_object_geometry(
            operations,
            graph_name,
            "Legend",
            legend_geometry,
            restore_size=False,
        )
        if restored.get("applied"):
            operations.run_labtalk(
                f'win -a "{quote_labtalk(graph_name)}"; legend.show=1;'
            )
            return {
                "applied": True,
                "visible": True,
                "method": "saved_template_native_object_geometry",
                "geometry": restored.get("geometry"),
                "saved_geometry": restored.get("saved_geometry"),
                "position_restored": restored.get("position_restored"),
                "size_restored": restored.get("size_restored"),
            }
    x_from = _snapshot_axis_value(layout, "layer.x.from")
    x_to = _snapshot_axis_value(layout, "layer.x.to")
    y_from = _snapshot_axis_value(layout, "layer.y.from")
    y_to = _snapshot_axis_value(layout, "layer.y.to")
    legend_x = _snapshot_axis_value(layout, "legend.x")
    legend_y = _snapshot_axis_value(layout, "legend.y")
    if None in {x_from, x_to, y_from, y_to, legend_x, legend_y}:
        return {"applied": False, "reason": "saved_template_legend_coordinates_unavailable"}
    x_span = float(x_to) - float(x_from)
    y_span = float(y_to) - float(y_from)
    if abs(x_span) <= 1e-12 or abs(y_span) <= 1e-12:
        return {"applied": False, "reason": "saved_template_axis_span_invalid"}
    x_fraction = (float(legend_x) - float(x_from)) / x_span
    y_fraction = (float(legend_y) - float(y_from)) / y_span
    if not (math.isfinite(x_fraction) and math.isfinite(y_fraction)):
        return {"applied": False, "reason": "saved_template_legend_fraction_invalid"}
    x_fraction = min(0.95, max(0.05, x_fraction))
    y_fraction = min(0.95, max(0.05, y_fraction))
    regenerate_command = "legend -r; " if regenerate else ""
    operations.run_labtalk(
        f'win -a "{quote_labtalk(graph_name)}"; '
        f"{regenerate_command}legend.show=1; "
        f"legend.x = layer.x.from + {x_fraction:.8g} * (layer.x.to - layer.x.from); "
        f"legend.y = layer.y.from + {y_fraction:.8g} * (layer.y.to - layer.y.from);"
    )
    return {
        "applied": True,
        "visible": True,
        "method": (
            "saved_template_fractional_anchor_before_plain_text_replacement"
            if regenerate
            else "saved_template_fractional_anchor_without_legend_regeneration"
        ),
        "x_fraction": x_fraction,
        "y_fraction": y_fraction,
        "saved_x": legend_x,
        "saved_y": legend_y,
    }


def _restore_graph_object_geometry(
    operations: object,
    graph_name: str,
    object_name: str,
    geometry: dict[str, object],
    *,
    restore_size: bool = True,
) -> dict[str, object]:
    app = getattr(operations, "app", None)
    if app is None:
        return {"applied": False, "reason": "origin_app_unavailable"}
    values: dict[str, int] = {}
    for key in ("left", "top", "width", "height"):
        value = _finite_float(geometry.get(key))
        if value is None:
            return {
                "applied": False,
                "reason": "saved_template_object_geometry_incomplete",
                "missing": key,
            }
        values[key] = int(round(value))
    try:
        layer = (
            app.FindGraphLayer(f"[{graph_name}]Layer1")
            or app.FindGraphLayer(f"[{graph_name}]1")
            or app.FindGraphLayer(graph_name)
        )
    except Exception:
        return {"applied": False, "reason": "graph_layer_unavailable"}
    if not layer:
        return {"applied": False, "reason": "graph_layer_unavailable"}
    graph_object = _find_origin_graph_object(layer, object_name)
    if graph_object is None:
        return {"applied": False, "reason": "graph_object_unavailable"}
    try:
        graph_object.Left = values["left"]
        graph_object.Top = values["top"]
        if restore_size:
            graph_object.Width = values["width"]
            graph_object.Height = values["height"]
        actual = {
            "left": int(round(float(graph_object.Left))),
            "top": int(round(float(graph_object.Top))),
            "width": int(round(float(graph_object.Width))),
            "height": int(round(float(graph_object.Height))),
        }
    except Exception as exc:
        return {
            "applied": False,
            "reason": "graph_object_geometry_restore_failed",
            "message": str(exc),
        }
    position_keys = ("left", "top")
    position_matches = all(actual[key] == values[key] for key in position_keys)
    if not position_matches:
        return {
            "applied": False,
            "reason": "graph_object_position_readback_mismatch",
            "expected": values,
            "actual": actual,
        }
    size_matches = all(actual[key] == values[key] for key in ("width", "height"))
    return {
        "applied": True,
        "method": "origin_native_graph_object_geometry",
        "geometry": actual,
        "saved_geometry": values,
        "position_restored": True,
        # Origin auto-sizes native text objects from their current text.  A
        # shortened dynamic legend therefore legitimately rejects the saved
        # width/height while still preserving the reviewed Left/Top anchor.
        "size_restored": size_matches,
    }


def _format_preserved_line_sample_legend(
    operations: object,
    graph_name: str,
    style: ResolvedPlotStyle,
    *,
    font_size: int | None = None,
) -> dict[str, object]:
    font_name = style.font_family or "Arial"
    resolved_font_size = int(font_size or style.legend_font_size or 26)
    commands = [
        f'win -a "{quote_labtalk(graph_name)}"; legend.show=1;',
        f'win -a "{quote_labtalk(graph_name)}"; legend.font$="{quote_labtalk(font_name)}";',
        f'win -a "{quote_labtalk(graph_name)}"; legend.fsize={resolved_font_size};',
        f'win -a "{quote_labtalk(graph_name)}"; legend.bold=1;',
        f'win -a "{quote_labtalk(graph_name)}"; legend.background=0;',
        f'win -a "{quote_labtalk(graph_name)}"; legend.border=0;',
        f'win -a "{quote_labtalk(graph_name)}"; legend.fill=0;',
    ]
    results = [operations.run_labtalk(command) for command in commands]
    com_style = _style_graph_object(
        operations,
        graph_name,
        "Legend",
        font_name=font_name,
        font_size=resolved_font_size,
        color=1,
    )
    applied = com_style or all(bool(getattr(result, "ok", False)) for result in results[:4])
    return {
        "applied": applied,
        "method": "preserve_line_samples_format_legend_text",
        "line_samples_preserved": True,
        "font_name": font_name,
        "font_size": resolved_font_size,
        "bold": True,
        "no_frame": True,
        "styled_with_com": com_style,
        "messages": [str(getattr(result, "message", "")) for result in results if not getattr(result, "ok", False)],
    }


def _read_plot_style_options(
    operations: object,
    plot_name: str,
    options: tuple[str, ...],
) -> dict[str, object]:
    if not hasattr(operations, "get_labtalk_variable"):
        return {}
    values: dict[str, object] = {}
    for option in options:
        key = option.lstrip("-")
        variable = f"__rdop_plot_style_{re.sub(r'[^A-Za-z0-9_]+', '_', key)}"
        try:
            operations.run_labtalk(f"get {plot_name} {option} {variable};")
            result = operations.get_labtalk_variable(variable)
            values[key] = getattr(result, "payload", {}).get("value")
        except Exception as exc:
            values[key] = f"read_failed: {exc}"
    return values


def _quote_origin_rich_text(text: object) -> str:
    return str(text or "").replace('"', '\\"').replace("\r", " ").replace("\n", " ")


def _style_graph_object(
    operations: object,
    graph_name: str,
    object_name: str,
    *,
    font_name: str,
    font_size: int,
    color: int,
    left: int | None = None,
    top: int | None = None,
    width: int | None = None,
    height: int | None = None,
    bold: int = 1,
    background: int = 0,
    border: int = 0,
    frame: int = 0,
    fill: int = 0,
    fill_color: int | None = None,
    border_color: int | None = None,
    line_width: float | None = None,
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
    graph_object = _find_origin_graph_object(layer, object_name)
    if graph_object is None:
        return False
    font_code = _origin_font_code(app, font_name)
    try:
        if left is not None:
            graph_object.Left = left
        if top is not None:
            graph_object.Top = top
        if width is not None:
            graph_object.Width = width
        if height is not None:
            graph_object.Height = height
    except Exception:
        return False
    for prop, value in (
        ("font", font_code),
        ("fsize", int(font_size)),
        ("bold", int(bold)),
        ("color", int(color)),
        ("background", int(background)),
        ("border", int(border)),
        ("frame", int(frame)),
        ("fill", int(fill)),
        ("fillColor", fill_color),
        ("borderColor", border_color),
        ("lineWidth", line_width),
    ):
        if value is None:
            continue
        try:
            graph_object.SetNumProp(prop, value)
        except Exception:
            pass
    return True


def _find_origin_graph_object(layer: object, name: str) -> object | None:
    collection = getattr(layer, "GraphObjects", None)
    if collection is None:
        return None
    try:
        return collection[name]
    except Exception:
        pass
    try:
        count = int(getattr(collection, "Count", 0))
    except Exception:
        return None
    for base in (0, 1):
        for index in range(count):
            try:
                obj = collection.Item(index + base)
            except Exception:
                continue
            if str(getattr(obj, "Name", "") or "").casefold() == name.casefold():
                return obj
    return None


def _find_unique_origin_graph_object(layer: object, name: str) -> object | None:
    """Return a named object only when the template contains it exactly once."""
    candidate = _find_origin_graph_object(layer, name)
    collection = getattr(layer, "GraphObjects", None)
    if candidate is None or collection is None:
        return None
    try:
        count = int(getattr(collection, "Count"))
    except (TypeError, ValueError, AttributeError):
        return None
    if count < 1:
        return None
    # Origin collections can be zero- or one-based depending on the COM
    # wrapper.  Use the first base that enumerates the full collection, then
    # reject duplicate case-insensitive object names rather than guessing.
    objects: list[object] = []
    for base in (0, 1):
        attempt: list[object] = []
        for index in range(count):
            try:
                attempt.append(collection.Item(index + base))
            except Exception:
                break
        if len(attempt) == count:
            objects = attempt
            break
    if not objects:
        return None
    matches = [
        graph_object
        for graph_object in objects
        if str(getattr(graph_object, "Name", "") or "").casefold() == name.casefold()
    ]
    return matches[0] if len(matches) == 1 else None


def _set_origin_graph_object_text(
    operations: object,
    graph_name: str,
    object_name: str,
    text: str,
) -> bool:
    app = getattr(operations, "app", None)
    if app is None:
        return False
    try:
        layer = app.FindGraphLayer(f"[{graph_name}]Layer1") or app.FindGraphLayer(f"[{graph_name}]1") or app.FindGraphLayer(graph_name)
    except Exception:
        return False
    if not layer:
        return False
    graph_object = _find_origin_graph_object(layer, object_name)
    if graph_object is None:
        return False
    try:
        # Refresh native annotation rendering after a LabTalk text change.
        graph_object.Text = text
    except Exception:
        return False
    return str(getattr(graph_object, "Text", "") or "") == text


def _origin_font_code(app: object, font_name: str) -> int:
    try:
        code = int(float(app.Evaluate(f"font({font_name})")))
        return code or 67
    except Exception:
        return 67


def _origin_rich_text_for_labtalk(value: object) -> str:
    text = str(value or "").replace("\r", " ").replace("\n", " ").strip()
    text = re.sub(
        r"/(?=(?:[bil]\(|[cf](?::|\d)|[+\-]\(|\(\d+\)))",
        r"\\",
        text,
    )
    return re.sub(r"[/\\]+$", "", text).strip()


def _strip_raster_metadata(path: Path, *, dpi: int) -> str:
    if path.suffix.casefold() in {".tif", ".tiff"}:
        return (
            f"TIFF metadata stripping is disabled for {path.name}; "
            "production TIFFs must remain the native Origin export and pass physical-resolution validation."
        )
    try:
        from PIL import Image

        with Image.open(path) as image:
            fmt = image.format or path.suffix.lstrip(".").upper()
            image.load()
            clean = Image.new(image.mode, image.size)
            # Copy the native pixel buffer without millions of Python pixel tuples.
            clean.paste(image)
            clean.info.clear()
            tmp = path.with_name(f"{path.stem}.stripped{path.suffix}")
            save_kwargs: dict[str, object] = {"dpi": (dpi, dpi)}
            if fmt.upper() in {"TIF", "TIFF"}:
                save_kwargs["compression"] = "tiff_lzw"
            clean.save(tmp, format=fmt, **save_kwargs)
        tmp.replace(path)
        return ""
    except Exception as exc:
        return f"raster metadata strip skipped for {path.name}: {exc}"


def _apply_template_base_global_policies(
    operations: object,
    graph_name: str,
    product: ProductContext,
    style: ResolvedPlotStyle,
    template_axis_titles: dict[str, object] | None = None,
) -> None:
    operations.run_labtalk(f'win -a "{quote_labtalk(graph_name)}";')
    axis_commands = _bold_template_axis_title_commands(template_axis_titles or {})
    if axis_commands:
        operations.run_labtalk(f'win -a "{quote_labtalk(graph_name)}"; {axis_commands}')
    operations.run_labtalk(f'win -a "{quote_labtalk(graph_name)}"; xb.bold=1; yl.bold=1; xb.show=1; yl.show=1;')
    operations.run_labtalk(
        f'win -a "{quote_labtalk(graph_name)}"; '
        f"doc -e DY {{set %C -wp {float(style.line_width_pt):g}; set %C -lw {float(style.line_width_pt):g};}} "
        "xb.bold=1; yl.bold=1; xb.show=1; yl.show=1;"
    )


def _bold_template_axis_title_commands(axis_titles: dict[str, object]) -> str:
    x_title = _bold_axis_title_message(axis_titles.get("xb.text$"))
    y_title = _bold_axis_title_message(axis_titles.get("yl.text$"))
    commands: list[str] = []
    if x_title:
        commands.append(f"label -s -xb {x_title};")
    if y_title:
        commands.append(f"label -s -yl {y_title};")
    return " ".join(commands)


def _bold_axis_title_message(value: object) -> str:
    text = str(value or "").replace(";", ",").replace("\r", " ").replace("\n", " ").strip()
    if not text:
        return ""
    return origin_bold_text(text)


def _template_base_xps_fill_intent(product: ProductContext, replacement: dict[str, object]) -> dict[str, object]:
    required = product.product_key.startswith("XPS")
    updates = replacement.get("template_dataset_updates") if isinstance(replacement.get("template_dataset_updates"), dict) else {}
    return {
        "required": required,
        "applied": required,
        "policy": "XPS component fill/gradient objects are preserved from the OPJU template base; only referenced workbook data are replaced.",
        "component_plot_count": updates.get("visual_plot_count", 0) if required else 0,
        "unique_dataset_count": (
            updates.get("unique_plot_pair_count", updates.get("unique_dataset_count", 0))
            if required
            else 0
        ),
    }


def _read_processed_csv(path: Path) -> tuple[list[str], list[list[object]]]:
    cache = current_template_inputs()
    if cache is not None and path in cache.tables:
        return cache.tables[path]
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.reader(handle)
        rows = [row for row in reader if any(str(cell).strip() for cell in row)]
    if len(rows) < 2:
        raise ValueError(f"processed CSV has no numeric rows: {path.name}")
    headers = [str(cell).strip() for cell in rows[0]]
    data_rows: list[list[object]] = []
    for row in rows[1:]:
        data_rows.append([_coerce_csv_cell(cell) for cell in row])
    result = headers, data_rows
    if cache is not None:
        cache.tables[path] = result
    return result


def _write_processed_csv(
    path: Path,
    headers: list[str],
    rows: list[list[object]],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        for row in rows:
            writer.writerow(
                [
                    ""
                    if value is None
                    or (isinstance(value, float) and not math.isfinite(value))
                    else value
                    for value in row
                ]
            )
    invalidate_processed_table(path)


def _coerce_csv_cell(value: object) -> object:
    text = str(value).strip()
    if text == "":
        return float("nan")
    try:
        return float(text)
    except ValueError:
        return text
