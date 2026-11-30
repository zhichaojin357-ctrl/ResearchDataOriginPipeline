from __future__ import annotations

import math
import re

from src.core import template_numeric as _template_numeric_mod
from src.core.template_numeric import _finite_float
from src.core.template_numeric import _finite_numeric_value
from src.core.template_product_common import ProductContext
from src.origin import operations as _origin_operations_mod
from src.origin.operations import quote_labtalk
from src.origin.text_format import origin_bold_text
from src.origin.user_style import ResolvedPlotStyle
from src.core.template_format import legends_styles
from src.core.template_format import objects_io
from src.core.template_format.constants import (
    BET_ADAPTIVE_Y_TITLE_LEFT,
    BET_ADAPTIVE_Y_TITLE_OBJECT,
    BET_ADAPTIVE_Y_TITLE_TOP,
    TAUC_REFERENCE_GUIDE_OBJECTS,
    TAUC_REFERENCE_INTERCEPT_LABELS,
    VERIFIED_BET_X_TITLE,
    VERIFIED_BET_Y_TITLE,
    VERIFIED_FTIR_SERIES_LABELS,
    VERIFIED_PHOTOCURRENT_X_TITLE,
)

def _validate_bet_axis_titles(
    snapshot: dict[str, object],
    headers: list[str],
) -> dict[str, object]:
    """Reject dynamic or worksheet-internal BET titles after save/reopen."""

    audit_strings = snapshot.get("audit_string_values")
    if not isinstance(audit_strings, dict):
        return {
            "ok": False,
            "message": "BET style readback does not contain axis-title text.",
            "x_title": "",
            "y_title": "",
        }
    x_title = str(audit_strings.get("xb.text$") or "").strip()
    y_title = str(audit_strings.get("yl.text$") or "").strip()
    folded_headers = {
        str(value).strip().casefold()
        for value in headers
        if str(value).strip()
    }
    internal_title = (
        x_title.casefold() in folded_headers
        or y_title.casefold() in folded_headers
        or any(
            fragment in value.casefold()
            for value in (x_title, y_title)
            for fragment in (
                "_relative_pressure_p_p0",
                "_quantity_adsorbed_cm3_g_stp",
            )
        )
    )
    dynamic_title = any("%(" in value or "%[" in value for value in (x_title, y_title))
    x_title_ok = VERIFIED_BET_X_TITLE.casefold() in x_title.casefold()
    y_title_ok = VERIFIED_BET_Y_TITLE.casefold() in y_title.casefold()
    reasons: list[str] = []
    if internal_title:
        reasons.append("an internal processed-data header was used as an axis title")
    if dynamic_title:
        reasons.append("a dynamic worksheet-title placeholder remains")
    if not x_title_ok:
        reasons.append(f"X title is not {VERIFIED_BET_X_TITLE!r}")
    if not y_title_ok:
        reasons.append(f"Y title is not {VERIFIED_BET_Y_TITLE!r}")
    return {
        "ok": not reasons,
        "message": (
            "BET axis titles match the reviewed Graph5 scientific titles."
            if not reasons
            else "BET axis-title hard gate failed: " + "; ".join(reasons)
        ),
        "x_title": x_title,
        "y_title": y_title,
        "internal_header_rejected": not internal_title,
        "dynamic_placeholder_rejected": not dynamic_title,
    }


def _validate_photocurrent_axis_titles(
    snapshot: dict[str, object],
    headers: list[str],
) -> dict[str, object]:
    """Require the reviewed scientific titles, never worksheet-derived text."""
    audit_strings = snapshot.get("audit_string_values")
    if not isinstance(audit_strings, dict):
        return {
            "ok": False,
            "message": "Photocurrent style readback does not contain axis-title text.",
            "x_title": "",
            "y_title": "",
        }
    x_title = str(audit_strings.get("xb.text$") or "").strip()
    y_title = str(audit_strings.get("yl.text$") or "").strip()
    normalized_headers = {
        str(value).strip().casefold()
        for value in headers
        if str(value).strip()
    }
    title_values = {x_title.casefold(), y_title.casefold()}
    internal_title = bool(title_values & normalized_headers) or any(
        fragment in value.casefold()
        for value in (x_title, y_title)
        for fragment in ("_time_s", "_current_a")
    )
    dynamic_title = any("%(" in value or "%[" in value for value in (x_title, y_title))
    placeholder_title = x_title.casefold() in {"a", "b"} or y_title.casefold() in {
        "a",
        "b",
    }
    x_title_ok = VERIFIED_PHOTOCURRENT_X_TITLE.casefold() in x_title.casefold()
    y_folded = y_title.casefold()
    y_unit_ok = any(
        marker in y_folded
        for marker in ("μa", "μ a", "a\\(41)", "microampere", "microamp")
    )
    y_title_ok = (
        "photocurrent" in y_folded
        and ("μ" in y_title or "micro" in y_folded)
        and y_unit_ok
    )
    reasons: list[str] = []
    if internal_title:
        reasons.append("an internal processed-data header was used as an axis title")
    if dynamic_title:
        reasons.append("a dynamic worksheet-title placeholder remains")
    if placeholder_title:
        reasons.append("the placeholder title A or B remains")
    if not x_title_ok:
        reasons.append(f"X title is not {VERIFIED_PHOTOCURRENT_X_TITLE!r}")
    if not y_title_ok:
        reasons.append("Y title is not the reviewed Photocurrent (μA) title")
    return {
        "ok": not reasons,
        "message": (
            "Photocurrent axis titles match the reviewed scientific title snapshot."
            if not reasons
            else "Photocurrent axis-title hard gate failed: " + "; ".join(reasons)
        ),
        "x_title": x_title,
        "y_title": y_title,
        "internal_header_rejected": not internal_title,
        "dynamic_placeholder_rejected": not dynamic_title,
        "a_b_placeholder_rejected": not placeholder_title,
    }


def _update_verified_uvvis_fixed_legend(
    operations: object,
    graph_name: str,
    product: ProductContext,
) -> dict[str, object]:
    labels = [str(value).strip() for value in product.legend_entries]
    visible_indices = (4, 5, 6) if product.product_key == "UV-vis DRS" else (2, 3)
    if len(labels) < max(visible_indices) or any(not labels[index - 1] for index in visible_indices):
        return {
            "applied": False,
            "reason": "visible_plot_labels_unavailable",
            "visible_plot_indices": list(visible_indices),
            "label_count": len(labels),
        }
    written = _origin_operations_mod.update_native_legend(
        operations, graph_name,
        [labels[index - 1] for index in visible_indices],
        plot_indices=visible_indices,
    ).ok
    return {
        "applied": bool(written),
        "method": "current_labels_for_reviewed_visible_plot_indices",
        "visible_plot_indices": list(visible_indices),
        "entries": [labels[index - 1] for index in visible_indices],
    }


def _apply_verified_uvvis_fixed_visibility(
    operations: object,
    graph_name: str,
    reference_style: dict[str, object],
) -> dict[str, object]:
    plot_names = operations._plot_names(graph_name) if hasattr(operations, "_plot_names") else []
    raw_visibility = reference_style.get("plot_visibility")
    visibility = list(raw_visibility) if isinstance(raw_visibility, list) else []
    if not plot_names or len(visibility) != len(plot_names):
        return {
            "applied": False,
            "reason": "reference_visibility_or_current_plot_count_mismatch",
            "plot_count": len(plot_names),
            "visibility_count": len(visibility),
        }
    commands: list[str] = []
    applied_visibility: list[int] = []
    for index, value in enumerate(visibility, start=1):
        numeric = _finite_numeric_value(value)
        show = 1 if numeric is not None and numeric > 0.5 else 0
        command = (
            f'win -a "{quote_labtalk(graph_name)}"; '
            f"layer.plot{index}.show={show};"
        )
        result = operations.run_labtalk(command)
        if not getattr(result, "ok", False):
            return {
                "applied": False,
                "reason": "reference_plot_visibility_restore_failed",
                "plot_index": index,
                "commands": commands,
            }
        commands.append(command)
        applied_visibility.append(show)
    return {
        "applied": True,
        "method": "reviewed_fixed_plot_visibility",
        "plot_visibility": applied_visibility,
        "commands": commands,
    }


def _apply_uvvis_current_axis_titles(
    operations: object,
    graph_name: str,
    x_label: str,
    y_label: str,
) -> dict[str, object]:
    labels = operations.set_axis_labels(graph_name, x_label, y_label, "")
    if not getattr(labels, "ok", False):
        return {"applied": False, "reason": "set_axis_labels_failed"}
    app = getattr(operations, "app", None)
    if app is None:
        return {"applied": False, "reason": "origin_app_unavailable"}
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
    readback: dict[str, dict[str, object]] = {}
    for object_name, plain_text in (("XB", x_label), ("YL", y_label)):
        graph_object = objects_io._find_origin_graph_object(layer, object_name)
        if graph_object is None:
            return {
                "applied": False,
                "reason": "axis_title_object_unavailable",
                "object_name": object_name,
            }
        rich_text = _uvvis_axis_title_rich_text(plain_text)
        try:
            graph_object.Text = rich_text
            graph_object.SetNumProp("bold", 1)
            graph_object.SetNumProp("show", 1)
        except Exception as exc:
            return {
                "applied": False,
                "reason": "axis_title_com_write_failed",
                "object_name": object_name,
                "error": f"{type(exc).__name__}: {exc}",
            }
        try:
            actual_text = str(getattr(graph_object, "Text", "") or "")
        except Exception:
            actual_text = ""
        try:
            actual_bold = _finite_float(graph_object.GetNumProp("bold"))
        except Exception:
            actual_bold = None
        if actual_bold is not None and actual_bold != 0.0 and abs(actual_bold) < 1e-250:
            # Origin returns a tiny finite missing-value sentinel for some
            # graph-object properties instead of raising or returning None.
            actual_bold = None
        elif actual_bold is not None and not (
            math.isclose(actual_bold, 0.0, abs_tol=1e-9)
            or math.isclose(actual_bold, 1.0, abs_tol=1e-9)
        ):
            actual_bold = None
        if actual_bold is not None and not math.isclose(actual_bold, 1.0, abs_tol=1e-9):
            return {
                "applied": False,
                "reason": "axis_title_immediate_bold_readback_mismatch",
                "object_name": object_name,
                "actual_text": actual_text,
                "actual_bold": actual_bold,
            }
        readback[object_name] = {
            "text": actual_text,
            "bold": actual_bold,
            "immediate_readback_available": bool(actual_text) and actual_bold is not None,
        }
    return {
        "applied": True,
        "method": "origin_native_axis_title_objects_with_save_reopen_hard_gate",
        "readback": readback,
    }


def _uvvis_axis_title_rich_text(value: str) -> str:
    compact = re.sub(r"\s+", "", str(value))
    if compact == "hν(eV)":
        return r"\b(\i(h\f:g(ν) )(eV))"
    if compact == "(αhν)^2":
        return r"\b(\(40)\i(\f:g(α)h\f:g(ν))\(41)\+(2))"
    if compact == "(F(R)hν)^2":
        return r"\b(\(40)\i(F\(40)R\(41)h\f:g(ν))\(41)\+(2))"
    return origin_bold_text(value)


def _remove_tauc_reference_candidate_guides(
    operations: object,
    graph_name: str,
) -> dict[str, object]:
    command = f'win -a "{quote_labtalk(graph_name)}"; ' + " ".join(
        f"label -r {name};" for name in TAUC_REFERENCE_GUIDE_OBJECTS
    )
    result = operations.run_labtalk(command)
    return {
        "applied": bool(getattr(result, "ok", False)),
        "method": "remove_reference_data_dependent_fit_guides_and_intercept_labels",
        "removed_objects": list(TAUC_REFERENCE_GUIDE_OBJECTS),
        "removed_intercept_labels": list(TAUC_REFERENCE_INTERCEPT_LABELS),
        "manual_check_required": True,
        "visible_claim": "none",
    }


def _validate_tauc_reference_guides_removed(
    operations: object,
    graph_name: str,
    product_style: dict[str, object],
) -> dict[str, object]:
    positions = product_style.get("graph_object_positions")
    position_names = (
        {str(name).casefold() for name in positions}
        if isinstance(positions, dict)
        else set()
    )
    present_names = [
        name
        for name in TAUC_REFERENCE_GUIDE_OBJECTS
        if name.casefold() in position_names
    ]
    present_intercept_labels: list[str] = []
    app = getattr(operations, "app", None)
    layer = None
    if app is not None:
        try:
            layer = app.FindGraphLayer(f"[{graph_name}]Layer1") or app.FindGraphLayer(graph_name)
        except Exception:
            layer = None
    if layer:
        for name in TAUC_REFERENCE_GUIDE_OBJECTS:
            if objects_io._find_origin_graph_object(layer, name) is not None and name not in present_names:
                present_names.append(name)
        collection = getattr(layer, "GraphObjects", None)
        if collection is not None:
            try:
                count = int(getattr(collection, "Count", 0))
            except Exception:
                count = 0
            objects: list[object] = []
            for base in (0, 1):
                attempt: list[object] = []
                for index in range(count):
                    try:
                        attempt.append(collection.Item(index + base))
                    except Exception:
                        continue
                if len(attempt) == count:
                    objects = attempt
                    break
            for graph_object in objects:
                text = str(getattr(graph_object, "Text", "") or "")
                for label in TAUC_REFERENCE_INTERCEPT_LABELS:
                    if label in text and label not in present_intercept_labels:
                        present_intercept_labels.append(label)
    return {
        "ok": not present_names and not present_intercept_labels,
        "status": "pass" if not present_names and not present_intercept_labels else "fail",
        "checked_objects": list(TAUC_REFERENCE_GUIDE_OBJECTS),
        "present_objects": present_names,
        "checked_intercept_labels": list(TAUC_REFERENCE_INTERCEPT_LABELS),
        "present_intercept_labels": present_intercept_labels,
    }


def _bet_template_legend_label(label: str, *, is_desorption: bool) -> str:
    """Keep the reviewed BET legend grammar while substituting the sample name."""
    value = str(label).strip()
    material = re.sub(
        r"(?:[\s_]*\(?(?:adsorption|desorption)\)?)\s*$",
        "",
        value,
        flags=re.IGNORECASE,
    ).strip(" _")
    if not material:
        material = value or "Series"
    branch = "Desorption" if is_desorption else "Adsorption"
    return f"{material} ({branch})"


def _validate_verified_bet_current_data(
    rows: list[list[object]],
    xy_ranges: list[dict[str, int]],
    graph_snapshot: dict[str, object],
) -> dict[str, object]:
    return _template_numeric_mod._validate_verified_current_data("BET", rows, xy_ranges, graph_snapshot)


def _apply_adaptive_bet_oth_json_text_policy(
    operations: object,
    graph_name: str,
    product: ProductContext,
    style: ResolvedPlotStyle,
    snapshot: dict[str, object],
    *,
    axis_range_changed: bool = False,
) -> dict[str, object]:
    """Restore reviewed BET titles and current adsorption/desorption labels."""

    x_text = origin_bold_text(VERIFIED_BET_X_TITLE)
    y_text = origin_bold_text(VERIFIED_BET_Y_TITLE)
    reset_titles = operations.run_labtalk(
        f'win -a "{quote_labtalk(graph_name)}"; '
        f'label -xb "{objects_io._quote_origin_rich_text(x_text)}"; '
        f'label -yl "{objects_io._quote_origin_rich_text(y_text)}";'
    )
    # The standard label commands recalculate the automatic title anchors.
    # Reassign through COM afterwards so Origin keeps rich-text escape codes
    # as formatting rather than displaying a literal backslash sequence.
    x_written = objects_io._set_origin_graph_object_text(
        operations,
        graph_name,
        "XB",
        x_text,
    )
    y_written = objects_io._set_origin_graph_object_text(
        operations,
        graph_name,
        "YL",
        y_text,
    )
    x_styled = objects_io._style_graph_object(
        operations,
        graph_name,
        "XB",
        font_name=style.font_family or "Arial",
        font_size=36,
        color=1,
    )
    y_styled = objects_io._style_graph_object(
        operations,
        graph_name,
        "YL",
        font_name=style.font_family or "Arial",
        font_size=36,
        color=1,
    )
    adaptive_y_title = (
        _replace_adaptive_bet_y_axis_title(
            operations,
            graph_name,
            y_text,
        )
        if axis_range_changed
        else {"applied": True, "method": "reviewed_special_yl_preserved"}
    )
    orientation = operations.run_labtalk(
        f'win -a "{quote_labtalk(graph_name)}"; '
        + (
            "xb.show=1; xb.rotate=0; yl.show=0; yl.rotate=90;"
            if axis_range_changed
            else "xb.show=1; xb.rotate=0; yl.show=1; yl.rotate=90;"
        )
    )
    entries = [
        _bet_template_legend_label(
            label,
            is_desorption="desorption" in str(label).casefold(),
        )
        for label in legends_styles._plain_text_legend_entries(product)
    ]
    legend_written = _origin_operations_mod.update_native_legend(
        operations, graph_name, entries,
        plot_indices=range(1, len(entries) + 1),
    ).ok
    font_size = legends_styles._reviewed_template_legend_font_size(snapshot, style)
    preserved = objects_io._format_preserved_line_sample_legend(
        operations,
        graph_name,
        style,
        font_size=font_size,
    )
    applied = (
        x_written
        and y_written
        and bool(getattr(reset_titles, "ok", False))
        and x_styled
        and y_styled
        and bool(adaptive_y_title.get("applied"))
        and bool(getattr(orientation, "ok", False))
        and legend_written
        and bool(preserved.get("applied"))
    )
    return {
        "applied": applied,
        "method": "adaptive_bet_fixed_reviewed_titles_current_pair_legend",
        "x_title": VERIFIED_BET_X_TITLE,
        "y_title": VERIFIED_BET_Y_TITLE,
        "axis_titles_written": x_written and y_written,
        "axis_titles_reset_with_origin_label_command": bool(
            getattr(reset_titles, "ok", False)
        ),
        "axis_title_objects_styled": x_styled and y_styled,
        "y_title_rotation_restored": bool(getattr(orientation, "ok", False)),
        "adaptive_y_title": adaptive_y_title,
        "entries": entries,
        "native_legend": True,
        "line_samples_preserved": True,
        "font_size": font_size,
        "preserved_line_sample_policy": preserved,
    }


def _replace_adaptive_bet_y_axis_title(
    operations: object,
    graph_name: str,
    rich_text: str,
) -> dict[str, object]:
    """Use a stable text object when Origin's special YL moves with tick width."""

    graph = quote_labtalk(graph_name)
    operations.run_labtalk(
        f'win -a "{graph}"; label -r {BET_ADAPTIVE_Y_TITLE_OBJECT};'
    )
    created = operations.run_labtalk(
        f'win -a "{graph}"; '
        f'label -n {BET_ADAPTIVE_Y_TITLE_OBJECT} '
        f'"{objects_io._quote_origin_rich_text(rich_text)}";'
    )
    if not getattr(created, "ok", False):
        return {"applied": False, "reason": "bet_adaptive_y_title_create_failed"}

    app = getattr(operations, "app", None)
    if app is None:
        return {"applied": False, "reason": "origin_application_unavailable"}
    try:
        layer = app.FindGraphLayer(f"[{graph_name}]Layer1") or app.FindGraphLayer(
            graph_name
        )
    except Exception:
        layer = None
    if not layer:
        return {"applied": False, "reason": "bet_graph_layer_unavailable"}
    special_title = objects_io._find_origin_graph_object(layer, "YL")
    stable_title = objects_io._find_origin_graph_object(layer, BET_ADAPTIVE_Y_TITLE_OBJECT)
    if special_title is None or stable_title is None:
        return {"applied": False, "reason": "bet_y_title_objects_unavailable"}

    try:
        stable_title.Text = rich_text
        # Attachment 0 is page-relative.  It prevents the title from moving
        # when the current data require wider or decimal Y tick labels.
        for prop, value in (
            ("attach", 0),
            ("rotate", 90),
            ("fsize", 36),
            ("color", 1),
            ("show", 1),
            ("background", 0),
            ("border", 0),
            ("frame", 0),
            ("fill", 0),
        ):
            stable_title.SetNumProp(prop, value)
        stable_title.Left = BET_ADAPTIVE_Y_TITLE_LEFT
        stable_title.Top = BET_ADAPTIVE_Y_TITLE_TOP
        stable_title.Show = 1
        special_title.Show = 0
    except Exception as exc:
        return {
            "applied": False,
            "reason": f"bet_adaptive_y_title_style_failed: {exc}",
        }
    return {
        "applied": True,
        "method": "origin_standard_page_attached_text_for_adaptive_y_title",
        "object_name": BET_ADAPTIVE_Y_TITLE_OBJECT,
        "special_axis_title_hidden": True,
        "left": BET_ADAPTIVE_Y_TITLE_LEFT,
        "top": BET_ADAPTIVE_Y_TITLE_TOP,
        "font_size": 36,
        "rotation": 90,
        "text": rich_text,
    }


def _read_adaptive_bet_y_title_overlay(
    operations: object,
    graph_name: str,
) -> dict[str, object]:
    app = getattr(operations, "app", None)
    if app is None:
        return {"ok": False, "message": "Origin application is unavailable."}
    try:
        layer = app.FindGraphLayer(f"[{graph_name}]Layer1") or app.FindGraphLayer(
            graph_name
        )
    except Exception:
        layer = None
    if not layer:
        return {"ok": False, "message": "BET graph layer is unavailable."}
    stable_title = objects_io._find_origin_graph_object(layer, BET_ADAPTIVE_Y_TITLE_OBJECT)
    special_title = objects_io._find_origin_graph_object(layer, "YL")
    if stable_title is None:
        return {
            "ok": False,
            "message": "Adaptive BET Y-axis title object is missing after reopen.",
        }

    def number(name: str) -> float | None:
        try:
            return float(stable_title.GetNumProp(name))
        except Exception:
            return None

    text = str(getattr(stable_title, "Text", "") or "").strip()
    show = number("show")
    rotate = number("rotate")
    font_size = number("fsize")
    attach = number("attach")
    special_show = None
    if special_title is not None:
        try:
            special_show = float(special_title.GetNumProp("show"))
        except Exception:
            try:
                special_show = float(special_title.Show)
            except Exception:
                special_show = None
    reasons: list[str] = []
    if VERIFIED_BET_Y_TITLE.casefold() not in text.casefold():
        reasons.append("reviewed BET Y title text is missing")
    if show is None or abs(show - 1.0) > 0.01:
        reasons.append("adaptive BET Y title is not visible")
    if rotate is None or abs(rotate - 90.0) > 0.01:
        reasons.append("adaptive BET Y title is not rotated 90 degrees")
    if font_size is None or abs(font_size - 36.0) > 0.01:
        reasons.append("adaptive BET Y title is not 36 pt")
    if attach is None or abs(attach) > 0.01:
        reasons.append("adaptive BET Y title is not page-attached")
    if special_show is None or abs(special_show) > 0.01:
        reasons.append("Origin special YL object is not hidden")
    return {
        "ok": not reasons,
        "message": (
            "Adaptive BET Y-axis title survived save/reopen with stable page attachment."
            if not reasons
            else "Adaptive BET Y-axis title hard gate failed: " + "; ".join(reasons)
        ),
        "object_name": BET_ADAPTIVE_Y_TITLE_OBJECT,
        "text": text,
        "show": show,
        "rotate": rotate,
        "font_size": font_size,
        "attach": attach,
        "special_axis_title_show": special_show,
        "left": getattr(stable_title, "Left", None),
        "top": getattr(stable_title, "Top", None),
        "width": getattr(stable_title, "Width", None),
        "height": getattr(stable_title, "Height", None),
    }


def _effective_bet_style_with_y_title_overlay(
    product_style: dict[str, object],
    overlay: dict[str, object],
) -> dict[str, object]:
    """Expose the validated visible replacement through the standard YL audit keys."""

    effective = dict(product_style)
    for section in ("layout_values", "audit_numeric_values"):
        values = dict(product_style.get(section) or {})
        values["yl.show"] = overlay.get("show")
        values["yl.fsize"] = overlay.get("font_size")
        values["yl.bold"] = 0.0
        effective[section] = values
    strings = dict(product_style.get("audit_string_values") or {})
    strings["yl.text$"] = overlay.get("text")
    effective["audit_string_values"] = strings
    effective["adaptive_bet_y_title_overlay"] = dict(overlay)
    return effective


def _apply_adaptive_ftir_oth_json_text_policy(
    operations: object,
    graph_name: str,
    product: ProductContext,
    style: ResolvedPlotStyle,
    snapshot: dict[str, object],
) -> dict[str, object]:
    legends_styles._apply_exemplar_axis_title_text(operations, graph_name, snapshot)
    headers, rows = objects_io._read_processed_csv(product.processed_data)
    pairs = objects_io._processed_csv_plot_pairs(product, headers)
    entries = [str(value).strip() for value in product.legend_entries if str(value).strip()]
    if len(entries) != len(pairs):
        entries = [
            str(headers[y_col - 1])[: -len("_transmittance")]
            for _x_col, y_col in pairs
        ]
    written = _origin_operations_mod.update_native_legend(
        operations, graph_name, legends_styles._ftir_native_legend_labels(entries),
        plot_indices=range(1, len(entries) + 1),
    ).ok
    legend_font_size = legends_styles._reviewed_template_legend_font_size(snapshot, style)
    preserved = objects_io._format_preserved_line_sample_legend(
        operations,
        graph_name,
        style,
        font_size=legend_font_size,
    )
    return {
        "applied": written,
        "method": "adaptive_ftir_dynamic_rich_text_legend_with_line_samples",
        "entries": entries,
        "native_legend": True,
        "line_samples_preserved": True,
        "font_size": legend_font_size,
        "old_sample_names_removed": True,
        "axis_titles_restored_from_style_snapshot": bool(snapshot),
        "preserved_line_sample_policy": preserved,
    }


def _apply_adaptive_photocurrent_oth_json_text_policy(
    operations: object,
    graph_name: str,
    product: ProductContext,
    style: ResolvedPlotStyle,
    snapshot: dict[str, object],
) -> dict[str, object]:
    """Restore the reviewed photocurrent dynamic legend without fixed plot objects."""
    try:
        headers, _rows = objects_io._read_processed_csv(product.processed_data)
    except (OSError, ValueError) as exc:
        return {
            "applied": False,
            "reason": f"photocurrent_processed_data_unavailable: {exc}",
        }
    axis_title_validation = _validate_photocurrent_axis_titles(snapshot, headers)
    if not axis_title_validation.get("ok"):
        return {
            "applied": False,
            "reason": "photocurrent_axis_title_hard_gate_failed",
            "axis_title_validation": axis_title_validation,
        }
    legends_styles._apply_exemplar_axis_title_text(operations, graph_name, snapshot)
    entries = legends_styles._plain_text_legend_entries(product)
    written = _origin_operations_mod.update_native_legend(
        operations, graph_name, entries,
        plot_indices=range(1, len(entries) + 1),
    ).ok
    layout = snapshot.get("layout_values") if isinstance(snapshot, dict) else {}
    if not isinstance(layout, dict):
        layout = {}

    def legend_value(name: str, fallback: float) -> float:
        value = _finite_float(layout.get(f"legend.{name}"))
        return fallback if value is None else value

    font_name = style.font_family or "Arial"
    font_size = max(1, int(round(legend_value("fsize", float(style.legend_font_size or 14)))))
    bold = int(round(legend_value("bold", 0.0)))
    background = int(round(legend_value("background", 1.0)))
    border = int(round(legend_value("border", 0.0)))
    frame = int(round(legend_value("frame", 0.0)))
    fill = int(round(legend_value("fill", 0.0)))
    fill_color = int(round(legend_value("fillColor", -4.0)))
    border_color = int(round(legend_value("borderColor", 1.0)))
    line_width = legend_value("lineWidth", 1.0)
    legend_x = legend_value("x", 247.59324665243545)
    legend_y = legend_value("y", 1.747362576346474e-06)
    reference_x_from = _finite_float(layout.get("layer.x.from"))
    reference_x_to = _finite_float(layout.get("layer.x.to"))
    reference_y_from = _finite_float(layout.get("layer.y.from"))
    reference_y_to = _finite_float(layout.get("layer.y.to"))
    if (
        reference_x_from is None
        or reference_x_to is None
        or reference_y_from is None
        or reference_y_to is None
        or abs(reference_x_to - reference_x_from) <= 1e-12
        or abs(reference_y_to - reference_y_from) <= 1e-12
    ):
        return {
            "applied": False,
            "reason": "photocurrent_reference_legend_fraction_unavailable",
            "axis_title_validation": axis_title_validation,
        }
    legend_x_fraction = min(
        0.95,
        max(0.05, (legend_x - reference_x_from) / (reference_x_to - reference_x_from)),
    )
    legend_y_fraction = min(
        0.95,
        max(0.05, (legend_y - reference_y_from) / (reference_y_to - reference_y_from)),
    )
    graph = quote_labtalk(graph_name)
    command = (
        f'win -a "{graph}"; legend.show=1; '
        f'legend.font$="{quote_labtalk(font_name)}"; legend.fsize={font_size}; '
        f"legend.bold={bold}; "
        f"legend.x=layer.x.from+{objects_io._origin_number(legend_x_fraction)}*(layer.x.to-layer.x.from); "
        f"legend.y=layer.y.from+{objects_io._origin_number(legend_y_fraction)}*(layer.y.to-layer.y.from); "
        f"legend.background={background}; legend.border={border}; legend.frame={frame}; "
        f"legend.fill={fill}; legend.fillColor={fill_color}; legend.borderColor={border_color}; "
        f"legend.lineWidth={objects_io._origin_number(line_width)};"
    )
    labtalk = operations.run_labtalk(command)
    com_style = objects_io._style_graph_object(
        operations,
        graph_name,
        "Legend",
        font_name=font_name,
        font_size=font_size,
        color=1,
        bold=bold,
        background=background,
        border=border,
        frame=frame,
        fill=fill,
        fill_color=fill_color,
        border_color=border_color,
        line_width=line_width,
    )
    return {
        "applied": written and (bool(getattr(labtalk, "ok", False)) or com_style),
        "method": "adaptive_photocurrent_dynamic_snapshot_legend_with_line_samples",
        "entries": entries,
        "native_legend": True,
        "line_samples_preserved": True,
        "font_name": font_name,
        "font_size": font_size,
        "bold": bold,
        "background": background,
        "border": border,
        "frame": frame,
        "fill": fill,
        "fill_color": fill_color,
        "border_color": border_color,
        "line_width": line_width,
        "x": legend_x,
        "y": legend_y,
        "x_fraction": legend_x_fraction,
        "y_fraction": legend_y_fraction,
        "styled_with_com": com_style,
        "axis_titles_restored_from_style_snapshot": bool(snapshot),
        "axis_title_validation": axis_title_validation,
    }


def _update_verified_epr_label_objects(
    operations: object,
    graph_name: str,
    entries: list[str],
) -> dict[str, object]:
    labels = [str(value).strip() for value in entries]
    if (
        len(labels) != 3
        or any(not label for label in labels)
        or len({label.casefold() for label in labels}) != 3
    ):
        return {"applied": False, "reason": "epr_labels_must_be_three_nonempty_unique_values"}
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
        return {"applied": False, "reason": "graph_layer_unavailable"}
    if not layer:
        return {"applied": False, "reason": "graph_layer_unavailable"}
    readback: dict[str, str] = {}
    for object_name, label in zip(("DL1", "DL2", "DL3"), labels):
        graph_object = objects_io._find_unique_origin_graph_object(layer, object_name)
        if graph_object is None:
            return {
                "applied": False,
                "reason": "required_epr_label_missing_or_not_unique",
                "object_name": object_name,
            }
        rich_text = origin_bold_text(label)
        try:
            graph_object.Text = rich_text
            actual = str(getattr(graph_object, "Text", "") or "")
        except Exception:
            return {
                "applied": False,
                "reason": "epr_label_write_or_readback_failed",
                "object_name": object_name,
            }
        if actual != rich_text:
            return {
                "applied": False,
                "reason": "epr_label_readback_mismatch",
                "object_name": object_name,
                "expected": rich_text,
                "actual": actual,
            }
        readback[object_name] = actual
    return {
        "applied": True,
        "method": "template_dl_objects_current_bold_rich_text",
        "objects": readback,
        "entries": labels,
    }


def _update_verified_pl_legend(
    operations: object,
    graph_name: str,
    entries: list[str],
) -> dict[str, object]:
    labels = [str(value).strip() for value in entries]
    if (
        not labels
        or any(not label for label in labels)
        or len({label.casefold() for label in labels}) != len(labels)
    ):
        return {"applied": False, "reason": "pl_legend_requires_nonempty_unique_current_values"}
    if not _origin_operations_mod.update_native_legend(
        operations, graph_name, labels,
        plot_indices=range(1, len(labels) + 1),
    ).ok:
        return {"applied": False, "reason": "pl_legend_com_text_write_failed"}
    return {
        "applied": True,
        "method": "template_legend_current_bold_rich_text",
        "entries": labels,
        "entry_count": len(labels),
        "line_samples_preserved": True,
    }


# Band placement of the reviewed Raman reference (Graph2), measured from its
# plotted data: layer 1 Y = -10000..60000 holds the shifted top curve (source
# series 1) and the raw bottom curve (series 3); layer 2 Y = 0..1600 holds the
# middle curve (series 2) on its own axis.  Values are fractions of each
# layer's Y span inside the reviewed 100-1400 cm^-1 window.  The reference
# uses raw intensities: no normalization, only a vertical shift.
RAMAN_REFERENCE_X_WINDOW = (100.0, 1400.0)
RAMAN_BOTTOM_BAND = (0.173571, 0.420900)
RAMAN_MIDDLE_BAND = (0.406810, 0.653060)
RAMAN_TOP_BAND = (0.777675, 0.95)
# Origin objects tied to the reference samples (the CuWO4 W-O band marker).
RAMAN_REFERENCE_SAMPLE_OBJECTS = ("Line",)


def _raman_series_extent(rows: list[list[object]], x_index: int, y_index: int) -> tuple[float, float] | None:
    low, high = RAMAN_REFERENCE_X_WINDOW
    values = [
        y
        for row in rows
        if max(x_index, y_index) < len(row)
        and (x := _finite_numeric_value(row[x_index])) is not None
        and (y := _finite_numeric_value(row[y_index])) is not None
        and low <= x <= high
    ]
    return (min(values), max(values)) if values else None


def _raman_band_layout(rows: list[list[object]]) -> dict[str, object]:
    """Place current Raman spectra in the reviewed reference's three bands.

    Intensities stay raw.  Layer 1 shares one axis between the top and bottom
    spectra, so its span fits whichever band needs more room; the top
    spectrum is shifted so its baseline sits where the reference's did.  The
    middle spectrum gets its own layer-2 range.  For the reference data this
    reproduces the reviewed graph (Y -10000..60000, shift +43806).
    """

    top = _raman_series_extent(rows, 0, 1)
    middle = _raman_series_extent(rows, 2, 3)
    bottom = _raman_series_extent(rows, 4, 5)
    if top is None or middle is None or bottom is None:
        return {"applied": False, "reason": "raman_series_missing_inside_reviewed_window"}
    tiny = 1e-9
    span = max(
        (bottom[1] - bottom[0]) / (RAMAN_BOTTOM_BAND[1] - RAMAN_BOTTOM_BAND[0]),
        (top[1] - top[0]) / (RAMAN_TOP_BAND[1] - RAMAN_TOP_BAND[0]),
        tiny,
    )
    layer1_from = bottom[0] - RAMAN_BOTTOM_BAND[0] * span
    top_shift = layer1_from + RAMAN_TOP_BAND[0] * span - top[0]
    middle_span = max((middle[1] - middle[0]) / (RAMAN_MIDDLE_BAND[1] - RAMAN_MIDDLE_BAND[0]), tiny)
    layer2_from = middle[0] - RAMAN_MIDDLE_BAND[0] * middle_span
    return {
        "applied": True,
        "rule": "reference_bands_raw_intensity_top_shift_only",
        "x_window_cm-1": list(RAMAN_REFERENCE_X_WINDOW),
        "layer1_y_range": [layer1_from, layer1_from + span],
        "layer2_y_range": [layer2_from, layer2_from + middle_span],
        "series_vertical_shift": [top_shift, 0.0, 0.0],
    }


def _raman_display_rows(rows: list[list[object]], layout: dict[str, object]) -> list[list[object]]:
    """Rows as plotted: the top spectrum's intensity plus its vertical shift."""

    if not layout.get("applied"):
        return rows
    shift = float(list(layout["series_vertical_shift"])[0])
    shifted: list[list[object]] = []
    for row in rows:
        copy = list(row)
        if len(copy) > 1 and (value := _finite_numeric_value(copy[1])) is not None:
            copy[1] = value + shift
        shifted.append(copy)
    return shifted


# Adaptive Raman (one layer, any number of spectra): as in the reviewed
# reference, intensities stay raw and spectra are only shifted up.  The first
# spectrum is on top; each spectrum keeps its own band, clear of the band
# below by a tenth of the median spectrum height.  The Y span keeps the
# reference's bottom and top margins.
RAMAN_ADAPTIVE_BAND_GAP_FRACTION = 0.1


def _raman_adaptive_stack_layout(
    rows: list[list[object]],
    plot_pairs: list[tuple[int, int]],
) -> dict[str, object]:
    extents = [_raman_series_extent(rows, x_col - 1, y_col - 1) for x_col, y_col in plot_pairs]
    if not extents or any(extent is None for extent in extents):
        return {"applied": False, "reason": "raman_series_missing_inside_reviewed_window"}
    heights = sorted(high - low for low, high in extents)
    middle = len(heights) // 2
    median_height = heights[middle] if len(heights) % 2 else (heights[middle - 1] + heights[middle]) / 2
    gap = RAMAN_ADAPTIVE_BAND_GAP_FRACTION * median_height
    shifts = [0.0] * len(extents)
    for index in range(len(extents) - 2, -1, -1):
        lower_top = extents[index + 1][1] + shifts[index + 1]
        shifts[index] = max(0.0, lower_top + gap - extents[index][0])
    bottom = min(low + shift for (low, _high), shift in zip(extents, shifts))
    top = max(high + shift for (_low, high), shift in zip(extents, shifts))
    span = max((top - bottom) / (RAMAN_TOP_BAND[1] - RAMAN_BOTTOM_BAND[0]), 1e-9)
    y_from = bottom - RAMAN_BOTTOM_BAND[0] * span
    return {
        "applied": True,
        "rule": "raw_intensity_first_spectrum_on_top_separate_bands_shift_up_only",
        "x_window_cm-1": list(RAMAN_REFERENCE_X_WINDOW),
        "band_gap": gap,
        "y_range": [y_from, y_from + span],
        "series_vertical_shift": shifts,
    }


def _raman_adaptive_display_rows(
    rows: list[list[object]],
    plot_pairs: list[tuple[int, int]],
    layout: dict[str, object],
) -> list[list[object]]:
    """Rows as plotted: each spectrum's intensity plus its vertical shift."""

    shifts = [float(value) for value in layout.get("series_vertical_shift") or []]
    shifted: list[list[object]] = []
    for row in rows:
        copy = list(row)
        for (_x_col, y_col), shift in zip(plot_pairs, shifts):
            index = y_col - 1
            if shift and index < len(copy) and (value := _finite_numeric_value(copy[index])) is not None:
                copy[index] = value + shift
        shifted.append(copy)
    return shifted


def _apply_raman_band_layout(
    operations: object,
    graph_name: str,
    layout: dict[str, object],
) -> dict[str, object]:
    if not layout.get("applied"):
        return {"applied": False, "reason": layout.get("reason") or "raman_layout_unavailable"}
    layer1_from, layer1_to = layout["layer1_y_range"]
    layer2_from, layer2_to = layout["layer2_y_range"]
    graph = quote_labtalk(graph_name)
    script = (
        f'win -a "{graph}"; layer -s 1; layer.y.from={layer1_from:.17g}; layer.y.to={layer1_to:.17g}; '
        f'layer -s 2; layer.y.from={layer2_from:.17g}; layer.y.to={layer2_to:.17g}; layer -s 1;'
    )
    for object_name in RAMAN_REFERENCE_SAMPLE_OBJECTS:
        script += f' label -r {quote_labtalk(object_name)};'
    result = operations.run_labtalk(script)
    if not getattr(result, "ok", False):
        return {"applied": False, "reason": "raman_layer_range_labtalk_failed"}
    return {
        "applied": True,
        "layer1_y_range": [layer1_from, layer1_to],
        "layer2_y_range": [layer2_from, layer2_to],
        "removed_reference_sample_objects": list(RAMAN_REFERENCE_SAMPLE_OBJECTS),
    }


def _update_verified_raman_label_objects(
    operations: object,
    graph_name: str,
    entries: list[str],
) -> dict[str, object]:
    """Rebuild Raman's distributed labels as native, linked Origin legends."""

    labels = [str(value).strip() for value in entries]
    if (
        len(labels) != 3
        or any(not label for label in labels)
        or len({label.casefold() for label in labels}) != 3
    ):
        return {
            "applied": False,
            "reason": "raman_labels_require_three_nonempty_unique_values",
        }
    app = getattr(operations, "app", None)
    if app is None or not hasattr(operations, "run_labtalk"):
        return {"applied": False, "reason": "no_origin_app"}

    def _layer(layer_index: int) -> object | None:
        references = [f"[{graph_name}]Layer{layer_index}", f"[{graph_name}]{layer_index}"]
        if layer_index == 1:
            references.append(graph_name)
        for reference in references:
            try:
                candidate = app.FindGraphLayer(reference)
            except Exception:
                continue
            if candidate is not None:
                return candidate
        return None

    layer1 = _layer(1)
    layer2 = _layer(2)
    if layer1 is None or layer2 is None:
        return {"applied": False, "reason": "graph_layer_unavailable"}

    def _snapshot(object_name: str, *, with_style: bool = True) -> dict[str, object] | None:
        graph_object = objects_io._find_unique_origin_graph_object(layer1, object_name)
        if graph_object is None:
            return None
        try:
            geometry = {
                key: getattr(graph_object, attribute)
                for key, attribute in (
                    ("left", "Left"), ("top", "Top"),
                    ("width", "Width"), ("height", "Height"),
                )
            }
            properties = {
                property_name: graph_object.GetNumProp(property_name)
                for property_name in (
                    "font", "fsize", "color", "bold", "background", "border", "frame",
                    "fill", "fillColor", "borderColor", "lineWidth",
                )
            } if with_style else {}
        except Exception:
            return None
        return {"geometry": geometry, "properties": properties}

    snapshots = {
        "Legend": _snapshot("Legend"),
        "Text1": _snapshot("Text1"),
        "Text": _snapshot("Text"),
        "Line1": _snapshot("Line1", with_style=False),
    }
    if any(snapshot is None for snapshot in snapshots.values()):
        return {"applied": False, "reason": "required_raman_label_missing_or_unreadable"}

    def _restore(
        layer: object,
        object_name: str,
        snapshot: dict[str, object],
        *,
        left: object | None = None,
        centered_top: object | None = None,
    ) -> bool:
        graph_object = objects_io._find_unique_origin_graph_object(layer, object_name)
        if graph_object is None:
            return False
        geometry = snapshot["geometry"]
        try:
            graph_object.Left = geometry["left"] if left is None else left
            graph_object.Top = geometry["top"] if centered_top is None else centered_top
            if left is None:
                graph_object.Width = geometry["width"]
                graph_object.Height = geometry["height"]
            for property_name, value in snapshot["properties"].items():
                graph_object.SetNumProp(property_name, value)
        except Exception:
            return False
        return True

    def _remove(layer_index: int, object_name: str) -> bool:
        return bool(getattr(operations.run_labtalk(
            f'win -a "{quote_labtalk(graph_name)}"; layer -s {layer_index}; '
            f'label -r {quote_labtalk(object_name)};'
        ), "ok", False))

    def _native(layer_index: int, plot_index: int, label: str, target_name: str) -> bool:
        generated = _origin_operations_mod.update_native_legend(
            operations, graph_name, [label], plot_indices=[plot_index], layer_index=layer_index,
        )
        if not getattr(generated, "ok", False):
            return False
        renamed = operations.run_labtalk(
            f'win -a "{quote_labtalk(graph_name)}"; layer -s {layer_index}; '
            f'legend.name$="{quote_labtalk(target_name)}";'
        )
        return bool(getattr(renamed, "ok", False))

    legend_snapshot = snapshots["Legend"]
    text1_snapshot = snapshots["Text1"]
    text_snapshot = snapshots["Text"]
    line_snapshot = snapshots["Line1"]
    assert all(value is not None for value in (legend_snapshot, text1_snapshot, text_snapshot, line_snapshot))

    if not _remove(1, "Text") or not _native(1, 2, labels[2], "Text"):
        return {"applied": False, "reason": "raman_native_legend_generation_failed"}
    if not _restore(layer1, "Text", text_snapshot):
        return {"applied": False, "reason": "raman_native_legend_layout_restore_failed"}

    if not _remove(1, "Text1") or not _remove(1, "Line1") or not _native(2, 1, labels[1], "Text1"):
        return {"applied": False, "reason": "raman_native_legend_generation_failed"}
    row_geometry = text1_snapshot["geometry"]
    sample_geometry = line_snapshot["geometry"]
    layer2_legend = objects_io._find_unique_origin_graph_object(layer2, "Text1")
    if layer2_legend is None:
        return {"applied": False, "reason": "raman_native_legend_layout_restore_failed"}
    centered_top = row_geometry["top"] + (row_geometry["height"] - layer2_legend.Height) / 2
    if not _restore(layer2, "Text1", text1_snapshot, left=sample_geometry["left"], centered_top=centered_top):
        return {"applied": False, "reason": "raman_native_legend_layout_restore_failed"}

    if not _origin_operations_mod.update_native_legend(
        operations, graph_name, [labels[0]], plot_indices=[1], layer_index=1,
    ).ok or not _restore(layer1, "Legend", legend_snapshot):
        return {"applied": False, "reason": "raman_native_legend_generation_failed"}
    return {
        "applied": True,
        "method": "origin_native_distributed_raman_legends",
        "entries": labels,
        "source_order_to_template_objects": {
            "1": "Legend/layer1_plot1",
            "2": "Text1/Line1(layer1)->layer2_plot1",
            "3": "Text/layer1_plot2",
        },
        "native_legends": True,
        "manual_line_removed": True,
    }


def _update_verified_photocurrent_legend(
    operations: object,
    graph_name: str,
    entries: list[str],
) -> dict[str, object]:
    labels = [str(value).strip() for value in entries]
    if (
        len(labels) != 3
        or any(not label for label in labels)
        or len({label.casefold() for label in labels}) != 3
    ):
        return {
            "applied": False,
            "reason": "photocurrent_legend_requires_three_nonempty_unique_current_labels",
        }
    if not _origin_operations_mod.update_native_legend(
        operations, graph_name, labels,
        plot_indices=range(1, len(labels) + 1),
    ).ok:
        return {
            "applied": False,
            "reason": "photocurrent_legend_com_text_write_failed",
        }
    return {
        "applied": True,
        "method": "template_legend_current_bold_rich_text",
        "entries": labels,
        "native_legend": True,
        "line_samples_preserved": True,
        "old_sample_names_removed": True,
    }


def _update_verified_ftir_legend(
    operations: object,
    graph_name: str,
    entries: list[str],
) -> dict[str, object]:
    labels = tuple(str(value).strip() for value in entries)
    if labels != VERIFIED_FTIR_SERIES_LABELS:
        return {
            "applied": False,
            "reason": "ftir_legend_requires_exact_reviewed_series_labels",
        }
    if not _origin_operations_mod.update_native_legend(
        operations, graph_name, legends_styles._ftir_native_legend_labels(labels),
        plot_indices=range(1, len(labels) + 1),
    ).ok:
        return {"applied": False, "reason": "ftir_legend_com_text_write_failed"}
    return {
        "applied": True,
        "method": "template_legend_exact_reference_rich_text",
        "entries": list(labels),
        "native_legend": True,
        "line_samples_preserved": True,
    }
