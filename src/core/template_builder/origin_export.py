"""Origin COM export, styling, and 600 dpi TIFF validation."""
from __future__ import annotations

import csv
import json
import math
import re
from pathlib import Path

from src.core.image_artifacts import expected_raster_pixels, validate_tif_physical_resolution
from src.core.output_sanitizer import scrub_output_text
from src.core.template_product_common import ProductContext
from src.origin.operations import quote_labtalk

from . import models as _models_mod
from . import helpers as _helpers_mod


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
        # As in the reviewed reference, each trace keeps its own band (top
        # col(8), middle col(9), bottom col(10)): grow the step until a
        # trace's highest point clears the lowest point above, plus a gap.
        "double need=max(col(9))-min(col(8)); double need2=max(col(10))-min(col(9)); if(need2>need) need=need2; "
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
    # Traces run top to bottom.  As in the reviewed reference, each keeps its
    # own band: grow the step until a trace's highest point clears the lowest
    # point of the trace above, plus a small gap.
    if trace_count > 1:
        commands.append("double need=-1e300")
        for index in range(trace_count - 1):
            upper = smoothed_start + index
            commands.append(f"if(max(col({upper + 1}))-min(col({upper}))>need) need=max(col({upper + 1}))-min(col({upper}))")
        commands.append("need=need+medr*0.1")
        commands.append("if(need>step) step=need")
    commands.append("if(step<=100) step=ceil(step/10)*10; else step=ceil(step/50)*50")
    for index in range(trace_count):
        multiplier = trace_count - index - 1
        commands.append(f"col({final_start + index})=col({smoothed_start + index})+{multiplier}*step")
    for index in range(trace_count):
        commands.append(f"wks.col{edge_start + index}.hidden=1")
    return "; ".join(commands) + ";"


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
