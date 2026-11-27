from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import shutil
import tempfile
import traceback

from src.core import origin_runtime as _origin_runtime_mod
from src.core import origin_style_assets as _origin_style_assets_mod
from src.core import template_product_builder as _template_product_builder_mod
from src.core.origin_runtime import copy_runtime_artifact as _copy_runtime_artifact
from src.core.origin_runtime import neutral_origin_runtime_root as _neutral_origin_runtime_root
from src.core.origin_style_assets import compare_graph_data_snapshots
from src.core.output_sanitizer import scrub_output_text
from src.core.template_inputs import template_input_scope
from src.core.template_product_builder import _strict_style_readback
from src.core.template_product_builder import _style_snapshot_axis_title_bold_required
from src.core.template_product_builder import template_plot_type_for_header
from src.core.template_product_common import ProductContext
from src.core.template_product_common import _product_output_path
from src.origin import conformance as _origin_conformance_mod
from src.origin import operations as _origin_operations_mod
from src.origin import style_mimic as _origin_style_mimic_mod
from src.origin import user_style as _origin_user_style_mod
from src.origin.embedded_template_snapshots import embedded_template_snapshot
from src.origin.operations import quote_labtalk
from src.origin.style_registry import origin_style_asset_read_scope
from src.origin.template_format import build_template_dataset_updates
from src.origin.template_format import build_template_format_plan
from src.origin.user_style import ResolvedPlotStyle
from src.processors.base import safe_name
from src.core.template_format import axis_ranges
from src.core.template_format import conformance as _conformance_mod
from src.core.template_format import dispatch
from src.core.template_format import export_oth_json
from src.core.template_format import export_otpu
from src.core.template_format import legends_styles
from src.core.template_format import objects_io
from src.core.template_format import xrd_policies
from src.core.template_format.constants import _OriginLifecycleFailure

def apply_template_base_data_replacement(operations: object, product: ProductContext, graph_name: str) -> dict[str, object]:
    plot_names_result = objects_io._read_template_plot_dataset_names(operations, graph_name)
    if not plot_names_result["ok"]:
        return {"ok": False, "message": str(plot_names_result.get("message") or "plot dataset read failed")}
    plot_dataset_names = list(plot_names_result["plot_dataset_names"])
    headers, rows = objects_io._read_processed_csv(product.processed_data)
    headers, rows, column_mapping = objects_io._template_base_ordered_processed_table(product, headers, rows)
    updates = build_template_dataset_updates(
        plot_dataset_names,
        headers,
        rows,
        allow_partial=True,
        paired_xy_columns=product.product_key == "XRD" and xrd_policies._xrd_standard_card_keeps_line_sample_legend(product),
    )
    if updates.status not in {"ready", "partial"}:
        return {
            "ok": False,
            "message": "; ".join(updates.warnings) or "template dataset update plan is blocked",
            "template_dataset_updates": updates.to_dict(),
        }
    replaced = operations.replace_template_workbook_columns(updates.workbook_columns)
    if not getattr(replaced, "ok", False):
        return {
            "ok": False,
            "message": getattr(replaced, "message", "template workbook replacement failed"),
            "template_dataset_updates": updates.to_dict(),
        }
    return {
        "ok": True,
        "message": "Template workbook columns replaced from processed data.",
        "template_dataset_updates": updates.to_dict(),
        "replace_result": getattr(replaced, "payload", {}),
        "processed_headers": headers,
        "processed_column_mapping": column_mapping,
        "template_plot_layers_read": plot_names_result["layers_read"],
    }


def export_template_base_product_with_origin(
    product: ProductContext,
    style: ResolvedPlotStyle,
    *,
    project_root: Path | None = None,
    prefer_project_style_asset: bool = True,
    preserve_exemplar_style: bool = False,
    asset_only: bool = False,
    origin_style_mode: str = "auto",
) -> dict[str, object]:
    try:
        with origin_style_asset_read_scope(), template_input_scope():
            return _export_template_base_product_with_origin_impl(
                product,
                style,
                project_root=project_root,
                prefer_project_style_asset=prefer_project_style_asset,
                preserve_exemplar_style=preserve_exemplar_style,
                asset_only=asset_only,
                origin_style_mode=origin_style_mode,
            )
    except _OriginLifecycleFailure as exc:
        return {
            "ok": False,
            "message": str(exc),
            "origin_runtime_cleanup": exc.payload,
        }


def _export_template_base_product_with_origin_impl(
    product: ProductContext,
    style: ResolvedPlotStyle,
    *,
    project_root: Path | None = None,
    prefer_project_style_asset: bool = True,
    preserve_exemplar_style: bool = False,
    asset_only: bool = False,
    origin_style_mode: str = "auto",
) -> dict[str, object]:
    operations = None
    runtime_cleanup_path: Path | None = None
    try:
        if asset_only and preserve_exemplar_style:
            return {"ok": False, "message": "asset-only export cannot preserve an external exemplar"}
        if asset_only and product.external_reference_opju is not None:
            product = replace(
                product,
                external_reference_opju=None,
                external_reference_graph="",
                external_reference_source="",
            )
        style_decision: dict[str, object] | None = None
        if (
            project_root is not None
            and prefer_project_style_asset
            and not preserve_exemplar_style
        ):
            style_decision, style_asset = dispatch._resolve_origin_style_execution_route(
                project_root,
                product,
                requested_mode=origin_style_mode,
                asset_only=asset_only,
            )
            if not bool(style_decision.get("ok")):
                return {
                    "ok": False,
                    "message": str(
                        style_decision.get("message")
                        or "Origin style execution route is blocked."
                    ),
                    "origin_style_decision": style_decision,
                    "origin_processing": dispatch._style_execution_metadata(style_decision),
                }
        else:
            style_asset = None
        neutral_root = _neutral_origin_runtime_root()
        with tempfile.TemporaryDirectory(prefix="rdop_origin_", dir=neutral_root, ignore_cleanup_errors=True) as runtime_text:
            runtime = Path(runtime_text)
            runtime_cleanup_path = runtime
            reference_source = product.reference_opju_copy
            runtime_reference = runtime / reference_source.name
            plan_opju: Path | None = None
            if (
                not asset_only
                and (style_asset is None or style_asset.runtime_asset_kind not in {"otpu", "oth_json"})
                and reference_source.suffix.casefold() in {".opju", ".opj"}
                and reference_source.is_file()
            ):
                shutil.copy2(reference_source, runtime_reference)
                plan_opju = runtime_reference
            runtime_origin = runtime / product.origin_file.name
            runtime_reference_png = runtime / product.reference_preview_png.name
            runtime_preview_png = runtime / product.preview_png.name
            runtime_tif = runtime / product.figure_tif.name
            runtime_debug = runtime / "debug"
            runtime_template_debug = runtime_debug / "template_preview.png"
            runtime_generated_debug = runtime_debug / "generated_preview.png"
            operations = _origin_operations_mod.connect_origin(entrypoint="Origin.Application", isolated=True, visible=False)
            if (
                style_asset is not None
                and style_asset.runtime_asset_kind == "otpu"
                and style_asset.runtime_asset_path is not None
            ):
                result = export_otpu._export_verified_graph_template_product_with_origin(
                    operations,
                    product,
                    style,
                    style_asset,
                    runtime_dir=runtime,
                )
                return dispatch._attach_style_execution_decision(result, style_decision)
            embedded_snapshot = embedded_template_snapshot(product.product_key)
            embedded_available = embedded_snapshot is not None

            plan = build_template_format_plan(
                product.product_key,
                opju_path=plan_opju,
                style_package_path=style_asset.format_theme_path if style_asset else None,
                graph_page=style_asset.graph_page if style_asset else (embedded_snapshot.graph_page if embedded_snapshot is not None else ""),
                reference_preview_png=runtime_reference_png,
                product_preview_png=runtime_preview_png,
                curve_line_width_pt=style.line_width_pt,
                axis_title_bold=style.font_bold,
                embedded_snapshot_available=embedded_available and plan_opju is None and style_asset is None,
            )
            if not plan.can_execute:
                return {"ok": False, "message": "; ".join(plan.warnings), "template_format_plan": plan.to_dict()}
            if plan.mode == "saved_format_theme":
                project_reference_opju, project_reference_graph, require_project_reference = (
                    dispatch._saved_theme_reference_policy(
                        style_asset,
                        style_decision,
                        asset_only=asset_only,
                    )
                )
                if product.product_key == "XRD" and str(style_decision.get("selected_mode")) == "oth-json":
                    project_reference_opju = getattr(style_asset, "template_opju_path", None)
                    project_reference_graph = str(getattr(style_asset, "graph_page", "") or "")
                    require_project_reference = bool(asset_only)
                result = export_oth_json._export_saved_format_theme_product_with_origin(
                    operations,
                    product,
                    style,
                    plan,
                    project_reference_opju=project_reference_opju,
                    project_reference_graph=project_reference_graph,
                    require_project_reference=require_project_reference,
                    runtime_dir=runtime,
                    style_snapshot_path=getattr(style_asset, "style_snapshot_path", None),
                    data_snapshot_path=getattr(style_asset, "data_snapshot_path", None),
                    style_execution_decision=style_decision,
                )
                return dispatch._attach_style_execution_decision(result, style_decision)
            if plan.mode == "embedded_template_snapshot" and embedded_snapshot is not None:
                return _export_template_snapshot_fallback_product_with_origin(
                    operations,
                    product,
                    style,
                    plan,
                    embedded_snapshot,
                    {
                        "ok": False,
                        "message": "External OPJU template was not used; script-embedded Origin template snapshot selected.",
                        "embedded_template_snapshot": True,
                    },
                    runtime_origin=runtime_origin,
                    runtime_reference_png=runtime_reference_png,
                    runtime_preview_png=runtime_preview_png,
                    runtime_tif=runtime_tif,
                    runtime_template_debug=runtime_template_debug,
                    runtime_generated_debug=runtime_generated_debug,
                    preserve_exemplar_style=preserve_exemplar_style,
                )
            if not runtime_reference.is_file():
                return {"ok": False, "message": "Template OPJU copy was not available.", "template_format_plan": plan.to_dict()}

            exemplar_snapshot = _origin_style_mimic_mod.extract_style_snapshot(operations, runtime_reference)
            exemplar_style = exemplar_snapshot.to_dict()
            graph_name = str(exemplar_snapshot.graph_page or "")
            if not graph_name:
                return {
                    "ok": False,
                    "message": "No graph page was available in the template OPJU copy.",
                    "template_format_plan": plan.to_dict(),
                    "exemplar_style": exemplar_style,
                }
            plan = build_template_format_plan(
                product.product_key,
                opju_path=runtime_reference,
                graph_page=graph_name,
                reference_preview_png=runtime_reference_png,
                product_preview_png=runtime_preview_png,
                curve_line_width_pt=style.line_width_pt,
                axis_title_bold=style.font_bold,
            )
            operations.export_graph(graph_name, runtime_reference_png, "png", dpi=style.export_dpi)
            operations.export_graph(graph_name, runtime_template_debug, "png", dpi=style.export_dpi)
            operations.new_project()
            exemplar_snapshot = _origin_style_mimic_mod.extract_style_snapshot(operations, runtime_reference)
            exemplar_style = exemplar_snapshot.to_dict()
            graph_name = str(exemplar_snapshot.graph_page or graph_name)
            reference_data_snapshot = (
                _origin_style_assets_mod.read_graph_data_snapshot(
                    operations,
                    graph_name,
                    source_label=runtime_reference.name,
                )
                if preserve_exemplar_style
                else {}
            )
            try:
                replacement = apply_template_base_data_replacement(
                    operations,
                    product,
                    graph_name,
                )
            except Exception as exc:
                if not preserve_exemplar_style and objects_io._can_use_template_snapshot_fallback(product):
                    replacement_failure = {
                        "ok": False,
                        "message": scrub_output_text(str(exc), output_root=product.type_root.parent),
                        "traceback": scrub_output_text(traceback.format_exc(), output_root=product.type_root.parent),
                    }
                    return _export_template_snapshot_fallback_product_with_origin(
                        operations,
                        product,
                        style,
                        plan,
                        exemplar_snapshot,
                        replacement_failure,
                        runtime_origin=runtime_origin,
                        runtime_reference_png=runtime_reference_png,
                        runtime_preview_png=runtime_preview_png,
                        runtime_tif=runtime_tif,
                        runtime_template_debug=runtime_template_debug,
                        runtime_generated_debug=runtime_generated_debug,
                        preserve_exemplar_style=preserve_exemplar_style,
                    )
                raise
            if not replacement.get("ok"):
                if not preserve_exemplar_style and objects_io._can_use_template_snapshot_fallback(product):
                    return _export_template_snapshot_fallback_product_with_origin(
                        operations,
                        product,
                        style,
                        plan,
                        exemplar_snapshot,
                        replacement,
                        runtime_origin=runtime_origin,
                        runtime_reference_png=runtime_reference_png,
                        runtime_preview_png=runtime_preview_png,
                        runtime_tif=runtime_tif,
                        runtime_template_debug=runtime_template_debug,
                        runtime_generated_debug=runtime_generated_debug,
                        preserve_exemplar_style=preserve_exemplar_style,
                    )
                return {
                    "ok": False,
                    "message": str(replacement.get("message") or "template base data replacement failed"),
                    "template_format_plan": plan.to_dict(),
                    "template_base_replacement": replacement,
                    "exemplar_style": exemplar_style,
                }

            if not preserve_exemplar_style:
                objects_io._apply_template_base_global_policies(
                    operations,
                    graph_name,
                    product,
                    style,
                    template_axis_titles=exemplar_snapshot.audit_string_values,
                )
                _origin_user_style_mod.apply_resolved_style_overrides(operations, graph_name, style)
            if preserve_exemplar_style:
                legend_policy: dict[str, object] = {
                    "mode": "template_legend_object_preserved",
                    "applied": False,
                    "style_mutation_blocked": True,
                    "reason": "Strict exemplar mode preserves the template legend and graph objects unchanged.",
                }
            else:
                legend_entries = legends_styles._plain_text_legend_entries(product, exemplar_snapshot)
                xrd_keep_line_legend = xrd_policies._xrd_standard_card_keeps_line_sample_legend(product)
                if xrd_keep_line_legend:
                    preserved_legend_policy = objects_io._format_preserved_line_sample_legend(operations, graph_name, style)
                    xrd_card_label_policy = xrd_policies._apply_xrd_standard_card_legend_and_label(
                        operations,
                        graph_name,
                        product,
                        legend_entries,
                        style,
                    )
                    legend_anchor_policy = {
                        "applied": False,
                        "reason": "xrd_standard_card_keeps_template_line_sample_legend",
                    }
                    xrd_plain_label_policy = {
                        "applied": False,
                        "reason": "xrd_standard_card_keeps_template_line_sample_legend",
                    }
                else:
                    legend_anchor_policy = {"applied": False, "reason": "native_legend_layout_deferred"}
                    if product.product_key == "XRD":
                        xrd_plain_label_policy = xrd_policies._apply_xrd_template_plain_legend_labels(
                            operations,
                            graph_name,
                            product,
                            legend_entries,
                            style,
                        )
                    else:
                        legends_styles._update_template_native_legend(
                            operations,
                            graph_name,
                            legend_entries,
                            style,
                        )
                        xrd_plain_label_policy = xrd_policies._apply_xrd_template_plain_legend_labels(
                            operations,
                            graph_name,
                            product,
                            legend_entries,
                            style,
                        )
                legend_policy = legends_styles._plain_text_legend_policy(
                    product,
                    entries=legend_entries,
                    anchor_policy=legend_anchor_policy,
                    xrd_plain_label_policy=xrd_plain_label_policy,
                    line_samples_removed=product.product_key == "XRD" and not xrd_keep_line_legend,
                    preserved_line_sample_policy=preserved_legend_policy if xrd_keep_line_legend else None,
                    xrd_card_label_policy=xrd_card_label_policy if xrd_keep_line_legend else None,
                    xrd_standard_card_reference_sticks_present=xrd_keep_line_legend,
                )
            legend_layout = _origin_operations_mod.avoid_native_legend_overlap(operations, graph_name)
            if not getattr(legend_layout, "ok", False):
                return {
                    "ok": False,
                    "message": getattr(legend_layout, "message", "native legend layout failed"),
                    "exemplar_style": exemplar_style,
                    "native_legend_layout": getattr(legend_layout, "payload", {}),
                }
            saved = operations.save_project(runtime_origin)
            if not getattr(saved, "ok", False):
                return {"ok": False, "message": getattr(saved, "message", "project save failed"), "exemplar_style": exemplar_style}

            operations.new_project()
            loaded = operations.load_project(runtime_origin)
            if not getattr(loaded, "ok", False):
                return {"ok": False, "message": getattr(loaded, "message", "saved product reload failed"), "exemplar_style": exemplar_style}
            pages = operations.list_worksheets().payload.get("pages", [])
            graph_pages = [str(item["name"]) for item in pages if item.get("type") == "graph"]
            reopened_graph = graph_name if graph_name in graph_pages else (graph_pages[0] if graph_pages else graph_name)
            product_snapshot = _origin_style_mimic_mod.read_graph_style_snapshot(
                operations,
                reopened_graph,
                source_label=product.origin_file.name,
                graph_pages=graph_pages,
                prefer_custom_rgb=product.product_key == "Mott-Schottky",
            )
            product_data_snapshot = (
                _origin_style_assets_mod.read_graph_data_snapshot(
                    operations,
                    reopened_graph,
                    source_label=runtime_origin.name,
                )
                if preserve_exemplar_style
                else {}
            )
            same_data_comparison = (
                compare_graph_data_snapshots(
                    reference_data_snapshot,
                    product_data_snapshot,
                    require_explicit_plotdata_mapping=True,
                )
                if preserve_exemplar_style
                else {
                    "status": "not_evaluated",
                    "same_data": False,
                    "reasons": [
                        "Same-data exact comparison is reserved for explicit exemplar diagnostics."
                    ],
                }
            )
            conformance = _origin_conformance_mod.compare_style_snapshots(
                exemplar_snapshot,
                product_snapshot,
                required_line_width_pt=None if preserve_exemplar_style else style.line_width_pt,
                require_axis_title_bold=not preserve_exemplar_style,
            )
            strict_readback = _strict_style_readback(product_snapshot.to_dict())
            png = operations.export_graph(reopened_graph, runtime_preview_png, "png", dpi=style.export_dpi)
            tif = _template_product_builder_mod._export_native_tif_with_physical_validation(
                operations,
                reopened_graph,
                runtime_tif,
                dpi=style.export_dpi,
            )
            operations.export_graph(reopened_graph, runtime_generated_debug, "png", dpi=style.export_dpi)
            metadata_warnings = [
                warning
                for warning in (
                    objects_io._strip_raster_metadata(runtime_reference_png, dpi=style.export_dpi),
                    objects_io._strip_raster_metadata(runtime_preview_png, dpi=style.export_dpi),
                )
                if warning
            ]
            missing = [
                path
                for path in (runtime_origin, runtime_reference_png, runtime_preview_png, runtime_tif)
                if not path.exists() or path.stat().st_size == 0
            ]
            if missing:
                return {
                    "ok": False,
                    "message": "missing artifacts: " + "; ".join(path.name for path in missing),
                    "template_format_plan": plan.to_dict(),
                    "template_base_replacement": replacement,
                    "exemplar_style": exemplar_style,
                    "product_style": product_snapshot.to_dict(),
                    "conformance": conformance.to_dict(),
                }
            if not getattr(png, "ok", False) or not bool(tif.get("ok")):
                return {
                    "ok": False,
                    "message": scrub_output_text(
                        f"{getattr(png, 'message', '')}; {tif.get('message', '')}",
                        output_root=product.type_root.parent,
                    ),
                    "template_format_plan": plan.to_dict(),
                    "template_base_replacement": replacement,
                    "exemplar_style": exemplar_style,
                }
            operations.new_project()
            _copy_runtime_artifact(runtime_origin, product.origin_file)
            _copy_runtime_artifact(runtime_reference_png, product.reference_preview_png)
            _copy_runtime_artifact(runtime_preview_png, product.preview_png)
            _copy_runtime_artifact(runtime_tif, product.figure_tif)
            if runtime_template_debug.exists():
                _copy_runtime_artifact(runtime_template_debug, product.type_root / "debug" / "template_preview.png")
            if runtime_generated_debug.exists():
                _copy_runtime_artifact(runtime_generated_debug, product.type_root / "debug" / "generated_preview.png")
        return {
            "ok": True,
            "message": "Origin template-base export succeeded after save/reopen/readback.",
            "template_format_plan": plan.to_dict(),
            "template_base_replacement": replacement,
            "exemplar_style": exemplar_style,
            "product_style": product_snapshot.to_dict(),
            "conformance": conformance.to_dict(),
            "strict_style_readback": strict_readback,
            "same_data_comparison": same_data_comparison,
            "reference_graph_data": objects_io._compact_graph_data_snapshot(reference_data_snapshot),
            "product_graph_data": objects_io._compact_graph_data_snapshot(product_data_snapshot),
            "origin_processing": {
                "required": True,
                "applied": True,
                "method": "opju_template_base_workbook_replacement",
                "processing_location": "Origin template-base workbook replacement",
                "source_opju_copy": _product_output_path(product.type_root.parent, product.reference_opju_copy),
                "graph_page": reopened_graph,
                "raster_metadata_stripped": not metadata_warnings,
                "metadata_warnings": metadata_warnings,
                "tif_resolution_evidence": tif.get("evidence", {}),
                "legend_policy": legend_policy,
                "style_contract": (
                    "preserve_exemplar_exact"
                    if preserve_exemplar_style
                    else "apply_resolved_style_policy"
                ),
            },
            "xps_component_fill": objects_io._template_base_xps_fill_intent(product, replacement),
            "reopened_graph": reopened_graph,
            "tif_resolution_evidence": tif.get("evidence", {}),
            "line_width_policy_pt": None if preserve_exemplar_style else style.line_width_pt,
            "line_width_reference_origin_units": (
                list(exemplar_snapshot.plot_line_widths)
                if preserve_exemplar_style
                else []
            ),
            "axis_title_bold_policy": None if preserve_exemplar_style else style.font_bold,
            "axis_title_bold_reference": (
                _style_snapshot_axis_title_bold_required(exemplar_snapshot.to_dict())
                if preserve_exemplar_style
                else None
            ),
            "one_to_one_pixel_comparison_eligible": bool(
                same_data_comparison.get("same_data")
            ),
        }
    except Exception as exc:
        return {
            "ok": False,
            "message": scrub_output_text(str(exc), output_root=product.type_root.parent),
            "traceback": scrub_output_text(traceback.format_exc(), output_root=product.type_root.parent),
        }
    finally:
        close_result = None
        close_exception = ""
        if operations is not None:
            try:
                close_result = operations.close()
            except Exception as exc:
                close_exception = f"{type(exc).__name__}: {exc}"
        try:
            cleanup_result = _origin_runtime_mod.cleanup_origin_runtime_directory(runtime_cleanup_path)
        except Exception as exc:
            cleanup_result = {
                "ok": False,
                "status": "cleanup_raised",
                "attempts": 0,
                "runtime_directory": runtime_cleanup_path.name if runtime_cleanup_path is not None else "",
                "error": f"{type(exc).__name__}: {exc}",
            }
        if (
            bool(close_exception)
            or (close_result is not None and not getattr(close_result, "ok", False))
            or not bool(cleanup_result.get("ok"))
        ):
            try:
                failure_payload = objects_io._record_origin_runtime_cleanup_failure(
                    product,
                    close_result=close_result,
                    close_exception=close_exception,
                    cleanup_result=cleanup_result,
                )
            except Exception as exc:
                failure_payload = {
                    "status": "failed",
                    "origin_close_ok": not bool(close_exception)
                    and (close_result is None or bool(getattr(close_result, "ok", False))),
                    "origin_close_message": scrub_output_text(
                        close_exception
                        or (getattr(close_result, "message", "") if close_result is not None else ""),
                        output_root=product.type_root.parent,
                    ),
                    "runtime_cleanup": dict(cleanup_result),
                    "diagnostic_write_error": scrub_output_text(
                        f"{type(exc).__name__}: {exc}",
                        output_root=product.type_root.parent,
                    ),
                }
            raise _OriginLifecycleFailure(failure_payload)


def _export_template_snapshot_fallback_product_with_origin(
    operations: object,
    product: ProductContext,
    style: ResolvedPlotStyle,
    plan: object,
    exemplar_snapshot: object,
    replacement_failure: dict[str, object],
    *,
    runtime_origin: Path,
    runtime_reference_png: Path,
    runtime_preview_png: Path,
    runtime_tif: Path,
    runtime_template_debug: Path,
    runtime_generated_debug: Path,
    preserve_exemplar_style: bool = False,
) -> dict[str, object]:
    if not runtime_reference_png.is_file() or runtime_reference_png.stat().st_size == 0:
        return {
            "ok": False,
            "message": "Snapshot fallback requires an independent reference preview; the generated product preview cannot be reused as its own reference.",
            "template_format_plan": plan.to_dict(),
            "template_base_replacement": replacement_failure,
            "exemplar_style": exemplar_snapshot.to_dict(),
            "reference_preview": {
                "required": True,
                "available": False,
                "generated_preview_reuse_blocked": True,
            },
        }
    headers, rows = objects_io._read_processed_csv(product.processed_data)
    if len(headers) < 2:
        return {
            "ok": False,
            "message": "processed CSV must contain at least one X column and one Y column",
            "template_format_plan": plan.to_dict(),
            "template_base_replacement": replacement_failure,
            "exemplar_style": exemplar_snapshot.to_dict(),
        }

    operations.new_project()
    imported = operations.import_csv_to_worksheet(product.processed_data, book_name=f"{product.slug}_data")
    if not getattr(imported, "ok", False):
        return {
            "ok": False,
            "message": getattr(imported, "message", "CSV import failed"),
            "template_format_plan": plan.to_dict(),
            "template_base_replacement": replacement_failure,
            "exemplar_style": exemplar_snapshot.to_dict(),
        }
    book_name = str(imported.payload["book_name"])
    graph_name = safe_name(product.slug)[:24] or "TemplateGraph"
    plot_pairs = objects_io._processed_csv_plot_pairs(product, headers)
    if not plot_pairs:
        return {
            "ok": False,
            "message": "processed CSV does not contain plottable column pairs",
            "template_format_plan": plan.to_dict(),
            "template_base_replacement": replacement_failure,
            "exemplar_style": exemplar_snapshot.to_dict(),
        }
    first_header = headers[plot_pairs[0][1] - 1] if plot_pairs[0][1] - 1 < len(headers) else ""
    created = operations.create_graph(
        graph_name,
        book_name,
        "Sheet1",
        plot_pairs[0][0],
        plot_pairs[0][1],
        plot_type=template_plot_type_for_header(product.product_key, str(first_header), product.plot_type),
    )
    if not getattr(created, "ok", False):
        return {
            "ok": False,
            "message": getattr(created, "message", "graph creation failed"),
            "template_format_plan": plan.to_dict(),
            "template_base_replacement": replacement_failure,
            "exemplar_style": exemplar_snapshot.to_dict(),
        }
    graph_name = str(created.payload.get("graph_name") or graph_name)
    for x_col, y_col in plot_pairs[1:]:
        header = headers[y_col - 1] if y_col - 1 < len(headers) else ""
        added = operations.add_plot_to_graph(
            graph_name,
            book_name,
            "Sheet1",
            x_col,
            y_col,
            plot_type=template_plot_type_for_header(product.product_key, str(header), product.plot_type),
        )
        if not getattr(added, "ok", False):
            return {
                "ok": False,
                "message": getattr(added, "message", f"plot add failed for columns {x_col}/{y_col}"),
                "template_format_plan": plan.to_dict(),
                "template_base_replacement": replacement_failure,
                "exemplar_style": exemplar_snapshot.to_dict(),
            }

    if not _origin_style_mimic_mod.apply_style_snapshot(
        operations,
        graph_name,
        exemplar_snapshot,
        apply_default_font=not preserve_exemplar_style,
    ) and hasattr(operations, "apply_graph4_fixed_style"):
        operations.apply_graph4_fixed_style(graph_name)
    if preserve_exemplar_style and hasattr(operations, "set_graph_font"):
        operations.set_graph_font(
            graph_name,
            font_name=style.font_family,
            axis_title_size=style.axis_title_font_size,
            x_tick_label_size=style.x_tick_label_font_size,
            y_tick_label_size=style.y_tick_label_font_size,
            legend_font_size=style.legend_font_size,
            annotation_font_size=style.legend_font_size,
        )
    if preserve_exemplar_style:
        legends_styles._apply_exemplar_axis_title_text(operations, graph_name, exemplar_snapshot)
    elif hasattr(operations, "set_axis_labels"):
        operations.set_axis_labels(graph_name, product.x_label, product.y_label, "")
    if not preserve_exemplar_style:
        objects_io._apply_template_base_global_policies(
            operations,
            graph_name,
            product,
            style,
            template_axis_titles=getattr(exemplar_snapshot, "audit_string_values", {}),
        )
        _origin_user_style_mod.apply_resolved_style_overrides(operations, graph_name, style)
    if not preserve_exemplar_style and hasattr(operations, "set_axis_and_tick_visibility"):
        operations.set_axis_and_tick_visibility(
            graph_name,
            y_axis=True,
            y_ticks=product.y_ticks,
            y_tick_values=product.y_tick_values,
        )
    data_axis_policy = axis_ranges._apply_embedded_snapshot_data_axis_range(operations, graph_name, product)
    legend_entries = legends_styles._plain_text_legend_entries(product, exemplar_snapshot)
    xrd_keep_line_legend = xrd_policies._xrd_standard_card_keeps_line_sample_legend(product)
    if xrd_keep_line_legend:
        preserved_legend_policy = objects_io._format_preserved_line_sample_legend(operations, graph_name, style)
        xrd_card_label_policy = xrd_policies._apply_xrd_standard_card_legend_and_label(
            operations,
            graph_name,
            product,
            legend_entries,
            style,
        )
        legend_anchor_policy = {
            "applied": False,
            "reason": "xrd_standard_card_keeps_template_line_sample_legend",
        }
        xrd_plain_label_policy = {
            "applied": False,
            "reason": "xrd_standard_card_keeps_template_line_sample_legend",
        }
    else:
        legend_anchor_policy = {"applied": False, "reason": "native_legend_layout_deferred"}
        if product.product_key == "XRD":
            xrd_plain_label_policy = xrd_policies._apply_xrd_template_plain_legend_labels(
                operations,
                graph_name,
                product,
                legend_entries,
                style,
            )
        else:
            legends_styles._update_template_native_legend(
                operations,
                graph_name,
                legend_entries,
                style,
            )
            xrd_plain_label_policy = xrd_policies._apply_xrd_template_plain_legend_labels(operations, graph_name, product, legend_entries, style)
    plot_sequence = export_oth_json._apply_external_reference_plot_sequence(
        operations,
        graph_name,
        exemplar_snapshot.to_dict(),
        product=product,
    )
    operations.run_labtalk(f'win -a "{quote_labtalk(graph_name)}"; title.show=0;')

    legend_layout = _origin_operations_mod.avoid_native_legend_overlap(operations, graph_name)
    if not getattr(legend_layout, "ok", False):
        return {
            "ok": False,
            "message": getattr(legend_layout, "message", "native legend layout failed"),
            "template_format_plan": plan.to_dict(),
            "template_base_replacement": replacement_failure,
            "exemplar_style": exemplar_snapshot.to_dict(),
            "native_legend_layout": getattr(legend_layout, "payload", {}),
        }
    saved = operations.save_project(runtime_origin)
    if not getattr(saved, "ok", False):
        return {
            "ok": False,
            "message": getattr(saved, "message", "project save failed"),
            "template_format_plan": plan.to_dict(),
            "template_base_replacement": replacement_failure,
            "exemplar_style": exemplar_snapshot.to_dict(),
        }

    operations.new_project()
    loaded = operations.load_project(runtime_origin)
    if not getattr(loaded, "ok", False):
        return {
            "ok": False,
            "message": getattr(loaded, "message", "saved product reload failed"),
            "template_format_plan": plan.to_dict(),
            "template_base_replacement": replacement_failure,
            "exemplar_style": exemplar_snapshot.to_dict(),
        }
    pages = operations.list_worksheets().payload.get("pages", [])
    graph_pages = [str(item["name"]) for item in pages if item.get("type") == "graph"]
    reopened_graph = graph_name if graph_name in graph_pages else (graph_pages[0] if graph_pages else graph_name)
    product_snapshot = _origin_style_mimic_mod.read_graph_style_snapshot(
        operations,
        reopened_graph,
        source_label=product.origin_file.name,
        graph_pages=graph_pages,
        prefer_custom_rgb=product.product_key == "Mott-Schottky",
    )
    conformance = _origin_conformance_mod.compare_style_snapshots(exemplar_snapshot, product_snapshot, required_line_width_pt=style.line_width_pt)
    strict_readback = _strict_style_readback(product_snapshot.to_dict())
    png = operations.export_graph(reopened_graph, runtime_preview_png, "png", dpi=style.export_dpi)
    tif = _template_product_builder_mod._export_native_tif_with_physical_validation(
        operations,
        reopened_graph,
        runtime_tif,
        dpi=style.export_dpi,
    )
    operations.export_graph(reopened_graph, runtime_generated_debug, "png", dpi=style.export_dpi)
    if not runtime_template_debug.exists() and runtime_reference_png.exists():
        runtime_template_debug.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(runtime_reference_png, runtime_template_debug)
    metadata_warnings = [
        warning
        for warning in (
            objects_io._strip_raster_metadata(runtime_reference_png, dpi=style.export_dpi),
            objects_io._strip_raster_metadata(runtime_preview_png, dpi=style.export_dpi),
        )
        if warning
    ]
    missing = [
        path
        for path in (runtime_origin, runtime_reference_png, runtime_preview_png, runtime_tif)
        if not path.exists() or path.stat().st_size == 0
    ]
    if missing:
        return {
            "ok": False,
            "message": "missing artifacts: " + "; ".join(path.name for path in missing),
            "template_format_plan": plan.to_dict(),
            "template_base_replacement": replacement_failure,
            "exemplar_style": exemplar_snapshot.to_dict(),
            "product_style": product_snapshot.to_dict(),
            "conformance": conformance.to_dict(),
        }
    if not getattr(png, "ok", False) or not bool(tif.get("ok")):
        return {
            "ok": False,
            "message": scrub_output_text(
                f"{getattr(png, 'message', '')}; {tif.get('message', '')}",
                output_root=product.type_root.parent,
            ),
            "template_format_plan": plan.to_dict(),
            "template_base_replacement": replacement_failure,
            "exemplar_style": exemplar_snapshot.to_dict(),
        }

    operations.new_project()
    _copy_runtime_artifact(runtime_origin, product.origin_file)
    _copy_runtime_artifact(runtime_reference_png, product.reference_preview_png)
    _copy_runtime_artifact(runtime_preview_png, product.preview_png)
    _copy_runtime_artifact(runtime_tif, product.figure_tif)
    if runtime_template_debug.exists():
        _copy_runtime_artifact(runtime_template_debug, product.type_root / "debug" / "template_preview.png")
    if runtime_generated_debug.exists():
        _copy_runtime_artifact(runtime_generated_debug, product.type_root / "debug" / "generated_preview.png")
    return {
        "ok": True,
        "message": "Origin snapshot fallback export succeeded after template workbook replacement failed.",
        "template_format_plan": plan.to_dict(),
        "template_base_replacement": {
            **replacement_failure,
            "fallback_applied": True,
        },
        "exemplar_style": exemplar_snapshot.to_dict(),
        "product_style": product_snapshot.to_dict(),
        "conformance": conformance.to_dict(),
        "strict_style_readback": strict_readback,
        "origin_processing": {
            "required": True,
            "applied": True,
            "method": "embedded_template_snapshot_graph"
            if replacement_failure.get("embedded_template_snapshot")
            else "opju_template_snapshot_fallback_graph",
            "processing_location": "Origin clean graph rebuilt from processed CSV using script-embedded template snapshot"
            if replacement_failure.get("embedded_template_snapshot")
            else "Origin clean graph rebuilt from processed CSV after template workbook replacement failed",
            "source_opju_copy": _product_output_path(product.type_root.parent, product.reference_opju_copy),
            "graph_page": reopened_graph,
            "fallback_reason": str(replacement_failure.get("message") or "template workbook replacement failed"),
            "plot_pairs": [{"x_col": x_col, "y_col": y_col} for x_col, y_col in plot_pairs],
            "plot_sequence": plot_sequence,
            "axis_range_policy": data_axis_policy,
            "raster_metadata_stripped": not metadata_warnings,
            "metadata_warnings": metadata_warnings,
            "tif_resolution_evidence": tif.get("evidence", {}),
            "legend_policy": legends_styles._plain_text_legend_policy(
                product,
                entries=legend_entries,
                anchor_policy=legend_anchor_policy,
                xrd_plain_label_policy=xrd_plain_label_policy,
                line_samples_removed=product.product_key == "XRD" and not xrd_keep_line_legend,
                preserved_line_sample_policy=preserved_legend_policy if xrd_keep_line_legend else None,
                xrd_card_label_policy=xrd_card_label_policy if xrd_keep_line_legend else None,
                xrd_standard_card_reference_sticks_present=xrd_keep_line_legend,
            ),
        },
        "xps_component_fill": objects_io._template_base_xps_fill_intent(product, {"ok": True, "template_dataset_updates": {}}),
        "reopened_graph": reopened_graph,
        "tif_resolution_evidence": tif.get("evidence", {}),
        "line_width_policy_pt": style.line_width_pt,
        "axis_title_bold_policy": style.font_bold,
    }
