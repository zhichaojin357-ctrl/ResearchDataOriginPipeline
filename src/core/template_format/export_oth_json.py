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
from src.core.template_format import axis_ranges
from src.core.template_format import conformance as _conformance_mod
from src.core.template_format import legends_styles
from src.core.template_format import objects_io
from src.core.template_format import spectroscopy_policies
from src.core.template_format import xps_policies
from src.core.template_format import xrd_policies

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
    theme_path = Path(str(getattr(plan, "style_package_path", "") or ""))
    if not theme_path.is_file():
        return {"ok": False, "message": f"Saved Origin format theme not found: {theme_path}", "template_format_plan": plan.to_dict()}
    headers, rows = objects_io._read_processed_csv(product.processed_data)
    if len(headers) < 2:
        return {"ok": False, "message": "processed CSV must contain at least one X column and one Y column", "template_format_plan": plan.to_dict()}
    runtime_context = (
        nullcontext(str(runtime_dir))
        if runtime_dir is not None
        else tempfile.TemporaryDirectory(
            prefix="rdop_origin_",
            dir=_neutral_origin_runtime_root(),
            ignore_cleanup_errors=True,
        )
    )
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
            return {
                "ok": False,
                "message": str(external_reference_preview.get("message") or "external reference preview export failed"),
                "template_format_plan": plan.to_dict(),
                "external_reference_preview": external_reference_preview,
            }
        if require_project_reference and external_reference_preview.get("reference_kind") != "project_local_reference_opju":
            return {
                "ok": False,
                "message": "Asset-only export requires an independently loaded project-local reference OPJU preview.",
                "template_format_plan": plan.to_dict(),
                "external_reference_preview": external_reference_preview,
                "asset_only": True,
            }

        plot_pairs = objects_io._processed_csv_plot_pairs(product, headers)
        if not plot_pairs:
            return {"ok": False, "message": "processed CSV does not contain plottable column pairs", "template_format_plan": plan.to_dict()}
        selected_oth_json = str(
            (style_execution_decision or {}).get("selected_mode") or ""
        ) == "oth-json"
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
                return {
                    "ok": False,
                    "message": str(xrd_adaptive_source_validation.get("message")),
                    "template_format_plan": plan.to_dict(),
                    "adaptive_xrd_source_validation": xrd_adaptive_source_validation,
                }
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
                return {
                    "ok": False,
                    "message": str(
                        adaptive_epr_processing.get("message")
                        or "Adaptive EPR Origin preprocessing failed."
                    ),
                    "template_format_plan": plan.to_dict(),
                    "adaptive_epr_processing": adaptive_epr_processing,
                }
            invalidate_processed_table(product.processed_data)
            try:
                headers, rows = objects_io._read_processed_csv(product.processed_data)
            except (OSError, ValueError) as exc:
                return {
                    "ok": False,
                    "message": f"Adaptive EPR processed CSV could not be read: {exc}",
                    "template_format_plan": plan.to_dict(),
                    "adaptive_epr_processing": adaptive_epr_processing,
                }
            plot_pairs = objects_io._processed_csv_plot_pairs(product, headers)
            if not plot_pairs:
                return {
                    "ok": False,
                    "message": "Adaptive EPR Origin preprocessing produced no valid shared-X curves.",
                    "template_format_plan": plan.to_dict(),
                    "adaptive_epr_processing": adaptive_epr_processing,
                }
            reset_after_processing = operations.new_project()
            if not getattr(reset_after_processing, "ok", False):
                return {
                    "ok": False,
                    "message": getattr(
                        reset_after_processing,
                        "message",
                        "Origin reset after adaptive EPR preprocessing failed",
                    ),
                    "template_format_plan": plan.to_dict(),
                    "adaptive_epr_processing": adaptive_epr_processing,
                }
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
                return {
                    "ok": False,
                    "message": str(
                        adaptive_xps_workbooks.get("message")
                        or "Adaptive XPS native workbook preparation failed."
                    ),
                    "template_format_plan": plan.to_dict(),
                    "adaptive_xps_workbooks": adaptive_xps_workbooks,
                }
            book_name = str(adaptive_xps_workbooks["book_name"])
        else:
            imported = operations.import_csv_to_worksheet(
                product.processed_data,
                book_name=f"{product.slug}_data",
            )
            if not getattr(imported, "ok", False):
                return {"ok": False, "message": getattr(imported, "message", "CSV import failed"), "template_format_plan": plan.to_dict()}
            book_name = str(imported.payload["book_name"])
        graph_name = safe_name(product.slug)[:24] or "TemplateGraph"
        adaptive_plot_bounds: dict[tuple[int, int], tuple[int, int]] = {}
        if selected_oth_json and product.product_key in {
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
                if bounds is None or (
                    product.product_key != "PL" and bounds[0] != 1
                ):
                    return {
                        "ok": False,
                        "message": (
                            f"Adaptive {product.product_key} requires one contiguous finite X/Y run "
                            "per spectrum followed only by blank tail rows."
                        ),
                        "template_format_plan": plan.to_dict(),
                    }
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
            return {
                "ok": False,
                "message": "Mott-Schottky native worksheet mask policy failed.",
                "template_format_plan": plan.to_dict(),
                "mott_schottky_mask_policy": mott_mask_policy,
            }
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
            return {
                "ok": False,
                "message": "Origin plot-source topology does not match current processed X/Y pairs.",
                "template_format_plan": plan.to_dict(),
            }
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
            return {"ok": False, "message": getattr(created, "message", "graph creation failed"), "template_format_plan": plan.to_dict()}
        graph_name = str(created.payload.get("graph_name") or graph_name)
        if product.product_key == "Mott-Schottky":
            mask_display = operations.run_labtalk(
                f'win -a "{quote_labtalk(graph_name)}"; page.mask=0;'
            )
            if not getattr(mask_display, "ok", False):
                return {
                    "ok": False,
                    "message": "Mott-Schottky masked-point display policy failed.",
                    "template_format_plan": plan.to_dict(),
                }
        for (x_col, y_col), origin_source in zip(
            plot_pairs[1:],
            origin_plot_sources[1:],
        ):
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
                return {"ok": False, "message": getattr(added, "message", f"plot add failed for columns {x_col}/{y_col}"), "template_format_plan": plan.to_dict()}
        applied = operations.apply_graph_theme(graph_name, runtime_theme)
        if not getattr(applied, "ok", False):
            return {"ok": False, "message": getattr(applied, "message", "format theme apply failed"), "template_format_plan": plan.to_dict()}
        operations.set_axis_labels(graph_name, product.x_label, product.y_label, "")
        objects_io._apply_template_base_global_policies(operations, graph_name, product, style)
        data_axis_policy = (
            {"applied": False, "reason": "deferred_until_saved_snapshots_are_applied"}
            if product.product_key in {"EIS", "EPR", "PL", "photocurrent", "UV-vis DRS", "Tauc", "XPS_non_in_situ", "XRD"}
            else axis_ranges._apply_embedded_snapshot_data_axis_range(operations, graph_name, product)
        )
        saved_style_snapshot = objects_io._load_saved_style_snapshot(
            theme_path,
            explicit_path=style_snapshot_path,
        )
        saved_data_snapshot = objects_io._load_saved_data_snapshot(
            theme_path,
            explicit_path=data_snapshot_path,
        )
        photocurrent_source_axis_titles: dict[str, object] | None = None
        if selected_oth_json and product.product_key == "photocurrent":
            photocurrent_source_axis_titles = spectroscopy_policies._validate_photocurrent_axis_titles(
                saved_style_snapshot,
                headers,
            )
            if not photocurrent_source_axis_titles.get("ok"):
                return {
                    "ok": False,
                    "message": str(photocurrent_source_axis_titles["message"]),
                    "template_format_plan": plan.to_dict(),
                    "photocurrent_axis_titles": photocurrent_source_axis_titles,
                }
        adaptive_cardinality = bool(
            (style_execution_decision or {}).get("adaptive_series_cardinality")
        )
        adaptive_uvvis = bool(
            selected_oth_json and product.product_key in {"UV-vis DRS", "Tauc"}
        )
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
            {
                "applied": False,
                "reason": "adaptive_xrd_semantic_styles_replace_fixed_plot_sequence",
            }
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
            xrd_policies._apply_adaptive_xrd_standard_card_plot_styles(
                operations,
                graph_name,
                headers,
            )
            if adaptive_xrd
            else legends_styles._apply_adaptive_oth_json_plot_styles(
                operations,
                graph_name,
                saved_data_snapshot,
                cycle_styles=adaptive_cardinality or adaptive_uvvis or adaptive_eis,
                preserve_custom_rgb=product.product_key in {
                    "EIS",
                    "Mott-Schottky",
                    "XPS_non_in_situ",
                    "EPR",
                    "PL",
                },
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
            return {
                "ok": False,
                "message": f"Adaptive {product.product_key} per-plot native style restoration failed.",
                "template_format_plan": plan.to_dict(),
                "adaptive_plot_style_policy": adaptive_plot_style_policy,
            }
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
        if adaptive_xrd:
            data_axis_policy = axis_ranges._apply_embedded_snapshot_data_axis_range(
                operations,
                graph_name,
                product,
                reference_style_snapshot=saved_style_snapshot,
            )
            if not data_axis_policy.get("applied"):
                return {
                    "ok": False,
                    "message": "Adaptive XRD current-data axis range restoration failed.",
                    "template_format_plan": plan.to_dict(),
                    "axis_range_policy": data_axis_policy,
                }
            axis_title_result = xrd_policies._position_adaptive_xrd_axis_titles(
                operations,
                graph_name,
                product.x_label,
                product.y_label,
                saved_style_snapshot,
                style,
            )
            if not axis_title_result.get("applied"):
                return {
                    "ok": False,
                    "message": "Adaptive XRD current axis-title restoration failed.",
                    "template_format_plan": plan.to_dict(),
                    "axis_title_policy": axis_title_result,
                }
            data_axis_policy["axis_title_policy"] = axis_title_result
        adaptive_mott_guide_policy = {
            "applied": False,
            "reason": "not_required_for_product_or_cardinality",
        }
        if (
            selected_oth_json
            and product.product_key == "Mott-Schottky"
            and adaptive_cardinality
        ):
            adaptive_mott_guide_policy = legends_styles._apply_mott_schottky_candidate_guides(
                operations,
                graph_name,
                product,
                saved_style_snapshot,
                series_count=len(plot_pairs),
            )
            if not adaptive_mott_guide_policy.get("applied"):
                if (
                    adaptive_mott_guide_policy.get("reason")
                    == "no_defensible_common_linear_window"
                ):
                    adaptive_mott_guide_policy = {
                        **adaptive_mott_guide_policy,
                        "status": "omitted",
                        "guides_omitted": True,
                        "manual_check_required": True,
                        "visible_claim": "none",
                        "message": (
                            "No common linear-window candidate passed the quality gate; "
                            "the native current-data curves are retained without fit guides."
                        ),
                    }
                else:
                    return {
                        "ok": False,
                        "message": "Adaptive Mott-Schottky candidate guide construction failed.",
                        "template_format_plan": plan.to_dict(),
                        "mott_schottky_candidate_guides": adaptive_mott_guide_policy,
                    }
        if product.product_key == "XPS_in_situ" and selected_oth_json:
            legend_policy = xps_policies._apply_adaptive_xps_in_situ_text_policy(
                operations,
                graph_name,
                product,
                style,
                saved_style_snapshot,
                saved_data_snapshot,
            )
            if not legend_policy.get("applied"):
                return {
                    "ok": False,
                    "message": "Adaptive XPS in-situ current annotation/legend policy failed.",
                    "template_format_plan": plan.to_dict(),
                    "legend_policy": legend_policy,
                }
        elif product.product_key == "XPS_non_in_situ" and selected_oth_json:
            data_axis_policy = axis_ranges._apply_xps_non_in_situ_data_axis_range(
                operations,
                graph_name,
                product,
                reference_style_snapshot=saved_style_snapshot,
                reference_data_snapshot=saved_data_snapshot,
            )
            if not data_axis_policy.get("applied"):
                return {
                    "ok": False,
                    "message": "Adaptive XPS non-in-situ current-data axis range failed.",
                    "template_format_plan": plan.to_dict(),
                    "axis_range_policy": data_axis_policy,
                }
            legend_policy = xps_policies._apply_adaptive_xps_non_in_situ_text_policy(
                operations,
                graph_name,
                product,
                style,
                saved_style_snapshot,
                saved_data_snapshot,
            )
            if not legend_policy.get("applied"):
                return {
                    "ok": False,
                    "message": "Adaptive XPS non-in-situ current annotation/legend policy failed.",
                    "template_format_plan": plan.to_dict(),
                    "legend_policy": legend_policy,
                }
        elif adaptive_eis:
            data_axis_policy = axis_ranges._apply_embedded_snapshot_data_axis_range(
                operations,
                graph_name,
                product,
                reference_style_snapshot=saved_style_snapshot,
                reference_data_snapshot=saved_data_snapshot,
            )
            if not data_axis_policy.get("applied"):
                return {
                    "ok": False,
                    "message": "Adaptive EIS current-data axis range failed.",
                    "template_format_plan": plan.to_dict(),
                    "axis_range_policy": data_axis_policy,
                }
            legend_anchor_policy = objects_io._apply_saved_template_legend_anchor(
                operations,
                graph_name,
                saved_style_snapshot,
            )
            if not legend_anchor_policy.get("applied"):
                return {
                    "ok": False,
                    "message": "Adaptive EIS reviewed legend anchor restoration failed.",
                    "template_format_plan": plan.to_dict(),
                    "legend_anchor_policy": legend_anchor_policy,
                }
            current_entries = [
                str(value).strip() for value in product.legend_entries
                if str(value).strip()
            ]
            legend_policy = legends_styles._update_eis_native_legend(
                operations,
                graph_name,
                product,
                saved_style_snapshot,
                style,
                visible_plot_indices=tuple(range(1, len(plot_pairs) + 1)),
                legend_entries=current_entries,
                force_current_visibility=True,
            )
            if not legend_policy.get("applied"):
                return {
                    "ok": False,
                    "message": "Adaptive EIS current native legend/visibility policy failed.",
                    "template_format_plan": plan.to_dict(),
                    "legend_policy": legend_policy,
                }
            legend_policy["anchor_policy"] = legend_anchor_policy
        elif adaptive_epr:
            data_axis_policy = axis_ranges._apply_adaptive_epr_data_axis_range(
                operations,
                graph_name,
                product,
                reference_style_snapshot=saved_style_snapshot,
                style=style,
            )
            if not data_axis_policy.get("applied"):
                return {
                    "ok": False,
                    "message": "Adaptive EPR current-data axis range failed.",
                    "template_format_plan": plan.to_dict(),
                    "axis_range_policy": data_axis_policy,
                }
            legend_policy = axis_ranges._apply_adaptive_epr_direct_labels(
                operations,
                graph_name,
                product,
                saved_style_snapshot,
                rows,
                plot_pairs,
                data_axis_policy,
            )
            if not legend_policy.get("applied"):
                return {
                    "ok": False,
                    "message": "Adaptive EPR native direct-label policy failed.",
                    "template_format_plan": plan.to_dict(),
                    "legend_policy": legend_policy,
                }
        elif product.product_key == "FTIR" and selected_oth_json:
            legend_policy = spectroscopy_policies._apply_adaptive_ftir_oth_json_text_policy(
                operations,
                graph_name,
                product,
                style,
                saved_style_snapshot,
            )
        elif product.product_key == "BET" and selected_oth_json:
            data_axis_policy = axis_ranges._apply_embedded_snapshot_data_axis_range(
                operations,
                graph_name,
                product,
                reference_style_snapshot=saved_style_snapshot,
                reference_data_snapshot=saved_data_snapshot,
            )
            if not data_axis_policy.get("applied"):
                return {
                    "ok": False,
                    "message": "Adaptive BET current-data axis range application failed.",
                    "template_format_plan": plan.to_dict(),
                    "axis_range_policy": data_axis_policy,
                }
            legend_policy = spectroscopy_policies._apply_adaptive_bet_oth_json_text_policy(
                operations,
                graph_name,
                product,
                style,
                saved_style_snapshot,
                axis_range_changed=bool(data_axis_policy.get("range_changed")),
            )
            if not legend_policy.get("applied"):
                return {
                    "ok": False,
                    "message": "Adaptive BET final axis-title/legend policy failed.",
                    "template_format_plan": plan.to_dict(),
                    "legend_policy": legend_policy,
                }
        elif product.product_key == "photocurrent" and selected_oth_json:
            data_axis_policy = axis_ranges._apply_embedded_snapshot_data_axis_range(
                operations,
                graph_name,
                product,
                reference_style_snapshot=saved_style_snapshot,
                reference_data_snapshot=saved_data_snapshot,
            )
            if not data_axis_policy.get("applied"):
                return {
                    "ok": False,
                    "message": "Adaptive photocurrent current-data axis range application failed.",
                    "template_format_plan": plan.to_dict(),
                    "axis_range_policy": data_axis_policy,
                }
            legend_policy = spectroscopy_policies._apply_adaptive_photocurrent_oth_json_text_policy(
                operations,
                graph_name,
                product,
                style,
                saved_style_snapshot,
            )
            if not legend_policy.get("applied"):
                return {
                    "ok": False,
                    "message": "Adaptive photocurrent final axis-title/legend policy failed.",
                    "template_format_plan": plan.to_dict(),
                    "legend_policy": legend_policy,
                }
        elif product.product_key == "PL" and selected_oth_json:
            data_axis_policy = axis_ranges._apply_embedded_snapshot_data_axis_range(
                operations,
                graph_name,
                product,
                reference_style_snapshot=saved_style_snapshot,
                reference_data_snapshot=saved_data_snapshot,
            )
            if not data_axis_policy.get("applied"):
                return {
                    "ok": False,
                    "message": "Adaptive PL current-data axis range application failed.",
                    "template_format_plan": plan.to_dict(),
                    "axis_range_policy": data_axis_policy,
                }
            legend_policy = spectroscopy_policies._update_verified_pl_legend(
                operations,
                graph_name,
                product.legend_entries,
            )
            if not legend_policy.get("applied"):
                return {
                    "ok": False,
                    "message": "Adaptive PL current-sample legend replacement failed.",
                    "template_format_plan": plan.to_dict(),
                    "legend_policy": legend_policy,
                }
        elif adaptive_xrd:
            legend_policy = xrd_policies._apply_xrd_standard_card_legend_and_label(
                operations,
                graph_name,
                product,
                legends_styles._plain_text_legend_entries(product),
                style,
                apply_reference_plot_style=False,
            )
            if not legend_policy.get("applied"):
                return {
                    "ok": False,
                    "message": "Adaptive XRD standard-card legend/label policy failed.",
                    "template_format_plan": plan.to_dict(),
                    "legend_policy": legend_policy,
                }
        elif adaptive_cardinality or adaptive_uvvis:
            legend_policy = legends_styles._apply_adaptive_dynamic_legend_policy(
                operations,
                graph_name,
                product,
                style,
                saved_style_snapshot,
            )
        else:
            legend_policy = legends_styles._apply_cached_style_rich_text_policies(
                operations,
                graph_name,
                product,
                style,
                snapshot=saved_style_snapshot,
            )
        uvvis_guide_policy: dict[str, object] = {
            "applied": False,
            "reason": "not_required_for_product",
        }
        uvvis_axis_title_policy: dict[str, object] = {
            "applied": False,
            "reason": "not_required_for_product",
        }
        if adaptive_uvvis:
            data_axis_policy = axis_ranges._apply_embedded_snapshot_data_axis_range(
                operations,
                graph_name,
                product,
            )
            if not data_axis_policy.get("applied"):
                return {
                    "ok": False,
                    "message": f"Adaptive {product.product_key} current-data axis range application failed.",
                    "template_format_plan": plan.to_dict(),
                    "axis_range_policy": data_axis_policy,
                }
            uvvis_axis_title_policy = spectroscopy_policies._apply_uvvis_current_axis_titles(
                operations,
                graph_name,
                product.x_label,
                product.y_label,
            )
            if not uvvis_axis_title_policy.get("applied"):
                return {
                    "ok": False,
                    "message": f"Adaptive {product.product_key} current scientific axis titles failed.",
                    "template_format_plan": plan.to_dict(),
                    "axis_title_policy": uvvis_axis_title_policy,
                }
            if product.product_key == "Tauc":
                uvvis_guide_policy = spectroscopy_policies._remove_tauc_reference_candidate_guides(
                    operations,
                    graph_name,
                )
                if not uvvis_guide_policy.get("applied"):
                    return {
                        "ok": False,
                        "message": "Adaptive Tauc old guide cleanup failed.",
                        "template_format_plan": plan.to_dict(),
                        "tauc_guide_policy": uvvis_guide_policy,
                    }
        legend_policy["adaptive_plot_style"] = adaptive_plot_style_policy
        legend_policy["adaptive_style_snapshot"] = {
            "loaded": bool(saved_style_snapshot),
            "applied": adaptive_snapshot_style_applied,
            "apply_default_font": False,
            "apply_axis_titles": True,
        }
        legend_policy["reviewed_template_plot_policy"] = reviewed_plot_policy
        legend_policy["mott_schottky_mask_policy"] = mott_mask_policy
        legend_policy["adaptive_mott_schottky_candidate_guides"] = (
            adaptive_mott_guide_policy
        )
        legend_policy["tauc_reference_guide_policy"] = uvvis_guide_policy
        legend_policy["final_reviewed_legend"] = (
            {
                "applied": False,
                "reason": "adaptive_oth_json_legend_already_finalized",
            }
            if selected_oth_json and product.product_key in {"BET", "EIS", "EPR", "FTIR", "PL", "photocurrent", "UV-vis DRS", "Tauc", "XRD"}
            else {"applied": False, "reason": "adaptive_cardinality_uses_dynamic_current_legend"}
            if adaptive_cardinality or adaptive_uvvis or adaptive_xrd
            else legends_styles._finalize_reviewed_template_legend(
                operations,
                graph_name,
                product,
                saved_style_snapshot,
                style,
            )
        )
        render_refresh = objects_io._refresh_graph_for_export(operations, graph_name)
        legend_layout = (
            _origin_operations_mod.avoid_native_legend_overlap(operations, graph_name, zero_based_column_plot=len(plot_pairs))
            if adaptive_xrd
            else _origin_operations_mod.avoid_native_legend_overlap(operations, graph_name)
        )
        if not getattr(legend_layout, "ok", False):
            return {
                "ok": False,
                "message": getattr(legend_layout, "message", "native legend layout failed"),
                "template_format_plan": plan.to_dict(),
                "native_legend_layout": getattr(legend_layout, "payload", {}),
            }
        saved = operations.save_project(runtime_origin)
        if not getattr(saved, "ok", False):
            return {"ok": False, "message": getattr(saved, "message", "project save failed"), "template_format_plan": plan.to_dict()}
        reset = operations.new_project()
        if not getattr(reset, "ok", False):
            return {
                "ok": False,
                "message": getattr(reset, "message", "new project before saved product reload failed"),
                "template_format_plan": plan.to_dict(),
            }
        loaded = operations.load_project(runtime_origin)
        if not getattr(loaded, "ok", False):
            return {
                "ok": False,
                "message": scrub_output_text(
                    getattr(loaded, "message", "saved product reload failed"),
                    output_root=product.type_root.parent,
                ),
                "template_format_plan": plan.to_dict(),
            }
        pages_result = operations.list_worksheets()
        if not getattr(pages_result, "ok", False):
            return {
                "ok": False,
                "message": getattr(pages_result, "message", "saved product page listing failed"),
                "template_format_plan": plan.to_dict(),
            }
        pages = getattr(pages_result, "payload", {}).get("pages", [])
        if not isinstance(pages, list):
            return {
                "ok": False,
                "message": "Saved product page listing returned an invalid payload.",
                "template_format_plan": plan.to_dict(),
            }
        graph_pages = [
            str(item["name"])
            for item in pages
            if isinstance(item, dict) and item.get("type") == "graph" and str(item.get("name") or "").strip()
        ]
        matching_graph_pages = [page_name for page_name in graph_pages if page_name == graph_name]
        if len(matching_graph_pages) != 1:
            reason = "missing" if not matching_graph_pages else "ambiguous"
            return {
                "ok": False,
                "message": f"Expected saved graph page {graph_name!r} was {reason} after project reload.",
                "template_format_plan": plan.to_dict(),
                "expected_graph_page": graph_name,
                "available_graph_pages": graph_pages,
            }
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
            return {
                "ok": False,
                "message": "Saved product style readback failed after project reload: "
                + scrub_output_text(exc, output_root=product.type_root.parent),
                "template_format_plan": plan.to_dict(),
                "expected_graph_page": graph_name,
                "available_graph_pages": graph_pages,
            }
        if str(product_style.get("status") or "") != "extracted" or str(product_style.get("graph_page") or "") != reopened_graph:
            return {
                "ok": False,
                "message": "Saved product style readback did not confirm the reopened graph page.",
                "template_format_plan": plan.to_dict(),
                "expected_graph_page": graph_name,
                "available_graph_pages": graph_pages,
                "product_style": product_style,
            }
        adaptive_xrd_plot_style_validation: dict[str, object] = {
            "ok": True,
            "status": "not_required",
        }
        adaptive_xrd_axis_title_validation: dict[str, object] = {
            "ok": True,
            "status": "not_required",
        }
        if adaptive_xrd:
            adaptive_xrd_axis_title_validation = xrd_policies._validate_xrd_axis_title_page_bounds(
                product_style
            )
            if not adaptive_xrd_axis_title_validation.get("ok"):
                return {
                    "ok": False,
                    "message": "Adaptive XRD axis titles moved outside the page after save/reopen.",
                    "template_format_plan": plan.to_dict(),
                    "adaptive_xrd_axis_title_validation": adaptive_xrd_axis_title_validation,
                }
            adaptive_xrd_plot_style_validation = xrd_policies._validate_adaptive_xrd_plot_styles(
                operations,
                reopened_graph,
                len(plot_pairs),
            )
            if not adaptive_xrd_plot_style_validation.get("ok"):
                return {
                    "ok": False,
                    "message": "Adaptive XRD native line/card styles changed after save/reopen.",
                    "template_format_plan": plan.to_dict(),
                    "adaptive_xrd_plot_style_validation": adaptive_xrd_plot_style_validation,
                }
        tauc_guide_cleanup_validation: dict[str, object] = {
            "ok": True,
            "status": "not_required",
        }
        if selected_oth_json and product.product_key == "Tauc":
            tauc_guide_cleanup_validation = spectroscopy_policies._validate_tauc_reference_guides_removed(
                operations,
                reopened_graph,
                product_style,
            )
            if not tauc_guide_cleanup_validation.get("ok"):
                return {
                    "ok": False,
                    "message": "Adaptive Tauc reference guides remained after save/reopen.",
                    "template_format_plan": plan.to_dict(),
                    "product_style": product_style,
                    "tauc_guide_cleanup_validation": tauc_guide_cleanup_validation,
                }
        current_data_snapshot: dict[str, object] = {}
        current_data_validation: dict[str, object] = {
            "ok": True,
            "status": "not_required",
        }
        if selected_oth_json and product.product_key in {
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
        }:
            current_data_snapshot = _origin_style_assets_mod.read_graph_data_snapshot(
                operations,
                reopened_graph,
                source_label=product.origin_file.name,
                prefer_custom_rgb=product.product_key in {
                    "EIS",
                    "Mott-Schottky",
                    "EPR",
                },
            )
            validation_ranges = _conformance_mod._adaptive_photocurrent_validation_ranges(
                rows,
                plot_pairs,
                mask_negative_x=product.product_key == "Mott-Schottky",
                shared_x_variable_y=product.product_key == "PL",
            )
            if len(validation_ranges) != len(plot_pairs):
                return {
                    "ok": False,
                    "message": (
                        f"Adaptive {product.product_key} processed CSV does not contain strict "
                        "contiguous finite X/Y runs for every plotted pair."
                    ),
                    "template_format_plan": plan.to_dict(),
                    "current_data_snapshot": current_data_snapshot,
                }
            current_data_validation = _template_numeric_mod._validate_verified_current_data(
                product.product_key,
                rows,
                validation_ranges,
                current_data_snapshot,
            )
            if not current_data_validation.get("ok"):
                return {
                    "ok": False,
                    "message": str(
                        current_data_validation.get("message")
                        or f"Adaptive {product.product_key} reopened graph data did not match the current CSV."
                    ),
                    "template_format_plan": plan.to_dict(),
                    "current_data_snapshot": current_data_snapshot,
                    "current_data_validation": current_data_validation,
                }
        adaptive_xps_plot_style_validation: dict[str, object] = {
            "ok": True,
            "status": "not_required",
        }
        if selected_oth_json and product.product_key in {"XPS_in_situ", "XPS_non_in_situ"}:
            adaptive_xps_plot_style_validation = (
                _validate_adaptive_xps_in_situ_reopened_plot_styles(
                    saved_data_snapshot,
                    current_data_snapshot,
                    expected_plot_count=len(plot_pairs),
                )
                if product.product_key == "XPS_in_situ"
                else _validate_adaptive_xps_non_in_situ_reopened_plot_styles(
                    saved_data_snapshot,
                    current_data_snapshot,
                    expected_plot_count=len(plot_pairs),
                )
            )
            if not adaptive_xps_plot_style_validation.get("ok"):
                return {
                    "ok": False,
                    "message": str(
                        adaptive_xps_plot_style_validation.get("message")
                        or "Adaptive XPS plot styles differ from the reviewed role cycle."
                    ),
                    "template_format_plan": plan.to_dict(),
                    "adaptive_xps_plot_style_validation": adaptive_xps_plot_style_validation,
                }
        adaptive_epr_plot_style_validation: dict[str, object] = {
            "ok": True,
            "status": "not_required",
        }
        adaptive_pl_plot_style_validation: dict[str, object] = {
            "ok": True,
            "status": "not_required",
        }
        adaptive_eis_plot_style_validation: dict[str, object] = {
            "ok": True,
            "status": "not_required",
        }
        adaptive_eis_legend_validation: dict[str, object] = {
            "ok": True,
            "status": "not_required",
        }
        adaptive_epr_direct_label_validation: dict[str, object] = {
            "ok": True,
            "status": "not_required",
        }
        adaptive_epr_axis_validation: dict[str, object] = {
            "ok": True,
            "status": "not_required",
        }
        if selected_oth_json and product.product_key == "PL":
            adaptive_pl_plot_style_validation = (
                _validate_adaptive_reopened_plot_style_cycle(
                    saved_data_snapshot,
                    current_data_snapshot,
                    product_key="PL",
                    reference_plot_count=3,
                    expected_plot_count=len(plot_pairs),
                )
            )
            if not adaptive_pl_plot_style_validation.get("ok"):
                return {
                    "ok": False,
                    "message": str(
                        adaptive_pl_plot_style_validation.get("message")
                        or "Adaptive PL native plot styles changed after save/reopen."
                    ),
                    "template_format_plan": plan.to_dict(),
                    "adaptive_pl_plot_style_validation": adaptive_pl_plot_style_validation,
                }
        if adaptive_eis:
            adaptive_eis_plot_style_validation = _validate_adaptive_eis_reopened_plot_styles(
                saved_data_snapshot,
                current_data_snapshot,
                expected_plot_count=len(plot_pairs),
            )
            if not adaptive_eis_plot_style_validation.get("ok"):
                return {
                    "ok": False,
                    "message": str(
                        adaptive_eis_plot_style_validation.get("message")
                        or "Adaptive EIS native plot styles changed after save/reopen."
                    ),
                    "template_format_plan": plan.to_dict(),
                    "adaptive_eis_plot_style_validation": adaptive_eis_plot_style_validation,
                }
            adaptive_eis_legend_validation = legends_styles._validate_reopened_adaptive_eis_legend(
                operations,
                reopened_graph,
                [str(value).strip() for value in product.legend_entries if str(value).strip()],
            )
            if not adaptive_eis_legend_validation.get("ok"):
                return {
                    "ok": False,
                    "message": str(
                        adaptive_eis_legend_validation.get("message")
                        or "Adaptive EIS native legend changed after save/reopen."
                    ),
                    "template_format_plan": plan.to_dict(),
                    "adaptive_eis_legend_validation": adaptive_eis_legend_validation,
                }
        if adaptive_epr:
            adaptive_epr_plot_style_validation = _validate_adaptive_epr_reopened_plot_styles(
                saved_data_snapshot,
                current_data_snapshot,
                expected_plot_count=len(plot_pairs),
            )
            if not adaptive_epr_plot_style_validation.get("ok"):
                return {
                    "ok": False,
                    "message": str(
                        adaptive_epr_plot_style_validation.get("message")
                        or "Adaptive EPR native plot styles changed after save/reopen."
                    ),
                    "template_format_plan": plan.to_dict(),
                    "adaptive_epr_plot_style_validation": adaptive_epr_plot_style_validation,
                }
            adaptive_epr_direct_label_validation = axis_ranges._validate_adaptive_epr_direct_labels(
                operations,
                reopened_graph,
                product,
                product_style,
            )
            if not adaptive_epr_direct_label_validation.get("ok"):
                return {
                    "ok": False,
                    "message": str(
                        adaptive_epr_direct_label_validation.get("message")
                        or "Adaptive EPR native direct labels changed after save/reopen."
                    ),
                    "template_format_plan": plan.to_dict(),
                    "adaptive_epr_direct_label_validation": adaptive_epr_direct_label_validation,
                }
            adaptive_epr_axis_validation = axis_ranges._validate_adaptive_epr_axis_bounds(
                product_style,
                rows,
                plot_pairs,
                saved_style_snapshot,
            )
            if not adaptive_epr_axis_validation.get("ok"):
                return {
                    "ok": False,
                    "message": str(
                        adaptive_epr_axis_validation.get("message")
                        or "Adaptive EPR current data are clipped after save/reopen."
                    ),
                    "template_format_plan": plan.to_dict(),
                    "adaptive_epr_axis_validation": adaptive_epr_axis_validation,
                }
        bet_product_axis_titles: dict[str, object] | None = None
        if selected_oth_json and product.product_key == "BET":
            bet_y_title_overlay = spectroscopy_policies._read_adaptive_bet_y_title_overlay(
                operations,
                reopened_graph,
            )
            if data_axis_policy.get("range_changed"):
                if not bet_y_title_overlay.get("ok"):
                    return {
                        "ok": False,
                        "message": str(
                            bet_y_title_overlay.get("message")
                            or "Adaptive BET Y-axis title overlay validation failed after reopen."
                        ),
                        "template_format_plan": plan.to_dict(),
                        "product_style": product_style,
                        "bet_y_title_overlay": bet_y_title_overlay,
                    }
                product_style = spectroscopy_policies._effective_bet_style_with_y_title_overlay(
                    product_style,
                    bet_y_title_overlay,
                )
                snapshot = replace(
                    snapshot,
                    layout_values=dict(product_style.get("layout_values") or {}),
                    audit_numeric_values=dict(
                        product_style.get("audit_numeric_values") or {}
                    ),
                    audit_string_values=dict(
                        product_style.get("audit_string_values") or {}
                    ),
                )
            bet_product_axis_titles = spectroscopy_policies._validate_bet_axis_titles(
                product_style,
                headers,
            )
            bet_product_axis_titles["y_title_overlay"] = bet_y_title_overlay
            if not bet_product_axis_titles.get("ok"):
                return {
                    "ok": False,
                    "message": str(bet_product_axis_titles["message"]),
                    "template_format_plan": plan.to_dict(),
                    "product_style": product_style,
                    "bet_axis_titles": bet_product_axis_titles,
                }
        photocurrent_product_axis_titles: dict[str, object] | None = None
        if selected_oth_json and product.product_key == "photocurrent":
            photocurrent_product_axis_titles = spectroscopy_policies._validate_photocurrent_axis_titles(
                product_style,
                headers,
            )
            if not photocurrent_product_axis_titles.get("ok"):
                return {
                    "ok": False,
                    "message": str(photocurrent_product_axis_titles["message"]),
                    "template_format_plan": plan.to_dict(),
                    "product_style": product_style,
                    "photocurrent_axis_titles": photocurrent_product_axis_titles,
                }
        strict_readback = _strict_style_readback(product_style)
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
        conformance_reference = (
            _conformance_mod._adaptive_eis_conformance_reference(
                reference_style_snapshot,
                saved_data_snapshot,
                len(plot_pairs),
                product_style,
            )
            if adaptive_eis
            else _conformance_mod._adaptive_epr_conformance_reference(
                reference_style_snapshot,
                saved_data_snapshot,
                len(plot_pairs),
                product_style,
            )
            if selected_oth_json and product.product_key == "EPR"
            else _conformance_mod._adaptive_raman_conformance_reference(
                reference_style_snapshot,
                saved_data_snapshot,
                len(plot_pairs),
            )
            if selected_oth_json and product.product_key == "Raman"
            else xrd_policies._adaptive_xrd_standard_card_conformance_reference(
                reference_style_snapshot,
                len(plot_pairs),
                product_style,
            )
            if selected_oth_json and product.product_key == "XRD"
            else _conformance_mod._adaptive_pl_conformance_reference(
                reference_style_snapshot,
                product_style,
            )
            if selected_oth_json and product.product_key == "PL"
            else _conformance_mod._verified_otpu_conformance_reference(
                product.product_key,
                _conformance_mod._adaptive_uvvis_conformance_reference(
                    product.product_key,
                    reference_style_snapshot,
                    saved_data_snapshot,
                    len(plot_pairs),
                ),
                product_style,
            )
            if selected_oth_json and product.product_key in {"UV-vis DRS", "Tauc"}
            else _conformance_mod._verified_otpu_conformance_reference(
                product.product_key,
                reference_style_snapshot,
                product_style,
            )
            if product.product_key in {"BET", "photocurrent", "UV-vis DRS", "Tauc"}
            else reference_style_snapshot
        )
        conformance = _origin_conformance_mod.compare_style_snapshots(
            conformance_reference,
            snapshot,
            required_line_width_pt=_conformance_mod._verified_otpu_required_line_width_pt(
                product.product_key,
                style,
            ),
            require_axis_title_bold=_style_snapshot_axis_title_bold_required(
                reference_style_snapshot
            ),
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
            return {
                "ok": False,
                "message": str(
                    adaptive_validation.get("message")
                    or "Adaptive OTH+JSON readback validation failed."
                ),
                "template_format_plan": plan.to_dict(),
                "product_style": product_style,
                "conformance": conformance,
                "adaptive_oth_json_validation": adaptive_validation,
            }
        if adaptive_validation.get("series_cardinality_relaxed"):
            conformance = _conformance_mod._adaptive_series_count_conformance(
                conformance,
                adaptive_validation,
            )
        if selected_oth_json and str(conformance.get("status") or "").casefold() == "fail":
            return {
                "ok": False,
                "message": (
                    "Adaptive OTH+JSON style conformance retained a hard failure "
                    "after the permitted series-cardinality differences were removed."
                ),
                "template_format_plan": plan.to_dict(),
                "product_style": product_style,
                "conformance": conformance,
                "adaptive_oth_json_validation": adaptive_validation,
            }
        conformance["reference_source"] = (
            external_reference_preview.get("reference_kind")
            if reference_style_snapshot is independent_style_snapshot
            else "saved_style_snapshot"
        )
        png = operations.export_graph(reopened_graph, runtime_png, "png", dpi=style.export_dpi)
        tif = _template_product_builder_mod._export_native_tif_with_physical_validation(
            operations,
            reopened_graph,
            runtime_tif,
            dpi=style.export_dpi,
        )
        metadata_warnings = [
            warning
            for warning in (
                objects_io._strip_raster_metadata(runtime_png, dpi=style.export_dpi),
            )
            if warning
        ]
        missing = [path for path in (runtime_origin, runtime_png, runtime_tif) if not path.exists() or path.stat().st_size == 0]
        if missing:
            return {
                "ok": False,
                "message": "missing artifacts: " + "; ".join(path.name for path in missing),
                "template_format_plan": plan.to_dict(),
            }
        if not getattr(png, "ok", False) or not bool(tif.get("ok")):
            return {
                "ok": False,
                "message": scrub_output_text(
                    f"{getattr(png, 'message', '')}; {tif.get('message', '')}",
                    output_root=product.type_root.parent,
                ),
                "template_format_plan": plan.to_dict(),
            }
        operations.new_project()
        _copy_runtime_artifact(runtime_origin, product.origin_file)
        if runtime_reference_png.exists():
            _copy_runtime_artifact(runtime_reference_png, product.reference_preview_png)
        _copy_runtime_artifact(runtime_png, product.preview_png)
        _copy_runtime_artifact(runtime_tif, product.figure_tif)
    missing = [path for path in (product.origin_file, product.preview_png, product.figure_tif) if not path.exists() or path.stat().st_size == 0]
    if missing:
        return {
            "ok": False,
            "message": "missing copied artifacts: " + "; ".join(_product_output_path(product.type_root.parent, path) for path in missing),
            "template_format_plan": plan.to_dict(),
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
            "graph_page": reopened_graph,
            "neutral_runtime": True,
            "raster_metadata_stripped": not metadata_warnings,
            "metadata_warnings": metadata_warnings,
            "tif_resolution_evidence": tif.get("evidence", {}),
            "axis_range_policy": data_axis_policy,
            "uvvis_axis_title_policy": uvvis_axis_title_policy,
            "legend_policy": legend_policy,
            "render_refresh": render_refresh,
            "adaptive_oth_json_validation": adaptive_validation,
            "adaptive_xps_plot_style_validation": adaptive_xps_plot_style_validation,
            "adaptive_eis_plot_style_validation": adaptive_eis_plot_style_validation,
            "adaptive_eis_legend_validation": adaptive_eis_legend_validation,
            "adaptive_epr_processing": adaptive_epr_processing,
            "adaptive_epr_plot_style_validation": adaptive_epr_plot_style_validation,
            "adaptive_pl_plot_style_validation": adaptive_pl_plot_style_validation,
            "adaptive_epr_direct_label_validation": adaptive_epr_direct_label_validation,
            "adaptive_epr_axis_validation": adaptive_epr_axis_validation,
            "adaptive_xrd_plot_style_validation": adaptive_xrd_plot_style_validation,
            "adaptive_xrd_axis_title_validation": adaptive_xrd_axis_title_validation,
            "adaptive_xps_workbooks": adaptive_xps_workbooks,
            "adaptive_xrd_source_validation": xrd_adaptive_source_validation,
            "bet_axis_titles": bet_product_axis_titles,
            "photocurrent_axis_titles": photocurrent_product_axis_titles,
            "current_data_validation": current_data_validation,
            "tauc_guide_cleanup_validation": tauc_guide_cleanup_validation,
            "adaptive_json_assets": {
                "style_snapshot_loaded": bool(saved_style_snapshot),
                "style_snapshot_applied": adaptive_snapshot_style_applied,
                "data_snapshot_loaded": bool(saved_data_snapshot),
                "data_snapshot_applied": bool(
                    selected_oth_json and adaptive_plot_style_policy.get("applied")
                ),
            },
            "reference_opju_loaded": False if selected_oth_json else None,
            "reference_opju_used_as_product_base": False,
        },
        "external_reference_preview": external_reference_preview,
        "external_reference_plot_sequence": plot_sequence,
        "saved_style_snapshot": {"loaded": bool(saved_style_snapshot)},
        "exemplar_style": reference_style_snapshot,
        "product_style": product_style,
        "strict_style_readback": strict_readback,
        "conformance": conformance,
        "adaptive_oth_json_validation": adaptive_validation,
        "adaptive_xps_plot_style_validation": adaptive_xps_plot_style_validation,
        "adaptive_eis_plot_style_validation": adaptive_eis_plot_style_validation,
        "adaptive_eis_legend_validation": adaptive_eis_legend_validation,
        "adaptive_epr_processing": adaptive_epr_processing,
        "adaptive_epr_plot_style_validation": adaptive_epr_plot_style_validation,
        "adaptive_pl_plot_style_validation": adaptive_pl_plot_style_validation,
        "adaptive_epr_direct_label_validation": adaptive_epr_direct_label_validation,
        "adaptive_epr_axis_validation": adaptive_epr_axis_validation,
        "adaptive_xrd_plot_style_validation": adaptive_xrd_plot_style_validation,
        "adaptive_xrd_axis_title_validation": adaptive_xrd_axis_title_validation,
        "adaptive_xps_workbooks": adaptive_xps_workbooks,
        "adaptive_xrd_source_validation": xrd_adaptive_source_validation,
        "bet_axis_titles": bet_product_axis_titles,
        "photocurrent_axis_titles": photocurrent_product_axis_titles,
        "current_data_snapshot": current_data_snapshot,
        "current_data_validation": current_data_validation,
        "xps_component_fill": objects_io._saved_format_theme_xps_fill_intent(product),
        "reopened_graph": reopened_graph,
        "tif_resolution_evidence": tif.get("evidence", {}),
        "line_width_policy_pt": _conformance_mod._verified_otpu_required_line_width_pt(
            product.product_key,
            style,
        ),
        "axis_title_bold_policy": style.font_bold,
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
            "message": (
                "Requested independent reference graph page does not exist: "
                f"{graph_name}"
            ),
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
