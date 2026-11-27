from __future__ import annotations

from pathlib import Path
import shutil

from src.core import template_product_builder as _template_product_builder_mod
from src.core.origin_runtime import copy_runtime_artifact as _copy_runtime_artifact
from src.core.output_sanitizer import scrub_output_text
from src.core.template_product_builder import _strict_style_readback
from src.core.template_product_builder import template_plot_type_for_header
from src.core.template_product_common import ProductContext
from src.core.template_product_common import _product_output_path
from src.origin import conformance as _origin_conformance_mod
from src.origin import operations as _origin_operations_mod
from src.origin import style_mimic as _origin_style_mimic_mod
from src.origin import user_style as _origin_user_style_mod
from src.origin.operations import quote_labtalk
from src.origin.user_style import ResolvedPlotStyle
from src.processors.base import safe_name
from src.core.template_format import axis_ranges
from src.core.template_format import conformance as _conformance_mod
from src.core.template_format import export_oth_json
from src.core.template_format import legends_styles
from src.core.template_format import objects_io
from src.core.template_format import xrd_policies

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
