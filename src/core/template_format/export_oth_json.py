from __future__ import annotations

from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
import shutil
import tempfile

from src.core import origin_style_assets as _origin_style_assets_mod
from src.core import template_numeric as _template_numeric_mod
from src.core import template_product_builder as _template_product_builder_mod
from src.core.file_utils import file_sha256
from src.core.origin_runtime import copy_runtime_artifact as _copy_runtime_artifact
from src.core.origin_runtime import neutral_origin_runtime_root as _neutral_origin_runtime_root
from src.core.output_sanitizer import scrub_output_text
from src.core.template_format import axis_ranges
from src.core.template_format import conformance as _conformance_mod
from src.core.template_format import legends_styles
from src.core.template_format import objects_io
from src.core.template_format import oth_json_product_policies as _product_policies
from src.core.template_format.oth_json_product_policies import _plan_failure
from src.core.template_format import spectroscopy_policies
from src.core.template_format import xps_policies
from src.core.template_format import xrd_policies
from src.core.template_format import user_style_overrides
from src.core.template_inputs import invalidate_processed_table
from src.core.template_numeric import _paired_numeric_row_bounds
from src.core.template_product_builder import _strict_style_readback
from src.core.template_product_builder import _style_snapshot_axis_title_bold_required
from src.core.template_product_builder import is_template_xrd_reference_stick_header
from src.core.template_product_builder import template_plot_type_for_header
from src.core.template_product_common import ProductContext
from src.core.template_product_common import _product_output_path
from src.core.template_style_validation import _validate_adaptive_eis_reopened_plot_styles
from src.core.template_style_validation import _validate_adaptive_epr_reopened_plot_styles
from src.core.template_style_validation import _validate_adaptive_reopened_plot_style_cycle
from src.core.template_style_validation import _validate_adaptive_xps_in_situ_reopened_plot_styles
from src.core.template_style_validation import _validate_adaptive_xps_non_in_situ_reopened_plot_styles
from src.origin import conformance as _origin_conformance_mod
from src.origin import operations as _origin_operations_mod
from src.origin import style_mimic as _origin_style_mimic_mod
from src.origin.operations import quote_labtalk
from src.origin.user_style import ResolvedPlotStyle
from src.processors.base import safe_name


def _prepare_saved_theme_sources(
    operations: object,
    product: ProductContext,
    plan: object,
    headers: list[str],
    rows: list[list[object]],
    *,
    selected_oth_json: bool,
) -> tuple[dict[str, object], dict[str, object] | None]:
    plot_pairs = objects_io._processed_csv_plot_pairs(product, headers)
    if not plot_pairs:
        return {}, _plan_failure(plan, "processed CSV does not contain plottable column pairs")
    xrd_adaptive_source_validation: dict[str, object] = {
        "ok": True,
        "status": "not_required",
    }
    if selected_oth_json and product.product_key == "XRD":
        xrd_adaptive_source_validation = xrd_policies._validate_adaptive_xrd_standard_card_headers(
            headers,
            plot_pairs,
        )
        if not xrd_adaptive_source_validation.get("ok"):
            return {}, _plan_failure(
                plan,
                str(xrd_adaptive_source_validation.get("message")),
                adaptive_xrd_source_validation=xrd_adaptive_source_validation,
            )
    operations.new_project()
    adaptive_epr_processing: dict[str, object] = {
        "ok": True,
        "status": "not_required",
    }
    if selected_oth_json and product.product_key == "EPR":
        adaptive_epr_processing = _template_product_builder_mod._prepare_template_epr_origin_processed_workbook(
            operations,
            product,
        )
        if not adaptive_epr_processing.get("ok"):
            return {}, _plan_failure(
                plan,
                str(adaptive_epr_processing.get("message") or "Adaptive EPR Origin preprocessing failed."),
                adaptive_epr_processing=adaptive_epr_processing,
            )
        invalidate_processed_table(product.processed_data)
        try:
            headers, rows = objects_io._read_processed_csv(product.processed_data)
        except (OSError, ValueError) as exc:
            return {}, _plan_failure(
                plan,
                f"Adaptive EPR processed CSV could not be read: {exc}",
                adaptive_epr_processing=adaptive_epr_processing,
            )
        plot_pairs = objects_io._processed_csv_plot_pairs(product, headers)
        if not plot_pairs:
            return {}, _plan_failure(
                plan,
                "Adaptive EPR Origin preprocessing produced no valid shared-X curves.",
                adaptive_epr_processing=adaptive_epr_processing,
            )
        reset_after_processing = operations.new_project()
        if not getattr(reset_after_processing, "ok", False):
            return {}, _plan_failure(
                plan,
                getattr(
                    reset_after_processing,
                    "message",
                    "Origin reset after adaptive EPR preprocessing failed",
                ),
                adaptive_epr_processing=adaptive_epr_processing,
            )
    adaptive_xps_workbooks: dict[str, object] = {
        "ok": True,
        "status": "not_required",
    }
    if selected_oth_json and product.product_key == "XPS_in_situ":
        adaptive_xps_workbooks = xps_policies._populate_adaptive_xps_in_situ_workbooks(
            operations,
            headers,
            rows,
        )
        if not adaptive_xps_workbooks.get("ok"):
            return {}, _plan_failure(
                plan,
                str(adaptive_xps_workbooks.get("message") or "Adaptive XPS native workbook preparation failed."),
                adaptive_xps_workbooks=adaptive_xps_workbooks,
            )
        book_name = str(adaptive_xps_workbooks["book_name"])
    else:
        imported = operations.import_csv_to_worksheet(
            product.processed_data,
            book_name=f"{product.slug}_data",
        )
        if not getattr(imported, "ok", False):
            return {}, _plan_failure(plan, getattr(imported, "message", "CSV import failed"))
        book_name = str(imported.payload["book_name"])
    raman_stack_layout: dict[str, object] = {"applied": False, "reason": "not_required_for_product"}
    if selected_oth_json and product.product_key == "Raman":
        raman_stack_layout = spectroscopy_policies._raman_adaptive_stack_layout(rows, plot_pairs)
        if not raman_stack_layout.get("applied"):
            return {}, _plan_failure(
                plan,
                "Adaptive Raman spectra have no points inside the reviewed Raman shift window.",
                raman_stack_layout=raman_stack_layout,
            )
        display_rows = spectroscopy_policies._raman_adaptive_display_rows(rows, plot_pairs, raman_stack_layout)
        shifted_columns = {
            y_col - 1: [row[y_col - 1] if y_col - 1 < len(row) else None for row in display_rows]
            for (_x_col, y_col), shift in zip(plot_pairs, raman_stack_layout["series_vertical_shift"])
            if shift
        }
        if shifted_columns:
            written = operations.replace_template_worksheet_columns({book_name: {"Sheet1": shifted_columns}})
            if not getattr(written, "ok", False):
                return {}, _plan_failure(
                    plan,
                    getattr(written, "message", "Adaptive Raman stacked worksheet write failed."),
                    raman_stack_layout=raman_stack_layout,
                )
        # As on the fixed route, the worksheet holds the plotted (shifted)
        # intensities and every later check compares against them; the
        # processed CSV keeps the raw values.
        rows = display_rows
    adaptive_plot_bounds: dict[tuple[int, int], tuple[int, int]] = {}
    if selected_oth_json and product.product_key in {
        "BET",
        "EIS",
        "EPR",
        "PL",
        "Raman",
        "UV-vis DRS",
        "Tauc",
        "XPS_in_situ",
        "XPS_non_in_situ",
    }:
        for x_col, y_col in plot_pairs:
            bounds = _paired_numeric_row_bounds(rows, x_col - 1, y_col - 1)
            if bounds is None or (product.product_key != "PL" and bounds[0] != 1):
                return {}, _plan_failure(
                    plan,
                    f"Adaptive {product.product_key} requires one contiguous finite X/Y run "
                    "per spectrum followed only by blank tail rows.",
                )
            adaptive_plot_bounds[(x_col, y_col)] = bounds
    mott_mask_policy = (
        legends_styles._apply_mott_schottky_source_masks(
            operations,
            book_name,
            rows,
            plot_pairs,
        )
        if product.product_key == "Mott-Schottky"
        else {"applied": False, "reason": "not_required_for_product"}
    )
    if product.product_key == "Mott-Schottky" and not mott_mask_policy.get("applied"):
        return {}, _plan_failure(
            plan,
            "Mott-Schottky native worksheet mask policy failed.",
            mott_schottky_mask_policy=mott_mask_policy,
        )
    origin_plot_sources = (
        [dict(value) for value in adaptive_xps_workbooks.get("plot_sources", []) if isinstance(value, dict)]
        if selected_oth_json and product.product_key == "XPS_in_situ"
        else [
            {
                "book_name": book_name,
                "sheet_name": "Sheet1",
                "x_col": x_col,
                "y_col": y_col,
                "row_from": adaptive_plot_bounds.get((x_col, y_col), (0, 0))[0],
                "row_to": adaptive_plot_bounds.get((x_col, y_col), (0, 0))[1],
            }
            for x_col, y_col in plot_pairs
        ]
    )
    if len(origin_plot_sources) != len(plot_pairs):
        return {}, _plan_failure(plan, "Origin plot-source topology does not match current processed X/Y pairs.")
    return {
        "headers": headers,
        "rows": rows,
        "plot_pairs": plot_pairs,
        "origin_plot_sources": origin_plot_sources,
        "mott_mask_policy": mott_mask_policy,
        "raman_stack_layout": raman_stack_layout,
        "adaptive_epr_processing": adaptive_epr_processing,
        "adaptive_xps_workbooks": adaptive_xps_workbooks,
        "xrd_adaptive_source_validation": xrd_adaptive_source_validation,
    }, None


def _build_and_theme_saved_graph(
    operations: object,
    product: ProductContext,
    style: ResolvedPlotStyle,
    plan: object,
    runtime_theme: Path,
    headers: list[str],
    plot_pairs: list[tuple[int, int]],
    origin_plot_sources: list[dict[str, object]],
) -> tuple[str, dict[str, object] | None]:
    graph_name = safe_name(product.slug)[:24] or "TemplateGraph"
    first_source = origin_plot_sources[0]
    first_header = headers[plot_pairs[0][1] - 1] if plot_pairs[0][1] - 1 < len(headers) else ""
    first_row_kwargs = (
        {
            "row_from": int(first_source["row_from"]),
            "row_to": int(first_source["row_to"]),
        }
        if int(first_source.get("row_from") or 0) > 0
        else {}
    )
    created = operations.create_graph(
        graph_name,
        str(first_source["book_name"]),
        str(first_source["sheet_name"]),
        int(first_source["x_col"]),
        int(first_source["y_col"]),
        plot_type=template_plot_type_for_header(product.product_key, str(first_header), product.plot_type),
        **first_row_kwargs,
    )
    if not getattr(created, "ok", False):
        return "", _plan_failure(plan, getattr(created, "message", "graph creation failed"))
    graph_name = str(created.payload.get("graph_name") or graph_name)
    if product.product_key == "Mott-Schottky":
        mask_display = operations.run_labtalk(f'win -a "{quote_labtalk(graph_name)}"; page.mask=0;')
        if not getattr(mask_display, "ok", False):
            return "", _plan_failure(plan, "Mott-Schottky masked-point display policy failed.")
    for (x_col, y_col), origin_source in zip(plot_pairs[1:], origin_plot_sources[1:]):
        header = headers[y_col - 1] if y_col - 1 < len(headers) else ""
        row_kwargs = (
            {
                "row_from": int(origin_source["row_from"]),
                "row_to": int(origin_source["row_to"]),
            }
            if int(origin_source.get("row_from") or 0) > 0
            else {}
        )
        added = operations.add_plot_to_graph(
            graph_name,
            str(origin_source["book_name"]),
            str(origin_source["sheet_name"]),
            int(origin_source["x_col"]),
            int(origin_source["y_col"]),
            plot_type=template_plot_type_for_header(product.product_key, str(header), product.plot_type),
            **row_kwargs,
        )
        if not getattr(added, "ok", False):
            return "", _plan_failure(plan, getattr(added, "message", f"plot add failed for columns {x_col}/{y_col}"))
    applied = operations.apply_graph_theme(graph_name, runtime_theme)
    if not getattr(applied, "ok", False):
        return "", _plan_failure(plan, getattr(applied, "message", "format theme apply failed"))
    operations.set_axis_labels(graph_name, product.x_label, product.y_label, "")
    objects_io._apply_template_base_global_policies(operations, graph_name, product, style)
    return graph_name, None


def _apply_saved_theme_policies_and_legend(
    operations: object,
    product: ProductContext,
    style: ResolvedPlotStyle,
    plan: object,
    theme_path: Path,
    graph_name: str,
    headers: list[str],
    rows: list[list[object]],
    plot_pairs: list[tuple[int, int]],
    mott_mask_policy: dict[str, object],
    external_reference_preview: dict[str, object],
    *,
    style_snapshot_path: str | Path | None,
    data_snapshot_path: str | Path | None,
    style_execution_decision: dict[str, object] | None,
    selected_oth_json: bool,
) -> tuple[dict[str, object], dict[str, object] | None]:
    data_axis_policy = (
        {"applied": False, "reason": "deferred_until_saved_snapshots_are_applied"}
        if product.product_key in {"EIS", "EPR", "PL", "photocurrent", "UV-vis DRS", "Tauc", "XPS_non_in_situ", "XRD", "Mott-Schottky"}
        else axis_ranges._apply_embedded_snapshot_data_axis_range(operations, graph_name, product)
    )
    saved_style_snapshot = objects_io._load_saved_style_snapshot(theme_path, explicit_path=style_snapshot_path)
    saved_data_snapshot = objects_io._load_saved_data_snapshot(theme_path, explicit_path=data_snapshot_path)
    if selected_oth_json and product.product_key == "photocurrent":
        photocurrent_source_axis_titles = spectroscopy_policies._validate_photocurrent_axis_titles(
            saved_style_snapshot,
            headers,
        )
        if not photocurrent_source_axis_titles.get("ok"):
            return {}, _plan_failure(
                plan,
                str(photocurrent_source_axis_titles["message"]),
                photocurrent_axis_titles=photocurrent_source_axis_titles,
            )
    adaptive_cardinality = bool((style_execution_decision or {}).get("adaptive_series_cardinality"))
    adaptive_uvvis = bool(selected_oth_json and product.product_key in {"UV-vis DRS", "Tauc"})
    adaptive_xrd = bool(selected_oth_json and product.product_key == "XRD")
    adaptive_epr = bool(selected_oth_json and product.product_key == "EPR")
    adaptive_eis = bool(selected_oth_json and product.product_key == "EIS")
    adaptive_snapshot_style_applied = bool(
        selected_oth_json
        and saved_style_snapshot
        and _origin_style_mimic_mod.apply_style_snapshot(
            operations,
            graph_name,
            saved_style_snapshot,
            apply_default_font=False,
            apply_axis_titles=True,
            preserve_custom_rgb=product.product_key in {"EIS", "Mott-Schottky", "EPR", "PL"},
        )
    )
    plot_sequence = (
        {"applied": False, "reason": "adaptive_xrd_semantic_styles_replace_fixed_plot_sequence"}
        if adaptive_xrd or adaptive_eis
        else _apply_external_reference_plot_sequence(
            operations,
            graph_name,
            saved_style_snapshot
            or (
                external_reference_preview.get("style_snapshot")
                if isinstance(external_reference_preview, dict)
                else {}
            ),
            product=product,
        )
    )
    adaptive_plot_style_policy = (
        xrd_policies._apply_adaptive_xrd_standard_card_plot_styles(operations, graph_name, headers)
        if adaptive_xrd
        else legends_styles._apply_adaptive_oth_json_plot_styles(
            operations,
            graph_name,
            saved_data_snapshot,
            cycle_styles=adaptive_cardinality or adaptive_uvvis or adaptive_eis,
            preserve_custom_rgb=product.product_key in {"EIS", "Mott-Schottky", "XPS_non_in_situ", "EPR", "PL"},
            product_key=product.product_key,
        )
        if selected_oth_json
        else {"applied": False, "reason": "not_oth_json_mode"}
    )
    if (
        selected_oth_json
        and product.product_key in {"EIS", "EPR", "PL", "XPS_in_situ", "XPS_non_in_situ"}
        and not adaptive_plot_style_policy.get("applied")
    ):
        return {}, _plan_failure(
            plan,
            f"Adaptive {product.product_key} per-plot native style restoration failed.",
            adaptive_plot_style_policy=adaptive_plot_style_policy,
        )
    reviewed_plot_policy = (
        {"applied": False, "reason": "adaptive_route_uses_all_current_plots"}
        if adaptive_cardinality or adaptive_uvvis or adaptive_xrd or adaptive_epr or adaptive_eis
        else legends_styles._apply_reviewed_template_plot_policy(
            operations,
            graph_name,
            product,
            saved_style_snapshot,
            style,
            data_snapshot=saved_data_snapshot,
        )
    )
    ctx = _product_policies.PolicyContext(
        operations=operations,
        product=product,
        style=style,
        plan=plan,
        graph_name=graph_name,
        rows=rows,
        plot_pairs=plot_pairs,
        saved_style_snapshot=saved_style_snapshot,
        saved_data_snapshot=saved_data_snapshot,
    )
    if adaptive_xrd:
        data_axis_policy, failure = _product_policies.apply_adaptive_xrd_axis_and_titles(ctx)
        if failure is not None:
            return {}, failure
    mott_guide_snapshot = saved_style_snapshot
    if product.product_key == "Mott-Schottky" and selected_oth_json:
        data_axis_policy, mott_guide_snapshot, failure = _product_policies.apply_mott_data_axis_range(ctx)
        if failure is not None:
            return {}, failure
    adaptive_mott_guide_policy = {"applied": False, "reason": "not_required_for_product_or_cardinality"}
    if selected_oth_json and product.product_key == "Mott-Schottky" and adaptive_cardinality:
        adaptive_mott_guide_policy, failure = _product_policies.apply_mott_candidate_guides(ctx, mott_guide_snapshot)
        if failure is not None:
            return {}, failure
    product_legend_policy = (
        _product_policies.ADAPTIVE_LEGEND_POLICIES.get(product.product_key) if selected_oth_json else None
    )
    if product_legend_policy is not None:
        data_axis_policy, legend_policy, failure = product_legend_policy(ctx, data_axis_policy)
        if failure is not None:
            return {}, failure
    elif adaptive_cardinality or adaptive_uvvis:
        legend_policy = legends_styles._apply_adaptive_dynamic_legend_policy(
            operations, graph_name, product, style, saved_style_snapshot,
        )
    else:
        legend_policy = legends_styles._apply_cached_style_rich_text_policies(
            operations, graph_name, product, style, snapshot=saved_style_snapshot,
        )
    uvvis_guide_policy: dict[str, object] = {"applied": False, "reason": "not_required_for_product"}
    uvvis_axis_title_policy: dict[str, object] = {"applied": False, "reason": "not_required_for_product"}
    if adaptive_uvvis:
        data_axis_policy, uvvis_axis_title_policy, uvvis_guide_policy, failure = (
            _product_policies.apply_uvvis_axis_titles_and_guides(ctx)
        )
        if failure is not None:
            return {}, failure
    legend_policy["adaptive_plot_style"] = adaptive_plot_style_policy
    legend_policy["adaptive_style_snapshot"] = {
        "loaded": bool(saved_style_snapshot),
        "applied": adaptive_snapshot_style_applied,
        "apply_default_font": False,
        "apply_axis_titles": True,
    }
    legend_policy["reviewed_template_plot_policy"] = reviewed_plot_policy
    legend_policy["mott_schottky_mask_policy"] = mott_mask_policy
    legend_policy["adaptive_mott_schottky_candidate_guides"] = adaptive_mott_guide_policy
    legend_policy["tauc_reference_guide_policy"] = uvvis_guide_policy
    legend_policy["final_reviewed_legend"] = (
        {"applied": False, "reason": "adaptive_oth_json_legend_already_finalized"}
        if selected_oth_json and product.product_key in {"BET", "EIS", "EPR", "FTIR", "PL", "Raman", "photocurrent", "UV-vis DRS", "Tauc", "XRD"}
        else {"applied": False, "reason": "adaptive_cardinality_uses_dynamic_current_legend"}
        if adaptive_cardinality or adaptive_uvvis or adaptive_xrd
        else legends_styles._finalize_reviewed_template_legend(
            operations, graph_name, product, saved_style_snapshot, style,
        )
    )
    render_refresh = objects_io._refresh_graph_for_export(operations, graph_name)
    legend_layout = legends_styles._place_native_legend(
        operations,
        graph_name,
        product,
        zero_based_column_plot=len(plot_pairs) if adaptive_xrd else None,
    )
    if not getattr(legend_layout, "ok", False):
        return {}, _plan_failure(
            plan,
            getattr(legend_layout, "message", "native legend layout failed"),
            native_legend_layout=getattr(legend_layout, "payload", {}),
        )
    widened = (getattr(legend_layout, "payload", {}) or {}).get("axes_widened_for_legend")
    if widened:
        # The axes now differ from the reviewed ones; audit them as current-data ranges.
        data_axis_policy = {**data_axis_policy, "range_changed": True, "widened_for_legend": widened}
    return {
        "saved_style_snapshot": saved_style_snapshot,
        "saved_data_snapshot": saved_data_snapshot,
        "data_axis_policy": data_axis_policy,
        "legend_policy": legend_policy,
        "plot_sequence": plot_sequence,
        "render_refresh": render_refresh,
        "adaptive_snapshot_style_applied": adaptive_snapshot_style_applied,
        "adaptive_plot_style_policy": adaptive_plot_style_policy,
        "uvvis_axis_title_policy": uvvis_axis_title_policy,
        "adaptive_xrd": adaptive_xrd,
        "adaptive_epr": adaptive_epr,
        "adaptive_eis": adaptive_eis,
    }, None


def _not_required() -> dict[str, object]:
    return {"ok": True, "status": "not_required"}


def _save_reopen_and_audit_saved_graph(
    operations: object,
    product: ProductContext,
    style: ResolvedPlotStyle,
    plan: object,
    runtime_origin: Path,
    graph_name: str,
    headers: list[str],
    rows: list[list[object]],
    plot_pairs: list[tuple[int, int]],
    external_reference_preview: dict[str, object],
    policy_state: dict[str, object],
    *,
    style_execution_decision: dict[str, object] | None,
    selected_oth_json: bool,
) -> tuple[dict[str, object], dict[str, object] | None]:
    reopened, failure = _save_and_reopen_saved_graph(operations, product, plan, runtime_origin, graph_name)
    if failure is not None:
        return {}, failure
    reopened_graph = reopened["reopened_graph"]
    product_style = reopened["product_style"]
    saved_style_snapshot = policy_state["saved_style_snapshot"]
    saved_data_snapshot = policy_state["saved_data_snapshot"]
    data_axis_policy = policy_state["data_axis_policy"]
    adaptive_eis = bool(policy_state["adaptive_eis"])

    checks: dict[str, object] = {}
    for phase in (
        _validate_reopened_xrd_and_tauc,
        _validate_reopened_current_data,
        _validate_reopened_plot_styles,
    ):
        failure = phase(
            operations, product, plan, reopened_graph, product_style, rows, plot_pairs, policy_state, checks,
            selected_oth_json=selected_oth_json,
        )
        if failure is not None:
            return {}, failure
    titles, failure = _validate_reopened_axis_titles(
        operations, product, plan, reopened_graph, product_style, reopened["snapshot"], headers, data_axis_policy,
        selected_oth_json=selected_oth_json,
    )
    if failure is not None:
        return {}, failure
    product_style = titles["product_style"]
    strict_readback = _strict_style_readback(product_style)
    audit, failure = _audit_adaptive_conformance(
        product,
        style,
        plan,
        plot_pairs,
        product_style,
        titles["snapshot"],
        external_reference_preview,
        saved_style_snapshot,
        saved_data_snapshot,
        data_axis_policy,
        checks["current_data_validation"],
        style_execution_decision=style_execution_decision,
        selected_oth_json=selected_oth_json,
        adaptive_eis=adaptive_eis,
    )
    if failure is not None:
        return {}, failure
    return {
        "reopened_graph": reopened_graph,
        "product_style": product_style,
        "strict_readback": strict_readback,
        "reference_style_snapshot": audit["reference_style_snapshot"],
        "conformance": audit["conformance"],
        "adaptive_validation": audit["adaptive_validation"],
        "adaptive_xps_plot_style_validation": checks["adaptive_xps_plot_style_validation"],
        "adaptive_eis_plot_style_validation": checks["adaptive_eis_plot_style_validation"],
        "adaptive_eis_legend_validation": checks["adaptive_eis_legend_validation"],
        "adaptive_epr_plot_style_validation": checks["adaptive_epr_plot_style_validation"],
        "adaptive_pl_plot_style_validation": checks["adaptive_pl_plot_style_validation"],
        "adaptive_epr_direct_label_validation": checks["adaptive_epr_direct_label_validation"],
        "adaptive_epr_axis_validation": checks["adaptive_epr_axis_validation"],
        "adaptive_xrd_plot_style_validation": checks["adaptive_xrd_plot_style_validation"],
        "adaptive_xrd_axis_title_validation": checks["adaptive_xrd_axis_title_validation"],
        "bet_axis_titles": titles["bet_axis_titles"],
        "photocurrent_axis_titles": titles["photocurrent_axis_titles"],
        "current_data_snapshot": checks["current_data_snapshot"],
        "current_data_validation": checks["current_data_validation"],
        "tauc_guide_cleanup_validation": checks["tauc_guide_cleanup_validation"],
    }, None


def _save_and_reopen_saved_graph(
    operations: object,
    product: ProductContext,
    plan: object,
    runtime_origin: Path,
    graph_name: str,
) -> tuple[dict[str, object], dict[str, object] | None]:
    """Save, reload into a fresh project, find the graph page and read its style back."""
    saved = operations.save_project(runtime_origin)
    if not getattr(saved, "ok", False):
        return {}, _plan_failure(plan, getattr(saved, "message", "project save failed"))
    reset = operations.new_project()
    if not getattr(reset, "ok", False):
        return {}, _plan_failure(plan, getattr(reset, "message", "new project before saved product reload failed"))
    loaded = operations.load_project(runtime_origin)
    if not getattr(loaded, "ok", False):
        return {}, _plan_failure(
            plan,
            scrub_output_text(getattr(loaded, "message", "saved product reload failed"), output_root=product.type_root.parent),
        )
    pages_result = operations.list_worksheets()
    if not getattr(pages_result, "ok", False):
        return {}, _plan_failure(plan, getattr(pages_result, "message", "saved product page listing failed"))
    pages = getattr(pages_result, "payload", {}).get("pages", [])
    if not isinstance(pages, list):
        return {}, _plan_failure(plan, "Saved product page listing returned an invalid payload.")
    graph_pages = [
        str(item["name"])
        for item in pages
        if isinstance(item, dict) and item.get("type") == "graph" and str(item.get("name") or "").strip()
    ]
    matching_graph_pages = [page_name for page_name in graph_pages if page_name == graph_name]
    if len(matching_graph_pages) != 1:
        reason = "missing" if not matching_graph_pages else "ambiguous"
        return {}, _plan_failure(
            plan,
            f"Expected saved graph page {graph_name!r} was {reason} after project reload.",
            expected_graph_page=graph_name,
            available_graph_pages=graph_pages,
        )
    reopened_graph = matching_graph_pages[0]
    try:
        snapshot = _origin_style_mimic_mod.read_graph_style_snapshot(
            operations,
            reopened_graph,
            source_label=product.origin_file.name,
            graph_pages=graph_pages,
            prefer_custom_rgb=product.product_key in {"EIS", "Mott-Schottky", "EPR"},
        )
        product_style = snapshot.to_dict()
    except Exception as exc:
        return {}, _plan_failure(
            plan,
            "Saved product style readback failed after project reload: "
            + scrub_output_text(exc, output_root=product.type_root.parent),
            expected_graph_page=graph_name,
            available_graph_pages=graph_pages,
        )
    if str(product_style.get("status") or "") != "extracted" or str(product_style.get("graph_page") or "") != reopened_graph:
        return {}, _plan_failure(
            plan,
            "Saved product style readback did not confirm the reopened graph page.",
            expected_graph_page=graph_name,
            available_graph_pages=graph_pages,
            product_style=product_style,
        )
    return {"reopened_graph": reopened_graph, "snapshot": snapshot, "product_style": product_style}, None


def _validate_reopened_xrd_and_tauc(
    operations: object,
    product: ProductContext,
    plan: object,
    reopened_graph: str,
    product_style: dict[str, object],
    rows: list[list[object]],
    plot_pairs: list[tuple[int, int]],
    policy_state: dict[str, object],
    checks: dict[str, object],
    *,
    selected_oth_json: bool,
) -> dict[str, object] | None:
    checks["adaptive_xrd_plot_style_validation"] = _not_required()
    checks["adaptive_xrd_axis_title_validation"] = _not_required()
    if bool(policy_state["adaptive_xrd"]):
        axis_titles = xrd_policies._validate_xrd_axis_title_page_bounds(product_style)
        checks["adaptive_xrd_axis_title_validation"] = axis_titles
        if not axis_titles.get("ok"):
            return _plan_failure(
                plan,
                "Adaptive XRD axis titles moved outside the page after save/reopen.",
                adaptive_xrd_axis_title_validation=axis_titles,
            )
        plot_styles = xrd_policies._validate_adaptive_xrd_plot_styles(operations, reopened_graph, len(plot_pairs))
        checks["adaptive_xrd_plot_style_validation"] = plot_styles
        if not plot_styles.get("ok"):
            return _plan_failure(
                plan,
                "Adaptive XRD native line/card styles changed after save/reopen.",
                adaptive_xrd_plot_style_validation=plot_styles,
            )
    checks["tauc_guide_cleanup_validation"] = _not_required()
    if selected_oth_json and product.product_key == "Tauc":
        cleanup = spectroscopy_policies._validate_tauc_reference_guides_removed(operations, reopened_graph, product_style)
        checks["tauc_guide_cleanup_validation"] = cleanup
        if not cleanup.get("ok"):
            return _plan_failure(
                plan,
                "Adaptive Tauc reference guides remained after save/reopen.",
                product_style=product_style,
                tauc_guide_cleanup_validation=cleanup,
            )
    return None


_CURRENT_DATA_CHECKED_PRODUCTS = {
    "BET", "EIS", "EPR", "PL", "Raman", "photocurrent", "Mott-Schottky",
    "UV-vis DRS", "Tauc", "XPS_in_situ", "XPS_non_in_situ", "XRD",
}


def _validate_reopened_current_data(
    operations: object,
    product: ProductContext,
    plan: object,
    reopened_graph: str,
    product_style: dict[str, object],
    rows: list[list[object]],
    plot_pairs: list[tuple[int, int]],
    policy_state: dict[str, object],
    checks: dict[str, object],
    *,
    selected_oth_json: bool,
) -> dict[str, object] | None:
    """The reopened graph must plot exactly the current processed CSV."""
    checks["current_data_snapshot"] = {}
    checks["current_data_validation"] = _not_required()
    if not (selected_oth_json and product.product_key in _CURRENT_DATA_CHECKED_PRODUCTS):
        return None
    current_data_snapshot = _origin_style_assets_mod.read_graph_data_snapshot(
        operations,
        reopened_graph,
        source_label=product.origin_file.name,
        prefer_custom_rgb=product.product_key in {"EIS", "Mott-Schottky", "EPR"},
    )
    checks["current_data_snapshot"] = current_data_snapshot
    validation_ranges = _conformance_mod._adaptive_photocurrent_validation_ranges(
        rows,
        plot_pairs,
        mask_negative_x=product.product_key == "Mott-Schottky",
        shared_x_variable_y=product.product_key == "PL",
    )
    if len(validation_ranges) != len(plot_pairs):
        return _plan_failure(
            plan,
            f"Adaptive {product.product_key} processed CSV does not contain strict "
            "contiguous finite X/Y runs for every plotted pair.",
            current_data_snapshot=current_data_snapshot,
        )
    current_data_validation = _template_numeric_mod._validate_verified_current_data(
        product.product_key, rows, validation_ranges, current_data_snapshot,
    )
    checks["current_data_validation"] = current_data_validation
    if not current_data_validation.get("ok"):
        return _plan_failure(
            plan,
            str(
                current_data_validation.get("message")
                or f"Adaptive {product.product_key} reopened graph data did not match the current CSV."
            ),
            current_data_snapshot=current_data_snapshot,
            current_data_validation=current_data_validation,
        )
    return None


def _validate_reopened_plot_styles(
    operations: object,
    product: ProductContext,
    plan: object,
    reopened_graph: str,
    product_style: dict[str, object],
    rows: list[list[object]],
    plot_pairs: list[tuple[int, int]],
    policy_state: dict[str, object],
    checks: dict[str, object],
    *,
    selected_oth_json: bool,
) -> dict[str, object] | None:
    """Per-product native plot style, legend and label checks after reopen."""
    saved_style_snapshot = policy_state["saved_style_snapshot"]
    saved_data_snapshot = policy_state["saved_data_snapshot"]
    current_data_snapshot = checks["current_data_snapshot"]
    expected_plot_count = len(plot_pairs)

    def checked(key: str, result: dict[str, object], default_message: str) -> dict[str, object] | None:
        checks[key] = result
        if result.get("ok"):
            return None
        return _plan_failure(plan, str(result.get("message") or default_message), **{key: result})

    checks["adaptive_xps_plot_style_validation"] = _not_required()
    if selected_oth_json and product.product_key in {"XPS_in_situ", "XPS_non_in_situ"}:
        validator = (
            _validate_adaptive_xps_in_situ_reopened_plot_styles
            if product.product_key == "XPS_in_situ"
            else _validate_adaptive_xps_non_in_situ_reopened_plot_styles
        )
        failure = checked(
            "adaptive_xps_plot_style_validation",
            validator(saved_data_snapshot, current_data_snapshot, expected_plot_count=expected_plot_count),
            "Adaptive XPS plot styles differ from the reviewed role cycle.",
        )
        if failure is not None:
            return failure
    for key in (
        "adaptive_epr_plot_style_validation",
        "adaptive_pl_plot_style_validation",
        "adaptive_eis_plot_style_validation",
        "adaptive_eis_legend_validation",
        "adaptive_epr_direct_label_validation",
        "adaptive_epr_axis_validation",
    ):
        checks[key] = _not_required()
    if selected_oth_json and product.product_key == "PL":
        failure = checked(
            "adaptive_pl_plot_style_validation",
            _validate_adaptive_reopened_plot_style_cycle(
                saved_data_snapshot,
                current_data_snapshot,
                product_key="PL",
                reference_plot_count=3,
                expected_plot_count=expected_plot_count,
            ),
            "Adaptive PL native plot styles changed after save/reopen.",
        )
        if failure is not None:
            return failure
    if bool(policy_state["adaptive_eis"]):
        failure = checked(
            "adaptive_eis_plot_style_validation",
            _validate_adaptive_eis_reopened_plot_styles(
                saved_data_snapshot, current_data_snapshot, expected_plot_count=expected_plot_count,
            ),
            "Adaptive EIS native plot styles changed after save/reopen.",
        ) or checked(
            "adaptive_eis_legend_validation",
            legends_styles._validate_reopened_adaptive_eis_legend(
                operations,
                reopened_graph,
                [str(value).strip() for value in product.legend_entries if str(value).strip()],
            ),
            "Adaptive EIS native legend changed after save/reopen.",
        )
        if failure is not None:
            return failure
    if bool(policy_state["adaptive_epr"]):
        failure = checked(
            "adaptive_epr_plot_style_validation",
            _validate_adaptive_epr_reopened_plot_styles(
                saved_data_snapshot, current_data_snapshot, expected_plot_count=expected_plot_count,
            ),
            "Adaptive EPR native plot styles changed after save/reopen.",
        ) or checked(
            "adaptive_epr_direct_label_validation",
            axis_ranges._validate_adaptive_epr_direct_labels(operations, reopened_graph, product, product_style),
            "Adaptive EPR native direct labels changed after save/reopen.",
        ) or checked(
            "adaptive_epr_axis_validation",
            axis_ranges._validate_adaptive_epr_axis_bounds(product_style, rows, plot_pairs, saved_style_snapshot),
            "Adaptive EPR current data are clipped after save/reopen.",
        )
        if failure is not None:
            return failure
    return None


def _validate_reopened_axis_titles(
    operations: object,
    product: ProductContext,
    plan: object,
    reopened_graph: str,
    product_style: dict[str, object],
    snapshot: object,
    headers: list[str],
    data_axis_policy: dict[str, object],
    *,
    selected_oth_json: bool,
) -> tuple[dict[str, object], dict[str, object] | None]:
    """BET and photocurrent axis titles; a rescaled BET graph reads its Y title from the overlay."""
    bet_product_axis_titles: dict[str, object] | None = None
    if selected_oth_json and product.product_key == "BET":
        bet_y_title_overlay = spectroscopy_policies._read_adaptive_bet_y_title_overlay(operations, reopened_graph)
        if data_axis_policy.get("range_changed"):
            if not bet_y_title_overlay.get("ok"):
                return {}, _plan_failure(
                    plan,
                    str(bet_y_title_overlay.get("message") or "Adaptive BET Y-axis title overlay validation failed after reopen."),
                    product_style=product_style,
                    bet_y_title_overlay=bet_y_title_overlay,
                )
            product_style = spectroscopy_policies._effective_bet_style_with_y_title_overlay(
                product_style, bet_y_title_overlay,
            )
            snapshot = replace(
                snapshot,
                layout_values=dict(product_style.get("layout_values") or {}),
                audit_numeric_values=dict(product_style.get("audit_numeric_values") or {}),
                audit_string_values=dict(product_style.get("audit_string_values") or {}),
            )
        bet_product_axis_titles = spectroscopy_policies._validate_bet_axis_titles(product_style, headers)
        bet_product_axis_titles["y_title_overlay"] = bet_y_title_overlay
        if not bet_product_axis_titles.get("ok"):
            return {}, _plan_failure(
                plan,
                str(bet_product_axis_titles["message"]),
                product_style=product_style,
                bet_axis_titles=bet_product_axis_titles,
            )
    photocurrent_product_axis_titles: dict[str, object] | None = None
    if selected_oth_json and product.product_key == "photocurrent":
        photocurrent_product_axis_titles = spectroscopy_policies._validate_photocurrent_axis_titles(
            product_style, headers,
        )
        if not photocurrent_product_axis_titles.get("ok"):
            return {}, _plan_failure(
                plan,
                str(photocurrent_product_axis_titles["message"]),
                product_style=product_style,
                photocurrent_axis_titles=photocurrent_product_axis_titles,
            )
    return {
        "product_style": product_style,
        "snapshot": snapshot,
        "bet_axis_titles": bet_product_axis_titles,
        "photocurrent_axis_titles": photocurrent_product_axis_titles,
    }, None


def _audit_adaptive_conformance(
    product: ProductContext,
    style: ResolvedPlotStyle,
    plan: object,
    plot_pairs: list[tuple[int, int]],
    product_style: dict[str, object],
    snapshot: object,
    external_reference_preview: dict[str, object],
    saved_style_snapshot: dict[str, object] | None,
    saved_data_snapshot: dict[str, object] | None,
    data_axis_policy: dict[str, object],
    current_data_validation: dict[str, object],
    *,
    style_execution_decision: dict[str, object] | None,
    selected_oth_json: bool,
    adaptive_eis: bool,
) -> tuple[dict[str, object], dict[str, object] | None]:
    """Compare the reopened style with the independent (or saved) reference."""
    independent_style_snapshot = (
        external_reference_preview.get("style_snapshot")
        if isinstance(external_reference_preview.get("style_snapshot"), dict)
        else {}
    )
    reference_style_snapshot = (
        independent_style_snapshot
        if str(independent_style_snapshot.get("status") or "") == "extracted"
        else saved_style_snapshot
    )
    conformance_reference = _product_policies.adaptive_conformance_reference(
        product.product_key,
        selected_oth_json=selected_oth_json,
        adaptive_eis=adaptive_eis,
        reference_style_snapshot=reference_style_snapshot,
        saved_data_snapshot=saved_data_snapshot,
        plot_count=len(plot_pairs),
        product_style=product_style,
        data_range_changed=bool(data_axis_policy.get("range_changed")),
    )
    conformance = _origin_conformance_mod.compare_style_snapshots(
        conformance_reference,
        snapshot,
        required_line_width_pt=_conformance_mod._verified_otpu_required_line_width_pt(product.product_key, style),
        require_axis_title_bold=_style_snapshot_axis_title_bold_required(reference_style_snapshot),
    ).to_dict()
    adaptive_validation = _conformance_mod._adaptive_oth_json_readback_validation(
        product,
        plot_pairs,
        product_style,
        style_execution_decision,
        conformance,
        current_data_validation=current_data_validation,
    )
    if not adaptive_validation.get("ok"):
        return {}, _plan_failure(
            plan,
            str(adaptive_validation.get("message") or "Adaptive OTH+JSON readback validation failed."),
            product_style=product_style,
            conformance=conformance,
            adaptive_oth_json_validation=adaptive_validation,
        )
    if adaptive_validation.get("series_cardinality_relaxed"):
        conformance = _conformance_mod._adaptive_series_count_conformance(conformance, adaptive_validation)
    if selected_oth_json and str(conformance.get("status") or "").casefold() == "fail":
        return {}, _plan_failure(
            plan,
            "Adaptive OTH+JSON style conformance retained a hard failure "
            "after the permitted series-cardinality differences were removed.",
            product_style=product_style,
            conformance=conformance,
            adaptive_oth_json_validation=adaptive_validation,
        )
    conformance["reference_source"] = (
        external_reference_preview.get("reference_kind")
        if reference_style_snapshot is independent_style_snapshot
        else "saved_style_snapshot"
    )
    return {
        "reference_style_snapshot": reference_style_snapshot,
        "conformance": conformance,
        "adaptive_validation": adaptive_validation,
    }, None


def _export_and_copy_saved_theme_artifacts(
    operations: object,
    product: ProductContext,
    style: ResolvedPlotStyle,
    plan: object,
    reopened_graph: str,
    runtime_origin: Path,
    runtime_reference_png: Path,
    runtime_png: Path,
    runtime_tif: Path,
) -> tuple[dict[str, object], dict[str, object] | None]:
    png = operations.export_graph(reopened_graph, runtime_png, "png", dpi=style.export_dpi)
    tif = _template_product_builder_mod._export_native_tif_with_physical_validation(
        operations,
        reopened_graph,
        runtime_tif,
        dpi=style.export_dpi,
    )
    metadata_warnings = [
        warning
        for warning in (objects_io._strip_raster_metadata(runtime_png, dpi=style.export_dpi),)
        if warning
    ]
    missing = [path for path in (runtime_origin, runtime_png, runtime_tif) if not path.exists() or path.stat().st_size == 0]
    if missing:
        return {}, _plan_failure(plan, "missing artifacts: " + "; ".join(path.name for path in missing))
    if not getattr(png, "ok", False) or not bool(tif.get("ok")):
        return {}, _plan_failure(
            plan,
            scrub_output_text(
                f"{getattr(png, 'message', '')}; {tif.get('message', '')}",
                output_root=product.type_root.parent,
            ),
        )
    operations.new_project()
    _copy_runtime_artifact(runtime_origin, product.origin_file)
    if runtime_reference_png.exists():
        _copy_runtime_artifact(runtime_reference_png, product.reference_preview_png)
    _copy_runtime_artifact(runtime_png, product.preview_png)
    _copy_runtime_artifact(runtime_tif, product.figure_tif)
    return {"tif": tif, "metadata_warnings": metadata_warnings}, None


def _export_saved_format_theme_product_with_origin(
    operations: object,
    product: ProductContext,
    style: ResolvedPlotStyle,
    plan: object,
    *,
    project_reference_opju: Path | None = None,
    project_reference_graph: str = "",
    require_project_reference: bool = False,
    runtime_dir: Path | None = None,
    style_snapshot_path: str | Path | None = None,
    data_snapshot_path: str | Path | None = None,
    style_execution_decision: dict[str, object] | None = None,
) -> dict[str, object]:
    # The reviewed template is reproduced and audited with the baseline style;
    # the user's explicit overrides are applied and verified afterwards.
    user_style, style = style, style.template_baseline()
    theme_path = Path(str(getattr(plan, "style_package_path", "") or ""))
    if not theme_path.is_file():
        return _plan_failure(plan, f"Saved Origin format theme not found: {theme_path}")
    headers, rows = objects_io._read_processed_csv(product.processed_data)
    if len(headers) < 2:
        return _plan_failure(plan, "processed CSV must contain at least one X column and one Y column")
    runtime_context = (
        nullcontext(str(runtime_dir))
        if runtime_dir is not None
        else tempfile.TemporaryDirectory(
            prefix="rdop_origin_",
            dir=_neutral_origin_runtime_root(),
            ignore_cleanup_errors=True,
        )
    )
    selected_oth_json = str((style_execution_decision or {}).get("selected_mode") or "") == "oth-json"
    with runtime_context as runtime_text:
        runtime = Path(runtime_text)
        runtime_theme = runtime / theme_path.name
        shutil.copy2(theme_path, runtime_theme)
        runtime_origin = runtime / product.origin_file.name
        runtime_reference_png = runtime / product.reference_preview_png.name
        runtime_png = runtime / product.preview_png.name
        runtime_tif = runtime / product.figure_tif.name

        external_reference_preview = _export_external_reference_preview_if_requested(
            operations,
            product,
            runtime,
            runtime_reference_png,
            style,
            project_reference_opju=project_reference_opju,
            project_reference_graph=project_reference_graph,
        )
        if not external_reference_preview.get("ok", True):
            return _plan_failure(
                plan,
                str(external_reference_preview.get("message") or "external reference preview export failed"),
                external_reference_preview=external_reference_preview,
            )
        if require_project_reference and external_reference_preview.get("reference_kind") != "project_local_reference_opju":
            return _plan_failure(
                plan,
                "Asset-only export requires an independently loaded project-local reference OPJU preview.",
                external_reference_preview=external_reference_preview,
                asset_only=True,
            )

        prepared, failure = _prepare_saved_theme_sources(
            operations,
            product,
            plan,
            headers,
            rows,
            selected_oth_json=selected_oth_json,
        )
        if failure is not None:
            return failure
        headers = prepared["headers"]
        rows = prepared["rows"]
        plot_pairs = prepared["plot_pairs"]

        graph_name, failure = _build_and_theme_saved_graph(
            operations,
            product,
            style,
            plan,
            runtime_theme,
            headers,
            plot_pairs,
            prepared["origin_plot_sources"],
        )
        if failure is not None:
            return failure

        policy_state, failure = _apply_saved_theme_policies_and_legend(
            operations,
            product,
            style,
            plan,
            theme_path,
            graph_name,
            headers,
            rows,
            plot_pairs,
            prepared["mott_mask_policy"],
            external_reference_preview,
            style_snapshot_path=style_snapshot_path,
            data_snapshot_path=data_snapshot_path,
            style_execution_decision=style_execution_decision,
            selected_oth_json=selected_oth_json,
        )
        if failure is not None:
            return failure

        audit_state, failure = _save_reopen_and_audit_saved_graph(
            operations,
            product,
            style,
            plan,
            runtime_origin,
            graph_name,
            headers,
            rows,
            plot_pairs,
            external_reference_preview,
            policy_state,
            style_execution_decision=style_execution_decision,
            selected_oth_json=selected_oth_json,
        )
        if failure is not None:
            return failure

        user_style_record, user_style_failure = user_style_overrides.apply_and_verify_user_style_overrides(
            operations,
            product,
            user_style,
            graph_name=audit_state["reopened_graph"],
            runtime_origin=runtime_origin,
            sample_plot_limit=len(plot_pairs),
        )
        if user_style_failure:
            return _plan_failure(plan, user_style_failure, user_style_overrides=user_style_record)

        artifact_state, failure = _export_and_copy_saved_theme_artifacts(
            operations,
            product,
            style,
            plan,
            audit_state["reopened_graph"],
            runtime_origin,
            runtime_reference_png,
            runtime_png,
            runtime_tif,
        )
        if failure is not None:
            return failure

    missing = [path for path in (product.origin_file, product.preview_png, product.figure_tif) if not path.exists() or path.stat().st_size == 0]
    if missing:
        return _plan_failure(
            plan,
            "missing copied artifacts: " + "; ".join(_product_output_path(product.type_root.parent, path) for path in missing),
        )
    tif = artifact_state["tif"]
    metadata_warnings = artifact_state["metadata_warnings"]
    validation_fields = {
        "adaptive_oth_json_validation": audit_state["adaptive_validation"],
        "adaptive_xps_plot_style_validation": audit_state["adaptive_xps_plot_style_validation"],
        "adaptive_eis_plot_style_validation": audit_state["adaptive_eis_plot_style_validation"],
        "adaptive_eis_legend_validation": audit_state["adaptive_eis_legend_validation"],
        "adaptive_epr_processing": prepared["adaptive_epr_processing"],
        "adaptive_epr_plot_style_validation": audit_state["adaptive_epr_plot_style_validation"],
        "adaptive_pl_plot_style_validation": audit_state["adaptive_pl_plot_style_validation"],
        "adaptive_epr_direct_label_validation": audit_state["adaptive_epr_direct_label_validation"],
        "adaptive_epr_axis_validation": audit_state["adaptive_epr_axis_validation"],
        "adaptive_xrd_plot_style_validation": audit_state["adaptive_xrd_plot_style_validation"],
        "adaptive_xrd_axis_title_validation": audit_state["adaptive_xrd_axis_title_validation"],
        "adaptive_xps_workbooks": prepared["adaptive_xps_workbooks"],
        "adaptive_xrd_source_validation": prepared["xrd_adaptive_source_validation"],
        "bet_axis_titles": audit_state["bet_axis_titles"],
        "photocurrent_axis_titles": audit_state["photocurrent_axis_titles"],
        "current_data_validation": audit_state["current_data_validation"],
    }
    return {
        "ok": True,
        "message": "Origin saved format-theme export succeeded after save/reopen/readback.",
        "template_format_plan": plan.to_dict(),
        "origin_processing": {
            "required": True,
            "applied": True,
            "method": "saved_format_theme_apply",
            "processing_location": "Origin clean target graph with project-local .oth format theme applied",
            "style_package_path": _product_output_path(product.type_root.parent, theme_path),
            "graph_page": audit_state["reopened_graph"],
            "neutral_runtime": True,
            "raster_metadata_stripped": not metadata_warnings,
            "metadata_warnings": metadata_warnings,
            "tif_resolution_evidence": tif.get("evidence", {}),
            "axis_range_policy": policy_state["data_axis_policy"],
            "uvvis_axis_title_policy": policy_state["uvvis_axis_title_policy"],
            "legend_policy": policy_state["legend_policy"],
            "render_refresh": policy_state["render_refresh"],
            "tauc_guide_cleanup_validation": audit_state["tauc_guide_cleanup_validation"],
            "adaptive_json_assets": {
                "style_snapshot_loaded": bool(policy_state["saved_style_snapshot"]),
                "style_snapshot_applied": policy_state["adaptive_snapshot_style_applied"],
                "data_snapshot_loaded": bool(policy_state["saved_data_snapshot"]),
                "data_snapshot_applied": bool(
                    selected_oth_json and policy_state["adaptive_plot_style_policy"].get("applied")
                ),
            },
            "reference_opju_loaded": False if selected_oth_json else None,
            "reference_opju_used_as_product_base": False,
            **validation_fields,
            **({"user_style_overrides": user_style_record} if user_style_record.get("requested") else {}),
        },
        "external_reference_preview": external_reference_preview,
        "external_reference_plot_sequence": policy_state["plot_sequence"],
        "saved_style_snapshot": {"loaded": bool(policy_state["saved_style_snapshot"])},
        "exemplar_style": audit_state["reference_style_snapshot"],
        "product_style": audit_state["product_style"],
        "strict_style_readback": audit_state["strict_readback"],
        "conformance": audit_state["conformance"],
        "current_data_snapshot": audit_state["current_data_snapshot"],
        "xps_component_fill": objects_io._saved_format_theme_xps_fill_intent(product),
        "reopened_graph": audit_state["reopened_graph"],
        "tif_resolution_evidence": tif.get("evidence", {}),
        "line_width_policy_pt": _conformance_mod._verified_otpu_required_line_width_pt(product.product_key, style),
        "axis_title_bold_policy": style.font_bold,
        **validation_fields,
    }


def _export_external_reference_preview_if_requested(
    operations: object,
    product: ProductContext,
    runtime: Path,
    runtime_reference_png: Path,
    style: ResolvedPlotStyle,
    *,
    project_reference_opju: Path | None = None,
    project_reference_graph: str = "",
) -> dict[str, object]:
    source = product.external_reference_opju
    graph_name = str(product.external_reference_graph or "").strip()
    external_selected = source is not None or bool(graph_name)
    if external_selected and (source is None or not graph_name):
        return {
            "requested": True,
            "ok": False,
            "message": "External reference selection is incomplete; both OPJU and graph page are required.",
            "reference_kind": "external_reference_opju",
        }
    if external_selected:
        reference_kind = "external_reference_opju"
        reference_source = product.external_reference_source
    else:
        source = project_reference_opju
        graph_name = str(project_reference_graph or "").strip()
        reference_kind = "project_local_reference_opju"
        reference_source = "project_origin_style_asset"
    if source is None or not graph_name:
        return {"requested": False, "ok": True, "message": "No independent reference OPJU was selected."}
    if not source.is_file():
        return {
            "requested": True,
            "ok": False,
            "message": f"Independent reference OPJU missing: {source}",
            "source_opju": _product_output_path(product.type_root.parent, source),
            "graph_page": graph_name,
            "reference_kind": reference_kind,
        }
    source_hash_before = file_sha256(source)
    runtime_reference_opju = runtime / f"independent_reference{source.suffix.casefold()}"
    shutil.copy2(source, runtime_reference_opju)
    try:
        runtime_reference_opju.chmod(0o444)
    except OSError as exc:
        return {
            "requested": True,
            "ok": False,
            "message": f"Could not make the isolated reference OPJU copy read-only: {exc}",
            "source_opju": _product_output_path(product.type_root.parent, source),
            "graph_page": graph_name,
            "reference_kind": reference_kind,
        }
    operations.new_project()
    loaded = operations.load_project(runtime_reference_opju)
    if not getattr(loaded, "ok", False):
        return {
            "requested": True,
            "ok": False,
            "message": scrub_output_text(
                getattr(loaded, "message", "independent reference OPJU load failed"),
                output_root=product.type_root.parent,
            ),
            "source_opju": _product_output_path(product.type_root.parent, source),
            "graph_page": graph_name,
            "reference_kind": reference_kind,
        }
    pages_result = operations.list_worksheets()
    if not getattr(pages_result, "ok", False):
        return {
            "requested": True,
            "ok": False,
            "message": "Could not enumerate graph pages in the independent reference OPJU.",
            "source_opju": _product_output_path(product.type_root.parent, source),
            "graph_page": graph_name,
            "reference_kind": reference_kind,
        }
    available_graph_pages = [
        str(page.get("name"))
        for page in getattr(pages_result, "payload", {}).get("pages", [])
        if isinstance(page, dict) and page.get("type") == "graph"
    ]
    if graph_name not in available_graph_pages:
        return {
            "requested": True,
            "ok": False,
            "message": f"Requested independent reference graph page does not exist: {graph_name}",
            "source_opju": _product_output_path(product.type_root.parent, source),
            "graph_page": graph_name,
            "available_graph_pages": available_graph_pages,
            "reference_kind": reference_kind,
        }
    exported = operations.export_graph(graph_name, runtime_reference_png, "png", dpi=style.export_dpi)
    snapshot_payload: dict[str, object] = {}
    try:
        snapshot_payload = _origin_style_mimic_mod.read_graph_style_snapshot(
            operations,
            graph_name,
            source_label=source.name,
            prefer_custom_rgb=product.product_key == "Mott-Schottky",
        ).to_dict()
    except Exception as exc:
        snapshot_payload = {"status": "readback_failed", "message": str(exc)}
    metadata_warning = objects_io._strip_raster_metadata(runtime_reference_png, dpi=style.export_dpi) if runtime_reference_png.exists() else ""
    if not getattr(exported, "ok", False) or not runtime_reference_png.exists() or runtime_reference_png.stat().st_size == 0:
        return {
            "requested": True,
            "ok": False,
            "message": scrub_output_text(
                getattr(exported, "message", "independent reference graph export failed"),
                output_root=product.type_root.parent,
            ),
            "source_opju": _product_output_path(product.type_root.parent, source),
            "graph_page": graph_name,
            "reference_kind": reference_kind,
        }
    if file_sha256(source) != source_hash_before:
        return {
            "requested": True,
            "ok": False,
            "message": "Independent reference source changed during isolated preview export.",
            "source_opju": _product_output_path(product.type_root.parent, source),
            "graph_page": graph_name,
            "reference_kind": reference_kind,
        }
    return {
        "requested": True,
        "ok": True,
        "source_opju": _product_output_path(product.type_root.parent, source),
        "graph_page": graph_name,
        "source": reference_source,
        "reference_kind": reference_kind,
        "read_only_runtime_copy": True,
        "runtime_copy_write_protected": True,
        "used_as_product_base": False,
        "source_sha256": source_hash_before,
        "preview_png": _product_output_path(product.type_root.parent, product.reference_preview_png),
        "style_snapshot": snapshot_payload,
        "raster_metadata_stripped": not metadata_warning,
        "metadata_warning": metadata_warning,
    }


def _apply_external_reference_plot_sequence(
    operations: object,
    graph_name: str,
    snapshot: object,
    *,
    product: ProductContext | None = None,
) -> dict[str, object]:
    if not isinstance(snapshot, dict):
        return {"applied": False, "reason": "missing external reference style snapshot"}
    colors = [objects_io._to_int(value) for value in snapshot.get("plot_colors", []) if objects_io._to_int(value) is not None]
    if not colors:
        return {"applied": False, "reason": "external reference style snapshot has no plot colors"}
    plot_names = operations._plot_names(graph_name) if hasattr(operations, "_plot_names") else []
    if not plot_names:
        return {"applied": False, "reason": "target graph has no readable plots"}
    skipped_reference_plots: list[int] = []
    plotted_headers: list[tuple[int, str]] = []
    if product is not None and product.product_key == "XRD":
        try:
            headers, _rows = objects_io._read_processed_csv(product.processed_data)
        except Exception:
            headers = []
        plotted_headers = objects_io._xrd_plotted_y_headers(product, headers)
        skipped_reference_plots = [
            index
            for index, (_csv_index, header) in enumerate(plotted_headers, start=1)
            if is_template_xrd_reference_stick_header(str(header))
        ]
    operations.run_labtalk(f'win -a "{quote_labtalk(graph_name)}";')
    applied: list[dict[str, object]] = []
    sample_color_sequence = xrd_policies._xrd_standard_card_sample_color_sequence(colors) if skipped_reference_plots else ()
    for index, plot_name in enumerate(plot_names, start=1):
        if index in skipped_reference_plots:
            continue
        if sample_color_sequence and index <= len(sample_color_sequence):
            color = sample_color_sequence[index - 1]
        else:
            color = colors[(index - 1) % len(colors)]
        operations.run_labtalk(f"set {plot_name} -c {color};")
        operations.run_labtalk(f"set {plot_name} -cl {color};")
        applied.append({"plot": plot_name, "color": color})
    return {
        "applied": True,
        "colors": colors,
        "sample_color_sequence": list(sample_color_sequence),
        "target_plots": len(plot_names),
        "applied_plots": applied,
        "skipped_reference_plot_indices": skipped_reference_plots,
    }
