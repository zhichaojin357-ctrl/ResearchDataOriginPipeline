from __future__ import annotations

import math
from pathlib import Path
import re

from src.core.template_numeric import _finite_float
from src.core.template_numeric import _finite_numeric_value
from src.core.template_numeric import _mott_schottky_candidate_guides
from src.core.template_product_builder import is_template_xrd_reference_stick_header
from src.core.template_product_common import ProductContext
from src.core.template_style_validation import REVIEWED_TEMPLATE_VISIBLE_PLOTS
from src.core.template_style_validation import _adaptive_eis_style_cycle_snapshot
from src.core.template_style_validation import _xps_non_in_situ_adaptive_plot_format_contracts
from src.origin import operations as _origin_operations_mod
from src.origin.operations import quote_labtalk
from src.origin.ops_mixins.common import OperationResult
from src.origin.style_mimic import _origin_color_value_for_labtalk
from src.origin.style_mimic import _origin_plot_color_for_labtalk
from src.origin.text_format import origin_bold_text
from src.origin.user_style import ResolvedPlotStyle
from src.core.template_format import objects_io
from src.core.template_format import xrd_policies

def _apply_mott_schottky_source_masks(
    operations: object,
    book_name: str,
    rows: list[list[object]],
    plot_pairs: list[tuple[int, int]],
) -> dict[str, object]:
    mask_writer = getattr(operations, "set_worksheet_column_mask_rows", None)
    if not callable(mask_writer):
        return {"applied": False, "reason": "worksheet_mask_operation_unavailable"}
    if not plot_pairs:
        return {"applied": False, "reason": "mott_plot_pairs_unavailable"}
    applied: list[dict[str, object]] = []
    for series_index, (x_col, y_col) in enumerate(plot_pairs, start=1):
        masked_rows = [
            row_index
            for row_index, row in enumerate(rows, start=1)
            if x_col - 1 < len(row)
            and y_col - 1 < len(row)
            and (x_value := _finite_numeric_value(row[x_col - 1])) is not None
            and _finite_numeric_value(row[y_col - 1]) is not None
            and x_value < -1.0e-8
        ]
        written = mask_writer(book_name, y_col, masked_rows)
        if not getattr(written, "ok", False):
            return {
                "applied": False,
                "reason": "worksheet_mask_write_failed",
                "series_index": series_index,
                "y_column": y_col,
                "message": getattr(written, "message", "mask write failed"),
            }
        applied.append(
            {
                "series_index": series_index,
                "x_column": x_col,
                "y_column": y_col,
                "masked_rows": masked_rows,
            }
        )
    return {
        "applied": True,
        "method": "origin_native_y_column_masks_for_negative_potential_rows",
        "zero_tolerance_v": 1.0e-8,
        "series": applied,
    }


def _apply_reviewed_template_plot_policy(
    operations: object,
    graph_name: str,
    product: ProductContext,
    snapshot: dict[str, object],
    style: ResolvedPlotStyle,
    *,
    data_snapshot: dict[str, object] | None = None,
    restore_plot_styles: bool = True,
) -> dict[str, object]:
    visible_indices = REVIEWED_TEMPLATE_VISIBLE_PLOTS.get(product.product_key)
    if visible_indices is None:
        return {"applied": False, "reason": "not_required_for_product"}
    plot_names = operations._plot_names(graph_name) if hasattr(operations, "_plot_names") else []
    if len(plot_names) < max(visible_indices):
        return {
            "applied": False,
            "reason": "insufficient_plot_count",
            "plot_count": len(plot_names),
            "required_visible_indices": list(visible_indices),
        }

    graph = quote_labtalk(graph_name)
    plot_style_policy = (
        _apply_reviewed_template_plot_styles(
            operations,
            graph_name,
            data_snapshot or {},
        )
        if restore_plot_styles
        else {
            "applied": False,
            "reason": "fixed_otpu_and_style_snapshot_preserve_native_plot_styles",
        }
    )
    # Every current curve is shown, including the template slots the reviewed
    # reference hides; each slot keeps its own reviewed style.
    shown_indices = tuple(range(1, len(plot_names) + 1))
    visibility_commands: list[str] = []
    for index in shown_indices:
        command = f'win -a "{graph}"; layer.plot{index}.show=1;'
        operations.run_labtalk(command)
        visibility_commands.append(command)

    entries = list(product.legend_entries)
    if len(entries) != len(shown_indices):
        return {
            "applied": False,
            "reason": "legend_entry_count_mismatch",
            "visible_indices": list(shown_indices),
            "legend_entries": entries,
        }
    legend_font_size = _reviewed_template_legend_font_size(snapshot, style)
    legend_com_text_refreshed = _origin_operations_mod.update_native_legend(
        operations, graph_name, entries, plot_indices=shown_indices,
    ).ok
    objects_io._style_graph_object(
        operations,
        graph_name,
        "Legend",
        font_name=style.font_family or "Arial",
        font_size=legend_font_size,
        color=1,
    )
    if snapshot:
        _apply_exemplar_axis_title_text(operations, graph_name, snapshot)
    mott_guide_policy = (
        _mott_guides_or_omission(
            _apply_mott_schottky_candidate_guides(
                operations, graph_name, product, snapshot, series_count=len(shown_indices),
            )
        )
        if product.product_key == "Mott-Schottky"
        else {"applied": False, "reason": "not_required_for_product"}
    )
    return {
        "applied": legend_com_text_refreshed,
        "visible_indices": list(shown_indices),
        "hidden_indices": [],
        "legend_entries": entries,
        "legend_font_size": legend_font_size,
        "legend_line_samples_preserved": True,
        "legend_com_text_refreshed": legend_com_text_refreshed,
        "axis_titles_restored_from_style_snapshot": bool(snapshot),
        "plot_style": plot_style_policy,
        "mott_schottky_candidate_guides": mott_guide_policy,
    }


def _reviewed_template_legend_rich_text(label: object) -> str:
    text = str(label or "").strip()
    return (
        text.replace("BiOBr0.5Cl0.5", r"BiOBr\-(0.5)Cl\-(0.5)")
        .replace("CuWO4", r"CuWO\-(4)")
    )


def _ftir_native_legend_labels(entries: list[str] | tuple[str, ...]) -> list[str]:
    """Preserve reviewed inline column-label formatting for native legends."""
    reviewed = {
        "BiOBr0.5Cl0.5": r"\b(\i( )\c1(BiOBr)\-(\c1(0.5))\c1(Cl)\-(\c1(0.5)))",
        "CuWO4": r"\b(\i( )CuWO\-(4))",
        "BiCu-10": r"\b(\i( )BiCu-10)",
    }
    return [reviewed.get(str(label), origin_bold_text(label)) for label in entries]


def _refresh_reviewed_template_legend_com_text(
    operations: object,
    graph_name: str,
    product: ProductContext,
) -> bool:
    if product.product_key not in REVIEWED_TEMPLATE_VISIBLE_PLOTS:
        return False
    entries = _plain_text_legend_entries(product)
    if not entries:
        return False
    # One entry per visible (that is, every current) curve.
    return _origin_operations_mod.update_native_legend(operations, graph_name, entries).ok


def _update_eis_native_legend(
    operations: object,
    graph_name: str,
    product: ProductContext,
    snapshot: dict[str, object],
    style: ResolvedPlotStyle,
    *,
    visible_plot_indices: tuple[int, ...] | None = None,
    legend_entries: list[str] | None = None,
    force_current_visibility: bool = False,
) -> dict[str, object]:
    if product.product_key != "EIS":
        return {"applied": False, "reason": "not_required_for_product"}
    if visible_plot_indices is None:
        # Every current curve is shown, including the template slots the
        # reviewed reference hides.
        plot_count = len(operations._plot_names(graph_name)) if hasattr(operations, "_plot_names") else 0
        visible_plot_indices = tuple(range(1, plot_count + 1))
        force_current_visibility = True
    visible_indices = tuple(visible_plot_indices)
    entries = (
        [str(value).strip() for value in legend_entries]
        if legend_entries is not None
        else _plain_text_legend_entries(product)
    )
    if len(entries) != len(visible_indices):
        return {"applied": False, "reason": "legend_entry_count_mismatch"}
    if any(not value for value in entries) or len(
        {value.casefold() for value in entries}
    ) != len(entries):
        return {"applied": False, "reason": "legend_entries_must_be_nonempty_and_unique"}
    visibility_commands: list[str] = []
    if force_current_visibility:
        plot_names = (
            operations._plot_names(graph_name)
            if hasattr(operations, "_plot_names")
            else []
        )
        if len(plot_names) != len(visible_indices):
            return {
                "applied": False,
                "reason": "adaptive_eis_plot_and_legend_count_mismatch",
                "plot_count": len(plot_names),
                "legend_entry_count": len(entries),
            }
        for plot_index in range(1, len(plot_names) + 1):
            command = (
                f'win -a "{quote_labtalk(graph_name)}"; '
                f"layer.plot{plot_index}.show=1;"
            )
            shown = operations.run_labtalk(command)
            if not getattr(shown, "ok", False):
                return {
                    "applied": False,
                    "reason": "adaptive_eis_plot_visibility_restore_failed",
                    "plot_index": plot_index,
                }
            visibility_commands.append(command)
    updated = _origin_operations_mod.update_native_legend(
        operations, graph_name, entries, plot_indices=visible_indices,
    )
    font_size = _reviewed_template_legend_font_size(snapshot, style)
    if updated.ok:
        objects_io._style_graph_object(
            operations, graph_name, "Legend",
            font_name=style.font_family or "Arial", font_size=font_size, color=1,
        )
    return {
        "applied": updated.ok,
        "method": "origin_legendupdate_long_name",
        "object_name": "Legend",
        "entries": entries,
        "visible_plot_indices": list(visible_indices),
        "all_current_plots_visible": bool(force_current_visibility),
        "visibility_commands": visibility_commands,
        "font_size": font_size,
        "message": updated.message,
    }


def _validate_reopened_adaptive_eis_legend(
    operations: object,
    graph_name: str,
    entries: list[str],
) -> dict[str, object]:
    app = getattr(operations, "app", None)
    reasons: list[str] = []
    actual_text = ""
    labels: list[str] = []
    visible = False
    try:
        if app is None or not entries:
            raise ValueError("Origin app or current entries are unavailable")
        layer = (app.FindGraphLayer(f"[{graph_name}]Layer1")
                 or app.FindGraphLayer(f"[{graph_name}]1")
                 or app.FindGraphLayer(graph_name))
        legend = objects_io._find_origin_graph_object(layer, "Legend")
        if legend is None:
            raise ValueError("native Origin legend is missing")
        actual_text = str(legend.Text or "")
        visible = float(legend.Show) > 0.5
        if objects_io._find_origin_graph_object(layer, "rdop_reviewed_legend") is not None:
            reasons.append("obsolete separate EIS legend overlay remains")
        symbols = [int(value) for value in re.findall(r"\\l\((\d+)\)", actual_text, flags=re.I)]
        substitutions = [int(value) for value in re.findall(r"%\((\d+)\)", actual_text)]
        expected_indices = list(range(1, len(entries) + 1))
        if symbols != expected_indices or substitutions != expected_indices:
            reasons.append("native legend curve-to-column substitutions differ")
        for index in expected_indices:
            read = operations.run_labtalk(
                f'range -wy __rdop_legend_y=[{graph_name}]1!{index}; '
                '__rdop_legend_label$=__rdop_legend_y[L]$;'
            )
            if not read.ok:
                raise ValueError("mapped Y long-name readback failed")
            labels.append(str(app.LTStr("__rdop_legend_label$") or ""))
        if labels != [origin_bold_text(entry) for entry in entries]:
            reasons.append("mapped Y labels differ from current sample names")
        if not visible:
            reasons.append("native Origin legend is hidden")
    except Exception as exc:
        reasons.append(str(exc))
    return {
        "ok": not reasons,
        "status": "matched" if not reasons else "mismatch",
        "message": "Native EIS legend and mapped sample labels match." if not reasons else "; ".join(reasons),
        "entries": entries,
        "actual_text": actual_text,
        "mapped_y_long_names": labels,
        "native_legend_visible": visible,
        "reasons": reasons,
    }


def _reviewed_template_legend_font_size(
    snapshot: dict[str, object],
    style: ResolvedPlotStyle,
) -> int:
    layout = snapshot.get("layout_values") if isinstance(snapshot, dict) else None
    saved_size = objects_io._snapshot_axis_value(layout, "legend.fsize")
    if saved_size is not None and saved_size > 0:
        return int(round(saved_size))
    return int(style.legend_font_size or 26)


def _finalize_reviewed_template_legend(
    operations: object,
    graph_name: str,
    product: ProductContext,
    snapshot: dict[str, object],
    style: ResolvedPlotStyle,
) -> dict[str, object]:
    if product.product_key == "EIS":
        return _update_eis_native_legend(
            operations,
            graph_name,
            product,
            snapshot,
            style,
        )
    if product.product_key in REVIEWED_TEMPLATE_VISIBLE_PLOTS:
        return {
            "applied": _refresh_reviewed_template_legend_com_text(operations, graph_name, product),
            "method": "origin_legendupdate_long_name",
        }
    return {"applied": False, "reason": "not_required_for_product"}


def _apply_reviewed_template_plot_styles(
    operations: object,
    graph_name: str,
    data_snapshot: dict[str, object],
    *,
    cycle_styles: bool = False,
    preserve_custom_rgb: bool = False,
) -> dict[str, object]:
    plot_names = operations._plot_names(graph_name) if hasattr(operations, "_plot_names") else []
    records = data_snapshot.get("plots") if isinstance(data_snapshot, dict) else None
    if not plot_names:
        return {"applied": False, "reason": "target_graph_has_no_readable_plots"}
    if not isinstance(records, list) or not records or (
        not cycle_styles and len(records) < len(plot_names)
    ):
        return {
            "applied": False,
            "reason": "saved_data_snapshot_plot_styles_unavailable",
            "target_plot_count": len(plot_names),
            "snapshot_plot_count": len(records) if isinstance(records, list) else 0,
        }

    option_fields = (
        ("line_color", "-cl", True),
        ("line_width_pt", "-wp", False),
        ("line_style", "-l", True),
        ("symbol_shape", "-k", True),
        ("symbol_size", "-z", False),
        ("fill_area", "-pfb", True),
        ("fill_color", "-pfc", True),
        ("border_color", "-pbc", True),
        ("border_width", "-pbw", False),
    )
    applied: list[dict[str, object]] = []
    graph = quote_labtalk(graph_name)
    target_records = (
        [records[index % len(records)] for index in range(len(plot_names))]
        if cycle_styles
        else records
    )
    for plot_name, record in zip(plot_names, target_records):
        plot_style = record.get("style") if isinstance(record, dict) else None
        if not isinstance(plot_style, dict):
            return {
                "applied": False,
                "reason": "saved_data_snapshot_plot_style_missing",
                "plot_name": plot_name,
            }
        commands: list[str] = []
        restored: dict[str, float | int] = {}
        for field, option, integer_value in option_fields:
            value = _finite_float(plot_style.get(field))
            if value is None:
                continue
            rendered: int | float = int(round(value)) if integer_value else value
            rendered_value = (
                _origin_color_value_for_labtalk(rendered)
                if preserve_custom_rgb and field == "line_color"
                else objects_io._origin_number(rendered)
            )
            commands.append(f"set {plot_name} {option} {rendered_value};")
            restored[field] = rendered
        color = _finite_float(plot_style.get("color"))
        if color is not None:
            if preserve_custom_rgb:
                color_option, color_value = _origin_plot_color_for_labtalk(color)
            else:
                color_option, color_value = "-c", str(int(round(color)))
            if color_option == "-cse":
                # Persist the same native state used by the reviewed Origin
                # line+symbol plots: the combined colour and symbol edge are
                # the marker RGB, while the line colour remains independent.
                # The reviewed project has custom colours enabled (``-cue 1``),
                # and Origin otherwise falls back to the line colour on reopen.
                # ``-cl`` can also relink/overwrite the symbol edge, so the edge
                # colour must be restored after the line colour.
                commands.append(f"set {plot_name} -cue 1;")
                commands.append(f"set {plot_name} -c {color_value};")
                line_color = _finite_float(plot_style.get("line_color"))
                if line_color is not None:
                    commands.append(
                        f"set {plot_name} -cl "
                        f"{_origin_color_value_for_labtalk(line_color)};"
                    )
                commands.append(f"set {plot_name} -cse {color_value};")
            else:
                commands.append(f"set {plot_name} {color_option} {color_value};")
            restored["color"] = int(round(color))
        if not commands:
            return {
                "applied": False,
                "reason": "saved_data_snapshot_plot_style_empty",
                "plot_name": plot_name,
            }
        result = operations.run_labtalk(f'win -a "{graph}"; ' + " ".join(commands))
        if not getattr(result, "ok", False):
            return {
                "applied": False,
                "reason": "origin_plot_style_restore_failed",
                "plot_name": plot_name,
            }
        applied.append({"plot_name": plot_name, "style": restored})
    return {
        "applied": True,
        "method": "project_local_data_snapshot_plot_style_restore",
        "plot_count": len(applied),
        "cycled_for_variable_series_count": cycle_styles,
        "plots": applied,
    }


# Marker colours for Mott-Schottky series beyond the reviewed five, chosen to
# stay distinct from its red, blue, green, orange and yellow markers.
MOTT_EXTRA_SERIES_RGB = (
    (180, 150, 230),
    (110, 205, 195),
    (245, 150, 205),
    (160, 160, 170),
    (196, 154, 108),
    (120, 130, 220),
)


def _with_distinct_extra_series_colors(data_snapshot: dict[str, object], plot_count: int) -> dict[str, object]:
    """Extend a cycled style snapshot so plots past the reference count get new colours."""

    records = [dict(value) for value in data_snapshot.get("plots", []) if isinstance(value, dict)]
    if not records or plot_count <= len(records):
        return data_snapshot
    extended = list(records)
    for extra_index in range(plot_count - len(records)):
        template = dict(records[(len(records) + extra_index) % len(records)])
        red, green, blue = MOTT_EXTRA_SERIES_RGB[extra_index % len(MOTT_EXTRA_SERIES_RGB)]
        style = dict(template.get("style") or {})
        style["color"] = float(0x01000000 | (blue << 16) | (green << 8) | red)
        template["style"] = style
        extended.append(template)
    return {**data_snapshot, "plots": extended, "plot_count": len(extended)}


def _apply_adaptive_oth_json_plot_styles(
    operations: object,
    graph_name: str,
    data_snapshot: dict[str, object],
    *,
    cycle_styles: bool,
    preserve_custom_rgb: bool = False,
    product_key: str = "",
) -> dict[str, object]:
    snapshot = data_snapshot
    if product_key == "Raman":
        raw_plots = data_snapshot.get("plots") if isinstance(data_snapshot, dict) else None
        if isinstance(raw_plots, list):
            plots = [dict(value) for value in raw_plots if isinstance(value, dict)]
            plots.sort(
                key=lambda value: (
                    str(value.get("book_name") or ""),
                    int(value.get("sheet_index") or 0),
                    int(value.get("x_col_index") or 0),
                )
            )
            snapshot = {**data_snapshot, "plots": plots}
    if product_key in {"UV-vis DRS", "Tauc"}:
        raw_plots = data_snapshot.get("plots") if isinstance(data_snapshot, dict) else None
        if isinstance(raw_plots, list):
            plots = [dict(value) for value in raw_plots if isinstance(value, dict)]
            visible_start = 3 if product_key == "UV-vis DRS" else 1
            visible_count = 3 if product_key == "UV-vis DRS" else 2
            visible_plots = plots[visible_start : visible_start + visible_count]
            if visible_plots:
                snapshot = {
                    **data_snapshot,
                    "plots": visible_plots,
                    "plot_count": len(visible_plots),
                }
    if product_key == "EIS":
        snapshot = _adaptive_eis_style_cycle_snapshot(data_snapshot)
        cycle_styles = True
    if product_key == "XPS_non_in_situ":
        raw_plots = data_snapshot.get("plots") if isinstance(data_snapshot, dict) else None
        if isinstance(raw_plots, list) and len(raw_plots) >= 9:
            snapshot = {
                **data_snapshot,
                "plots": [
                    dict(value)
                    for value in raw_plots[:9]
                    if isinstance(value, dict)
                ],
                "plot_count": 9,
            }
            cycle_styles = True
    if product_key == "Mott-Schottky" and cycle_styles and isinstance(snapshot, dict):
        plot_names = operations._plot_names(graph_name) if hasattr(operations, "_plot_names") else []
        snapshot = _with_distinct_extra_series_colors(snapshot, len(plot_names))
    restored = _apply_reviewed_template_plot_styles(
        operations,
        graph_name,
        snapshot,
        cycle_styles=cycle_styles,
        preserve_custom_rgb=preserve_custom_rgb,
    )
    if product_key != "XPS_non_in_situ" or not restored.get("applied"):
        return restored
    plot_names = operations._plot_names(graph_name) if hasattr(operations, "_plot_names") else []
    native_formats = operations.apply_graph_plot_format_contracts(
        graph_name,
        _xps_non_in_situ_adaptive_plot_format_contracts(len(plot_names)),
    )
    if not getattr(native_formats, "ok", False):
        return {
            "applied": False,
            "reason": "xps_non_in_situ_native_fill_style_restore_failed",
            "plot_style_restore": restored,
            "message": getattr(native_formats, "message", "native fill restore failed"),
        }
    return {
        **restored,
        "method": "project_local_nine_role_style_cycle_with_native_origin_fill_contracts",
        "native_plot_format_readback": dict(
            getattr(native_formats, "payload", {}) or {}
        ),
    }


def _apply_adaptive_dynamic_legend_policy(
    operations: object,
    graph_name: str,
    product: ProductContext,
    style: ResolvedPlotStyle,
    snapshot: dict[str, object],
) -> dict[str, object]:
    _apply_exemplar_axis_title_text(operations, graph_name, snapshot)
    entries = _plain_text_legend_entries(product)
    plot_names = (
        operations._plot_names(graph_name)
        if hasattr(operations, "_plot_names")
        else []
    )
    if plot_names and len(plot_names) != len(entries):
        return {
            "applied": False,
            "reason": "current_plot_and_legend_entry_count_mismatch",
            "plot_count": len(plot_names),
            "legend_entry_count": len(entries),
        }
    visibility_commands: list[str] = []
    for index in range(1, len(plot_names) + 1):
        command = (
            f'win -a "{quote_labtalk(graph_name)}"; '
            f"layer.plot{index}.show=1;"
        )
        result = operations.run_labtalk(command)
        if not getattr(result, "ok", False):
            return {
                "applied": False,
                "reason": "current_plot_visibility_restore_failed",
                "plot_index": index,
            }
        visibility_commands.append(command)
    native_legend = _origin_operations_mod.update_native_legend(
        operations, graph_name, entries,
        plot_indices=range(1, len(entries) + 1),
    )
    written = native_legend.ok
    native_bold = {"applied": False, "reason": "not_required"}
    if product.product_key in {"UV-vis DRS", "Tauc"}:
        native_bold = _bold_native_linked_legend(operations, graph_name, native_legend)
        written = written and bool(native_bold.get("applied"))
    font_size = _reviewed_template_legend_font_size(snapshot, style)
    preserved = objects_io._format_preserved_line_sample_legend(
        operations,
        graph_name,
        style,
        font_size=font_size,
    )
    anchor_policy = objects_io._apply_saved_template_legend_anchor(
        operations,
        graph_name,
        snapshot,
        regenerate=False,
    )
    return {
        "applied": written,
        "method": "adaptive_dynamic_rich_text_legend_all_current_plots",
        "entries": entries,
        "visible_plot_indices": list(range(1, len(entries) + 1)),
        "all_current_plots_visible": len(plot_names) == len(entries),
        "visibility_commands": visibility_commands,
        "line_samples_preserved": True,
        "font_size": font_size,
        "anchor_policy": anchor_policy,
        "preserved_line_sample_policy": preserved,
        "native_linked_bold_policy": native_bold,
        "axis_titles_restored_from_style_snapshot": bool(snapshot),
    }


def _bold_native_linked_legend(
    operations: object,
    graph_name: str,
    native_legend: object,
) -> dict[str, object]:
    """Bold the Origin-generated link expression, preserving every native link.

    Bold long names render correctly but do not set legend.bold; wrapping the
    generated expression also makes saved/reopened typography auditable.
    """
    native_text = str(getattr(native_legend, "payload", {}).get("text") or "")
    if not getattr(native_legend, "ok", False) or not native_text.strip():
        return {"applied": False, "reason": "native_legend_expression_unavailable"}
    app = getattr(operations, "app", None)
    try:
        layer = app.FindGraphLayer(f"[{graph_name}]Layer1") or app.FindGraphLayer(graph_name)
        legend = objects_io._find_origin_graph_object(layer, "Legend") if layer else None
        if legend is None:
            return {"applied": False, "reason": "native_legend_object_unavailable"}
        # Origin closes rich-text scopes at each line break. A multiline
        # wrapper leaves a visible trailing ')' on the final legend row.
        legend.Text = "\r\n".join(origin_bold_text(row) for row in native_text.splitlines())
    except Exception as exc:
        return {"applied": False, "reason": f"native_legend_bold_failed: {exc}"}
    return {"applied": True, "method": "bold_wrapper_preserving_origin_generated_links"}


def _mott_guides_or_omission(policy: dict[str, object]) -> dict[str, object]:
    """Treat curves with no defensible linear window as an omitted, flagged guide set."""
    if policy.get("applied") or policy.get("reason") != "no_defensible_linear_window":
        return policy
    return {
        **policy,
        "status": "omitted",
        "guides_omitted": True,
        "manual_check_required": True,
        "visible_claim": "none",
        "message": (
            "No curve has a linear window that passes the quality gate; "
            "the native current-data curves are retained without fit guides."
        ),
    }


def _apply_mott_schottky_candidate_guides(
    operations: object,
    graph_name: str,
    product: ProductContext,
    snapshot: dict[str, object],
    *,
    series_count: int = 3,
) -> dict[str, object]:
    try:
        headers, rows = objects_io._read_processed_csv(product.processed_data)
    except (OSError, ValueError) as exc:
        return {"applied": False, "reason": f"processed_data_unavailable: {exc}"}
    candidate = _mott_schottky_candidate_guides(
        headers,
        rows,
        series_count=series_count,
    )

    # The reference's own guides and intercept label never describe current
    # data, so they are removed whether or not new guides can be drawn.
    graph = quote_labtalk(graph_name)
    fit_names = " ".join(f"label -r rdop_mott_fit_{index};" for index in range(1, max(3, series_count) + 1))
    cleared = operations.run_labtalk(
        f'win -a "{graph}"; '
        "label -r Line3; label -r Line4; label -r Line5; label -r Text; "
        f"{fit_names} label -r rdop_mott_x_intercept;"
    )
    if not getattr(cleared, "ok", False):
        return {
            "applied": False,
            "reason": "template_candidate_guide_cleanup_failed",
            **candidate,
        }
    if not candidate:
        return {"applied": False, "reason": "no_defensible_linear_window"}
    line_results: list[dict[str, object]] = []
    for index, guide in enumerate(candidate["guides"], start=1):
        name = f"rdop_mott_fit_{index}"
        x_start, x_end, y_end = (float(guide[key]) for key in ("x_start", "x_end", "y_end"))
        command = (
            f'win -a "{graph}"; label -r {name}; '
            f"draw -n {name} -w 3 -d 1 -l "
            f"{{{objects_io._origin_number(x_start)},0,{objects_io._origin_number(x_end)},{objects_io._origin_number(y_end)}}}; "
            f"{name}.color=color(128,128,128);"
        )
        result = operations.run_labtalk(command)
        if not getattr(result, "ok", False):
            return {
                "applied": False,
                "reason": "origin_candidate_guide_creation_failed",
                "failed_guide": index,
                **candidate,
            }
        line_results.append({"object_name": name, **guide})

    annotation = _draw_mott_intercept_annotation(operations, graph_name, snapshot, candidate)
    if annotation.get("failed"):
        return {
            "applied": False,
            "reason": "origin_candidate_intercept_label_creation_failed",
            **annotation,
            "guides_created": line_results,
            **candidate,
        }
    return {
        "applied": True,
        "manual_check_required": True,
        "visible_claim": (
            "numeric x-intercept candidate only"
            if annotation.get("annotation")
            else "candidate tangent guides only; per-curve intercepts differ and are not annotated"
        ),
        "forbidden_automatic_claims": ["carrier type", "carrier density", "band-edge position"],
        "annotation": annotation.get("annotation"),
        "annotation_object": annotation.get("annotation_object"),
        "guide_objects": line_results,
        **candidate,
    }


def _draw_mott_intercept_annotation(
    operations: object,
    graph_name: str,
    snapshot: dict[str, object],
    candidate: dict[str, object],
) -> dict[str, object]:
    """Label the intercept when every drawn guide meets the axis at the same point."""
    x_intercept = candidate.get("annotation_x_intercept")
    if x_intercept is None:
        return {"annotation": None, "annotation_object": None, "reason": "guides_do_not_share_one_intercept"}
    x_intercept = float(x_intercept)
    graph = quote_labtalk(graph_name)
    layout = snapshot.get("layout_values") if isinstance(snapshot, dict) else None
    x_span = objects_io._snapshot_axis_span(layout, "layer.x", fallback=float(candidate["data_x_span"]))
    y_max = objects_io._snapshot_axis_value(layout, "layer.y.to")
    if y_max is None or y_max <= 0:
        y_max = float(candidate["visible_y_max"])
    label_x = x_intercept + 0.03 * x_span
    label_y = 0.2 * y_max
    label_text = f"{x_intercept:.2f} V"
    label_name = "rdop_mott_x_intercept"
    operations.run_labtalk(f'win -a "{graph}"; label -r {label_name};')
    label_result = operations.run_labtalk(
        f'win -a "{graph}"; label -n {label_name} '
        f'"{objects_io._quote_origin_rich_text(origin_bold_text(label_text))}"; '
        f"{label_name}.attach=2; {label_name}.x={objects_io._origin_number(label_x)}; "
        f"{label_name}.y={objects_io._origin_number(label_y)}; {label_name}.show=1;"
    )
    label_text_refreshed = objects_io._set_origin_graph_object_text(
        operations,
        graph_name,
        label_name,
        origin_bold_text(label_text),
    )
    label_styled = objects_io._style_graph_object(
        operations,
        graph_name,
        label_name,
        font_name="Arial",
        font_size=28,
        color=1,
    )
    com_required = getattr(operations, "app", None) is not None
    if not getattr(label_result, "ok", False) or (com_required and (not label_text_refreshed or not label_styled)):
        return {
            "failed": True,
            "labtalk_created": bool(getattr(label_result, "ok", False)),
            "com_text_refreshed": label_text_refreshed,
            "com_style_applied": label_styled,
        }
    return {"annotation": label_text, "annotation_object": label_name}


def _apply_cached_style_rich_text_policies(
    operations: object,
    graph_name: str,
    product: ProductContext,
    style: ResolvedPlotStyle,
    *,
    snapshot: dict[str, object] | None = None,
) -> dict[str, object]:
    if product.product_key in REVIEWED_TEMPLATE_VISIBLE_PLOTS:
        entries = _plain_text_legend_entries(product)
        # Same size as the reviewed template legend (the fixed route does this too).
        preserved_legend_policy = objects_io._format_preserved_line_sample_legend(
            operations,
            graph_name,
            style,
            font_size=_reviewed_template_legend_font_size(snapshot or {}, style),
        )
        policy = _plain_text_legend_policy(
            product,
            entries=entries,
            anchor_policy={"applied": False, "visible": True, "reason": "reviewed_template_legend_position_preserved"},
            line_samples_removed=False,
            preserved_line_sample_policy=preserved_legend_policy,
        )
        policy["legend_com_text_refreshed_after_formatting"] = _refresh_reviewed_template_legend_com_text(
            operations,
            graph_name,
            product,
        )
        return policy
    commands = objects_io._bold_template_axis_title_commands({"xb.text$": product.x_label, "yl.text$": product.y_label})
    operations.run_labtalk(f'win -a "{quote_labtalk(graph_name)}";')
    if commands:
        operations.run_labtalk(f'win -a "{quote_labtalk(graph_name)}"; {commands}')
    entries = _plain_text_legend_entries(product)
    xrd_keep_line_legend = xrd_policies._xrd_standard_card_keeps_line_sample_legend(product)
    if xrd_keep_line_legend:
        preserved_legend_policy = objects_io._format_preserved_line_sample_legend(operations, graph_name, style)
        xrd_card_label_policy = xrd_policies._apply_xrd_standard_card_legend_and_label(
            operations,
            graph_name,
            product,
            entries,
            style,
            snapshot=snapshot,
        )
        return _plain_text_legend_policy(
            product,
            entries=entries,
            anchor_policy={"applied": False, "reason": "xrd_standard_card_keeps_template_line_sample_legend"},
            xrd_plain_label_policy={"applied": False, "reason": "xrd_standard_card_keeps_template_line_sample_legend"},
            line_samples_removed=False,
            preserved_line_sample_policy=preserved_legend_policy,
            xrd_card_label_policy=xrd_card_label_policy,
            xrd_standard_card_reference_sticks_present=True,
        )
    anchor_policy = objects_io._apply_saved_template_legend_anchor(
        operations,
        graph_name,
        snapshot or {},
    )
    if not anchor_policy.get("applied"):
        anchor_policy = {"applied": False, "reason": "native_legend_layout_deferred"}
    if product.product_key == "XRD":
        xrd_plain_label_policy = xrd_policies._apply_xrd_template_plain_legend_labels(
            operations,
            graph_name,
            product,
            entries,
            style,
        )
        return _plain_text_legend_policy(
            product,
            entries=entries,
            anchor_policy=anchor_policy,
            xrd_plain_label_policy=xrd_plain_label_policy,
            line_samples_removed=True,
            xrd_standard_card_reference_sticks_present=False,
        )
    _update_template_native_legend(
        operations,
        graph_name,
        entries,
        style,
    )
    return _plain_text_legend_policy(product, entries=entries, anchor_policy=anchor_policy, line_samples_removed=False)


def _apply_exemplar_axis_title_text(operations: object, graph_name: str, exemplar_snapshot: object) -> None:
    audit_strings = getattr(exemplar_snapshot, "audit_string_values", None)
    if not isinstance(audit_strings, dict) and isinstance(exemplar_snapshot, dict):
        audit_strings = exemplar_snapshot.get("audit_string_values")
    if not isinstance(audit_strings, dict):
        return
    commands: list[str] = []
    x_title = objects_io._origin_rich_text_for_labtalk(audit_strings.get("xb.text$"))
    y_title = objects_io._origin_rich_text_for_labtalk(audit_strings.get("yl.text$"))
    if x_title:
        commands.append(f"label -s -xb {x_title};")
    if y_title:
        commands.append(f"label -s -yl {y_title};")
    if commands:
        operations.run_labtalk(f'win -a "{quote_labtalk(graph_name)}"; ' + " ".join(commands))


def _update_template_native_legend(
    operations: object,
    graph_name: str,
    entries: list[str],
    style: ResolvedPlotStyle,
) -> None:
    result = _origin_operations_mod.update_native_legend(operations, graph_name, entries)
    if not getattr(result, "ok", False):
        raise RuntimeError(getattr(result, "message", "native legend update failed"))
    objects_io._style_graph_object(
        operations, graph_name, "Legend", font_name=style.font_family,
        font_size=int(style.legend_font_size), color=1,
    )


def _plain_text_legend_policy(
    product: ProductContext,
    *,
    entries: list[str] | None = None,
    anchor_policy: dict[str, object] | None = None,
    xrd_plain_label_policy: dict[str, object] | None = None,
    line_samples_removed: bool = True,
    preserved_line_sample_policy: dict[str, object] | None = None,
    xrd_card_label_policy: dict[str, object] | None = None,
    xrd_standard_card_reference_sticks_present: bool | None = None,
) -> dict[str, object]:
    resolved_entries = _plain_text_legend_entries(product) if entries is None else list(entries)
    policy = {
        "line_samples_removed": bool(line_samples_removed),
        "method": "plain_text_labels" if line_samples_removed else "template_line_sample_legend_preserved",
        "entry_count": len(resolved_entries),
        "entries": resolved_entries,
        "visible": bool(resolved_entries),
        "anchor_policy": anchor_policy or {},
        "reason": (
            "User requested legend text without the colored sample line."
            if line_samples_removed
            else (
                f"{product.product_key} preserves the reviewed template's colored line-sample legend."
                if product.product_key in REVIEWED_TEMPLATE_VISIBLE_PLOTS
                else "XRD standard-card figures keep the template legend colored line samples; no-card XRD removes them."
            )
        ),
    }
    if xrd_plain_label_policy:
        policy["xrd_plain_text_labels"] = xrd_plain_label_policy
    if preserved_line_sample_policy:
        policy["preserved_line_sample_legend"] = preserved_line_sample_policy
    if xrd_card_label_policy:
        policy["xrd_standard_card_labels"] = xrd_card_label_policy
    if product.product_key == "XRD":
        policy["xrd_standard_card_reference_sticks_present"] = (
            bool(not line_samples_removed)
            if xrd_standard_card_reference_sticks_present is None
            else bool(xrd_standard_card_reference_sticks_present)
        )
    return policy


def _plain_text_legend_entries(product: ProductContext, exemplar_snapshot: object | None = None) -> list[str]:
    if product.product_key == "EIS":
        # One entry per current curve; every curve is shown.
        return list(product.legend_entries)
    if product.product_key == "XRD":
        try:
            headers, _rows = objects_io._read_processed_csv(product.processed_data)
        except Exception:
            headers = []
        sample_headers = [
            header
            for _csv_index, header in objects_io._xrd_plotted_y_headers(product, headers)
            if not is_template_xrd_reference_stick_header(header)
        ]
        entries = list(product.legend_entries)
        if entries and sample_headers:
            return entries[: len(sample_headers)]
        if entries:
            return entries
        return [header.replace("_", " ").strip() for header in sample_headers]
    if product.product_key.startswith("XPS"):
        entries = _xps_measured_legend_entries(product.processed_data)
        if entries:
            return entries
    entries = _legend_entries_for_product(product, exemplar_snapshot)
    return _strip_redundant_measurement_suffixes(product.product_key, entries)


def _strip_redundant_measurement_suffixes(product_key: str, entries: list[str]) -> list[str]:
    suffixes = {
        "FTIR": ("transmittance",),
        "PL": ("counts",),
        "Raman": ("intensity",),
        "UV-vis DRS": ("drs signal",),
        "Tauc": ("tauc y direct candidate",),
        "photocurrent": ("current a",),
    }.get(product_key, ())
    if not suffixes:
        return entries
    cleaned: list[str] = []
    for entry in entries:
        text = str(entry).strip()
        for suffix in suffixes:
            text = re.sub(rf"\s+{re.escape(suffix)}\s*$", "", text, flags=re.IGNORECASE)
        cleaned.append(text)
    return cleaned


def _xps_measured_legend_entries(processed_csv: Path) -> list[str]:
    try:
        headers, _rows = objects_io._read_processed_csv(processed_csv)
    except Exception:
        return []
    entries: list[str] = []
    seen: set[str] = set()
    for header in headers:
        text = str(header).strip()
        if not text.casefold().endswith("_measured"):
            continue
        label = text[: -len("_measured")].replace("_", " ").strip()
        if not label or label.casefold() in seen:
            continue
        seen.add(label.casefold())
        entries.append(label)
    return entries[:6]


def _legend_entries_for_product(product: ProductContext, exemplar_snapshot: object | None = None) -> list[str]:
    entries = _legend_entries_from_exemplar_snapshot(exemplar_snapshot)
    return entries or list(product.legend_entries)


def _legend_entries_from_exemplar_snapshot(exemplar_snapshot: object | None) -> list[str]:
    if exemplar_snapshot is None:
        return []
    audit_strings = getattr(exemplar_snapshot, "audit_string_values", None)
    if not isinstance(audit_strings, dict) and isinstance(exemplar_snapshot, dict):
        audit_strings = exemplar_snapshot.get("audit_string_values")
    if not isinstance(audit_strings, dict):
        return []
    text = str(audit_strings.get("legend.text$") or "").strip()
    if not text:
        return []
    entries: list[str] = []
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    pattern = re.compile(r"(?:\\|/)l\(\d+\)\s*(.*?)(?=(?:\\|/)l\(\d+\)|$)", re.DOTALL)
    matches = list(pattern.finditer(normalized))
    parts = [match.group(1) for match in matches] if matches else normalized.split("\n")
    for part in parts:
        entry = _clean_exemplar_legend_entry(part)
        if entry and "%(" not in entry:
            entries.append(entry)
    return entries


def _clean_exemplar_legend_entry(value: object) -> str:
    text = str(value or "").replace("/", "\\").replace("\r", " ").replace("\n", " ").strip()
    text = re.sub(r"^\\l\(\d+\)\s*", "", text).strip()
    text = re.sub(r"\\+$", "", text).strip()
    text = text.strip(" /\t")
    return text


# Products whose axis ranges already follow the current data may widen them so
# a long native legend gets a free position (font, canvas and layer stay
# fixed).  EIS widens both axes together, keeping its Nyquist proportions;
# Mott-Schottky gains headroom above its curves and guides.
LEGEND_ROOM_AXES: dict[str, tuple[str, ...]] = {"EIS": ("x", "y"), "Mott-Schottky": ("y",)}
LEGEND_ROOM_STEP = 1.12
LEGEND_ROOM_MAX_STEPS = 8


def _place_native_legend(
    operations: object,
    graph_name: str,
    product: ProductContext,
    *,
    zero_based_column_plot: int | None = None,
) -> object:
    """Ask Origin for a collision-free legend position, widening data axes when none exists."""
    options = {} if zero_based_column_plot is None else {"zero_based_column_plot": zero_based_column_plot}
    layout = _origin_operations_mod.avoid_native_legend_overlap(operations, graph_name, **options)
    axes = LEGEND_ROOM_AXES.get(product.product_key, ())
    payload = dict(getattr(layout, "payload", {}) or {})
    app = getattr(operations, "app", None)
    if getattr(layout, "ok", False) or not axes or payload.get("status") != 0 or app is None:
        return layout
    graph = quote_labtalk(graph_name)
    original: dict[str, tuple[float, float]] = {}
    for axis in axes:
        read = operations.run_labtalk(
            f'win -a "{graph}"; __rdop_room_from=layer.{axis}.from; __rdop_room_to=layer.{axis}.to;'
        )
        try:
            low, high = float(app.LTVar("__rdop_room_from")), float(app.LTVar("__rdop_room_to"))
        except (TypeError, ValueError, AttributeError):
            return layout
        if not getattr(read, "ok", False) or not (math.isfinite(low) and math.isfinite(high) and high > low):
            return layout
        original[axis] = (low, high)

    from src.core.template_format.axis_ranges import _nice_axis_increment

    increments: dict[str, float | None] = {}
    for axis in original:
        operations.run_labtalk(f'win -a "{graph}"; __rdop_room_inc=layer.{axis}.inc;')
        try:
            increments[axis] = float(app.LTVar("__rdop_room_inc"))
        except (TypeError, ValueError, AttributeError):
            increments[axis] = None

    def set_upper_ends(factor: float) -> dict[str, list[float]]:
        commands: list[str] = []
        ranges: dict[str, list[float]] = {}
        for axis, (low, high) in original.items():
            upper = low + (high - low) * factor
            title, coordinate = ("xb", "x") if axis == "x" else ("yl", "y")
            commands.append(f"layer.{axis}.to={objects_io._origin_number(upper)};")
            # Keep the reviewed tick step unless the wider axis would crowd it.
            step = increments.get(axis)
            if step and step > 0 and math.isfinite(step):
                crowded = (upper - low) / step > 10
                commands.append(
                    f"layer.{axis}.inc="
                    f"{objects_io._origin_number(_nice_axis_increment(upper - low, target_ticks=7) if crowded else step)};"
                )
            commands.append(f"{title}.{coordinate}=(layer.{axis}.from+layer.{axis}.to)/2; {title}.attach=1;")
            ranges[axis] = [low, upper]
        operations.run_labtalk(f'win -a "{graph}"; ' + " ".join(commands) + " doc -uw;")
        return ranges

    for step in range(1, LEGEND_ROOM_MAX_STEPS + 1):
        factor = LEGEND_ROOM_STEP ** step
        ranges = set_upper_ends(factor)
        layout = _origin_operations_mod.avoid_native_legend_overlap(operations, graph_name, **options)
        if getattr(layout, "ok", False):
            return OperationResult(
                True,
                f"{getattr(layout, 'message', 'Native legend placed')}; data axes widened to make room",
                {
                    **dict(getattr(layout, "payload", {}) or {}),
                    "axes_widened_for_legend": ranges,
                    "widening_factor": factor,
                    "original_axis_ranges": {axis: list(bounds) for axis, bounds in original.items()},
                },
            )
    set_upper_ends(1.0)
    return OperationResult(
        False,
        getattr(layout, "message", "No collision-free native legend position is available"),
        {
            **dict(getattr(layout, "payload", {}) or {}),
            "axis_widening_attempted_up_to": LEGEND_ROOM_STEP ** LEGEND_ROOM_MAX_STEPS,
            "original_axis_ranges_restored": {axis: list(bounds) for axis, bounds in original.items()},
        },
    )
