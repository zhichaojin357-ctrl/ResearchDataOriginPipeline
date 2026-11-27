"""Origin COM export, styling, and 600 dpi TIFF validation."""
from __future__ import annotations

import csv
import json
import math
import re
from pathlib import Path

from src.core.image_artifacts import expected_raster_pixels, validate_tif_physical_resolution
from src.core.output_sanitizer import scrub_output_text
from src.core.template_product_common import (
    ProductContext,
    _set_bold_axis_title_objects,
    _csv_header,
    _csv_x_bounds,
)
from src.origin import conformance as _origin_conformance_mod
from src.origin import operations as _origin_operations_mod
from src.origin.operations import quote_labtalk
from src.origin import style_mimic as _style_mimic_mod
from src.origin.style_mimic import OpjuStyleSnapshot
from src.origin.text_format import origin_bold_text
from src.origin.user_style import ResolvedPlotStyle, apply_resolved_style_overrides
from src.processors.base import safe_name

from . import models as _models_mod
from . import helpers as _helpers_mod
from . import discovery as _discovery_mod


def _export_native_tif_with_physical_validation(
    operations: object,
    graph_name: str,
    target: Path,
    *,
    dpi: int,
) -> dict[str, object]:
    activated = operations.run_labtalk(f'win -a "{quote_labtalk(graph_name)}";')
    if not getattr(activated, "ok", False):
        return {"ok": False, "message": f"Could not activate reopened graph {graph_name!r} before TIFF export."}
    dimensions: dict[str, float] = {}
    for name in ("page.width", "page.height"):
        result = operations.get_labtalk_variable(name)
        if not getattr(result, "ok", False):
            return {"ok": False, "message": f"Could not read {name} from reopened graph {graph_name!r}."}
        try:
            value = float(getattr(result, "payload", {}).get("value"))
        except (TypeError, ValueError, OverflowError):
            return {"ok": False, "message": f"Reopened graph returned an invalid {name} value."}
        if not math.isfinite(value) or value <= 0:
            return {"ok": False, "message": f"Reopened graph returned a non-positive {name} value."}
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
            "message": "Origin project identity reset is unavailable before native TIFF export.",
        }
    try:
        identity = reset_identity()
    except Exception:
        return {
            "ok": False,
            "message": "Origin project identity reset failed before native TIFF export.",
        }
    if not getattr(identity, "ok", False):
        return {
            "ok": False,
            "message": "Origin project identity verification failed before native TIFF export.",
        }
    reactivated = operations.run_labtalk(f'win -a "{quote_labtalk(graph_name)}";')
    if not getattr(reactivated, "ok", False):
        return {
            "ok": False,
            "message": f"Could not reactivate reopened graph {graph_name!r} after project identity reset.",
        }
    exported = operations.export_graph(
        graph_name,
        target,
        "tif",
        dpi=dpi,
        pixel_width=expected_width,
    )
    if not getattr(exported, "ok", False):
        return {
            "ok": False,
            "message": getattr(exported, "message", "Origin native TIFF export failed"),
        }
    try:
        evidence = validate_tif_physical_resolution(
            target,
            page_width_origin_units=dimensions["page.width"],
            page_height_origin_units=dimensions["page.height"],
            dpi=dpi,
        ).as_dict()
    except Exception as exc:
        return {
            "ok": False,
            "message": scrub_output_text(str(exc)),
        }
    evidence["path"] = target.name
    return {
        "ok": True,
        "message": "Origin native TIFF export passed physical-resolution validation.",
        "evidence": evidence,
    }


class _OriginLifecycleFinalizationError(RuntimeError):
    """Raised when an isolated Origin session cannot be confirmed closed."""


def export_template_product_with_origin(
    product: ProductContext,
    style: ResolvedPlotStyle,
) -> dict[str, object]:
    try:
        return _export_template_product_with_origin_connected(product, style)
    except _OriginLifecycleFinalizationError as exc:
        return {
            "ok": False,
            "message": str(exc),
            "failure_stage": "origin_close",
        }


def _export_template_product_with_origin_connected(
    product: ProductContext,
    style: ResolvedPlotStyle,
) -> dict[str, object]:
    operations = _origin_operations_mod.connect_origin(entrypoint="Origin.Application", isolated=True, visible=False)
    try:
        exemplar_snapshot = _discovery_mod._extract_template_product_reference_snapshot(operations, product)
        exemplar_style = exemplar_snapshot.to_dict()
        if exemplar_snapshot.graph_page:
            operations.export_graph(exemplar_snapshot.graph_page, product.reference_preview_png, "png", dpi=style.export_dpi)
            operations.export_graph(exemplar_snapshot.graph_page, product.type_root / "debug" / "template_preview.png", "png", dpi=style.export_dpi)
        operations.new_project()
        epr_origin_processing: dict[str, object] = {"required": product.product_key == "EPR", "applied": False}
        origin_processing: dict[str, object] = {"required": product.product_key != "EIS", "applied": False}
        plots_created_in_origin_processing = False
        if product.product_key == "EPR":
            epr_graph = _create_template_epr_origin_processed_graph(operations, product)
            if not epr_graph.get("ok"):
                return {"ok": False, "message": str(epr_graph.get("message")), "exemplar_style": exemplar_style}
            headers = list(epr_graph["headers"])
            book_name = str(epr_graph["book_name"])
            graph_name = str(epr_graph["graph_name"])
            epr_origin_processing = dict(epr_graph["origin_processing"])
            origin_processing = dict(epr_origin_processing)
            plots_created_in_origin_processing = True
        elif product.product_key != "EIS" and (product.type_root / "metadata" / "origin_processing_plan.json").is_file():
            processed_graph = _create_template_origin_processed_graph(operations, product)
            if not processed_graph.get("ok"):
                return {"ok": False, "message": str(processed_graph.get("message")), "exemplar_style": exemplar_style}
            headers = list(processed_graph["headers"])
            book_name = str(processed_graph["book_name"])
            graph_name = str(processed_graph["graph_name"])
            origin_processing = dict(processed_graph["origin_processing"])
            plots_created_in_origin_processing = True
        else:
            imported = operations.import_csv_to_worksheet(product.processed_data, book_name=f"{product.slug}_data")
            if not imported.ok:
                return {"ok": False, "message": imported.message, "exemplar_style": exemplar_style}
            headers = _csv_header(product.processed_data)
            book_name = str(imported.payload["book_name"])
            graph_name = safe_name(product.slug)[:24] or "TemplateGraph"
            created = operations.create_graph(graph_name, book_name, "Sheet1", 1, 2, plot_type=product.plot_type)
            if not created.ok:
                return {"ok": False, "message": created.message, "exemplar_style": exemplar_style}
            graph_name = str(created.payload["graph_name"])
        xps_fill_intent: dict[str, object] = {"required": product.product_key.startswith("XPS"), "applied": False, "component_plot_count": 0}
        if plots_created_in_origin_processing:
            if product.product_key.startswith("XPS"):
                xps_fill_intent["component_plot_count"] = sum(1 for header in headers if _models_mod.is_template_xps_component_curve_header(header))
        elif product.product_key == "EIS" and len(headers) >= 4:
            operations.add_plot_to_graph(graph_name, book_name, "Sheet1", 3, 4, plot_type=product.plot_type)
        else:
            for column_index in range(3, len(headers) + 1):
                header = headers[column_index - 1] if column_index - 1 < len(headers) else ""
                plot_type = _models_mod.template_plot_type_for_header(product.product_key, header, product.plot_type)
                added = operations.add_plot_to_graph(graph_name, book_name, "Sheet1", 1, column_index, plot_type=plot_type)
                if not getattr(added, "ok", False):
                    return {
                        "ok": False,
                        "message": getattr(added, "message", f"Origin plot add failed for column {column_index}"),
                        "exemplar_style": exemplar_style,
                    }
                if added.ok and product.product_key.startswith("XPS") and _models_mod.is_template_xps_component_curve_header(header):
                    xps_fill_intent["component_plot_count"] = int(xps_fill_intent["component_plot_count"]) + 1
        if not _style_mimic_mod.apply_style_snapshot(operations, graph_name, exemplar_snapshot):
            operations.apply_graph4_fixed_style(graph_name)
        _apply_template_plot_style(operations, graph_name, exemplar_snapshot, style)
        operations.set_axis_labels(graph_name, product.x_label, product.y_label, "")
        operations.set_graph_font(
            graph_name,
            font_name=style.font_family,
            axis_title_size=style.axis_title_font_size,
            x_tick_label_size=style.x_tick_label_font_size,
            y_tick_label_size=style.y_tick_label_font_size,
            legend_font_size=style.legend_font_size,
            annotation_font_size=style.title_font_size,
        )
        _set_bold_axis_title_objects(operations, graph_name, product.x_label, product.y_label)
        apply_resolved_style_overrides(operations, graph_name, style)
        _apply_template_axis_range(operations, graph_name, product)
        operations.set_tick_style(graph_name)
        operations.set_axis_and_tick_visibility(graph_name, y_axis=True, y_ticks=product.y_ticks, y_tick_values=product.y_tick_values)
        _position_template_axis_titles_outside_plot(operations, graph_name, exemplar_snapshot)
        _force_template_axis_titles_visible(operations, graph_name)
        y_axis_title_overlay = _apply_template_xps_y_axis_title_overlay(operations, graph_name, product, style)
        legend_visible = False if product.product_key == "EIS" else bool(exemplar_snapshot.audit_numeric_values.get("legend.show", 0))
        operations.set_legend(graph_name, visible=legend_visible, entries=product.legend_entries)
        if legend_visible:
            _restore_template_legend_position(operations, graph_name, exemplar_snapshot)
        operations.run_labtalk(f'win -a "{quote_labtalk(graph_name)}"; title.show=0;')
        series_count = 2 if product.product_key == "EIS" and len(headers) >= 4 else len(headers) - 1
        _style_template_series(operations, graph_name, product, series_count, style, headers=headers)
        xps_peak_annotations: dict[str, object] = {"required": product.product_key.startswith("XPS"), "applied": False, "annotation_count": 0}
        if product.product_key.startswith("XPS"):
            xps_fill_intent = _apply_template_xps_component_fill(operations, graph_name, headers, xps_fill_intent, style=style)
            xps_peak_annotations = _apply_template_xps_peak_annotations(
                operations,
                graph_name,
                product.processed_data,
                product_title=product.graph_title,
                style=style,
            )
            xps_peak_annotations["sample_labels"] = _apply_template_xps_sample_labels(
                operations,
                graph_name,
                product.processed_data,
                style=style,
            )
        product.origin_file.parent.mkdir(parents=True, exist_ok=True)
        legend_layout = _origin_operations_mod.avoid_native_legend_overlap(operations, graph_name)
        if not getattr(legend_layout, "ok", False):
            return {
                "ok": False,
                "message": getattr(legend_layout, "message", "native legend layout failed"),
                "exemplar_style": exemplar_style,
                "native_legend_layout": getattr(legend_layout, "payload", {}),
            }
        saved = operations.save_project(product.origin_file)
        if not saved.ok:
            return {"ok": False, "message": saved.message, "exemplar_style": exemplar_style}
        operations.new_project()
        loaded = operations.load_project(product.origin_file)
        if not loaded.ok:
            return {"ok": False, "message": loaded.message, "exemplar_style": exemplar_style}
        pages = operations.list_worksheets().payload.get("pages", [])
        graph_pages = [str(item["name"]) for item in pages if item.get("type") == "graph"]
        reopened_graph = graph_name if graph_name in graph_pages else (graph_pages[0] if graph_pages else graph_name)
        product_snapshot = _style_mimic_mod.read_graph_style_snapshot(
            operations,
            reopened_graph,
            source_label=product.origin_file.name,
            graph_pages=graph_pages,
            prefer_custom_rgb=product.product_key == "Mott-Schottky",
        )
        conformance = _origin_conformance_mod.compare_style_snapshots(exemplar_snapshot, product_snapshot, required_line_width_pt=style.line_width_pt)
        strict_readback = _helpers_mod._strict_style_readback(product_snapshot.to_dict())
        png = operations.export_graph(reopened_graph, product.preview_png, "png", dpi=style.export_dpi)
        tif = _export_native_tif_with_physical_validation(
            operations,
            reopened_graph,
            product.figure_tif,
            dpi=style.export_dpi,
        )
        operations.export_graph(reopened_graph, product.type_root / "debug" / "generated_preview.png", "png", dpi=style.export_dpi)
        missing = [path for path in (product.origin_file, product.preview_png, product.figure_tif) if not path.exists() or path.stat().st_size == 0]
        if missing:
            return {
                "ok": False,
                "message": "missing artifacts: " + "; ".join(str(path) for path in missing),
                "exemplar_style": exemplar_style,
                "product_style": product_snapshot.to_dict(),
                "conformance": conformance.to_dict(),
            }
        if not png.ok or not bool(tif.get("ok")):
            return {
                "ok": False,
                "message": f"{png.message}; {tif.get('message', '')}",
                "exemplar_style": exemplar_style,
                "product_style": product_snapshot.to_dict(),
                "conformance": conformance.to_dict(),
            }
        return {
            "ok": True,
            "message": "Origin isolated template export succeeded after save/reopen/readback",
            "exemplar_style": exemplar_style,
            "product_style": product_snapshot.to_dict(),
            "conformance": conformance.to_dict(),
            "strict_style_readback": strict_readback,
            "xps_component_fill": xps_fill_intent,
            "xps_peak_annotations": xps_peak_annotations,
            "y_axis_title_overlay": y_axis_title_overlay,
            "origin_processing": origin_processing,
            "epr_origin_processing": epr_origin_processing,
            "reopened_graph": reopened_graph,
            "tif_resolution_evidence": tif.get("evidence", {}),
            "line_width_policy_pt": style.line_width_pt,
            "axis_title_bold_policy": style.font_bold,
        }
    except Exception as exc:
        return {"ok": False, "message": str(exc)}
    finally:
        try:
            close_result = operations.close()
        except Exception as exc:
            raise _OriginLifecycleFinalizationError(
                "Origin lifecycle close failed after template product export: "
                f"{type(exc).__name__}: {exc}"
            ) from exc
        if not getattr(close_result, "ok", False):
            raise _OriginLifecycleFinalizationError(
                str(
                    getattr(
                    close_result,
                    "message",
                    "Origin lifecycle close did not confirm success after template product export.",
                    )
                )
            )


def _create_template_origin_processed_graph(operations: object, product: ProductContext) -> dict[str, object]:
    plan_path = product.type_root / "metadata" / "origin_processing_plan.json"
    if not plan_path.is_file():
        return {"ok": False, "message": f"Origin processing plan not found: {plan_path}"}
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    raw_csv = _helpers_mod._resolve_template_plan_path(plan_path, plan.get("raw_origin_input_csv"))
    if not raw_csv.is_file():
        return {"ok": False, "message": f"Origin raw input CSV not found: {raw_csv}"}
    imported = operations.import_csv_to_worksheet(raw_csv, book_name=f"{product.slug}_raw")
    if not getattr(imported, "ok", False):
        return {"ok": False, "message": getattr(imported, "message", "Origin raw import failed")}
    book_name = str(imported.payload["book_name"])
    headers = [str(value) for value in plan.get("final_headers", [])]
    transforms = plan.get("transforms", [])
    raw_column_count = int(plan.get("raw_column_count") or 0)
    if len(headers) < 2 or not isinstance(transforms, list) or raw_column_count < 1:
        return {"ok": False, "message": "Origin processing plan is incomplete"}
    script = _template_origin_processing_script(book_name, raw_column_count, transforms)
    executed = operations.run_labtalk(script)
    if not getattr(executed, "ok", False):
        return {"ok": False, "message": "Origin LabTalk processing returned failure"}
    worksheet = operations.get_worksheet_data(book_name, "Sheet1")
    if not getattr(worksheet, "ok", False):
        return {"ok": False, "message": getattr(worksheet, "message", "Origin processed worksheet readback failed")}
    columns = worksheet.payload.get("columns", [])
    final_start_col = raw_column_count + 1
    final_end_col = final_start_col + len(headers) - 1
    if not isinstance(columns, list) or len(columns) < final_end_col:
        return {"ok": False, "message": f"Origin processed worksheet has too few columns: {len(columns) if isinstance(columns, list) else 'unreadable'}"}
    final_columns = columns[final_start_col - 1 : final_end_col]
    _helpers_mod._write_columns_csv(product.processed_data, headers, final_columns)
    graph_name = safe_name(product.slug)[:24] or "TemplateGraph"
    first_y_header = headers[1] if len(headers) > 1 else ""
    created = operations.create_graph(
        graph_name,
        book_name,
        "Sheet1",
        final_start_col,
        final_start_col + 1,
        plot_type=_models_mod.template_plot_type_for_header(product.product_key, first_y_header, product.plot_type),
    )
    if not getattr(created, "ok", False):
        return {"ok": False, "message": getattr(created, "message", "Origin processed graph creation failed")}
    graph_name = str(created.payload["graph_name"])
    for column_index in range(final_start_col + 2, final_end_col + 1):
        header = headers[column_index - final_start_col] if column_index - final_start_col < len(headers) else ""
        added = operations.add_plot_to_graph(
            graph_name,
            book_name,
            "Sheet1",
            final_start_col,
            column_index,
            plot_type=_models_mod.template_plot_type_for_header(product.product_key, header, product.plot_type),
        )
        if not getattr(added, "ok", False):
            return {"ok": False, "message": getattr(added, "message", f"Origin processed plot add failed for column {column_index}")}
    return {
        "ok": True,
        "headers": headers,
        "book_name": book_name,
        "graph_name": graph_name,
        "origin_processing": {
            "required": True,
            "applied": True,
            "processing_location": str(plan.get("processing_location") or "Origin workbook LabTalk"),
            "processing_kind": str(plan.get("processing_kind") or ""),
            "raw_origin_input_csv": str(raw_csv),
            "final_product_processed_csv": str(product.processed_data),
            "final_headers": headers,
            "transform_count": len(transforms),
            "review_policy": str(plan.get("review_policy") or ""),
        },
    }


def _template_origin_processing_script(book_name: str, raw_column_count: int, transforms: list[object]) -> str:
    final_start = raw_column_count + 1
    commands = [
        f'win -a "{quote_labtalk(book_name)}"',
        f"wks.nCols={raw_column_count + len(transforms)}",
    ]
    for transform_index, raw_transform in enumerate(transforms, start=0):
        if not isinstance(raw_transform, dict):
            raise ValueError("Origin processing transform must be a mapping")
        out_col = final_start + transform_index
        header = quote_labtalk(str(raw_transform.get("header") or f"processed_{transform_index + 1}"))
        commands.append(f'wks.col{out_col}.lname$="{header}"')
        kind = str(raw_transform.get("kind") or "copy")
        if kind == "copy":
            source_col = int(raw_transform.get("source_col") or 1)
            commands.append(f"col({out_col})=col({source_col})")
        elif kind == "normalize_with_offset":
            source_col = int(raw_transform.get("source_col") or 1)
            scale_col = int(raw_transform.get("scale_col") or source_col)
            offset = float(raw_transform.get("offset") or 0.0)
            min_var = f"__template_min_{transform_index}"
            span_var = f"__template_span_{transform_index}"
            commands.append(f"double {min_var}=min(col({scale_col}))")
            commands.append(f"double {span_var}=max(col({scale_col}))-{min_var}")
            commands.append(f"if({span_var}<=0) {span_var}=1")
            commands.append(f"col({out_col})=(col({source_col})-{min_var})/{span_var}+{offset:g}")
        else:
            raise ValueError(f"Unsupported Origin processing transform kind: {kind}")
    for raw_col in range(1, raw_column_count + 1):
        commands.append(f"wks.col{raw_col}.hidden=1")
    return "; ".join(commands) + ";"


def _create_template_epr_origin_processed_graph(operations: object, product: ProductContext) -> dict[str, object]:
    processed = _prepare_template_epr_origin_processed_workbook(operations, product)
    if not processed.get("ok"):
        return processed
    book_name = str(processed["book_name"])
    final_headers = [str(value) for value in processed["headers"]]
    final_origin_columns = [int(value) for value in processed.get("final_origin_columns", [])]
    if len(final_headers) < 2 or len(final_origin_columns) != len(final_headers):
        return {"ok": False, "message": "EPR processed output columns are incomplete"}
    graph_name = safe_name(product.slug)[:24] or "TemplateGraph"
    created = operations.create_graph(
        graph_name,
        book_name,
        "Sheet1",
        final_origin_columns[0],
        final_origin_columns[1],
        plot_type=product.plot_type,
    )
    if not getattr(created, "ok", False):
        return {"ok": False, "message": getattr(created, "message", "EPR Origin graph creation failed")}
    graph_name = str(created.payload["graph_name"])
    for column_index in final_origin_columns[2:]:
        added = operations.add_plot_to_graph(graph_name, book_name, "Sheet1", 1, column_index, plot_type=product.plot_type)
        if not getattr(added, "ok", False):
            return {"ok": False, "message": getattr(added, "message", f"EPR plot add failed for column {column_index}")}
    return {
        "ok": True,
        "headers": final_headers,
        "book_name": book_name,
        "graph_name": graph_name,
        "origin_processing": dict(processed["origin_processing"]),
    }


def _prepare_template_epr_origin_processed_workbook(operations: object, product: ProductContext) -> dict[str, object]:
    """Run the single approved EPR Origin transform and retain its workbook.

    Both the legacy graph path and the detached verified-OTPU path use this
    helper, so baseline correction, seven-point AAV smoothing and offsets stay
    byte-for-byte in the one LabTalk implementation below.
    """
    plan_path = _helpers_mod._template_epr_origin_processing_plan_path(product)
    if not plan_path.is_file():
        return {"ok": False, "message": f"EPR Origin processing plan not found: {plan_path}"}
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    raw_csv = _helpers_mod._resolve_template_plan_path(plan_path, plan.get("raw_origin_input_csv"))
    if not raw_csv.is_file():
        return {"ok": False, "message": f"EPR raw Origin input CSV not found: {raw_csv}"}
    imported = operations.import_csv_to_worksheet(raw_csv, book_name=f"{product.slug}_raw")
    if not getattr(imported, "ok", False):
        return {"ok": False, "message": getattr(imported, "message", "EPR raw import failed")}
    book_name = str(imported.payload["book_name"])
    labels = [str(value).strip() for value in plan.get("labels", [])]
    if not labels or any(not label for label in labels) or len(set(label.casefold() for label in labels)) != len(labels):
        return {"ok": False, "message": f"EPR Origin processing requires non-empty unique trace labels, got labels={labels}"}
    script = _template_epr_origin_processing_script(book_name, labels)
    executed = operations.run_labtalk(script)
    if not getattr(executed, "ok", False):
        return {"ok": False, "message": "EPR Origin LabTalk processing returned failure"}
    worksheet = operations.get_worksheet_data(book_name, "Sheet1")
    if not getattr(worksheet, "ok", False):
        return {"ok": False, "message": getattr(worksheet, "message", "EPR processed worksheet readback failed")}
    columns = worksheet.payload.get("columns", [])
    trace_count = len(labels)
    raw_start = 2
    baseline_start = raw_start + trace_count
    smoothed_start = baseline_start + trace_count
    final_start = smoothed_start + trace_count
    final_origin_columns = [1, *range(final_start, final_start + trace_count)]
    final_end = final_origin_columns[-1]
    if not isinstance(columns, list) or len(columns) < final_end:
        return {"ok": False, "message": f"EPR processed worksheet has too few columns: {len(columns) if isinstance(columns, list) else 'unreadable'}"}
    final_headers = ["magnetic_field", *labels]
    detail_headers = ["magnetic_field"]
    detail_columns: list[list[object]] = [columns[0]]
    for index, label in enumerate(labels):
        detail_headers.extend(
            [
                f"{label}_raw",
                f"{label}_baseline_corrected",
                f"{label}_smoothed",
                f"{label}_offset",
            ]
        )
        detail_columns.extend(
            [
                columns[raw_start - 1 + index],
                columns[baseline_start - 1 + index],
                columns[smoothed_start - 1 + index],
                columns[final_start - 1 + index],
            ]
        )
    _helpers_mod._write_columns_csv(
        product.processed_data,
        final_headers,
        [columns[column_index - 1] for column_index in final_origin_columns],
    )
    detail_csv = _helpers_mod._resolve_template_plan_path(plan_path, plan.get("origin_detail_csv")) if plan.get("origin_detail_csv") else (product.type_root / "processed_data" / "epr_origin_detail.csv")
    _helpers_mod._write_columns_csv(
        detail_csv,
        detail_headers,
        detail_columns,
    )
    return {
        "ok": True,
        "headers": final_headers,
        "book_name": book_name,
        "final_origin_columns": final_origin_columns,
        "origin_processing": {
            "required": True,
            "applied": True,
            "processing_location": "Origin workbook LabTalk",
            "raw_origin_input_csv": str(raw_csv),
            "final_product_processed_csv": str(product.processed_data),
            "origin_detail_csv": str(detail_csv),
            "baseline_correction": plan.get("baseline_correction"),
            "smoothing": plan.get("smoothing"),
            "normalization": plan.get("normalization"),
            "input_files": list(plan.get("input_files", [])),
            "labels": labels,
            "trace_count": trace_count,
            "final_headers": final_headers,
            "final_origin_columns": final_origin_columns,
            "detail_headers": detail_headers,
            "labtalk_script_written_to_workbook": True,
        },
    }


def _template_epr_origin_processing_script_legacy_three_trace(book_name: str, labels: list[str]) -> str:
    safe_labels = [quote_labtalk(label) for label in labels]
    return (
        f'win -a "{quote_labtalk(book_name)}"; '
        "wks.nCols=16; "
        'wks.col1.lname$="magnetic_field"; '
        f'wks.col2.lname$="{safe_labels[0]}_raw"; '
        f'wks.col3.lname$="{safe_labels[1]}_raw"; '
        f'wks.col4.lname$="{safe_labels[2]}_raw"; '
        f'wks.col5.lname$="{safe_labels[0]}_baseline_corrected"; '
        f'wks.col6.lname$="{safe_labels[1]}_baseline_corrected"; '
        f'wks.col7.lname$="{safe_labels[2]}_baseline_corrected"; '
        f'wks.col8.lname$="{safe_labels[0]}_smoothed"; '
        f'wks.col9.lname$="{safe_labels[1]}_smoothed"; '
        f'wks.col10.lname$="{safe_labels[2]}_smoothed"; '
        f'wks.col11.lname$="{safe_labels[0]}"; '
        f'wks.col12.lname$="{safe_labels[1]}"; '
        f'wks.col13.lname$="{safe_labels[2]}"; '
        'wks.col14.lname$="baseline_edge_1"; '
        'wks.col15.lname$="baseline_edge_2"; '
        'wks.col16.lname$="baseline_edge_3"; '
        "int nrows=wks.maxRows; "
        "int edge=max(20, int(nrows*0.05)); "
        "if(edge*2>nrows) edge=max(1, int(nrows/2)); "
        "col(14)=; col(15)=; col(16)=; "
        "for(ii=1; ii<=edge; ii++) { "
        "col(14)[ii]=col(2)[ii]; col(14)[ii+edge]=col(2)[nrows-edge+ii]; "
        "col(15)[ii]=col(3)[ii]; col(15)[ii+edge]=col(3)[nrows-edge+ii]; "
        "col(16)[ii]=col(4)[ii]; col(16)[ii+edge]=col(4)[nrows-edge+ii]; "
        "} "
        "double base1=median(col(14)); double base2=median(col(15)); double base3=median(col(16)); "
        "col(5)=col(2)-base1; col(6)=col(3)-base2; col(7)=col(4)-base3; "
        "smooth iy:=col(5) method:=aav npts:=7 oy:=col(8); "
        "smooth iy:=col(6) method:=aav npts:=7 oy:=col(9); "
        "smooth iy:=col(7) method:=aav npts:=7 oy:=col(10); "
        "double r1=max(col(8))-min(col(8)); double r2=max(col(9))-min(col(9)); double r3=max(col(10))-min(col(10)); "
        "double medr=r1; "
        "if((r2>=r1 && r2<=r3) || (r2>=r3 && r2<=r1)) medr=r2; "
        "if((r3>=r1 && r3<=r2) || (r3>=r2 && r3<=r1)) medr=r3; "
        "double step=medr*0.85; "
        # Grow the step only when a trace would cross its neighbour (top
        # col(8), middle col(9), bottom col(10)), keeping a small gap.
        "dataset __rdop_epr_gap; __rdop_epr_gap=col(9)-col(8); double need=max(__rdop_epr_gap); "
        "__rdop_epr_gap=col(10)-col(9); double need2=max(__rdop_epr_gap); if(need2>need) need=need2; "
        "need=need+medr*0.1; if(need>step) step=need; "
        "if(step<=100) step=ceil(step/10)*10; else step=ceil(step/50)*50; "
        "col(11)=col(8)+2*step; col(12)=col(9)+step; col(13)=col(10); "
        "wks.col14.hidden=1; wks.col15.hidden=1; wks.col16.hidden=1;"
    )


def _template_epr_origin_processing_script(book_name: str, labels: list[str]) -> str:
    """Build the Origin-native EPR transform for one or more aligned traces.

    The three-trace product is a verified legacy contract: retaining its
    LabTalk verbatim preserves its A/K/L/M workbook layout.  The adaptive
    OTH+JSON route uses the same raw/baseline/smoothed/final column bands for
    arbitrary trace counts, with the final traces vertically ordered from the
    first current input at the top to the last at the bottom.
    """

    if len(labels) == 3:
        return _template_epr_origin_processing_script_legacy_three_trace(book_name, labels)
    if not labels:
        raise ValueError("EPR Origin processing requires at least one trace label")
    if any(not str(label).strip() for label in labels):
        raise ValueError("EPR Origin processing labels must be non-empty")
    if len({str(label).casefold() for label in labels}) != len(labels):
        raise ValueError("EPR Origin processing labels must be unique")

    trace_count = len(labels)
    raw_start = 2
    baseline_start = raw_start + trace_count
    smoothed_start = baseline_start + trace_count
    final_start = smoothed_start + trace_count
    edge_start = final_start + trace_count
    commands = [
        f'win -a "{quote_labtalk(book_name)}"',
        f"wks.nCols={1 + 5 * trace_count}",
        'wks.col1.lname$="magnetic_field"',
    ]
    for index, label in enumerate(labels):
        safe_label = quote_labtalk(str(label))
        raw_col = raw_start + index
        baseline_col = baseline_start + index
        smoothed_col = smoothed_start + index
        final_col = final_start + index
        edge_col = edge_start + index
        commands.extend(
            [
                f'wks.col{raw_col}.lname$="{safe_label}_raw"',
                f'wks.col{baseline_col}.lname$="{safe_label}_baseline_corrected"',
                f'wks.col{smoothed_col}.lname$="{safe_label}_smoothed"',
                f'wks.col{final_col}.lname$="{safe_label}"',
                f'wks.col{edge_col}.lname$="baseline_edge_{index + 1}"',
            ]
        )
    commands.extend(
        [
            "int nrows=wks.maxRows",
            "int edge=max(20, int(nrows*0.05))",
            "if(edge*2>nrows) edge=max(1, int(nrows/2))",
        ]
    )
    for index in range(trace_count):
        raw_col = raw_start + index
        edge_col = edge_start + index
        commands.extend(
            [
                f"col({edge_col})=",
                "for(ii=1; ii<=edge; ii++) { "
                f"col({edge_col})[ii]=col({raw_col})[ii]; "
                f"col({edge_col})[ii+edge]=col({raw_col})[nrows-edge+ii]; "
                "}",
                f"double base{index + 1}=median(col({edge_col}))",
                f"col({baseline_start + index})=col({raw_col})-base{index + 1}",
                f"smooth iy:=col({baseline_start + index}) method:=aav npts:=7 oy:=col({smoothed_start + index})",
            ]
        )
    commands.append("dataset __template_epr_ranges")
    commands.append(f"__template_epr_ranges.SetSize({trace_count})")
    for index in range(trace_count):
        smoothed_col = smoothed_start + index
        commands.append(
            f"__template_epr_ranges[{index + 1}]=max(col({smoothed_col}))-min(col({smoothed_col}))"
        )
    commands.extend(
        [
            "double medr=median(__template_epr_ranges)",
            "double step=medr*0.85",
        ]
    )
    # Traces run top to bottom; grow the step only when one would cross its
    # neighbour, keeping a small gap.
    if trace_count > 1:
        commands.append("dataset __rdop_epr_gap")
        commands.append("double need=-1e300")
        for index in range(trace_count - 1):
            upper = smoothed_start + index
            commands.append(f"__rdop_epr_gap=col({upper + 1})-col({upper})")
            commands.append("if(max(__rdop_epr_gap)>need) need=max(__rdop_epr_gap)")
        commands.append("need=need+medr*0.1")
        commands.append("if(need>step) step=need")
    commands.append("if(step<=100) step=ceil(step/10)*10; else step=ceil(step/50)*50")
    for index in range(trace_count):
        multiplier = trace_count - index - 1
        commands.append(f"col({final_start + index})=col({smoothed_start + index})+{multiplier}*step")
    for index in range(trace_count):
        commands.append(f"wks.col{edge_start + index}.hidden=1")
    return "; ".join(commands) + ";"


def _apply_template_plot_style(operations: object, graph_name: str, snapshot: OpjuStyleSnapshot, style: ResolvedPlotStyle) -> None:
    operations.run_labtalk(f'win -a "{quote_labtalk(graph_name)}";')
    plot_names = getattr(operations, "_plot_names", lambda _name: [])(graph_name)
    for index, plot_name in enumerate(plot_names, start=1):
        color = _models_mod._list_value(snapshot.plot_colors, index - 1)
        marker = _models_mod._list_value(snapshot.marker_shapes, index - 1)
        marker_size = _models_mod._list_value(snapshot.marker_sizes, index - 1)
        commands = [f"set {plot_name} -wp {float(style.line_width_pt):g}"]
        if color is not None:
            commands.append(f"set {plot_name} -c {int(color)}")
        if marker is not None:
            commands.append(f"set {plot_name} -k {int(marker)}")
        if marker_size is not None:
            commands.append(f"set {plot_name} -z {int(marker_size)}")
        operations.run_labtalk("; ".join(commands) + ";")


def _style_template_series(
    operations: object,
    graph_name: str,
    product: ProductContext,
    series_count: int,
    style: ResolvedPlotStyle,
    *,
    headers: list[str] | None = None,
) -> None:
    if product.product_key == "BET":
        colors = ("black", "black", "red", "red", "blue", "blue", "green", "green")
    elif product.product_key == "XRD":
        colors = ("green", "blue", "purple", "orange", "orange")
    elif product.product_key.startswith("XPS"):
        colors = ("black", "gray", "black", "cyan", "magenta")
    else:
        colors = ("blue", "red", "black", "orange", "purple", "green", "cyan", "magenta", "gray")
    for index in range(1, series_count + 1):
        header = headers[index] if headers is not None and index < len(headers) else ""
        color = _template_xps_series_color(header, colors[(index - 1) % len(colors)]) if product.product_key.startswith("XPS") else colors[(index - 1) % len(colors)]
        result = operations.set_plot_style(graph_name, index, line_width=style.line_width_pt, symbol_size=style.marker_size, color=color)
        if not result.ok and index == 1:
            break
        if product.product_key == "BET":
            line_style = 2 if index % 2 == 0 else 1
            operations.run_labtalk(f'win -a "{quote_labtalk(graph_name)}"; layer.plot{index}.linestyle={line_style};')
        if product.product_key == "XRD" and _models_mod.is_template_xrd_reference_stick_header(header):
            operations.run_labtalk(
                f'win -a "{quote_labtalk(graph_name)}"; '
                f"layer.plot{index}.color=19; layer.plot{index}.fillcolor=19; layer.plot{index}.bordercolor=19;"
            )
    if product.product_key == "EIS" and series_count >= 2:
        plot_names = getattr(operations, "_plot_names", lambda _name: [])(graph_name)
        if len(plot_names) >= 2:
            operations.run_labtalk(f'win -a "{quote_labtalk(graph_name)}"; set {plot_names[0]} -l 0; set {plot_names[0]} -z {style.marker_size};')
            operations.run_labtalk(f'win -a "{quote_labtalk(graph_name)}"; set {plot_names[1]} -k 0; set {plot_names[1]} -l 1; set {plot_names[1]} -z 0; set {plot_names[1]} -wp {float(style.line_width_pt):g};')


def _template_xps_series_color(header: str, fallback: str) -> str:
    text = str(header).casefold()
    if text.endswith("_measured") or text.endswith("_envelope"):
        return "black"
    if "background" in text:
        return "gray"
    if text.endswith("_fill_baseline"):
        return "gray"
    return fallback


def _apply_template_xps_component_fill(
    operations: object,
    graph_name: str,
    headers: list[str],
    intent: dict[str, object],
    *,
    style: ResolvedPlotStyle,
) -> dict[str, object]:
    plot_names = getattr(operations, "_plot_names", lambda _name: [])(graph_name)
    component_fill_pairs = _models_mod.template_xps_component_fill_pairs(headers)
    applied = 0
    template_component_colors = (30586738, 27692005)
    for pair_number, (component_plot_index, baseline_plot_index) in enumerate(component_fill_pairs, start=1):
        if component_plot_index - 1 >= len(plot_names) or baseline_plot_index - 1 >= len(plot_names):
            continue
        plot_name = plot_names[component_plot_index - 1]
        baseline_plot_name = plot_names[baseline_plot_index - 1]
        component_color = template_component_colors[(pair_number - 1) % len(template_component_colors)]
        operations.run_labtalk(
            f'win -a "{quote_labtalk(graph_name)}"; '
            f"set {plot_name} -l 1; "
            f"set {plot_name} -wp {float(style.line_width_pt):g}; "
            f"set {plot_name} -c {component_color}; "
            f"set {plot_name} -pf 1; set {plot_name} -pfv 8; set {plot_name} -pfn 1; "
            f"set {plot_name} -pfb {component_color}; set {plot_name} -pfc {component_color}; "
            f"set {plot_name} -pfm 3; set {plot_name} -pff 33554431; "
            f"set {plot_name} -pfp 0; set {plot_name} -pfw 0.5; "
            f"set {plot_name} -pi 0; set {plot_name} -fi 1; "
            f"set {plot_name} -fc 1; set {plot_name} -fl 1; set {plot_name} -fb 1; "
            f"set {plot_name} -fp 1; set {plot_name} -fd 1;"
        )
        operations.run_labtalk(
            f'win -a "{quote_labtalk(graph_name)}"; '
            f"set {baseline_plot_name} -l 1; set {baseline_plot_name} -w 0; "
            f"set {baseline_plot_name} -k 0; set {baseline_plot_name} -z 0; "
            f"set {baseline_plot_name} -c 33554431; set {baseline_plot_name} -pf 0; "
            f"set {baseline_plot_name} -s 1;"
        )
        applied += 1
    updated = dict(intent)
    updated["component_plot_count"] = len(component_fill_pairs)
    updated["fill_target"] = "following Backgnd./baseline helper plot"
    updated["component_fill_pairs"] = component_fill_pairs
    updated["template_gradient"] = {"pfv": 8, "pfm": 3, "gradient_to": 33554431, "component_colors": list(template_component_colors)}
    updated["applied_component_fill_count"] = applied
    updated["applied"] = applied > 0 and applied == len(component_fill_pairs)
    updated["policy"] = "component curves remain line plots and fill to the following Backgnd./baseline helper plot, matching the XPS reference OPJU structure"
    return updated


def _apply_template_axis_range(operations: object, graph_name: str, product: ProductContext) -> None:
    if product.product_key not in {"EIS", "XRD", "EPR", "UV-vis DRS", "Tauc"}:
        return
    if product.product_key == "EIS":
        x_min, x_max = _helpers_mod._csv_bounds_for_columns(product.processed_data, (0, 2))
        y_min, y_max = _helpers_mod._csv_bounds_for_columns(product.processed_data, (1, 3))
    elif product.product_key == "XRD":
        x_min, x_max = _csv_x_bounds(product.processed_data)
        y_min, y_max = _helpers_mod._csv_y_bounds(product.processed_data)
    else:
        x_min, x_max = _csv_x_bounds(product.processed_data)
        y_min, y_max = None, None
    if x_min is not None and x_max is not None:
        operations.set_axis_range(graph_name, x_min=x_max if product.x_descending else x_min, x_max=x_min if product.x_descending else x_max)
    if y_min is not None and y_max is not None and y_max > y_min:
        pad = (y_max - y_min) * 0.08
        operations.set_axis_range(graph_name, y_min=y_min - pad, y_max=y_max + pad)


def _restore_template_legend_position(operations: object, graph_name: str, exemplar_snapshot: OpjuStyleSnapshot) -> None:
    x_value = _models_mod._to_float(exemplar_snapshot.layout_values.get("legend.x"))
    y_value = _models_mod._to_float(exemplar_snapshot.layout_values.get("legend.y"))
    if x_value is None or y_value is None:
        return
    operations.run_labtalk(f'win -a "{quote_labtalk(graph_name)}"; legend.x={x_value:g}; legend.y={y_value:g};')


def _position_template_axis_titles_outside_plot(
    operations: object,
    graph_name: str,
    exemplar_snapshot: OpjuStyleSnapshot | None = None,
) -> None:
    layout = exemplar_snapshot.layout_values if exemplar_snapshot is not None else {}
    y_title_x_offset_ratio = _bounded_axis_title_ratio(
        layout.get("yl.x"),
        layout.get("layer.x.from"),
        layout.get("layer.x.to"),
        default=0.06,
        low=0.015,
        high=0.09,
    )
    x_title_y_offset_ratio = _bounded_axis_title_ratio(
        layout.get("xb.y"),
        layout.get("layer.y.from"),
        layout.get("layer.y.to"),
        default=0.16,
        low=0.05,
        high=0.28,
        below_axis=True,
    )
    operations.run_labtalk(f'win -a "{quote_labtalk(graph_name)}";')
    operations.run_labtalk(
        "xb.x=(layer.x.from+layer.x.to)/2; "
        f"xb.y=layer.y.from-{x_title_y_offset_ratio:g}*(layer.y.to-layer.y.from); "
        f"if(layer.x.from>layer.x.to) {{yl.x=layer.x.from+{y_title_x_offset_ratio:g}*abs(layer.x.to-layer.x.from);}} "
        f"else {{yl.x=layer.x.from-{y_title_x_offset_ratio:g}*abs(layer.x.to-layer.x.from);}}; "
        "yl.y=(layer.y.from+layer.y.to)/2;"
    )


def _force_template_axis_titles_visible(operations: object, graph_name: str) -> None:
    operations.run_labtalk(f'win -a "{quote_labtalk(graph_name)}";')
    operations.run_labtalk("xb.show=1; yl.show=1; layer.x.label.show=1; layer.y.label.show=1; xb.bold=1; yl.bold=1;")


def _apply_template_xps_y_axis_title_overlay(
    operations: object,
    graph_name: str,
    product: ProductContext,
    style: ResolvedPlotStyle,
) -> dict[str, object]:
    if not product.product_key.startswith("XPS") or not product.y_label:
        return {"required": product.product_key.startswith("XPS"), "applied": False}
    name = "TemplateYTitleFix"
    text = _quote_template_origin_rich_text(origin_bold_text(product.y_label))
    font = quote_labtalk(style.font_family or "Arial")
    operations.run_labtalk(f'win -a "{quote_labtalk(graph_name)}";')
    commands = [
        f"label -r {name};",
        f'label -p 8 50 -n {name} "{text}";',
        f"{name}.font=font({font});",
        f"{name}.fsize={int(style.axis_title_font_size)};",
        f"{name}.color=color(black);",
        f"{name}.rotate=90;",
        f"if(layer.x.from>layer.x.to) {{{name}.x=layer.x.from+0.04*abs(layer.x.to-layer.x.from);}} "
        f"else {{{name}.x=layer.x.from-0.04*abs(layer.x.to-layer.x.from);}};",
        f"{name}.y=(layer.y.from+layer.y.to)/2;",
        f"{name}.clip=0;",
        f"{name}.draw(global);",
    ]
    results = []
    for command in commands:
        result = operations.run_labtalk(command)
        results.append(bool(getattr(result, "ok", True)))
    return {
        "required": True,
        "applied": all(results),
        "object_name": name,
        "rotation_deg": 90,
        "x_offset_ratio": 0.04,
        "policy": "XPS y-axis title is mirrored with a rotated text object because Origin YL readback can be true while the exported PNG omits it.",
    }


def _quote_template_origin_rich_text(value: str) -> str:
    return str(value).replace('"', '\\"')


def _bounded_axis_title_ratio(
    title_coordinate: float | None,
    axis_from: float | None,
    axis_to: float | None,
    *,
    default: float,
    low: float,
    high: float,
    below_axis: bool = False,
) -> float:
    try:
        title_value = float(title_coordinate)
        start = float(axis_from)
        end = float(axis_to)
    except (TypeError, ValueError):
        return default
    span = abs(end - start)
    if not math.isfinite(title_value) or not math.isfinite(start) or not math.isfinite(end) or span <= 0:
        return default
    raw_ratio = (start - title_value) / span if below_axis else abs(title_value - start) / span
    if not math.isfinite(raw_ratio) or raw_ratio <= 0:
        return default
    return min(max(raw_ratio, low), high)


def _xps_peak_annotations_from_processed_data(processed_data: Path, *, product_title: str) -> list[dict[str, object]]:
    with processed_data.open(newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    if not rows:
        return []
    headers = list(rows[0].keys())
    component_headers = [header for header in headers if _models_mod.is_template_xps_component_curve_header(header)]
    if not component_headers:
        return []
    finite_y = [
        number
        for row in rows
        for header in headers[1:]
        for number in [_models_mod._to_float(row.get(header))]
        if number is not None
    ]
    y_min = min(finite_y) if finite_y else 0.0
    y_max = max(finite_y) if finite_y else 1.0
    y_span = y_max - y_min if y_max > y_min else 1.0
    element = _helpers_mod._xps_element_from_title(product_title)
    region = _helpers_mod._xps_default_region_label(element)
    annotations: list[dict[str, object]] = []
    for header in component_headers:
        sample = header.rsplit("_component_", 1)[0]
        sample_x_header = f"{sample}_binding_energy_eV"
        x_header = sample_x_header if sample_x_header in headers else headers[0]
        points: list[tuple[float, float]] = []
        for row in rows:
            x_value = _models_mod._to_float(row.get(x_header))
            y_value = _models_mod._to_float(row.get(header))
            if x_value is not None and y_value is not None:
                points.append((x_value, y_value))
        if not points:
            continue
        peak_x, peak_y = max(points, key=lambda item: item[1])
        component = re.sub(r"_(?:line|fill_upper)$", "", header.rsplit("_component_", 1)[-1])
        annotations.append(
            {
                "sample": sample,
                "component": component,
                "header": header,
                "x": peak_x,
                "y": min(peak_y + 0.035 * y_span, y_max - 0.025 * y_span),
                "peak_y": peak_y,
                "region": region,
            }
        )
    _assign_xps_peak_text(annotations, region)
    return annotations


def _apply_template_xps_peak_annotations(
    operations: object,
    graph_name: str,
    processed_data: Path,
    *,
    product_title: str,
    style: ResolvedPlotStyle,
) -> dict[str, object]:
    annotations = _xps_peak_annotations_from_processed_data(processed_data, product_title=product_title)
    annotation_font_size = min(14, max(10, int(style.title_font_size)))
    for index, annotation in enumerate(annotations, start=1):
        name = safe_name(f"xps_peak_{index}")[:24] or f"xps_peak_{index}"
        text = quote_labtalk(str(annotation["text"]))
        x_value = float(annotation["x"])
        y_value = float(annotation["y"])
        operations.run_labtalk(
            f'win -a "{quote_labtalk(graph_name)}"; '
            f'label -a {x_value:g} {y_value:g} -n {name} "{text}"; '
            f'{name}.font$="{quote_labtalk(style.font_family)}"; '
            f"{name}.fsize={annotation_font_size}; {name}.bold=1; {name}.color=1;"
        )
    return {
        "required": True,
        "applied": bool(annotations),
        "annotation_count": len(annotations),
        "annotations": annotations,
        "policy": "XPS peak labels are calculated from current component maxima and remain draft labels for manual review.",
    }


def _apply_template_xps_sample_labels(
    operations: object,
    graph_name: str,
    processed_data: Path,
    *,
    style: ResolvedPlotStyle,
) -> dict[str, object]:
    headers, rows = _helpers_mod._read_template_csv_table(processed_data)
    if len(headers) < 2 or not rows:
        return {"applied": False, "label_count": 0, "labels": []}
    labels: list[dict[str, object]] = []
    for column_index, header in enumerate(headers[1:], start=1):
        if not header.endswith("_measured"):
            continue
        sample = header[: -len("_measured")]
        sample_x_header = f"{sample}_binding_energy_eV"
        x_column_index = headers.index(sample_x_header) if sample_x_header in headers else 0
        x_values = [
            _models_mod._to_float(row[x_column_index])
            for row in rows
            if x_column_index < len(row)
        ]
        finite_x = [
            value for value in x_values if value is not None and math.isfinite(value)
        ]
        if not finite_x:
            continue
        x_pos = max(finite_x) - abs(max(finite_x) - min(finite_x)) * 0.06
        values = [_models_mod._to_float(row[column_index]) for row in rows if column_index < len(row)]
        finite_y = [value for value in values if value is not None and math.isfinite(value)]
        if not finite_y:
            continue
        y_pos = min(finite_y) + (max(finite_y) - min(finite_y)) * 0.72
        labels.append(
            {
                "sample": sample,
                "text": _helpers_mod._template_xps_sample_display_label(sample),
                "x": x_pos,
                "y": y_pos,
            }
        )
    font_size = min(18, max(12, int(style.title_font_size)))
    for index, label in enumerate(labels, start=1):
        name = safe_name(f"template_xps_sample_{index}")[:24] or f"template_xps_sample_{index}"
        operations.run_labtalk(
            f'win -a "{quote_labtalk(graph_name)}"; '
            f'label -a {float(label["x"]):g} {float(label["y"]):g} -n {name} "{quote_labtalk(str(label["text"]))}"; '
            f'{name}.font$="{quote_labtalk(style.font_family)}"; '
            f"{name}.fsize={font_size}; {name}.bold=1; {name}.color=1;"
        )
    return {"applied": bool(labels), "label_count": len(labels), "labels": labels}


def _assign_xps_peak_text(annotations: list[dict[str, object]], region: str) -> None:
    by_sample: dict[str, list[dict[str, object]]] = {}
    for annotation in annotations:
        by_sample.setdefault(str(annotation["sample"]), []).append(annotation)
    for sample_annotations in by_sample.values():
        ranked = sorted(sample_annotations, key=lambda item: float(item["x"]), reverse=True)
        suffix_by_id = {id(item): _helpers_mod._xps_spin_orbit_suffix(region, rank, len(ranked)) for rank, item in enumerate(ranked)}
        for item in sample_annotations:
            suffix = suffix_by_id.get(id(item), "")
            if region:
                item["text"] = f"{region}{suffix} {float(item['x']):.2f} eV"
            else:
                item["text"] = f"Peak {float(item['x']):.2f} eV"
