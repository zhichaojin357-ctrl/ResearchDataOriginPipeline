"""Independent and fresh-project Origin style asset replay orchestration."""
from __future__ import annotations

import json
import math
import shutil
import tempfile
from pathlib import Path

from src.core.file_utils import file_sha256
from src.core.output_sanitizer import render_output_path, scrub_output_text
from src.origin.conformance import compare_style_snapshots
from src.origin import operations as _origin_operations_mod
from src.origin.operations import safe_origin_name, quote_labtalk
from src.origin import style_mimic as _style_mimic_mod
from src.origin.style_mimic import apply_style_snapshot
from src.origin import style_registry as _style_registry_mod
from src.origin.template_binding import resolve_template_binding_contract

from . import models as _models_mod
from . import data_snapshot as _data_snapshot_mod
from . import replay_helpers as _replay_helpers_mod


def run_origin_style_asset_replay(
    project_root: Path,
    plan_path: Path,
    output_dir: Path,
    *,
    with_origin: bool = False,
) -> dict[str, object]:
    plan = build_origin_style_asset_replay_plan(project_root, plan_path, output_dir)
    plan.output_dir.mkdir(parents=True, exist_ok=True)
    (plan.output_dir / "products").mkdir(parents=True, exist_ok=True)
    if not with_origin:
        summary = {
            "planned_count": len(plan.items),
            "compared_count": 0,
            "self_replay_count": 0,
            "inconclusive_count": 0,
            "failure_count": len(plan.items),
            "items": [
                {
                    "product_key": item.product_key,
                    "data_type": item.data_type,
                    "status": "blocked",
                    "message": "Origin replay comparison requires --with-origin.",
                }
                for item in plan.items
            ],
        }
        _replay_helpers_mod._write_replay_summary(plan.output_dir, summary)
        return {
            "output_dir": render_output_path(plan.output_dir, project_root=project_root),
            **summary,
        }

    operations = _origin_operations_mod.connect_origin(entrypoint="Origin.Application", isolated=True, visible=False)
    results: list[dict[str, object]] = []
    close_failure = ""
    try:
        for item in plan.items:
            results.append(_replay_compare_one_item(operations, project_root, plan.output_dir, item))
    finally:
        try:
            close_result = operations.close()
        except Exception as exc:
            close_failure = scrub_output_text(
                f"Origin lifecycle close failed: {type(exc).__name__}: {exc}",
                project_root=project_root,
            )
        else:
            if not getattr(close_result, "ok", False):
                close_failure = scrub_output_text(
                    getattr(
                        close_result,
                        "message",
                        "Origin lifecycle close did not confirm success.",
                    ),
                    project_root=project_root,
                )
    compared_count = sum(
        1
        for item in results
        if item.get("status") in {"matched", "fresh_project_same_data_match"}
    )
    self_replay_count = sum(
        1 for item in results if item.get("status") == "reference_opju_self_replay"
    )
    item_failure_count = sum(
        1 for item in results if item.get("status") in {"failed", "mismatch", "blocked"}
    )
    lifecycle_failure_count = 1 if close_failure else 0
    failure_count = item_failure_count + lifecycle_failure_count
    summary = {
        "planned_count": len(plan.items),
        "compared_count": compared_count,
        "self_replay_count": self_replay_count,
        "inconclusive_count": self_replay_count,
        "failure_count": failure_count,
        "item_failure_count": item_failure_count,
        "lifecycle_failure_count": lifecycle_failure_count,
        "origin_close_ok": not bool(close_failure),
        "origin_close_message": close_failure,
        "items": results,
    }
    _replay_helpers_mod._write_replay_summary(plan.output_dir, summary)
    return {
        "output_dir": render_output_path(plan.output_dir, project_root=project_root),
        **summary,
    }


def build_origin_style_asset_replay_plan(
    project_root: Path,
    plan_path: Path,
    output_dir: Path,
) -> _models_mod.OriginStyleAssetReplayPlan:
    loaded = json.loads(plan_path.read_text(encoding="utf-8"))
    raw_items = loaded.get("items") if isinstance(loaded, dict) else loaded
    if not isinstance(raw_items, list):
        raise ValueError("Origin style asset replay plan must be a JSON object with an items list or a JSON list.")
    items: list[_models_mod.OriginStyleAssetReplayItem] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        product_key = str(raw.get("product_key") or raw.get("data_type") or "").strip()
        source_text = str(raw.get("source_opju") or raw.get("template_opju") or "").strip()
        graph_page = str(raw.get("graph_page") or "").strip()
        if not product_key or not source_text or not graph_page:
            raise ValueError(f"Replay plan item is missing product_key/source_opju/graph_page: {raw}")
        source = Path(source_text)
        if not source.is_absolute():
            source = project_root / source
        comparison_mode = str(
            raw.get("comparison_mode") or "reference_opju_comparison"
        ).strip()
        if comparison_mode not in {
            "reference_opju_comparison",
            "fresh_project_graph_template_same_data",
        }:
            raise ValueError(
                f"Unsupported Origin style replay comparison_mode: {comparison_mode}"
            )
        graph_template_path: Path | None = None
        graph_template_text = str(raw.get("graph_template") or "").strip()
        if graph_template_text:
            graph_template_path = Path(graph_template_text)
            if not graph_template_path.is_absolute():
                graph_template_path = project_root / graph_template_path
        if (
            comparison_mode == "fresh_project_graph_template_same_data"
            and graph_template_path is None
        ):
            raise ValueError(
                "fresh_project_graph_template_same_data replay requires graph_template"
            )
        style_snapshot_path: Path | None = None
        style_snapshot_text = str(raw.get("style_snapshot") or "").strip()
        if style_snapshot_text:
            style_snapshot_path = Path(style_snapshot_text)
            if not style_snapshot_path.is_absolute():
                style_snapshot_path = project_root / style_snapshot_path
        binding_contract_path: Path | None = None
        binding_contract_text = str(raw.get("binding_contract") or "").strip()
        if binding_contract_text:
            binding_contract_path = Path(binding_contract_text)
            if not binding_contract_path.is_absolute():
                binding_contract_path = project_root / binding_contract_path
        style_source_product_key = str(raw.get("style_source_product_key") or "").strip()
        style_source_theme_path = _models_mod._style_source_theme_from_plan(project_root, raw, style_source_product_key)
        items.append(
            _models_mod.OriginStyleAssetReplayItem(
                product_key=product_key,
                data_type=str(raw.get("data_type") or product_key),
                source_opju=source,
                graph_page=graph_page,
                comparison_mode=comparison_mode,
                graph_template_path=graph_template_path,
                style_snapshot_path=style_snapshot_path,
                binding_contract_path=binding_contract_path,
                style_source_product_key=style_source_product_key,
                style_source_theme_path=style_source_theme_path,
            )
        )
    return _models_mod.OriginStyleAssetReplayPlan(project_root=project_root, output_dir=output_dir, items=items)


def _replay_compare_one_item(
    operations: object,
    project_root: Path,
    output_dir: Path,
    item: _models_mod.OriginStyleAssetReplayItem,
) -> dict[str, object]:
    product_dir = output_dir / "products" / safe_origin_name(item.product_key, "Product")
    product_dir.mkdir(parents=True, exist_ok=True)
    if item.comparison_mode == "fresh_project_graph_template_same_data":
        return _replay_fresh_graph_template_same_data(
            operations,
            project_root,
            product_dir,
            item,
        )
    asset = _style_registry_mod.resolve_origin_style_asset(project_root, item.product_key)
    if asset is None or asset.template_opju_path is None or not asset.template_opju_path.is_file():
        result = {
            "product_key": item.product_key,
            "data_type": item.data_type,
            "status": "failed",
            "message": "Project-local template OPJU asset is missing.",
            "source_opju": render_output_path(item.source_opju, project_root=project_root),
            "graph_page": item.graph_page,
        }
        (product_dir / "comparison.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        return result
    if not item.source_opju.is_file():
        result = {
            "product_key": item.product_key,
            "data_type": item.data_type,
            "status": "failed",
            "message": "Source template OPJU is missing.",
            "source_opju": render_output_path(item.source_opju, project_root=project_root),
            "asset_opju": render_output_path(asset.template_opju_path, project_root=project_root),
            "graph_page": item.graph_page,
        }
        (product_dir / "comparison.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        return result

    source = _replay_helpers_mod._export_replay_graph(
        operations,
        item.source_opju,
        item.graph_page,
        product_dir,
        "source_template",
        theme_path=item.style_source_theme_path,
    )
    asset_export = _replay_helpers_mod._export_replay_graph(operations, asset.template_opju_path, item.graph_page or asset.graph_page, product_dir, "project_asset")
    source_sha256 = file_sha256(item.source_opju)
    asset_sha256 = file_sha256(asset.template_opju_path)
    same_reference_content = source_sha256 == asset_sha256
    result = {
        "product_key": item.product_key,
        "data_type": item.data_type,
        "source_opju": render_output_path(item.source_opju, project_root=project_root),
        "asset_opju": render_output_path(asset.template_opju_path, project_root=project_root),
        "graph_page": item.graph_page,
        "source_export": source,
        "asset_export": asset_export,
        "style_source_product_key": item.style_source_product_key,
        "style_source_theme": render_output_path(item.style_source_theme_path, project_root=project_root)
        if item.style_source_theme_path
        else "",
        "source_opju_sha256": source_sha256,
        "asset_opju_sha256": asset_sha256,
        "same_reference_content": same_reference_content,
    }
    if not source.get("ok") or not asset_export.get("ok"):
        result.update({"status": "failed", "message": "Source or project asset graph export failed."})
        (product_dir / "comparison.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        return result
    comparison = _replay_helpers_mod._compare_replay_pngs(Path(str(source["png"])), Path(str(asset_export["png"])), product_dir)
    exact_pixel_match = bool(comparison.get("exact_pixel_match"))
    if exact_pixel_match and same_reference_content:
        status = "reference_opju_self_replay"
        message = (
            "The same reference OPJU content re-exported pixel-identically. "
            "This is deterministic-export evidence only and does not validate "
            "the product format theme on a newly constructed graph."
        )
        comparison_scope = "deterministic_reference_opju_export"
        style_asset_validated = False
    else:
        status = "reference_opju_match" if exact_pixel_match else "mismatch"
        message = (
            "Two reference OPJU exports were compared. Even an exact result "
            "does not validate the .oth asset because the project-side graph "
            "was not newly constructed from data and the saved theme."
        )
        comparison_scope = "reference_opju_comparison"
        style_asset_validated = False
    result.update(
        {
            "status": status,
            "message": message,
            "comparison_scope": comparison_scope,
            "style_asset_validated": style_asset_validated,
            "comparison": comparison,
        }
    )
    (product_dir / "comparison.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def _optional_file_sha256(path: Path | None) -> str:
    return file_sha256(path) if path is not None and path.is_file() else ""


def _parse_fresh_template_source_schema(raw_schema: object) -> dict[str, object]:
    source_schema = dict(raw_schema) if isinstance(raw_schema, dict) else {}
    plot_type = str(source_schema.get("plot_type") or "line+symbol").strip()
    group_plots = bool(source_schema.get("group_plots", False))
    raw_group_layers = source_schema.get("group_layer_indices") or []
    if not isinstance(raw_group_layers, list):
        raise RuntimeError(
            "Binding source_schema.group_layer_indices must be an array."
        )
    raw_stack_offsets = source_schema.get("individual_stack_offsets") or []
    if not isinstance(raw_stack_offsets, list) or any(
        not isinstance(entry, dict) for entry in raw_stack_offsets
    ):
        raise RuntimeError(
            "Binding source_schema.individual_stack_offsets must be an array of objects."
        )
    raw_plot_formats = source_schema.get("plot_format_contracts") or []
    if not isinstance(raw_plot_formats, list) or any(
        not isinstance(entry, dict) for entry in raw_plot_formats
    ):
        raise RuntimeError(
            "Binding source_schema.plot_format_contracts must be an array of objects."
        )
    raw_page_mask_override = source_schema.get("page_mask_override")
    page_mask_override: int | None = None
    if raw_page_mask_override is not None:
        try:
            page_mask_override = int(raw_page_mask_override)
        except (TypeError, ValueError):
            raise RuntimeError(
                "Binding source_schema.page_mask_override must be numeric."
            )
        if page_mask_override not in {0, 1, 2}:
            raise RuntimeError(
                "Binding source_schema.page_mask_override must be 0, 1, or 2."
            )
    return {
        "plot_type": plot_type,
        "group_plots": group_plots,
        "group_layer_indices": list(raw_group_layers),
        "individual_stack_offsets": [dict(entry) for entry in raw_stack_offsets],
        "plot_format_contracts": [dict(entry) for entry in raw_plot_formats],
        "page_mask_override": page_mask_override,
        "annotation_contract": source_schema.get("xrd_standard_card_annotations"),
    }


def _collect_fresh_template_reference_payload(
    operations: object,
    item: _models_mod.OriginStyleAssetReplayItem,
    source_hash_before: str,
    runtime_reference: Path,
    runtime_reference_png: Path,
) -> dict[str, object]:
    operations.new_project()
    loaded = operations.load_project(runtime_reference)
    if not getattr(loaded, "ok", False):
        raise RuntimeError(getattr(loaded, "message", "Reference OPJU load failed."))

    reference_data = _data_snapshot_mod.read_graph_data_snapshot(
        operations,
        item.graph_page,
        source_label="isolated_reference_copy.opju",
    )
    if str(reference_data.get("status") or "") != "ready":
        raise RuntimeError("Reference graph data snapshot is not ready.")
    plot_records = [
        dict(plot)
        for plot in reference_data.get("plots", [])
        if isinstance(plot, dict)
    ]
    mapping_records = [
        {
            "layer_index": plot.get("layer_index"),
            "plot_index": plot.get("plot_index"),
            "x_dataset": plot.get("x_dataset"),
            "y_dataset": plot.get("y_dataset"),
            "row_from": plot.get("plot_row_from"),
            "row_to": plot.get("plot_row_to"),
        }
        for plot in plot_records
    ]
    binding = resolve_template_binding_contract(
        item.product_key,
        item.graph_page,
        mapping_records,
        path=item.binding_contract_path,
    )
    if not binding.ok or binding.contract is None:
        raise RuntimeError(binding.message)
    if source_hash_before != binding.contract.reference_opju_sha256:
        raise RuntimeError(
            "Reference OPJU hash does not match the reviewed binding contract."
        )
    if any(int(plot.get("layer_index") or 0) < 1 for plot in plot_records):
        raise RuntimeError(
            "Fresh graph-template replay requires positive graph-layer indices."
        )

    # A reviewed graph can legitimately bind plots from multiple source
    # workbooks and layers (XRD Graph4 is one example).  Recreate the same
    # workbook/sheet/column topology in the fresh project so both the
    # plotted values and Origin's explicit X/Y mapping remain comparable.
    book_sheet_indices: dict[str, set[int]] = {}
    book_sheet_column_records: dict[str, dict[int, dict[int, dict[str, object]]]] = {}
    xy_ranges: list[dict[str, object]] = []
    for plot in plot_records:
        x_book = str(plot.get("x_book_name") or "").strip()
        y_book = str(plot.get("book_name") or "").strip()
        if not x_book or x_book != y_book:
            raise RuntimeError(
                "Fresh graph-template replay requires each plot's X/Y datasets in the same named workbook."
            )
        x_sheet_index = int(plot.get("x_sheet_index") or 0)
        y_sheet_index = int(plot.get("sheet_index") or 0)
        if x_sheet_index < 1 or x_sheet_index != y_sheet_index:
            raise RuntimeError(
                "Fresh graph-template replay requires each plot's X/Y datasets on the same worksheet."
            )
        book_sheet_indices.setdefault(y_book, set()).add(y_sheet_index)
        x_col = int(plot.get("x_col_index")) + 1
        y_col = int(plot.get("y_col_index")) + 1
        row_from = int(plot.get("plot_row_from"))
        row_to = int(plot.get("plot_row_to"))
        x_values = [
            math.nan if value is None else float(value)
            for value in list(plot.get("x_values") or [])
        ]
        y_values = [
            math.nan if value is None else float(value)
            for value in list(plot.get("y_values") or [])
        ]
        expected_value_count = row_to - row_from + 1
        if (
            row_from < 1
            or row_to < row_from
            or len(x_values) != expected_value_count
            or len(y_values) != expected_value_count
        ):
            raise RuntimeError(
                f"Reference plot {plot.get('plot_index')} has inconsistent row bounds or value counts."
            )
        column_records = book_sheet_column_records.setdefault(y_book, {}).setdefault(
            y_sheet_index, {}
        )
        for index, values, masked_rows in (
            (x_col, x_values, list(plot.get("x_masked_rows") or [])),
            (y_col, y_values, list(plot.get("y_masked_rows") or [])),
        ):
            record = {
                "row_from": row_from,
                "row_to": row_to,
                "values": values,
                "masked_rows": masked_rows,
            }
            existing = column_records.get(index)
            column_records[index] = _replay_helpers_mod._merge_replay_worksheet_column_record(
                existing,
                record,
                sheet_index=y_sheet_index,
                column_index=index,
            )
        xy_ranges.append(
            {
                "book_name": y_book,
                "sheet_index": y_sheet_index,
                "layer_index": int(plot.get("layer_index")),
                "x_col": x_col,
                "y_col": y_col,
                "row_from": row_from,
                "row_to": row_to,
            }
        )
    if not book_sheet_indices:
        raise RuntimeError("Fresh graph-template replay found no source workbooks.")
    for book_name, sheet_indices in book_sheet_indices.items():
        if sheet_indices != set(range(1, max(sheet_indices) + 1)):
            raise RuntimeError(
                "Fresh graph-template replay requires contiguous worksheet creation "
                f"indices starting at 1 for workbook {book_name}."
            )
    sheet_payloads: list[dict[str, object]] = []
    for book_name, sheet_indices in book_sheet_indices.items():
        for sheet_index in sorted(sheet_indices):
            records = book_sheet_column_records.get(book_name, {}).get(sheet_index, {})
            if not records:
                raise RuntimeError(
                    f"Reference worksheet [{book_name}]{sheet_index} has no contracted plot columns."
                )
            max_column = max(records)
            max_row = max(int(record["row_to"]) for record in records.values())
            columns: list[list[float]] = []
            for column_index in range(1, max_column + 1):
                values = [math.nan] * max_row
                record = records.get(column_index)
                if record is not None:
                    start = int(record["row_from"]) - 1
                    plotted_values = [float(value) for value in list(record["values"])]
                    values[start : start + len(plotted_values)] = plotted_values
                columns.append(values)
            metadata_read = operations.get_worksheet_column_metadata(
                book_name,
                range(1, max_column + 1),
                sheet_index=sheet_index,
            )
            if not getattr(metadata_read, "ok", False):
                raise RuntimeError(
                    getattr(
                        metadata_read,
                        "message",
                        "Reference column metadata read failed.",
                    )
                )
            sheet_payloads.append(
                {
                    "book_name": book_name,
                    "sheet_index": sheet_index,
                    "columns": columns,
                    "mask_rows_by_column": {
                        int(column_index): list(record.get("masked_rows") or [])
                        for column_index, record in records.items()
                    },
                    "column_metadata": list(metadata_read.payload.get("columns", [])),
                }
            )
    schema = _parse_fresh_template_source_schema(binding.contract.source_schema)
    activated_layer = operations.run_labtalk(
        f'win -a "{quote_labtalk(item.graph_page)}"; layer -s 1;'
    )
    if not getattr(activated_layer, "ok", False):
        raise RuntimeError(
            getattr(
                activated_layer,
                "message",
                "Could not activate reference graph layer 1 for style readback.",
            )
        )
    reference_style = _style_mimic_mod.read_graph_style_snapshot(
        operations,
        item.graph_page,
        source_label="isolated_reference_copy.opju",
        prefer_custom_rgb=item.product_key == "Mott-Schottky",
    )
    try:
        page_width = int(round(float(reference_style.layout_values["page.width"])))
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise RuntimeError("Reference graph page width readback failed.") from exc
    reference_png_export = operations.export_graph(
        item.graph_page,
        runtime_reference_png,
        "png",
        dpi=600,
        pixel_width=page_width,
    )
    if not getattr(reference_png_export, "ok", False):
        raise RuntimeError(
            getattr(reference_png_export, "message", "Reference PNG export failed.")
        )
    return {
        "reference_data": reference_data,
        "binding": binding,
        "book_sheet_indices": book_sheet_indices,
        "xy_ranges": xy_ranges,
        "sheet_payloads": sheet_payloads,
        "schema": schema,
        "reference_style": reference_style,
        "page_width": page_width,
    }


def _populate_fresh_template_workbooks(
    operations: object,
    book_sheet_indices: dict[str, set[int]],
    sheet_payloads: list[dict[str, object]],
) -> tuple[dict[str, str], str]:
    operations.new_project()
    actual_books: dict[str, str] = {}
    actual_sheet_names: dict[tuple[str, int], str] = {}
    for reference_book, sheet_indices in book_sheet_indices.items():
        created = operations.create_worksheet(reference_book, "Sheet1")
        if not getattr(created, "ok", False):
            raise RuntimeError(
                getattr(created, "message", "Fresh worksheet creation failed.")
            )
        actual_book = str(created.payload.get("book_name") or "")
        if not actual_book:
            raise RuntimeError(
                f"Fresh workbook creation returned no name for {reference_book}."
            )
        actual_books[reference_book] = actual_book
        actual_sheet_names[(reference_book, 1)] = str(
            created.payload.get("sheet_name") or "Sheet1"
        )
        for sheet_index in range(2, max(sheet_indices) + 1):
            added = operations.add_worksheet(actual_book, f"Sheet{sheet_index}")
            if not getattr(added, "ok", False):
                raise RuntimeError(
                    getattr(added, "message", "Fresh worksheet append failed.")
                )
            actual_sheet_names[(reference_book, sheet_index)] = str(
                added.payload.get("sheet_name") or f"Sheet{sheet_index}"
            )
    for payload in sheet_payloads:
        reference_book = str(payload["book_name"])
        actual_book = actual_books[reference_book]
        sheet_index = int(payload["sheet_index"])
        written = operations.set_worksheet_data(
            actual_book,
            actual_sheet_names[(reference_book, sheet_index)],
            list(payload["columns"]),
        )
        if not getattr(written, "ok", False):
            raise RuntimeError(
                getattr(written, "message", "Fresh worksheet data write failed.")
            )
        metadata_write = operations.set_worksheet_column_metadata(
            actual_book,
            list(payload["column_metadata"]),
            sheet_index=sheet_index,
        )
        if not getattr(metadata_write, "ok", False):
            raise RuntimeError(
                getattr(metadata_write, "message", "Fresh worksheet metadata write failed.")
            )
        for column_index, masked_rows in dict(
            payload.get("mask_rows_by_column") or {}
        ).items():
            if not masked_rows:
                continue
            mask_write = operations.set_worksheet_column_mask_rows(
                actual_book,
                int(column_index),
                list(masked_rows),
                sheet_index=sheet_index,
            )
            if not getattr(mask_write, "ok", False):
                raise RuntimeError(
                    getattr(
                        mask_write,
                        "message",
                        "Fresh worksheet mask-state write failed.",
                    )
                )
    return actual_books, actual_books[next(iter(book_sheet_indices))]


def _apply_fresh_template_detached_styles(
    operations: object,
    item: _models_mod.OriginStyleAssetReplayItem,
    runtime_theme: Path,
    schema: dict[str, object],
    fresh_xy_ranges: list[dict[str, object]],
    initial_plot_format_readback: list[object],
) -> tuple[list[object], dict[str, object]]:
    plot_format_contracts = list(schema["plot_format_contracts"])
    page_mask_override = schema["page_mask_override"]
    annotation_contract = schema["annotation_contract"]
    final_plot_format_readback = list(initial_plot_format_readback)

    # Multi-layer templates leave the final populated layer active.  The
    # reviewed detached theme/snapshot for the graph is anchored to layer
    # 1, so make that target explicit before applying any style.  Without
    # this, Origin applies the layer-1 style to the last populated overlay
    # (for example XRD's top sample layer), duplicating axes and retaining
    # placeholder legend text even though all data mappings are correct.
    activated_candidate_layer = operations.run_labtalk(
        f'win -a "{quote_labtalk(item.graph_page)}"; layer -s 1;'
    )
    if not getattr(activated_candidate_layer, "ok", False):
        raise RuntimeError(
            getattr(
                activated_candidate_layer,
                "message",
                "Could not activate candidate graph layer 1 before style apply.",
            )
        )
    if item.style_source_theme_path is not None:
        themed = operations.apply_graph_theme(item.graph_page, runtime_theme)
        if not getattr(themed, "ok", False):
            raise RuntimeError(
                getattr(themed, "message", "Detached Origin format theme apply failed.")
            )
    if item.style_snapshot_path is not None:
        if not item.style_snapshot_path.is_file():
            raise RuntimeError("Detached candidate style snapshot is missing.")
        style_payload = json.loads(
            item.style_snapshot_path.read_text(encoding="utf-8")
        )
        snapshot_target_layers = sorted(
            {int(xy_range["layer_index"]) for xy_range in fresh_xy_ranges}
        )
        pre_snapshot_fill_colors = _replay_helpers_mod._read_fresh_template_filled_plot_colors(
            operations,
            item.graph_page,
            snapshot_target_layers,
        )
        if not isinstance(style_payload, dict) or not apply_style_snapshot(
            operations,
            item.graph_page,
            style_payload,
            apply_default_font=False,
            apply_axis_titles=True,
            preserve_custom_rgb=item.product_key == "Mott-Schottky",
        ):
            raise RuntimeError("Detached candidate style snapshot could not be applied.")
        if pre_snapshot_fill_colors:
            preserved_fill_contracts = _replay_helpers_mod._build_clobbered_template_fill_contracts(
                operations,
                item.graph_page,
                pre_snapshot_fill_colors,
                explicit_plot_format_contracts=plot_format_contracts,
            )
            if preserved_fill_contracts:
                restored_fills = operations.apply_graph_plot_format_contracts(
                    item.graph_page,
                    preserved_fill_contracts,
                )
                if not getattr(restored_fills, "ok", False):
                    raise RuntimeError(
                        getattr(
                            restored_fills,
                            "message",
                            "Native template fill colors could not be restored after detached style application.",
                        )
                    )
    if plot_format_contracts:
        reapplied_formats = operations.apply_graph_plot_format_contracts(
            item.graph_page,
            plot_format_contracts,
        )
        if not getattr(reapplied_formats, "ok", False):
            raise RuntimeError(
                getattr(
                    reapplied_formats,
                    "message",
                    "Native plot-format contracts could not be restored after detached style application.",
                )
            )
        final_plot_format_readback = list(
            reapplied_formats.payload.get("plot_format_readback", [])
        )
    if page_mask_override is not None:
        mask_display = operations.run_labtalk(
            f'win -a "{quote_labtalk(item.graph_page)}"; '
            f"page.mask={page_mask_override};"
        )
        if not getattr(mask_display, "ok", False):
            raise RuntimeError(
                "Detached candidate page-level mask display could not be applied."
            )
    annotation_policy: dict[str, object] = {
        "applied": True,
        "status": "not_required",
    }
    if annotation_contract is not None:
        annotation_policy = _replay_helpers_mod._replay_xrd_standard_card_annotations(
            operations,
            item.graph_page,
            annotation_contract,
        )
        if not annotation_policy.get("applied"):
            raise RuntimeError(
                "Detached candidate XRD annotation contract could not be applied: "
                + json.dumps(annotation_policy, ensure_ascii=False, sort_keys=True)
            )
    return final_plot_format_readback, annotation_policy


def _reopen_verify_and_build_fresh_replay_result(
    operations: object,
    product_dir: Path,
    item: _models_mod.OriginStyleAssetReplayItem,
    template_path: Path,
    reference_bundle: dict[str, object],
    plotted: object,
    initial_plot_format_readback: list[object],
    final_plot_format_readback: list[object],
    annotation_policy: dict[str, object],
    before_hashes: dict[str, str],
    paths: dict[str, Path],
) -> dict[str, object]:
    runtime_candidate_opju = paths["runtime_candidate_opju"]
    runtime_reference_png = paths["runtime_reference_png"]
    runtime_candidate_png = paths["runtime_candidate_png"]
    runtime_candidate_tif = paths["runtime_candidate_tif"]
    final_reference_png = paths["final_reference_png"]
    final_candidate_png = paths["final_candidate_png"]
    final_candidate_tif = paths["final_candidate_tif"]
    final_candidate_opju = paths["final_candidate_opju"]

    saved = operations.save_project(runtime_candidate_opju)
    if not getattr(saved, "ok", False) or not runtime_candidate_opju.is_file():
        raise RuntimeError(
            getattr(saved, "message", "Fresh candidate OPJU save failed.")
        )

    operations.new_project()
    reopened = operations.load_project(runtime_candidate_opju)
    if not getattr(reopened, "ok", False):
        raise RuntimeError(
            getattr(reopened, "message", "Fresh candidate OPJU reopen failed.")
        )
    candidate_data = _data_snapshot_mod.read_graph_data_snapshot(
        operations,
        item.graph_page,
        source_label="fresh_graph_template_candidate.opju",
    )
    # Data snapshot traversal intentionally visits every graph layer and
    # therefore leaves the final layer active.  Restore layer 1 so style
    # readback and export inspect the same graph context as the reference.
    reactivated_candidate_layer = operations.run_labtalk(
        f'win -a "{quote_labtalk(item.graph_page)}"; layer -s 1;'
    )
    if not getattr(reactivated_candidate_layer, "ok", False):
        raise RuntimeError(
            getattr(
                reactivated_candidate_layer,
                "message",
                "Could not reactivate candidate graph layer 1 for final readback.",
            )
        )
    candidate_style = _style_mimic_mod.read_graph_style_snapshot(
        operations,
        item.graph_page,
        source_label="fresh_graph_template_candidate.opju",
        prefer_custom_rgb=item.product_key == "Mott-Schottky",
    )
    page_width = int(reference_bundle["page_width"])
    candidate_png_export = operations.export_graph(
        item.graph_page,
        runtime_candidate_png,
        "png",
        dpi=600,
        pixel_width=page_width,
    )
    if not getattr(candidate_png_export, "ok", False):
        raise RuntimeError(
            getattr(candidate_png_export, "message", "Candidate PNG export failed.")
        )
    tif_evidence = _replay_helpers_mod._export_replay_tif_with_physical_validation(
        operations,
        item.graph_page,
        runtime_candidate_tif,
        dpi=600,
    )

    reference_data = reference_bundle["reference_data"]
    reference_style = reference_bundle["reference_style"]
    binding = reference_bundle["binding"]
    sheet_payloads = reference_bundle["sheet_payloads"]
    schema = reference_bundle["schema"]

    same_data = _data_snapshot_mod.compare_graph_data_snapshots(reference_data, candidate_data)
    style_conformance = compare_style_snapshots(
        reference_style,
        candidate_style,
        required_line_width_pt=None,
        # A detached asset must reproduce the reference template, not a
        # global bold-axis policy.  Some valid Origin templates use
        # dynamic axis-title expressions and non-bold titles.
        require_axis_title_bold=_replay_helpers_mod._fresh_template_reference_axis_titles_bold(
            reference_style
        ),
    ).to_dict()
    pixels = _replay_helpers_mod._compare_replay_pngs(
        runtime_reference_png,
        runtime_candidate_png,
        product_dir,
    )
    axis_gate = _replay_helpers_mod._fresh_template_axis_title_gate(
        reference_style,
        candidate_style,
    )
    source_hash_before = before_hashes["source"]
    template_hash_before = before_hashes["template"]
    style_snapshot_hash_before = before_hashes["style_snapshot"]
    format_theme_hash_before = before_hashes["format_theme"]
    source_hash_after = file_sha256(item.source_opju)
    template_hash_after = file_sha256(template_path)
    style_snapshot_hash_after = _optional_file_sha256(item.style_snapshot_path)
    format_theme_hash_after = _optional_file_sha256(item.style_source_theme_path)
    automated_pass = bool(
        same_data.get("same_data")
        and style_conformance.get("status") == "pass"
        and axis_gate.get("pass")
        and pixels.get("exact_pixel_match")
        and tif_evidence.get("ok")
        and source_hash_before == source_hash_after
        and template_hash_before == template_hash_after
        and style_snapshot_hash_before == style_snapshot_hash_after
        and format_theme_hash_before == format_theme_hash_after
    )
    for source, target in (
        (runtime_reference_png, final_reference_png),
        (runtime_candidate_png, final_candidate_png),
        (runtime_candidate_tif, final_candidate_tif),
        (runtime_candidate_opju, final_candidate_opju),
    ):
        if source.is_file() and source.stat().st_size > 0:
            shutil.copy2(source, target)
    return {
        "status": "fresh_project_same_data_match" if automated_pass else "mismatch",
        "message": (
            "Fresh-project same-data graph-template replay passed all automated gates; manual preview is still required."
            if automated_pass
            else "Fresh-project same-data graph-template replay failed one or more automated gates."
        ),
        "automated_acceptance_passed": automated_pass,
        "candidate_graph_template_sha256": template_hash_before,
        "candidate_graph_template_unchanged": template_hash_before == template_hash_after,
        "candidate_style_snapshot_sha256": style_snapshot_hash_before,
        "candidate_style_snapshot_unchanged": style_snapshot_hash_before
        == style_snapshot_hash_after,
        "candidate_format_theme_sha256": format_theme_hash_before,
        "candidate_format_theme_unchanged": format_theme_hash_before
        == format_theme_hash_after,
        "source_opju_sha256": source_hash_before,
        "source_opju_unchanged": source_hash_before == source_hash_after,
        "binding_contract": binding.to_dict(),
        "annotation_policy": annotation_policy,
        "reference_column_metadata": (
            list(sheet_payloads[0]["column_metadata"])
            if len(sheet_payloads) == 1
            else []
        ),
        "reference_column_metadata_by_sheet": [
            {
                "sheet_index": int(payload["sheet_index"]),
                "columns": list(payload["column_metadata"]),
            }
            for payload in sheet_payloads
        ],
        "plot_type": schema["plot_type"],
        "group_plots": schema["group_plots"],
        "group_layer_indices": schema["group_layer_indices"],
        "individual_stack_offsets": schema["individual_stack_offsets"],
        "individual_stack_readback": list(
            plotted.payload.get("individual_stack_readback", [])
        ),
        "plot_format_contracts": schema["plot_format_contracts"],
        "page_mask_override": schema["page_mask_override"],
        "initial_plot_format_readback": initial_plot_format_readback,
        "plot_format_readback": final_plot_format_readback,
        "template_axis_scales": dict(plotted.payload.get("template_axis_scales", {})),
        "axis_scale_readback": dict(plotted.payload.get("axis_scale_readback", {})),
        "reference_data": reference_data,
        "candidate_data": candidate_data,
        "same_data_comparison": same_data,
        "reference_style": reference_style.to_dict(),
        "candidate_style": candidate_style.to_dict(),
        "style_conformance": style_conformance,
        "axis_title_hard_gate": axis_gate,
        "comparison": pixels,
        "tif_resolution_evidence": tif_evidence,
        "artifacts": {
            "reference_png": str(final_reference_png),
            "candidate_png": str(final_candidate_png),
            "candidate_tif": str(final_candidate_tif),
            "candidate_opju": str(final_candidate_opju),
        },
        "reference_plot_values_sha256": reference_data.get("plot_values_sha256", ""),
        "generated_plot_values_sha256": candidate_data.get("plot_values_sha256", ""),
        "reference_plot_mapping_sha256": reference_data.get("plot_mapping_sha256", ""),
        "generated_plot_mapping_sha256": candidate_data.get("plot_mapping_sha256", ""),
        "saved_reopened": True,
        "native_tif_600dpi_verified": bool(tif_evidence.get("ok")),
        "exact_pixel_match": bool(pixels.get("exact_pixel_match")),
        "same_size": bool(pixels.get("same_size")),
        "changed_pixels": pixels.get("changed_pixels"),
        "rms": pixels.get("rms"),
        "reference_opju_self_replay": False,
    }


def _replay_fresh_graph_template_same_data(
    operations: object,
    project_root: Path,
    product_dir: Path,
    item: _models_mod.OriginStyleAssetReplayItem,
) -> dict[str, object]:
    """Validate one OTP/OTPU in a new project with exact reference plot data.

    The reference OPJU is copied and opened only to read the reviewed graph,
    its explicit X/Y mappings, column metadata, and reference pixels.  The
    candidate project is then created from scratch and receives only those
    values plus the detached graph template and its optional detached style
    snapshot.  The reference OPJU is never a product base and is not loaded
    while the candidate graph is constructed.
    """

    template_path = item.graph_template_path
    base_result: dict[str, object] = {
        "product_key": item.product_key,
        "data_type": item.data_type,
        "comparison_mode": item.comparison_mode,
        "comparison_scope": "fresh_project_same_data",
        "source_opju": render_output_path(item.source_opju, project_root=project_root),
        "graph_template": render_output_path(template_path, project_root=project_root)
        if template_path is not None
        else "",
        "style_snapshot": render_output_path(
            item.style_snapshot_path,
            project_root=project_root,
        )
        if item.style_snapshot_path is not None
        else "",
        "format_theme": render_output_path(
            item.style_source_theme_path,
            project_root=project_root,
        )
        if item.style_source_theme_path is not None
        else "",
        "graph_page": item.graph_page,
        "reference_opju_used_as_product_base": False,
        "runtime_reference_opju_loaded_during_fresh_plot": False,
        "manual_preview_required": True,
        "style_asset_validated": False,
    }
    if not item.source_opju.is_file():
        return _replay_helpers_mod._write_fresh_template_replay_failure(
            product_dir,
            base_result,
            "Source reference OPJU is missing.",
        )
    if (
        template_path is None
        or not template_path.is_file()
        or template_path.suffix.casefold() not in {".otp", ".otpu"}
    ):
        return _replay_helpers_mod._write_fresh_template_replay_failure(
            product_dir,
            base_result,
            "Candidate graph template is missing or is not OTP/OTPU.",
        )

    before_hashes = {
        "source": file_sha256(item.source_opju),
        "template": file_sha256(template_path),
        "style_snapshot": _optional_file_sha256(item.style_snapshot_path),
        "format_theme": _optional_file_sha256(item.style_source_theme_path),
    }
    runtime_dir = Path(
        tempfile.mkdtemp(
            prefix=f"rdop_fresh_replay_{safe_origin_name(item.product_key, 'Style')}_"
        )
    )
    runtime_reference = runtime_dir / f"reference{item.source_opju.suffix.casefold()}"
    runtime_template = runtime_dir / f"candidate{template_path.suffix.casefold()}"
    runtime_theme = runtime_dir / "candidate.oth"
    paths = {
        "runtime_candidate_opju": runtime_dir / "candidate.opju",
        "runtime_reference_png": runtime_dir / "reference_same_data.png",
        "runtime_candidate_png": runtime_dir / "candidate_same_data.png",
        "runtime_candidate_tif": runtime_dir / "candidate_600dpi.tif",
        "final_reference_png": product_dir / "reference_same_data.png",
        "final_candidate_png": product_dir / "candidate_same_data.png",
        "final_candidate_tif": product_dir / "candidate_600dpi.tif",
        "final_candidate_opju": product_dir / f"{safe_origin_name(item.product_key, 'Product')}.opju",
    }
    result = dict(base_result)
    try:
        shutil.copy2(item.source_opju, runtime_reference)
        shutil.copy2(template_path, runtime_template)
        if item.style_source_theme_path is not None:
            if not item.style_source_theme_path.is_file():
                raise RuntimeError("Detached candidate Origin format theme is missing.")
            shutil.copy2(item.style_source_theme_path, runtime_theme)

        reference_bundle = _collect_fresh_template_reference_payload(
            operations,
            item,
            before_hashes["source"],
            runtime_reference,
            paths["runtime_reference_png"],
        )
        book_sheet_indices = reference_bundle["book_sheet_indices"]
        schema = reference_bundle["schema"]
        actual_books, default_book = _populate_fresh_template_workbooks(
            operations,
            book_sheet_indices,
            reference_bundle["sheet_payloads"],
        )
        fresh_xy_ranges = [
            {
                **xy_range,
                "book_name": actual_books[str(xy_range["book_name"])],
            }
            for xy_range in reference_bundle["xy_ranges"]
        ]
        plotted = operations.create_graph_from_xy_pairs_template(
            item.graph_page,
            runtime_template,
            default_book,
            fresh_xy_ranges,
            plot_type=schema["plot_type"],
            rescale=False,
            legend=False,
            group_plots=schema["group_plots"],
            group_layer_indices=schema["group_layer_indices"],
            individual_stack_offsets=schema["individual_stack_offsets"],
            plot_format_contracts=schema["plot_format_contracts"],
        )
        if not getattr(plotted, "ok", False):
            raise RuntimeError(
                getattr(plotted, "message", "Fresh graph-template plot failed.")
            )
        initial_plot_format_readback = list(
            plotted.payload.get("plot_format_readback", [])
        )
        final_plot_format_readback, annotation_policy = _apply_fresh_template_detached_styles(
            operations,
            item,
            runtime_theme,
            schema,
            fresh_xy_ranges,
            initial_plot_format_readback,
        )
        result.update(
            _reopen_verify_and_build_fresh_replay_result(
                operations,
                product_dir,
                item,
                template_path,
                reference_bundle,
                plotted,
                initial_plot_format_readback,
                final_plot_format_readback,
                annotation_policy,
                before_hashes,
                paths,
            )
        )
    except Exception as exc:
        result.update(
            {
                "status": "failed",
                "message": scrub_output_text(
                    f"Fresh graph-template replay failed: {type(exc).__name__}: {exc}",
                    project_root=project_root,
                ),
                "automated_acceptance_passed": False,
                "source_opju_sha256": before_hashes["source"],
                "candidate_graph_template_sha256": before_hashes["template"],
            }
        )
    finally:
        shutil.rmtree(runtime_dir, ignore_errors=True)
    (product_dir / "comparison.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return result
