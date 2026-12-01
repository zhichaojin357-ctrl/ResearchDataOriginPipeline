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
from src.core.template_product_common import ProductContext
from src.core.template_product_common import _product_output_path
from src.origin import conformance as _origin_conformance_mod
from src.origin import operations as _origin_operations_mod
from src.origin import style_mimic as _origin_style_mimic_mod
from src.origin.style_registry import origin_style_asset_read_scope
from src.origin.template_format import build_template_dataset_updates
from src.origin.template_format import build_template_format_plan
from src.origin.user_style import ResolvedPlotStyle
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
    preserve_exemplar_style: bool = False,
    asset_only: bool = False,
    origin_style_mode: str = "auto",
) -> dict[str, object]:
    """Formal routes use a verified project asset (fixed OTPU or adaptive OTH+JSON).

    Only the explicit exemplar-driven diagnostic mode replaces the data in an
    isolated copy of the reviewed OPJU and keeps its style exactly.
    """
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
        style_asset = None
        if not preserve_exemplar_style:
            if project_root is None:
                return {"ok": False, "message": "A project root is required to select a verified Origin style asset."}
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
            plan = build_template_format_plan(
                product.product_key,
                opju_path=plan_opju,
                style_package_path=style_asset.format_theme_path if style_asset else None,
                graph_page=style_asset.graph_page if style_asset else "",
                reference_preview_png=runtime_reference_png,
                product_preview_png=runtime_preview_png,
                # The plan records the template stage; user overrides come after it.
                curve_line_width_pt=style.template_baseline().line_width_pt,
                axis_title_bold=style.template_baseline().font_bold,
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
            return _export_reference_opju_template_base(
                operations,
                product,
                style,
                plan,
                runtime_reference=runtime_reference,
                runtime_origin=runtime_origin,
                runtime_reference_png=runtime_reference_png,
                runtime_preview_png=runtime_preview_png,
                runtime_tif=runtime_tif,
                runtime_template_debug=runtime_template_debug,
                runtime_generated_debug=runtime_generated_debug,
            )
    except Exception as exc:
        return {
            "ok": False,
            "message": scrub_output_text(str(exc), output_root=product.type_root.parent),
            "traceback": scrub_output_text(traceback.format_exc(), output_root=product.type_root.parent),
        }
    finally:
        _close_origin_and_cleanup_runtime(operations, runtime_cleanup_path, product)


def _export_reference_opju_template_base(
    operations: object,
    product: ProductContext,
    style: ResolvedPlotStyle,
    plan: object,
    *,
    runtime_reference: Path,
    runtime_origin: Path,
    runtime_reference_png: Path,
    runtime_preview_png: Path,
    runtime_tif: Path,
    runtime_template_debug: Path,
    runtime_generated_debug: Path,
) -> dict[str, object]:
    """Exemplar-driven diagnostics: replace the data in an isolated copy of the
    reviewed OPJU, keep its style, legend and graph objects exactly, then save,
    reopen and export."""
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
    reference_data_snapshot = _origin_style_assets_mod.read_graph_data_snapshot(
        operations,
        graph_name,
        source_label=runtime_reference.name,
    )
    replacement = apply_template_base_data_replacement(operations, product, graph_name)
    if not replacement.get("ok"):
        return {
            "ok": False,
            "message": str(replacement.get("message") or "template base data replacement failed"),
            "template_format_plan": plan.to_dict(),
            "template_base_replacement": replacement,
            "exemplar_style": exemplar_style,
        }
    legend_policy = {
        "mode": "template_legend_object_preserved",
        "applied": False,
        "style_mutation_blocked": True,
        "reason": "Strict exemplar mode preserves the template legend and graph objects unchanged.",
    }
    legend_layout = legends_styles._place_native_legend(operations, graph_name, product)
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
    product_data_snapshot = _origin_style_assets_mod.read_graph_data_snapshot(
        operations,
        reopened_graph,
        source_label=runtime_origin.name,
    )
    same_data_comparison = compare_graph_data_snapshots(
        reference_data_snapshot,
        product_data_snapshot,
        require_explicit_plotdata_mapping=True,
    )
    conformance = _origin_conformance_mod.compare_style_snapshots(
        exemplar_snapshot,
        product_snapshot,
        required_line_width_pt=None,
        require_axis_title_bold=False,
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
            "style_contract": "preserve_exemplar_exact",
        },
        "xps_component_fill": objects_io._template_base_xps_fill_intent(product, replacement),
        "reopened_graph": reopened_graph,
        "tif_resolution_evidence": tif.get("evidence", {}),
        "line_width_policy_pt": None,
        "line_width_reference_origin_units": list(exemplar_snapshot.plot_line_widths),
        "axis_title_bold_policy": None,
        "axis_title_bold_reference": _style_snapshot_axis_title_bold_required(exemplar_snapshot.to_dict()),
        "one_to_one_pixel_comparison_eligible": bool(
            same_data_comparison.get("same_data")
        ),
    }


def _close_origin_and_cleanup_runtime(
    operations: object,
    runtime_cleanup_path: Path | None,
    product: ProductContext,
) -> None:
    """Close the task-owned Origin and remove its runtime folder; raise if either step failed."""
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
