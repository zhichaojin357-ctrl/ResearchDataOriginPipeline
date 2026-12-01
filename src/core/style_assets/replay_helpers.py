"""Helper functions for graph template replay, fill preservation, and pixel comparison."""
from __future__ import annotations

import json
import math
import shutil
import tempfile
import csv
from pathlib import Path

from src.core.image_artifacts import expected_raster_pixels, validate_tif_physical_resolution
from src.core.output_sanitizer import scrub_output_text
from src.origin.operations import quote_labtalk, safe_origin_name
from src.origin.xrd_annotations import (
    _positive_int,
    _create_reviewed_text,
    _hide_layer_legend,
    _safe_object_name,
    _graph_layer,
    _graph_object,
    _finite_number,
)

from . import models as _models_mod


def _read_plot_labtalk_options(
    operations: object,
    plot_name: str,
    options: tuple[tuple[str, str], ...],
) -> dict[str, float]:
    """Read a small set of numeric plot properties with short LabTalk names."""

    variables = [f"rdopfc{index}" for index in range(len(options))]
    script = " ".join(f"{name}=nan;" for name in variables)
    script += " " + " ".join(
        f"get {plot_name} {option} {name};"
        for (_key, option), name in zip(options, variables)
    )
    try:
        result = operations.run_labtalk(script)
        batch_ok = bool(getattr(result, "ok", False))
    except Exception:
        batch_ok = False
    values: dict[str, float] = {}
    for (key, option), name in zip(options, variables):
        try:
            target = name
            if not batch_ok:
                target = "rdopfc0"
                single = operations.run_labtalk(
                    f"{target}=nan; get {plot_name} {option} {target};"
                )
                if not getattr(single, "ok", False):
                    continue
            read = operations.get_labtalk_variable(target)
            safe = _models_mod._json_safe_value(getattr(read, "payload", {}).get("value"))
        except Exception:
            continue
        if isinstance(safe, float):
            values[key] = safe
    return values


def _read_fresh_template_filled_plot_colors(
    operations: object,
    graph_page: str,
    layer_indices: list[int],
) -> dict[tuple[int, int], tuple[str, dict[str, float]]]:
    """Capture fill colors set by a detached OTPU before style-snapshot writes.

    ``apply_style_snapshot`` writes ``set <plot> -c ...`` on every plot, which
    causes Origin to reset custom Fill Area Under Curve colors (``-pfb``) to
    ``-1`` (Auto/Black).  Reading the fresh template graph's own fill colors
    beforehand allows the replay to restore any fill color that the snapshot
    write clobbers without touching the reference OPJU.
    """

    if not all(
        callable(getattr(operations, attr, None))
        for attr in ("get_graph_plot_dataset_names", "run_labtalk", "get_labtalk_variable")
    ):
        return {}
    captured: dict[tuple[int, int], tuple[str, dict[str, float]]] = {}
    graph = quote_labtalk(graph_page)
    for layer_index in sorted(set(layer_indices)):
        names_result = operations.get_graph_plot_dataset_names(
            graph_page,
            layer_index=layer_index,
        )
        if not getattr(names_result, "ok", False):
            continue
        plot_names = [
            str(name)
            for name in list(getattr(names_result, "payload", {}).get("plot_dataset_names") or [])
            if str(name)
        ]
        if not plot_names:
            continue
        activated = operations.run_labtalk(f'win -a "{graph}"; layer -s {layer_index};')
        if not getattr(activated, "ok", False):
            continue
        for plot_index, plot_name in enumerate(plot_names, start=1):
            enabled = _read_plot_labtalk_options(
                operations,
                plot_name,
                (("fill_enabled", "-pf"),),
            ).get("fill_enabled")
            if enabled is None or enabled <= 0.5:
                continue
            colors = _read_plot_labtalk_options(
                operations,
                plot_name,
                _models_mod.TEMPLATE_PRESERVABLE_FILL_COLOR_OPTIONS,
            )
            if colors:
                captured[(layer_index, plot_index)] = (plot_name, colors)
    if layer_indices:
        operations.run_labtalk(f'win -a "{graph}"; layer -s 1;')
    return captured


def _build_clobbered_template_fill_contracts(
    operations: object,
    graph_page: str,
    pre_snapshot_fill_colors: dict[tuple[int, int], tuple[str, dict[str, float]]],
    *,
    explicit_plot_format_contracts: list[dict[str, object]],
) -> list[dict[str, object]]:
    """Build native plot-format contracts for OTPU fill colors reset by snapshot writes."""

    explicit_keys_by_target: dict[tuple[int, int], set[str]] = {}
    for contract in explicit_plot_format_contracts:
        try:
            target = (int(contract["layer_index"]), int(contract["plot_index"]))
        except (KeyError, TypeError, ValueError):
            continue
        explicit_keys_by_target.setdefault(target, set()).update(
            key for key in contract if key not in {"layer_index", "plot_index"}
        )

    restores: list[dict[str, object]] = []
    graph = quote_labtalk(graph_page)
    active_layer: int | None = None
    for (layer_index, plot_index), (plot_name, before_colors) in sorted(
        pre_snapshot_fill_colors.items()
    ):
        explicit_keys = explicit_keys_by_target.get((layer_index, plot_index), set())
        candidate_options = tuple(
            (key, option)
            for key, option in _models_mod.TEMPLATE_PRESERVABLE_FILL_COLOR_OPTIONS
            if key in before_colors and key not in explicit_keys and before_colors[key] >= 0.0
        )
        if not candidate_options:
            continue
        if active_layer != layer_index:
            operations.run_labtalk(f'win -a "{graph}"; layer -s {layer_index};')
            active_layer = layer_index
        after_colors = _read_plot_labtalk_options(operations, plot_name, candidate_options)
        clobbered: dict[str, float] = {}
        for key, _option in candidate_options:
            before_value = before_colors[key]
            after_value = after_colors.get(key)
            if after_value is None or not math.isclose(
                after_value,
                before_value,
                rel_tol=1e-12,
                abs_tol=1e-9,
            ):
                clobbered[key] = before_value
        if clobbered:
            restores.append(
                {
                    "layer_index": layer_index,
                    "plot_index": plot_index,
                    **clobbered,
                }
            )
    if active_layer is not None and active_layer != 1:
        operations.run_labtalk(f'win -a "{graph}"; layer -s 1;')
    return restores


def _replay_xrd_standard_card_annotations(
    operations: object,
    graph_name: str,
    annotation_contract: object,
) -> dict[str, object]:
    """Replay reviewed XRD reference-OPJU annotation objects from the binding contract.

    Formal XRD product routes use Origin's native linked legend on Layer 3 via
    ``apply_xrd_standard_card_annotations``.  Fixed-template same-data replay
    compares directly against the frozen ``reference_opju/XRD.opju`` whose top
    series row is a reviewed flat-capped ``Line`` + ``Text`` pair on Layer 1
    with Layer 2/3 legends hidden.
    """

    contract = annotation_contract if isinstance(annotation_contract, dict) else {}
    if not contract:
        return {"applied": False, "reason": "annotation_contract_missing"}
    if getattr(operations, "app", None) is None:
        return {"applied": False, "reason": "origin_app_unavailable"}

    hidden_layers: list[int] = []
    for value in list(contract.get("hide_layer_legends") or []):
        layer_index = _positive_int(value)
        if layer_index is None:
            continue
        if not _hide_layer_legend(operations, graph_name, layer_index):
            return {
                "applied": False,
                "reason": "layer_legend_hide_failed",
                "layer_index": layer_index,
            }
        hidden_layers.append(layer_index)

    top_series = contract.get("top_series")
    if not isinstance(top_series, dict):
        return {"applied": False, "reason": "top_series_contract_missing"}
    top_layer_index = _positive_int(top_series.get("layer_index"))
    line_contract = top_series.get("line")
    top_text_contract = top_series.get("text")
    if (
        top_layer_index is None
        or not isinstance(line_contract, dict)
        or not isinstance(top_text_contract, dict)
    ):
        return {"applied": False, "reason": "top_series_contract_invalid"}
    top_line = _create_replay_reviewed_line(
        operations,
        graph_name,
        top_layer_index,
        line_contract,
    )
    top_text = _create_reviewed_text(
        operations,
        graph_name,
        top_layer_index,
        top_text_contract,
    )

    reference_card = contract.get("reference_card")
    if not isinstance(reference_card, dict):
        return {"applied": False, "reason": "reference_card_contract_missing"}
    card_layer_index = _positive_int(reference_card.get("layer_index"))
    card_text_contract = reference_card.get("text")
    if card_layer_index is None or not isinstance(card_text_contract, dict):
        return {"applied": False, "reason": "reference_card_contract_invalid"}
    card_text = _create_reviewed_text(
        operations,
        graph_name,
        card_layer_index,
        card_text_contract,
    )

    refreshed = operations.run_labtalk(
        f'win -a "{quote_labtalk(graph_name)}"; layer -s 1; doc -uw;'
    )
    operations.run_labtalk(
        f'win -a "{quote_labtalk(graph_name)}"; draw -uwi;'
    )
    applied = bool(top_line and top_text and card_text and getattr(refreshed, "ok", False))
    return {
        "applied": applied,
        "method": "reviewed_binding_contract_graph_objects",
        "hidden_layer_legends": hidden_layers,
        "top_series_line": top_line,
        "top_series_text": top_text,
        "reference_card_text": card_text,
        "refresh_ok": bool(getattr(refreshed, "ok", False)),
    }


def _create_replay_reviewed_line(
    operations: object,
    graph_name: str,
    layer_index: int,
    contract: dict[str, object],
) -> bool:
    name = _safe_object_name(contract.get("name"))
    if not name:
        return False
    try:
        x1 = _finite_number(contract.get("x1"))
        y1 = _finite_number(contract.get("y1"))
        x2 = _finite_number(contract.get("x2"))
        y2 = _finite_number(contract.get("y2"))
    except (TypeError, ValueError):
        return False
    graph = quote_labtalk(graph_name)
    created = operations.run_labtalk(
        f'win -a "{graph}"; layer -s {int(layer_index)}; label -r {name}; '
        f'draw -n {name} -l {{{x1:g},{y1:g},{x2:g},{y2:g}}};'
    )
    if not getattr(created, "ok", False):
        return False
    layer = _graph_layer(operations, graph_name, layer_index)
    graph_object = _graph_object(layer, name)
    if graph_object is None:
        return False
    for prop, value in (
        ("color", _finite_number(contract.get("color"))),
        ("linewidth", _finite_number(contract.get("line_width"))),
        ("linetype", _finite_number(contract.get("line_type"))),
        ("arrowBeginShape", 1),
        ("arrowEndShape", 1),
        ("show", 1),
    ):
        try:
            graph_object.SetNumProp(prop, value)
        except Exception:
            pass
    operations.run_labtalk(
        f'win -a "{graph}"; layer -s {int(layer_index)}; '
        f"{name}.attach=2; {name}.x1={x1:.15g}; {name}.y1={y1:.15g}; "
        f"{name}.x2={x2:.15g}; {name}.y2={y2:.15g}; {name}.show=1;"
    )
    try:
        graph_object.Show = 1
    except Exception:
        return False
    return True


def _merge_replay_worksheet_column_record(
    existing: dict[str, object] | None,
    incoming: dict[str, object],
    *,
    sheet_index: int,
    column_index: int,
) -> dict[str, object]:
    """Merge plotted ranges that share a worksheet column without losing gaps.

    A reference graph can legitimately use a long source column for one plot and
    a shorter overlapping prefix (or another subrange) for a second plot.  The
    fresh replay needs one worksheet column containing the union of those
    ranges.  Values are checked exactly where the ranges overlap; rows between
    non-adjacent ranges remain missing values in the constructed worksheet.
    """
    incoming_from = int(incoming["row_from"])
    incoming_to = int(incoming["row_to"])
    incoming_values = [float(value) for value in list(incoming["values"])]
    incoming_masks = {
        int(row) for row in list(incoming.get("masked_rows") or [])
    }
    if any(row < incoming_from or row > incoming_to for row in incoming_masks):
        raise RuntimeError(
            f"Reference worksheet {sheet_index} column {column_index} has a mask outside its incoming row range."
        )
    if incoming_to - incoming_from + 1 != len(incoming_values):
        raise RuntimeError(
            f"Reference worksheet {sheet_index} column {column_index} has an invalid incoming row range."
        )
    if existing is None:
        return {
            "row_from": incoming_from,
            "row_to": incoming_to,
            "values": incoming_values,
            "masked_rows": sorted(incoming_masks),
            "_covered_rows": frozenset(range(incoming_from, incoming_to + 1)),
        }

    existing_from = int(existing["row_from"])
    existing_to = int(existing["row_to"])
    existing_values = [float(value) for value in list(existing["values"])]
    if existing_to - existing_from + 1 != len(existing_values):
        raise RuntimeError(
            f"Reference worksheet {sheet_index} column {column_index} has an invalid existing row range."
        )
    existing_covered_rows = set(
        existing.get("_covered_rows", range(existing_from, existing_to + 1))
    )
    covered_rows = set(existing_covered_rows)
    existing_masks = {
        int(row) for row in list(existing.get("masked_rows") or [])
    }
    merged_from = min(existing_from, incoming_from)
    merged_to = max(existing_to, incoming_to)
    merged_values = [math.nan] * (merged_to - merged_from + 1)

    for row in covered_rows:
        if existing_from <= row <= existing_to:
            merged_values[row - merged_from] = existing_values[row - existing_from]
    for offset, incoming_value in enumerate(incoming_values):
        row = incoming_from + offset
        slot = row - merged_from
        if row in covered_rows:
            existing_value = merged_values[slot]
            if not _replay_column_values_equal(existing_value, incoming_value):
                raise RuntimeError(
                    f"Reference plots disagree on worksheet {sheet_index} column {column_index} "
                    f"at row {row}: {existing_value!r} != {incoming_value!r}."
                )
        else:
            merged_values[slot] = incoming_value
            covered_rows.add(row)
    incoming_rows = set(range(incoming_from, incoming_to + 1))
    for row in existing_covered_rows & incoming_rows:
        if (row in existing_masks) != (row in incoming_masks):
            raise RuntimeError(
                f"Reference plots disagree on mask state for worksheet {sheet_index} "
                f"column {column_index} at row {row}."
            )
    return {
        "row_from": merged_from,
        "row_to": merged_to,
        "values": merged_values,
        "masked_rows": sorted(existing_masks | incoming_masks),
        "_covered_rows": frozenset(covered_rows),
    }


def _replay_column_values_equal(left: float, right: float) -> bool:
    return math.isnan(left) and math.isnan(right) or left == right


def _fresh_template_axis_title_gate(
    reference_style: object,
    candidate_style: object,
) -> dict[str, object]:
    reference_strings = dict(getattr(reference_style, "audit_string_values", {}) or {})
    candidate_strings = dict(getattr(candidate_style, "audit_string_values", {}) or {})
    reference_numeric = {
        **dict(getattr(reference_style, "layout_values", {}) or {}),
        **dict(getattr(reference_style, "audit_numeric_values", {}) or {}),
    }
    candidate_numeric = {
        **dict(getattr(candidate_style, "layout_values", {}) or {}),
        **dict(getattr(candidate_style, "audit_numeric_values", {}) or {}),
    }
    reference_x_text = str(reference_strings.get("xb.text$", ""))
    candidate_x_text = str(candidate_strings.get("xb.text$", ""))
    reference_y_text = str(reference_strings.get("yl.text$", ""))
    candidate_y_text = str(candidate_strings.get("yl.text$", ""))
    reference_x_normalized = reference_x_text.strip()
    candidate_x_normalized = candidate_x_text.strip()
    reference_y_normalized = reference_y_text.strip()
    candidate_y_normalized = candidate_y_text.strip()

    def _title_text_matches(
        reference_text: str,
        candidate_text: str,
        *,
        dynamic_expression: str,
    ) -> bool:
        # Origin expands %(?X)/%(?Y) when a template is saved and reopened.
        # The expansion is valid only for that exact reference expression;
        # static title text remains an exact (outer-whitespace-normalized)
        # contract.
        if reference_text == dynamic_expression:
            return bool(candidate_text)
        return candidate_text == reference_text

    def _title_rich_text_bold(text: str) -> bool:
        return "\\b(" in text

    gate: dict[str, object] = {
        "reference_x_text": reference_x_text,
        "candidate_x_text": candidate_x_text,
        "reference_y_text": reference_y_text,
        "candidate_y_text": candidate_y_text,
        "x_text_matches": _title_text_matches(
            reference_x_normalized,
            candidate_x_normalized,
            dynamic_expression="%(?X)",
        ),
        "y_text_matches": _title_text_matches(
            reference_y_normalized,
            candidate_y_normalized,
            dynamic_expression="%(?Y)",
        ),
        "x_title_numeric_bold_matches": candidate_numeric.get("xb.bold")
        == reference_numeric.get("xb.bold"),
        "y_title_numeric_bold_matches": candidate_numeric.get("yl.bold")
        == reference_numeric.get("yl.bold"),
        "x_title_rich_text_bold_matches": _title_rich_text_bold(
            candidate_x_normalized
        )
        == _title_rich_text_bold(reference_x_normalized),
        "y_title_rich_text_bold_matches": _title_rich_text_bold(
            candidate_y_normalized
        )
        == _title_rich_text_bold(reference_y_normalized),
        "x_size_matches": candidate_numeric.get("xb.fsize")
        == reference_numeric.get("xb.fsize"),
        "y_size_matches": candidate_numeric.get("yl.fsize")
        == reference_numeric.get("yl.fsize"),
        "x_tick_bold_matches": candidate_numeric.get("layer.x.label.bold")
        == reference_numeric.get("layer.x.label.bold"),
        "y_tick_bold_matches": candidate_numeric.get("layer.y.label.bold")
        == reference_numeric.get("layer.y.label.bold"),
    }
    gate["pass"] = all(
        value is True for key, value in gate.items() if key.endswith("_matches")
    )
    return gate


def _fresh_template_reference_axis_titles_bold(reference_style: object) -> bool:
    """Return whether the reference itself requires the bold-title policy.

    The generic conformance helper only knows how to require bold titles.  A
    fresh template replay must enable that requirement only when both
    reference titles are bold; equality of per-axis bold state is enforced by
    :func:`_fresh_template_axis_title_gate` for every reference template.
    """
    reference_strings = dict(getattr(reference_style, "audit_string_values", {}) or {})
    reference_numeric = {
        **dict(getattr(reference_style, "layout_values", {}) or {}),
        **dict(getattr(reference_style, "audit_numeric_values", {}) or {}),
    }
    return all(
        reference_numeric.get(numeric_field) == 1.0
        or "\\b(" in str(reference_strings.get(text_field, "")).strip()
        for numeric_field, text_field in (("xb.bold", "xb.text$"), ("yl.bold", "yl.text$"))
    )


def _write_fresh_template_replay_failure(
    product_dir: Path,
    base_result: dict[str, object],
    message: str,
) -> dict[str, object]:
    result = {
        **base_result,
        "status": "failed",
        "message": message,
        "automated_acceptance_passed": False,
    }
    (product_dir / "comparison.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return result


def _export_replay_graph(
    operations: object,
    source_opju: Path,
    graph_page: str,
    product_dir: Path,
    label: str,
    *,
    theme_path: Path | None = None,
) -> dict[str, object]:
    runtime_dir = Path(tempfile.mkdtemp(prefix=f"rdop_replay_{safe_origin_name(label, 'Replay')}_"))
    final_png = product_dir / f"{label}.png"
    final_tif = product_dir / f"{label}.tif"
    final_opju_name = f"{product_dir.name}.opju" if label == "project_asset" else f"{label}.opju"
    final_opju = product_dir / final_opju_name
    try:
        for target in (final_png, final_tif, final_opju):
            if target.exists():
                if not target.is_file():
                    return {"ok": False, "message": f"Replay output target is not a file: {target}"}
                target.unlink()
        runtime_opju = runtime_dir / f"{safe_origin_name(label, 'Replay')}{source_opju.suffix}"
        shutil.copy2(source_opju, runtime_opju)
        operations.new_project()
        loaded = operations.load_project(runtime_opju)
        if not getattr(loaded, "ok", False):
            return {"ok": False, "message": getattr(loaded, "message", "Origin project load failed")}
        pages_result = operations.list_worksheets()
        graph_pages = [
            str(page["name"])
            for page in getattr(pages_result, "payload", {}).get("pages", [])
            if isinstance(page, dict) and page.get("type") == "graph"
        ]
        if graph_page not in graph_pages:
            return {
                "ok": False,
                "message": f"Requested graph page does not exist: {graph_page}",
                "requested_graph_page": graph_page,
                "exported_graph_page": "",
                "graph_pages": graph_pages,
                "theme_path": str(theme_path) if theme_path else "",
            }
        graph_name = graph_page
        if theme_path is not None:
            applied = operations.apply_graph_theme(graph_name, theme_path)
            if not getattr(applied, "ok", False):
                return {
                    "ok": False,
                    "message": getattr(applied, "message", "Origin graph theme apply failed"),
                    "requested_graph_page": graph_page,
                    "exported_graph_page": graph_name,
                    "graph_pages": graph_pages,
                    "theme_path": str(theme_path),
                }
        runtime_png = runtime_dir / f"{label}.png"
        runtime_tif = runtime_dir / f"{label}.tif"
        png = operations.export_graph(graph_name, runtime_png, "png", dpi=600)
        tif = _export_replay_tif_with_physical_validation(
            operations,
            graph_name,
            runtime_tif,
            dpi=600,
        )
        export_message = f"{getattr(png, 'message', '')}; {tif.get('message', '')}".strip("; ")
        if not getattr(png, "ok", False) or not bool(tif.get("ok")):
            return {
                "ok": False,
                "message": export_message or "Origin replay graph export failed",
                "requested_graph_page": graph_page,
                "exported_graph_page": graph_name,
                "graph_pages": graph_pages,
                "theme_path": str(theme_path) if theme_path else "",
            }
        missing_runtime = [path for path in (runtime_png, runtime_tif, runtime_opju) if not path.is_file() or path.stat().st_size == 0]
        if missing_runtime:
            return {
                "ok": False,
                "message": "Replay export did not produce nonempty runtime artifacts: " + ", ".join(path.name for path in missing_runtime),
                "requested_graph_page": graph_page,
                "exported_graph_page": graph_name,
                "graph_pages": graph_pages,
                "theme_path": str(theme_path) if theme_path else "",
            }
        shutil.copy2(runtime_png, final_png)
        shutil.copy2(runtime_tif, final_tif)
        shutil.copy2(runtime_opju, final_opju)
        artifacts_ok = all(path.is_file() and path.stat().st_size > 0 for path in (final_png, final_tif, final_opju))
        return {
            "ok": artifacts_ok,
            "message": export_message,
            "requested_graph_page": graph_page,
            "exported_graph_page": graph_name,
            "graph_pages": graph_pages,
            "theme_path": str(theme_path) if theme_path else "",
            "opju": str(final_opju),
            "opju_size": final_opju.stat().st_size if final_opju.exists() else 0,
            "png": str(final_png),
            "png_size": final_png.stat().st_size if final_png.exists() else 0,
            "tif": str(final_tif),
            "tif_size": final_tif.stat().st_size if final_tif.exists() else 0,
            "tif_resolution_evidence": tif.get("evidence", {}),
        }
    finally:
        shutil.rmtree(runtime_dir, ignore_errors=True)


def _export_replay_tif_with_physical_validation(
    operations: object,
    graph_name: str,
    target: Path,
    *,
    dpi: int,
) -> dict[str, object]:
    activated = operations.run_labtalk(f'win -a "{quote_labtalk(graph_name)}";')
    if not getattr(activated, "ok", False):
        return {"ok": False, "message": f"Could not activate replay graph {graph_name!r} before TIFF export."}
    dimensions: dict[str, float] = {}
    for name in ("page.width", "page.height"):
        result = operations.get_labtalk_variable(name)
        if not getattr(result, "ok", False):
            return {"ok": False, "message": f"Could not read {name} from replay graph {graph_name!r}."}
        try:
            value = float(getattr(result, "payload", {}).get("value"))
        except (TypeError, ValueError, OverflowError):
            return {"ok": False, "message": f"Replay graph returned an invalid {name} value."}
        if not math.isfinite(value) or value <= 0:
            return {"ok": False, "message": f"Replay graph returned a non-positive {name} value."}
        dimensions[name] = value
    expected_width, _expected_height = expected_raster_pixels(
        dimensions["page.width"],
        dimensions["page.height"],
        dpi=dpi,
    )
    reset_identity = getattr(operations, "reset_project_identity_for_export", None)
    if not callable(reset_identity):
        return {
            "ok": False,
            "message": "Origin project identity reset is unavailable before replay TIFF export.",
        }
    try:
        identity = reset_identity()
    except Exception:
        return {
            "ok": False,
            "message": "Origin project identity reset failed before replay TIFF export.",
        }
    if not getattr(identity, "ok", False):
        return {
            "ok": False,
            "message": "Origin project identity verification failed before replay TIFF export.",
        }
    reactivated = operations.run_labtalk(f'win -a "{quote_labtalk(graph_name)}";')
    if not getattr(reactivated, "ok", False):
        return {
            "ok": False,
            "message": f"Could not reactivate replay graph {graph_name!r} after project identity reset.",
        }
    exported = operations.export_graph(
        graph_name,
        target,
        "tif",
        dpi=dpi,
        pixel_width=expected_width,
    )
    if not getattr(exported, "ok", False):
        return {"ok": False, "message": getattr(exported, "message", "Origin replay TIFF export failed")}
    try:
        evidence = validate_tif_physical_resolution(
            target,
            page_width_origin_units=dimensions["page.width"],
            page_height_origin_units=dimensions["page.height"],
            dpi=dpi,
        ).as_dict()
    except Exception as exc:
        return {"ok": False, "message": scrub_output_text(str(exc))}
    evidence["path"] = target.name
    return {
        "ok": True,
        "message": "Origin replay TIFF passed physical-resolution validation.",
        "evidence": evidence,
    }


def _compare_replay_pngs(source_png: Path, asset_png: Path, product_dir: Path) -> dict[str, object]:
    from PIL import Image, ImageChops, ImageStat

    with Image.open(source_png) as source_image, Image.open(asset_png) as asset_image:
        source = source_image.convert("RGBA")
        asset = asset_image.convert("RGBA")
    if source.size != asset.size:
        return {
            "image_size": list(source.size),
            "asset_image_size": list(asset.size),
            "same_size": False,
            "changed_pixels": None,
            "exact_pixel_match": False,
            "rms": math.inf,
            "diff_bbox": "size_mismatch",
        }
    diff = ImageChops.difference(source, asset)
    stat = ImageStat.Stat(diff)
    rms = math.sqrt(sum(value * value for value in stat.rms))
    # Pillow's RGBA ``getbbox()`` can return ``None`` when RGB channels differ
    # but the alpha-difference band is entirely zero.  Collapse all decoded
    # channels into one non-zero mask so opaque color changes cannot be
    # misclassified as an exact match.
    diff_bands = diff.split()
    change_mask = diff_bands[0]
    for band in diff_bands[1:]:
        change_mask = ImageChops.lighter(change_mask, band)
    bbox = change_mask.getbbox()
    changed_pixels = 0 if bbox is None else sum(change_mask.histogram()[1:])
    side_by_side = product_dir / "side_by_side.png"
    side = Image.new("RGBA", (source.width * 2, source.height), "white")
    side.paste(source, (0, 0))
    side.paste(asset, (source.width, 0))
    side.save(side_by_side)
    return {
        "image_size": list(source.size),
        "asset_image_size": list(asset.size),
        "same_size": True,
        "changed_pixels": changed_pixels,
        "rms": float(rms),
        "diff_bbox": list(bbox) if bbox else None,
        "exact_pixel_match": bbox is None and rms == 0.0,
        "side_by_side_png": str(side_by_side),
    }


def _write_replay_summary(output_dir: Path, summary: dict[str, object]) -> None:
    summary_json = output_dir / "summary.json"
    summary_json.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    rows = summary.get("items") if isinstance(summary.get("items"), list) else []
    summary_csv = output_dir / "summary.csv"
    with summary_csv.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["product_key", "data_type", "status", "graph_page", "rms", "exact_pixel_match", "message"],
        )
        writer.writeheader()
        for row in rows:
            if not isinstance(row, dict):
                continue
            comparison = row.get("comparison") if isinstance(row.get("comparison"), dict) else {}
            writer.writerow(
                {
                    "product_key": row.get("product_key", ""),
                    "data_type": row.get("data_type", ""),
                    "status": row.get("status", ""),
                    "graph_page": row.get("graph_page", ""),
                    "rms": comparison.get("rms", ""),
                    "exact_pixel_match": comparison.get("exact_pixel_match", ""),
                    "message": row.get("message", ""),
                }
            )
