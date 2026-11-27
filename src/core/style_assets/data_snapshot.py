"""Origin graph worksheet data snapshot extraction and comparison."""
from __future__ import annotations

import re

from src.origin.operations import quote_labtalk
from src.origin.template_format import parse_origin_dataset_reference

from . import models as _models_mod


def read_graph_data_snapshot(
    operations: object,
    graph_page: str,
    *,
    source_label: str = "",
    sheet_name: str = "Sheet1",
    max_layers: int = 12,
    prefer_custom_rgb: bool = False,
) -> dict[str, object]:
    plots: list[dict[str, object]] = []
    layers: list[dict[str, object]] = []
    worksheet_cache: dict[tuple[str, int], dict[str, object]] = {}
    mask_cache: dict[tuple[str, int, int], dict[str, object]] = {}
    layer_limit = max_layers
    count_reader = getattr(operations, "get_graph_layer_count", None)
    if callable(count_reader):
        count_result = count_reader(graph_page)
        if getattr(count_result, "ok", False):
            layer_limit = min(max_layers, int(count_result.payload["layer_count"]))
        else:
            layer_limit = 0
    for layer_index in range(1, layer_limit + 1):
        result = operations.get_graph_plot_dataset_names(graph_page, layer_index=layer_index)
        if not getattr(result, "ok", False):
            continue
        result_payload = dict(getattr(result, "payload", {}) or {})
        names = [str(name) for name in result_payload.get("plot_dataset_names", []) if str(name).strip()]
        if not names:
            continue
        explicit_plot_mappings = _read_explicit_plot_mappings(
            operations,
            graph_page,
            layer_index,
            names,
            result_payload,
        )
        layer_plots: list[dict[str, object]] = []
        for plot_index, dataset in enumerate(names, start=1):
            plot_record = _graph_plot_data_record(
                operations,
                graph_page,
                layer_index,
                plot_index,
                dataset,
                worksheet_cache,
                sheet_name=sheet_name,
                explicit_mapping=explicit_plot_mappings.get((plot_index, dataset)),
                prefer_custom_rgb=prefer_custom_rgb,
                mask_cache=mask_cache,
            )
            plots.append(plot_record)
            layer_plots.append(plot_record)
        layers.append(
            {
                "layer_index": layer_index,
                "plot_count": len(layer_plots),
                "plot_datasets": [str(plot["y_dataset"]) for plot in layer_plots],
            }
        )
    failed_plots = [plot for plot in plots if plot.get("status") != "ready"]
    data_digest_rows = [
        {
            "layer_index": plot.get("layer_index"),
            "plot_index": plot.get("plot_index"),
            "xy_data_sha256": plot.get("xy_data_sha256"),
            "mask_data_sha256": plot.get("mask_data_sha256"),
        }
        for plot in plots
        if plot.get("status") == "ready"
    ]
    mapping_digest_rows = [
        {
            "layer_index": plot.get("layer_index"),
            "plot_index": plot.get("plot_index"),
            "x_dataset": plot.get("x_dataset"),
            "y_dataset": plot.get("y_dataset"),
            "x_mapping_source": plot.get("x_mapping_source"),
            "plot_row_from": plot.get("plot_row_from"),
            "plot_row_to": plot.get("plot_row_to"),
        }
        for plot in plots
        if plot.get("status") == "ready"
    ]
    plot_values_sha256 = _models_mod._stable_json_sha256(data_digest_rows) if data_digest_rows else ""
    plot_mapping_sha256 = _models_mod._stable_json_sha256(mapping_digest_rows) if mapping_digest_rows else ""
    return {
        "schema_version": 3,
        "status": "ready" if plots and not failed_plots else "failed",
        "source_opju": source_label,
        "graph_page": graph_page,
        "sheet_name": sheet_name,
        "layer_count_with_plots": len(layers),
        "plot_count": len(plots),
        "layers": layers,
        "plots": plots,
        "plot_values_sha256": plot_values_sha256,
        "plot_mapping_sha256": plot_mapping_sha256,
        "plot_data_sha256": _models_mod._stable_json_sha256(
            {"values": plot_values_sha256, "mapping": plot_mapping_sha256}
        )
        if data_digest_rows
        else "",
        "mapping_failure_count": len(failed_plots),
        "mapping_policy": "Use Origin range -wx/-wy plus nameof(range)$ first, preserving @sheet creation indices and plotted row bounds; worksheet designations/findX are diagnostic fallbacks only and cannot prove same-data exact replay.",
        "same_data_exact_requirement": "Reference and generated graphs must have identical plot_values_sha256 and plot_mapping_sha256 values from explicit Origin plotdata X/Y readback before pixel equality may be accepted as one-to-one evidence.",
    }


def compare_graph_data_snapshots(
    reference: dict[str, object],
    generated: dict[str, object],
    *,
    require_explicit_plotdata_mapping: bool = True,
) -> dict[str, object]:
    """Verify that two graph snapshots use the same plotted data and mapping."""

    reasons: list[str] = []
    for label, snapshot in (("reference", reference), ("generated", generated)):
        try:
            schema_version = int(snapshot.get("schema_version", 0) or 0)
        except (TypeError, ValueError):
            schema_version = 0
        if schema_version != 3:
            reasons.append(f"{label} graph data snapshot is not schema_version 3")
    if str(reference.get("status") or "") != "ready":
        reasons.append("reference graph data snapshot is not ready")
    if str(generated.get("status") or "") != "ready":
        reasons.append("generated graph data snapshot is not ready")
    for field in ("plot_count", "layer_count_with_plots"):
        if reference.get(field) != generated.get(field):
            reasons.append(f"{field} differs")

    reference_values_hash = str(reference.get("plot_values_sha256") or "")
    generated_values_hash = str(generated.get("plot_values_sha256") or "")
    if not re.fullmatch(r"[0-9a-f]{64}", reference_values_hash):
        reasons.append("reference plot-values hash is missing or malformed")
    if not re.fullmatch(r"[0-9a-f]{64}", generated_values_hash):
        reasons.append("generated plot-values hash is missing or malformed")
    if reference_values_hash and generated_values_hash and reference_values_hash != generated_values_hash:
        reasons.append("plotted X/Y values differ")

    reference_mapping_hash = str(reference.get("plot_mapping_sha256") or "")
    generated_mapping_hash = str(generated.get("plot_mapping_sha256") or "")
    if reference_mapping_hash != generated_mapping_hash:
        reasons.append("plot X/Y dataset mapping differs")

    plot_records: dict[str, dict[tuple[int, int], dict[str, object]]] = {}
    for label, snapshot in (("reference", reference), ("generated", generated)):
        indexed: dict[tuple[int, int], dict[str, object]] = {}
        raw_plots = snapshot.get("plots")
        if not isinstance(raw_plots, list) or not raw_plots:
            reasons.append(f"{label} plot records are missing")
            plot_records[label] = indexed
            continue
        for raw in raw_plots:
            if not isinstance(raw, dict):
                reasons.append(f"{label} contains a non-object plot record")
                continue
            try:
                key = (int(raw.get("layer_index")), int(raw.get("plot_index")))
            except (TypeError, ValueError):
                reasons.append(f"{label} plot record lacks numeric layer/plot identity")
                continue
            if key in indexed:
                reasons.append(f"{label} contains duplicate plot identity {key}")
                continue
            indexed[key] = raw
            for hash_field in ("x_data_sha256", "y_data_sha256", "xy_data_sha256"):
                if re.fullmatch(r"[0-9a-f]{64}", str(raw.get(hash_field) or "")) is None:
                    reasons.append(f"{label} plot {key} has no valid {hash_field}")
        plot_records[label] = indexed

    reference_plots = plot_records.get("reference", {})
    generated_plots = plot_records.get("generated", {})
    if set(reference_plots) != set(generated_plots):
        reasons.append("layer/plot identities differ")
    for key in sorted(set(reference_plots) & set(generated_plots)):
        reference_plot = reference_plots[key]
        generated_plot = generated_plots[key]
        for field, message in (
            ("x_data_sha256", "X values differ"),
            ("y_data_sha256", "Y values differ"),
            ("xy_data_sha256", "paired X/Y values differ"),
            ("mask_data_sha256", "worksheet mask state differs"),
            ("x_masked_rows", "X mask rows differ"),
            ("y_masked_rows", "Y mask rows differ"),
            ("plot_row_from", "displayed row start differs"),
            ("plot_row_to", "displayed row end differs"),
            ("row_count", "displayed row count differs"),
        ):
            if reference_plot.get(field) != generated_plot.get(field):
                reasons.append(f"plot {key} {message}")

    if require_explicit_plotdata_mapping:
        for label, snapshot in (("reference", reference), ("generated", generated)):
            plots = snapshot.get("plots")
            if not isinstance(plots, list) or not plots:
                continue
            fallback_indices = [
                str(plot.get("plot_index") or "?")
                for plot in plots
                if not isinstance(plot, dict)
                or str(plot.get("x_mapping_source") or "") != "graph_plot_mapping"
                or str(plot.get("plot_row_range_source") or "") != "graph_plot_mapping"
            ]
            if fallback_indices:
                reasons.append(
                    f"{label} plots lack explicit Origin plotdata X/Y readback: "
                    + ", ".join(fallback_indices)
                )

    return {
        "status": "matched" if not reasons else "mismatch",
        "same_data": not reasons,
        "reference_plot_values_sha256": reference_values_hash,
        "generated_plot_values_sha256": generated_values_hash,
        "reference_plot_mapping_sha256": reference_mapping_hash,
        "generated_plot_mapping_sha256": generated_mapping_hash,
        "reasons": reasons,
    }


def _graph_plot_data_record(
    operations: object,
    graph_page: str,
    layer_index: int,
    plot_index: int,
    dataset: str,
    worksheet_cache: dict[tuple[str, int], dict[str, object]],
    *,
    sheet_name: str,
    explicit_mapping: dict[str, object] | None = None,
    prefer_custom_rgb: bool = False,
    mask_cache: dict[tuple[str, int, int], dict[str, object]] | None = None,
) -> dict[str, object]:
    parsed = parse_origin_dataset_reference(dataset)
    base = {
        "graph_page": graph_page,
        "layer_index": int(layer_index),
        "plot_index": int(plot_index),
        "y_dataset": dataset,
    }
    if parsed is None:
        return {**base, "status": "unparsed_dataset_name"}
    book_name = parsed.book_name
    y_col_index = parsed.column_index
    y_sheet_index = parsed.sheet_index
    y_worksheet = _cached_worksheet_data(
        operations,
        worksheet_cache,
        book_name,
        y_sheet_index,
        default_sheet_name=sheet_name,
    )
    if not y_worksheet.get("ok"):
        return {
            **base,
            "status": "worksheet_read_failed",
            "book_name": book_name,
            "sheet_name": str(y_sheet_index),
            "sheet_index": y_sheet_index,
            "message": str(y_worksheet.get("message") or ""),
        }
    y_columns = list(y_worksheet.get("columns", []))
    actual_sheet_name = str(y_worksheet.get("sheet_name") or "")

    mapping_source = ""
    explicit_x_dataset = str((explicit_mapping or {}).get("x_dataset") or "").strip()
    if explicit_x_dataset:
        parsed_x = parse_origin_dataset_reference(explicit_x_dataset)
        if parsed_x is None:
            return {
                **base,
                "status": "x_mapping_invalid",
                "book_name": book_name,
                "sheet_name": actual_sheet_name,
                "x_dataset_readback": explicit_x_dataset,
                "message": "explicit graph plot X dataset name could not be parsed",
            }
        x_book_name = parsed_x.book_name
        x_col_index = parsed_x.column_index
        x_sheet_index = parsed_x.sheet_index
        mapping_source = "graph_plot_mapping"
    else:
        resolved_x = _resolve_corresponding_x_column(
            operations,
            book_name,
            actual_sheet_name,
            y_col_index,
        )
        if resolved_x is None:
            return {
                **base,
                "status": "x_mapping_unavailable",
                "book_name": book_name,
                "sheet_name": actual_sheet_name,
                "y_col_index": y_col_index,
                "message": "Origin plot mapping, worksheet designation, and wks.col.findX() readback were unavailable",
            }
        x_col_index, mapping_source = resolved_x
        x_book_name = book_name
        x_sheet_index = y_sheet_index

    x_worksheet = (
        y_worksheet
        if x_book_name == book_name and x_sheet_index == y_sheet_index
        else _cached_worksheet_data(
            operations,
            worksheet_cache,
            x_book_name,
            x_sheet_index,
            default_sheet_name=sheet_name,
        )
    )
    if not x_worksheet.get("ok"):
        return {
            **base,
            "status": "x_worksheet_read_failed",
            "book_name": book_name,
            "sheet_name": actual_sheet_name,
            "x_book_name": x_book_name,
            "x_sheet_index": x_sheet_index,
            "message": str(x_worksheet.get("message") or ""),
        }
    x_columns = list(x_worksheet.get("columns", []))
    x_sheet_name = str(x_worksheet.get("sheet_name") or "")
    if y_col_index >= len(y_columns) or x_col_index >= len(x_columns):
        return {
            **base,
            "status": "column_missing",
            "book_name": book_name,
            "sheet_name": actual_sheet_name,
            "x_book_name": x_book_name,
            "x_col_index": x_col_index,
            "y_col_index": y_col_index,
            "available_y_columns": len(y_columns),
            "available_x_columns": len(x_columns),
        }
    x_values = [_models_mod._json_safe_value(value) for value in x_columns[x_col_index]]
    y_values = [_models_mod._json_safe_value(value) for value in y_columns[y_col_index]]
    available_row_count = min(len(x_values), len(y_values))
    raw_row_from = (explicit_mapping or {}).get("row_from")
    raw_row_to = (explicit_mapping or {}).get("row_to")
    try:
        plot_row_from = int(raw_row_from) if raw_row_from is not None else 1
        plot_row_to = int(raw_row_to) if raw_row_to is not None else available_row_count
    except (TypeError, ValueError):
        plot_row_from = 0
        plot_row_to = -1
    if (
        plot_row_from < 1
        or plot_row_to < plot_row_from
        or plot_row_to > available_row_count
    ):
        return {
            **base,
            "status": "plot_row_range_invalid",
            "book_name": book_name,
            "sheet_name": actual_sheet_name,
            "x_dataset": explicit_x_dataset,
            "plot_row_from": plot_row_from,
            "plot_row_to": plot_row_to,
            "available_row_count": available_row_count,
        }
    start = plot_row_from - 1
    stop = plot_row_to
    x_values = x_values[start:stop]
    y_values = y_values[start:stop]
    row_count = len(x_values)
    x_dataset = explicit_x_dataset or _models_mod._format_origin_dataset_reference(
        x_book_name,
        x_col_index,
        x_sheet_index,
    )
    x_masks = _read_dataset_mask_rows(
        operations,
        x_dataset,
        row_from=plot_row_from,
        row_to=plot_row_to,
        cache=mask_cache,
    )
    y_masks = _read_dataset_mask_rows(
        operations,
        dataset,
        row_from=plot_row_from,
        row_to=plot_row_to,
        cache=mask_cache,
    )
    x_masked_rows = list(x_masks.get("masked_rows", []))
    y_masked_rows = list(y_masks.get("masked_rows", []))
    mask_payload = {
        "x_masked_rows": x_masked_rows,
        "y_masked_rows": y_masked_rows,
    }
    _activate_graph_layer_for_style_readback(operations, graph_page, layer_index)
    return {
        **base,
        "status": "ready",
        "book_name": book_name,
        "sheet_name": actual_sheet_name,
        "sheet_index": y_sheet_index,
        "x_dataset": x_dataset,
        "x_book_name": x_book_name,
        "x_sheet_name": x_sheet_name,
        "x_sheet_index": x_sheet_index,
        "x_mapping_source": mapping_source,
        "x_col_index": x_col_index,
        "y_col_index": y_col_index,
        "x_col_letter": _models_mod._origin_column_letters(x_col_index),
        "y_col_letter": _models_mod._origin_column_letters(y_col_index),
        "row_count": row_count,
        "plot_row_from": plot_row_from,
        "plot_row_to": plot_row_to,
        "plot_row_range_source": (
            "graph_plot_mapping"
            if raw_row_from is not None and raw_row_to is not None
            else "full_worksheet_fallback"
        ),
        "mask_readback_status": (
            "ready"
            if x_masks.get("status") == "ready" and y_masks.get("status") == "ready"
            else "unavailable"
        ),
        "x_masked_rows": x_masked_rows,
        "y_masked_rows": y_masked_rows,
        "mask_data_sha256": _models_mod._stable_json_sha256(mask_payload),
        "style": _read_plot_style_properties(
            operations,
            dataset,
            prefer_custom_rgb=prefer_custom_rgb,
        ),
        "x_values": x_values,
        "y_values": y_values,
        "x_data_sha256": _models_mod._stable_json_sha256(x_values),
        "y_data_sha256": _models_mod._stable_json_sha256(y_values),
        "xy_data_sha256": _models_mod._stable_json_sha256(
            {"x": x_values, "y": y_values, **mask_payload}
        ),
    }


def _read_dataset_mask_rows(
    operations: object,
    dataset: str,
    *,
    row_from: int,
    row_to: int,
    cache: dict[tuple[str, int, int], dict[str, object]] | None = None,
) -> dict[str, object]:
    # The cache belongs to one immutable graph readback; no result survives a
    # save/reopen, worksheet replacement, or another snapshot.
    key = (dataset, int(row_from), int(row_to))
    if cache is not None and key in cache:
        return cache[key]
    result = _read_dataset_mask_rows_uncached(
        operations, dataset, row_from=row_from, row_to=row_to,
    )
    if cache is not None and result.get("status") == "ready":
        cache[key] = result
    return result


def _read_dataset_mask_rows_uncached(
    operations: object,
    dataset: str,
    *,
    row_from: int,
    row_to: int,
) -> dict[str, object]:
    if parse_origin_dataset_reference(dataset) is None:
        return {"status": "unavailable", "masked_rows": []}
    variable = "__rdop_mask_state"
    try:
        counted = operations.run_labtalk(f"{variable}=ismasked(0,{dataset});")
        if not getattr(counted, "ok", False):
            return {"status": "unavailable", "masked_rows": []}
        raw_count = operations.get_labtalk_variable(variable).payload.get("value")
        count = int(round(float(raw_count)))
    except (AttributeError, TypeError, ValueError, OverflowError):
        return {"status": "unavailable", "masked_rows": []}
    if count <= 0:
        return {"status": "ready", "masked_rows": [], "dataset_mask_count": 0}
    masked_rows = _read_mask_rows_in_blocks(
        operations, dataset, row_from=row_from, row_to=row_to,
    )
    if masked_rows is None:
        # Preserve the existing reader for older COM/LabTalk bridges. A failed
        # block is never accepted as an all-unmasked range.
        masked_rows = _read_mask_rows_individually(
            operations, dataset, row_from=row_from, row_to=row_to,
        )
    if masked_rows is None:
        return {"status": "unavailable", "masked_rows": []}
    return {"status": "ready", "masked_rows": masked_rows, "dataset_mask_count": count}


def _read_mask_rows_in_blocks(
    operations: object,
    dataset: str,
    *,
    row_from: int,
    row_to: int,
) -> list[int] | None:
    masked_rows: list[int] = []
    for start in range(row_from, row_to + 1, 512):
        stop = min(start + 511, row_to)
        script = (
            'string rdmask$=""; '
            f'for(rdmi={start};rdmi<={stop};rdmi++) {{ '
            f'if(ismasked(rdmi,{dataset})) {{ rdmask$=rdmask$+"1"; }} '
            'else { rdmask$=rdmask$+"0"; } };'
        )
        try:
            read = operations.run_labtalk(script)
            if not getattr(read, "ok", False):
                return None
            bits = operations.get_labtalk_variable("rdmask$").payload.get("value")
        except (AttributeError, TypeError, ValueError, OverflowError):
            return None
        if not isinstance(bits, str) or len(bits) != stop - start + 1 or set(bits) - {"0", "1"}:
            return None
        masked_rows.extend(start + offset for offset, bit in enumerate(bits) if bit == "1")
    return masked_rows


def _read_mask_rows_individually(
    operations: object,
    dataset: str,
    *,
    row_from: int,
    row_to: int,
) -> list[int] | None:
    variable = "__rdop_mask_state"
    masked_rows: list[int] = []
    for row in range(int(row_from), int(row_to) + 1):
        try:
            read = operations.run_labtalk(
                f"{variable}=ismasked({row},{dataset});"
            )
            if not getattr(read, "ok", False):
                return None
            raw_state = getattr(
                operations.get_labtalk_variable(variable),
                "payload",
                {},
            ).get("value")
            state = int(round(float(raw_state)))
        except (AttributeError, TypeError, ValueError, OverflowError):
            return None
        if state:
            masked_rows.append(row)
    return masked_rows


def _read_explicit_plot_mappings(
    operations: object,
    graph_page: str,
    layer_index: int,
    plot_dataset_names: list[str],
    initial_payload: dict[str, object],
) -> dict[tuple[int, str], dict[str, object]]:
    payloads = [initial_payload]
    for method_name in ("get_graph_plot_dataset_mappings", "get_graph_plot_xy_mappings"):
        method = getattr(operations, method_name, None)
        if method is None:
            continue
        try:
            result = method(graph_page, layer_index=layer_index)
        except Exception:
            continue
        if getattr(result, "ok", False):
            payloads.append(dict(getattr(result, "payload", {}) or {}))

    resolved: dict[tuple[int, str], dict[str, object]] = {}
    for payload in payloads:
        for key in ("plot_x_dataset_names", "x_dataset_names"):
            x_names = payload.get(key)
            if not isinstance(x_names, (list, tuple)):
                continue
            for index, value in enumerate(x_names, start=1):
                if index <= len(plot_dataset_names) and str(value).strip():
                    dataset = plot_dataset_names[index - 1]
                    resolved.setdefault(
                        (index, dataset),
                        {"plot_index": index, "x_dataset": str(value).strip(), "y_dataset": dataset},
                    )

        for key in ("plot_mappings", "plot_dataset_mappings", "plot_xy_mappings", "plots"):
            mappings = payload.get(key)
            if isinstance(mappings, dict):
                mappings = [
                    {"y_dataset": y_dataset, "x_dataset": x_dataset}
                    for y_dataset, x_dataset in mappings.items()
                ]
            if not isinstance(mappings, (list, tuple)):
                continue
            for row in mappings:
                if not isinstance(row, dict):
                    continue
                x_dataset = str(row.get("x_dataset") or row.get("x") or "").strip()
                y_dataset = str(row.get("y_dataset") or row.get("y") or "").strip()
                if not x_dataset:
                    continue
                raw_index = row.get("plot_index")
                try:
                    plot_index = int(raw_index) if raw_index is not None else 0
                except (TypeError, ValueError):
                    plot_index = 0
                if plot_index < 1 and y_dataset in plot_dataset_names:
                    plot_index = plot_dataset_names.index(y_dataset) + 1
                if 1 <= plot_index <= len(plot_dataset_names):
                    dataset = plot_dataset_names[plot_index - 1]
                    if not y_dataset or y_dataset == dataset:
                        candidate = {
                            "plot_index": plot_index,
                            "x_dataset": x_dataset,
                            "y_dataset": dataset,
                            "row_from": row.get("row_from"),
                            "row_to": row.get("row_to"),
                            "row_count": row.get("row_count"),
                        }
                        key = (plot_index, dataset)
                        existing = resolved.get(key)
                        candidate_has_range = (
                            candidate.get("row_from") is not None
                            and candidate.get("row_to") is not None
                        )
                        existing_has_range = bool(
                            existing
                            and existing.get("row_from") is not None
                            and existing.get("row_to") is not None
                        )
                        if existing is None or (candidate_has_range and not existing_has_range):
                            resolved[key] = candidate
    return resolved


def _cached_worksheet_data(
    operations: object,
    worksheet_cache: dict[tuple[str, int], dict[str, object]],
    book_name: str,
    sheet_index: int,
    *,
    default_sheet_name: str,
) -> dict[str, object]:
    cache_key = (book_name, int(sheet_index))
    cached = worksheet_cache.get(cache_key)
    if cached is not None:
        return {"ok": True, **cached}
    read = _read_worksheet_data_with_fallback(
        operations,
        book_name,
        str(int(sheet_index)),
        default_sheet_name=default_sheet_name if int(sheet_index) == 1 else "",
    )
    if not getattr(read, "ok", False):
        return {"ok": False, "message": str(getattr(read, "message", ""))}
    payload = dict(getattr(read, "payload", {}) or {})
    cached = {
        "columns": list(payload.get("columns", [])),
        "sheet_name": str(payload.get("sheet_name") or ""),
    }
    worksheet_cache[cache_key] = cached
    return {"ok": True, **cached}


def _resolve_corresponding_x_column(
    operations: object,
    book_name: str,
    sheet_name: str,
    y_col_index: int,
) -> tuple[int, str] | None:
    designation_index = _x_column_from_designations(operations, book_name, sheet_name, y_col_index)
    if designation_index is not None:
        return designation_index, "worksheet_column_designations"
    findx_index = _x_column_from_origin_findx(operations, book_name, sheet_name, y_col_index)
    if findx_index is not None:
        return findx_index, "origin_wks_col_findx"
    return None


def _x_column_from_designations(
    operations: object,
    book_name: str,
    sheet_name: str,
    y_col_index: int,
) -> int | None:
    method = getattr(operations, "get_worksheet_column_designations", None)
    if method is None:
        return None
    try:
        result = method(book_name, sheet_name)
    except Exception:
        return None
    if not getattr(result, "ok", False):
        return None
    payload = dict(getattr(result, "payload", {}) or {})
    designations = payload.get("column_designations", payload.get("designations", payload.get("column_types")))
    if not isinstance(designations, (list, tuple)) or y_col_index >= len(designations):
        return None
    if _normalized_column_designation(designations[y_col_index]) != "Y":
        return None
    for index in range(y_col_index - 1, -1, -1):
        if _normalized_column_designation(designations[index]) == "X":
            return index
    return None


def _normalized_column_designation(value: object) -> str:
    numeric = _models_mod._to_float(value) if not isinstance(value, bool) else None
    if numeric is not None:
        number = int(numeric)
        if numeric == number:
            return {1: "Y", 4: "X"}.get(number, "")
    text = str(value or "").strip().upper()
    return text if text in {"X", "Y"} else ""


def _x_column_from_origin_findx(
    operations: object,
    book_name: str,
    sheet_name: str,
    y_col_index: int,
) -> int | None:
    runner = getattr(operations, "run_labtalk", None)
    getter = getattr(operations, "get_labtalk_variable", None)
    if runner is None or getter is None:
        return None
    sheet_reference = sheet_name or "1"
    if any(token in book_name for token in "[]!;") or any(token in sheet_reference for token in "[]!;"):
        return None
    variable = "__rdop_snapshot_x_col"
    script = (
        f"{variable}=nan; range __rdop_snapshot_wks=[{book_name}]{sheet_reference}!; "
        f"{variable}=__rdop_snapshot_wks.col{int(y_col_index) + 1}.findX();"
    )
    try:
        executed = runner(script)
        if not getattr(executed, "ok", False):
            return None
        read = getter(variable)
        value = _models_mod._to_float(getattr(read, "payload", {}).get("value"))
    except Exception:
        return None
    if value is None:
        return None
    one_based = int(round(value))
    if one_based < 1 or abs(value - one_based) > 1e-6:
        return None
    return one_based - 1


def _read_worksheet_data_with_fallback(
    operations: object,
    book_name: str,
    sheet_name: str,
    *,
    default_sheet_name: str = "",
) -> object:
    attempts: list[str] = []
    for candidate in (sheet_name, default_sheet_name, ""):
        if candidate in attempts:
            continue
        attempts.append(candidate)
        read = operations.get_worksheet_data(book_name, candidate)
        if getattr(read, "ok", False):
            payload = dict(getattr(read, "payload", {}) or {})
            payload["sheet_name"] = candidate
            return type(read)(getattr(read, "ok", False), getattr(read, "message", ""), payload)
    return read


def _activate_graph_layer_for_style_readback(operations: object, graph_page: str, layer_index: int) -> None:
    runner = getattr(operations, "run_labtalk", None)
    if runner is None:
        return
    try:
        runner(f'win -a "{quote_labtalk(graph_page)}"; layer -s {int(layer_index)};')
    except Exception:
        return


def _read_plot_style_properties(
    operations: object,
    dataset: str,
    *,
    prefer_custom_rgb: bool = False,
) -> dict[str, float]:
    if not hasattr(operations, "run_labtalk") or not hasattr(operations, "get_labtalk_variable"):
        return {}
    # Legacy snapshot fields alias the same Origin property. Query each option
    # once and retain every original output key for schema compatibility.
    options = list(dict.fromkeys(_models_mod.PLOT_STYLE_READBACK_OPTIONS.values()))
    if prefer_custom_rgb:
        options.append("-cse")
    values: dict[str, float] = {}
    # LabTalk silently fails to expose long/underscore-heavy variable names to
    # LTVar even when Execute reports success. Keep these temporary names short
    # so a successful grouped query cannot be mistaken for an all-zero style.
    variable = "rdopps"
    variables = [f"{variable}{index}" for index in range(len(options))]
    # Initialize the entire group first: an unsupported property must never
    # reuse a value from the preceding curve, even if Origin continues execution.
    script = " ".join(f"{name}=nan;" for name in variables)
    script += " " + " ".join(
        f"get {dataset} {option} {name};"
        for option, name in zip(options, variables)
    )
    try:
        result = operations.run_labtalk(script)
        batch_ok = bool(getattr(result, "ok", False))
    except Exception:
        batch_ok = False
    for option, name in zip(options, variables):
        try:
            if not batch_ok:
                # Some bridges stop a command group at an unsupported property.
                # Retain the established per-property readback in that case.
                name = variable
                result = operations.run_labtalk(f"{name}=nan; get {dataset} {option} {name};")
                if not getattr(result, "ok", False):
                    continue
            read = operations.get_labtalk_variable(name)
            safe = _models_mod._json_safe_value(getattr(read, "payload", {}).get("value"))
        except Exception:
            continue
        if isinstance(safe, float):
            values[option] = safe
    style = {
        key: values[option]
        for key, option in _models_mod.PLOT_STYLE_READBACK_OPTIONS.items()
        if option in values
    }
    symbol_edge = values.get("-cse")
    if symbol_edge is not None and 0x01000000 <= int(round(symbol_edge)) <= 0x01FFFFFF:
        style["color"] = symbol_edge
    return style
