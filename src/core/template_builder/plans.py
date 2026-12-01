"""Origin processing plan writers and product context preparation."""
from __future__ import annotations

import json
import math
from dataclasses import replace
from pathlib import Path

from src.core.template_product_common import (
    TargetPairing,
    _write_csv,
    ProductContext,
    _copy_inputs,
    _copy_reference,
    _series_sample_name,
    XPS_IN_SITU_REVIEWED_VERTICAL_OFFSETS,
    _xps_in_situ_sample_files,
    _xps_non_in_situ_sample_files,
)
from src.core.xrd_no_card_overlay import xrd_no_card_offset_for_index
from src.core import xps_heterojunction as _xps_heterojunction_mod
from src.core.xps_heterojunction import (
    XpsFitRecord,
    _component_key,
    _select_best_records,
    build_comparison_plan,
    XpsHeterojunctionOptions,
)
from src.processors.base import safe_name

from . import models as _models_mod
from . import helpers as _helpers_mod
from . import tables as _tables_mod


def prepare_template_product(
    run_root: Path,
    pairing: TargetPairing,
    template: _models_mod.TemplateCandidate,
    *,
    slug_version: str = "template",
    eis_strict_semicircle_branch: bool = False,
    xps_smooth_gradient_fill: bool = False,
    compact_output: bool = False,
    origin_style_mode: str = "auto",
    uvvis_cache: _models_mod.UvvisProcessedCache | None = None,
) -> tuple[ProductContext, dict[str, object]]:
    origin_style_mode = _models_mod._normalized_origin_style_mode(origin_style_mode)
    product_key = pairing.product_key
    type_root = _helpers_mod._template_type_root(run_root, product_key, compact=compact_output)
    _helpers_mod._ensure_template_type_dirs(type_root, compact=compact_output)
    slug = _helpers_mod._versioned_template_slug(product_key, slug_version)
    if product_key == "XRD" and pairing.raw.get("xrd_reference_card") is not None and len(pairing.data_paths) == 1:
        slug = f"XRD_{safe_name(pairing.data_paths[0].stem)}_with_card"
    input_copies = [] if (compact_output or product_key == "EPR") else _copy_inputs(pairing.data_paths, type_root / "input_copies")
    if template.source == "embedded_template_snapshot":
        reference_copy = template.path
    elif compact_output:
        reference_copy = template.path
    else:
        reference_dir = "reference_opju" if template.path.suffix.casefold() in {".opju", ".opj"} else "format_assets"
        reference_copy = _copy_reference(template.path, type_root / reference_dir)
    extra: dict[str, object] = {
        "template": _helpers_mod._candidate_to_dict(template),
        "origin_style_mode_requested": origin_style_mode,
    }
    product_pairing = pairing
    xps_records = (
        _select_template_xps_records_for_origin_processing(pairing)
        if product_key.startswith("XPS")
        else None
    )
    if product_key == "EIS":
        headers, rows, labels, eis_extra = _tables_mod._build_template_eis_table(
            pairing,
            type_root,
            template,
            strict_semicircle_branch=eis_strict_semicircle_branch,
            compact_output=compact_output,
            origin_style_mode=origin_style_mode,
        )
        extra.update(eis_extra)
        eis_overlay = eis_extra.get("eis_overlay") if isinstance(eis_extra.get("eis_overlay"), dict) else {}
        eis_input_files = [Path(value) for value in eis_overlay.get("source_files", []) if str(value).strip()]
        if eis_input_files:
            input_copies = [] if compact_output else _copy_inputs(eis_input_files, type_root / "input_copies")
            product_pairing = replace(pairing, data_paths=eis_input_files)
    elif product_key == "EPR":
        headers, rows, labels, epr_extra = _tables_mod._build_template_epr_table(
            pairing,
            type_root,
            template,
            slug,
            compact_output=compact_output,
            origin_style_mode=origin_style_mode,
        )
        extra.update(epr_extra)
        epr_overlay = epr_extra.get("epr_overlay") if isinstance(epr_extra.get("epr_overlay"), dict) else {}
        epr_input_files = [Path(value) for value in epr_overlay.get("input_files", []) if str(value).strip()]
        if epr_input_files:
            input_copies = [] if compact_output else _copy_inputs(epr_input_files, type_root / "input_copies")
            product_pairing = replace(pairing, data_paths=epr_input_files)
    elif product_key in _models_mod.FIRST_BATCH_TYPES:
        enriched = _tables_mod._build_template_aligned_first_batch_table(
            pairing,
            template,
            xps_component_fill_mode="template_line_fill" if xps_smooth_gradient_fill else "plain",
            origin_style_mode=origin_style_mode,
            xps_records=xps_records,
        )
        headers, rows, labels = enriched["headers"], enriched["rows"], enriched["labels"]
        extra["template_data_alignment"] = enriched["alignment"]
    else:
        enriched = _tables_mod._build_template_aligned_remaining_table(
            pairing,
            template,
            origin_style_mode=origin_style_mode,
            uvvis_cache=uvvis_cache,
        )
        headers, rows, labels = enriched["headers"], enriched["rows"], enriched["labels"]
        extra["template_data_alignment"] = enriched["alignment"]
    if product_key not in {"EIS", "EPR"}:
        extra["origin_processing"] = _write_template_origin_processing_plan(
            pairing,
            type_root,
            slug,
            headers,
            rows,
            xps_component_fill_mode="template_line_fill" if xps_smooth_gradient_fill else "plain",
            compact_output=compact_output,
            origin_style_mode=origin_style_mode,
            alignment=extra.get("template_data_alignment") if isinstance(extra.get("template_data_alignment"), dict) else None,
            xps_records=xps_records,
        )
    processed_data = type_root / f"{slug}.csv" if compact_output else type_root / "processed_data" / f"{slug}.csv"
    _write_csv(processed_data, headers, rows)
    product = ProductContext(
        product_key=product_key,
        slug=slug,
        pairing=product_pairing,
        type_root=type_root,
        processed_data=processed_data,
        input_copies=input_copies,
        reference_opju_copy=reference_copy,
        reference_preview_png=type_root / f"{slug}_reference.png" if compact_output else type_root / "reference_exports" / f"{slug}_reference_preview.png",
        origin_file=type_root / f"{slug}.opju" if compact_output else type_root / "origin_files" / f"{slug}.opju",
        figure_tif=type_root / f"{slug}.tif" if compact_output else type_root / "figures_tif" / f"{slug}.tif",
        preview_png=type_root / f"{slug}.png" if compact_output else type_root / "figures_preview" / f"{slug}_preview.png",
        x_label=labels["x_label"],
        y_label=labels["y_label"],
        graph_title=labels["title"],
        plot_type=labels.get("plot_type", "line"),
        x_descending=labels.get("x_descending", "false") == "true",
        y_ticks=labels.get("y_ticks", "true") == "true",
        y_tick_values=labels.get("y_tick_values", "true") == "true",
        legend_entries=list(labels.get("legend_entries", [])) or [header.replace("_", " ") for header in headers[1:]],
        notes=labels.get("notes", "").splitlines() if labels.get("notes") else [],
    )
    return product, extra


def _write_template_origin_processing_plan(
    pairing: TargetPairing,
    type_root: Path,
    slug: str,
    headers: list[str],
    rows: list[list[float | str | None]],
    *,
    xps_component_fill_mode: str = "plain",
    compact_output: bool = False,
    origin_style_mode: str = "auto",
    alignment: dict[str, object] | None = None,
    xps_records: list[XpsFitRecord] | None = None,
) -> dict[str, object]:
    origin_style_mode = _models_mod._normalized_origin_style_mode(origin_style_mode)
    if pairing.product_key.startswith("XPS"):
        plan = _write_template_xps_origin_processing_plan(pairing, type_root, slug, xps_component_fill_mode=xps_component_fill_mode, compact_output=compact_output, selected_records=xps_records, write_plan=False)
    elif pairing.product_key == "XRD":
        plan = _write_template_xrd_origin_processing_plan(type_root, slug, headers, rows, compact_output=compact_output, write_plan=False)
    elif pairing.product_key == "FTIR":
        plan = _write_template_ftir_origin_processing_plan(type_root, slug, headers, rows, compact_output=compact_output, write_plan=False)
    else:
        plan = _write_template_identity_origin_processing_plan(pairing.product_key, type_root, slug, headers, rows, compact_output=compact_output, write_plan=False)
    shape = dict(alignment or {})
    current_series_count = int(
        shape.get("current_series_count")
        or shape.get("product_series_count")
        or (len(headers) // 2 if pairing.product_key in {"FTIR", "photocurrent"} else max(len(headers) - 1, 0))
    )
    fixed_contract_series_count = int(
        shape.get("fixed_contract_series_count")
        or shape.get("template_plot_count")
        or current_series_count
    )
    plan.update(
        _helpers_mod._template_style_shape_payload(
            requested_mode=origin_style_mode,
            current_series_count=current_series_count,
            fixed_contract_series_count=fixed_contract_series_count,
        )
    )
    plan.update(
        {
            "interpolation": str(shape.get("interpolation") or plan.get("interpolation") or "not_applied"),
            "smoothing": str(shape.get("smoothing") or plan.get("smoothing") or "not_applied"),
            "normalization": str(shape.get("normalization") or plan.get("normalization") or "not_applied"),
        }
    )
    if pairing.product_key == "FTIR":
        for key in (
            "raw_to_plotted_vertical_offsets",
            "last_origin_curve_translate_annotations",
            "offset_application",
        ):
            if key in shape:
                plan[key] = shape[key]
    if not compact_output:
        plan_path = type_root / "metadata" / "origin_processing_plan.json"
        plan_path.parent.mkdir(parents=True, exist_ok=True)
        plan_path.write_text(
            json.dumps(_helpers_mod._safe_metadata_payload(plan), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return plan


def _write_template_identity_origin_processing_plan(
    product_key: str,
    type_root: Path,
    slug: str,
    headers: list[str],
    rows: list[list[float | str | None]],
    *,
    compact_output: bool = False,
    write_plan: bool = True,
) -> dict[str, object]:
    raw_headers = [headers[0], *[f"{header}_raw" for header in headers[1:]]]
    raw_csv = type_root / "processed_data" / f"{slug}_origin_raw_input.csv"
    plan_path = type_root / "metadata" / "origin_processing_plan.json"
    final_csv = type_root / f"{slug}.csv" if compact_output else type_root / "processed_data" / f"{slug}.csv"
    if not compact_output:
        _write_csv(raw_csv, raw_headers, rows)
    transforms = [
        {"header": header, "kind": "copy", "source_col": index}
        for index, header in enumerate(headers, start=1)
    ]
    plan = {
        "product_key": product_key,
        "processing_location": "Origin workbook LabTalk after raw data import",
        "processing_kind": "origin_identity_copy",
        "raw_origin_input_csv": "" if compact_output else _helpers_mod._template_plan_relative_path(plan_path, raw_csv),
        "final_product_processed_csv": _helpers_mod._template_plan_relative_path(plan_path, final_csv),
        "final_headers": headers,
        "raw_headers": raw_headers,
        "raw_column_count": len(raw_headers),
        "transforms": transforms,
        "review_policy": "Origin copies imported raw plotting columns to final graph columns; no additional scientific analysis is claimed.",
    }
    if not compact_output and write_plan:
        plan_path.parent.mkdir(parents=True, exist_ok=True)
        plan_path.write_text(
            json.dumps(_helpers_mod._safe_metadata_payload(plan), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return plan


def _write_template_ftir_origin_processing_plan(
    type_root: Path,
    slug: str,
    headers: list[str],
    rows: list[list[float | str | None]],
    *,
    compact_output: bool = False,
    write_plan: bool = True,
) -> dict[str, object]:
    """Record the already-applied FTIR reference offsets in product metadata.

    The Origin plan remains an identity copy: the source-to-final plotted-Y
    transformation was deliberately performed while constructing the explicit
    independent XY table, before the executor binds Book2 A/B, E/F and G/H.
    """

    contract = _tables_mod._load_ftir_verified_binding_contract()
    plan = _write_template_identity_origin_processing_plan(
        "FTIR",
        type_root,
        slug,
        headers,
        rows,
        compact_output=compact_output,
        write_plan=False,
    )
    plan.update(
        {
            "processing_kind": "ftir_explicit_independent_xy_preapplied_reviewed_offsets",
            "vertical_offset_source": "templates/origin_styles/binding_contracts/FTIR.json",
            "raw_to_plotted_vertical_offsets": list(contract["raw_to_plotted_vertical_offsets"]),
            "last_origin_curve_translate_annotations": list(contract["last_origin_curve_translate_annotations"]),
            "offset_application": "pointwise_y_plus_raw_to_plotted_offset_before_Origin_import",
            "interpolation": "not_applied",
            "smoothing": "not_applied",
            "normalization": "not_applied",
            "review_policy": (
                "Each FTIR source keeps its original independent X/Y row sequence; "
                "only the reviewed raw-to-plotted vertical offset is applied. "
                "Origin translate annotations are audit evidence and are not reapplied."
            ),
        }
    )
    if not compact_output and write_plan:
        plan_path = type_root / "metadata" / "origin_processing_plan.json"
        plan_path.parent.mkdir(parents=True, exist_ok=True)
        plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    return plan


def _write_template_xrd_origin_processing_plan(
    type_root: Path,
    slug: str,
    headers: list[str],
    rows: list[list[float | str | None]],
    *,
    compact_output: bool = False,
    write_plan: bool = True,
) -> dict[str, object]:
    raw_headers = [headers[0], *[f"{header}_raw" for header in headers[1:]]]
    raw_csv = type_root / "processed_data" / f"{slug}_origin_raw_input.csv"
    plan_path = type_root / "metadata" / "origin_processing_plan.json"
    final_csv = type_root / f"{slug}.csv" if compact_output else type_root / "processed_data" / f"{slug}.csv"
    if not compact_output:
        _write_csv(raw_csv, raw_headers, rows)
    transforms: list[dict[str, object]] = [{"header": headers[0], "kind": "copy", "source_col": 1}]
    reference_count = sum(1 for header in headers[1:] if _models_mod.is_template_xrd_reference_stick_header(header))
    sample_count = max(0, len(headers) - 1 - reference_count)
    offset_count = sample_count + (1 if reference_count else 0)
    sample_index = 0
    for raw_col, header in enumerate(headers[1:], start=2):
        if _models_mod.is_template_xrd_reference_stick_header(header):
            transforms.append({"header": header, "kind": "copy", "source_col": raw_col})
            continue
        transforms.append(
            {
                "header": header,
                "kind": "normalize_with_offset",
                "source_col": raw_col,
                "scale_col": raw_col,
                "offset": xrd_no_card_offset_for_index(sample_index, offset_count),
            }
        )
        sample_index += 1
    plan = {
        "product_key": "XRD",
        "processing_location": "Origin workbook LabTalk after raw XRD pattern and reference-card import",
        "processing_kind": "origin_xrd_normalize_stack_with_reference_sticks",
        "raw_origin_input_csv": "" if compact_output else _helpers_mod._template_plan_relative_path(plan_path, raw_csv),
        "final_product_processed_csv": _helpers_mod._template_plan_relative_path(plan_path, final_csv),
        "final_headers": headers,
        "raw_headers": raw_headers,
        "raw_column_count": len(raw_headers),
        "transforms": transforms,
        "review_policy": (
            "Origin normalizes and vertically offsets XRD sample traces for visual comparison. "
            "Offsets follow the reviewed xrd-no-card-overlay spacing rule. "
            "Reference-card sticks are plotted from real PDF/JCPDS text data for comparison only; no phase conclusion is emitted."
        ),
    }
    if not compact_output and write_plan:
        plan_path.parent.mkdir(parents=True, exist_ok=True)
        plan_path.write_text(
            json.dumps(_helpers_mod._safe_metadata_payload(plan), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return plan


def _xps_scaled_transform(
    header: str, source_col: int, scale_col: int, offset: float, **extra: object
) -> dict[str, object]:
    """One ``normalize_with_offset`` entry of the XPS Origin processing plan."""
    return {
        "header": header,
        "kind": "normalize_with_offset",
        "source_col": source_col,
        "scale_col": scale_col,
        "offset": offset,
        **extra,
    }


def _write_template_xps_origin_processing_plan(
    pairing: TargetPairing,
    type_root: Path,
    slug: str,
    *,
    xps_component_fill_mode: str,
    compact_output: bool = False,
    selected_records: list[XpsFitRecord] | None = None,
    write_plan: bool = True,
) -> dict[str, object]:
    records = _select_template_xps_records_for_origin_processing(pairing) if selected_records is None else selected_records
    in_situ = pairing.product_key == "XPS_in_situ"
    point_count = min(len(record.data) for record in records)
    # Raw rows follow the product table: in situ pairs rows by index (each
    # record has its own X column); otherwise rows are matched by binding
    # energy on the first record's grid, keeping energies every record has.
    row_indices = (
        [[index] * len(records) for index in range(point_count)]
        if in_situ
        else _xps_rows_matched_by_binding_energy(records)
    )

    def raw_values(record_index: int, values: list[float | None]) -> list[float | None]:
        return [values[indices[record_index]] for indices in row_indices]

    if in_situ:
        raw_headers: list[str] = []
        raw_columns: list[list[float | None]] = []
        transforms: list[dict[str, object]] = []
    else:
        raw_headers = ["binding_energy_eV"]
        raw_columns = [raw_values(0, [
            _models_mod._to_float(row.get("binding_energy_eV")) for row in records[0].data
        ])]
        transforms = [{"header": "binding_energy_eV", "kind": "copy", "source_col": 1}]

    def add_raw_column(header: str, values: list[float | None]) -> int:
        raw_headers.append(header)
        raw_columns.append(values)
        return len(raw_headers)

    for record_index, record in enumerate(records):
        offset = (
            XPS_IN_SITU_REVIEWED_VERTICAL_OFFSETS[record_index]
            if pairing.product_key == "XPS_in_situ"
            else record_index * 1.35
        )
        sample = _series_sample_name(record.sample)
        record_count = point_count if in_situ else len(record.data)
        if in_situ:
            binding_energy_col = add_raw_column(
                f"{sample}_binding_energy_eV_raw",
                [
                    _models_mod._to_float(record.data[index].get("binding_energy_eV"))
                    for index in range(point_count)
                ],
            )
            transforms.append(
                {
                    "header": f"{sample}_binding_energy_eV",
                    "kind": "copy",
                    "source_col": binding_energy_col,
                }
            )
        measured_col = add_raw_column(
            f"{sample}_measured_raw",
            raw_values(record_index, _xps_raw_series(record, "raw_intensity", record_count)),
        )
        measured_transform = _xps_scaled_transform(f"{sample}_measured", measured_col, measured_col, offset)
        envelope_values = raw_values(record_index, _xps_raw_series(record, "envelope", record_count))
        envelope_transform: dict[str, object] | None = None
        if any(value is not None for value in envelope_values):
            envelope_col = add_raw_column(f"{sample}_envelope_raw", envelope_values)
            envelope_transform = _xps_scaled_transform(f"{sample}_envelope", envelope_col, measured_col, offset)
        background_values = raw_values(record_index, _xps_raw_series_any(
            record,
            tuple(key for key in ("background", record.background_label, "Backgnd.", "Background") if key),
            record_count,
        ))
        background_col = add_raw_column(f"{sample}_background_raw", background_values)
        background_transform: dict[str, object] | None = None
        if any(value is not None for value in background_values):
            background_transform = _xps_scaled_transform(f"{sample}_background", background_col, measured_col, offset)
        # Both XPS tables put the higher-binding-energy component first.
        component_labels = sorted(
            record.component_labels,
            key=lambda label: _xps_raw_component_peak_binding_energy(record, label, record_count),
            reverse=True,
        )
        component_transforms: list[tuple[dict[str, object], dict[str, object]]] = []
        for component_index, label in enumerate(component_labels, start=1):
            component_values = raw_values(
                record_index, _xps_raw_series_any(record, (_component_key(label), label), record_count)
            )
            if not any(value is not None for value in component_values):
                continue
            component_col = add_raw_column(f"{sample}_component_{component_index}_raw", component_values)
            header = f"{sample}_component_{component_index}"
            component_transforms.append((
                _xps_scaled_transform(header, component_col, measured_col, offset),
                _xps_scaled_transform(
                    f"{header}_fill_baseline", background_col, measured_col, offset,
                    baseline_for_component_col=component_col,
                ),
            ))

        if xps_component_fill_mode != "template_line_fill":
            # The compact table has no background column.
            transforms.append(measured_transform)
            if envelope_transform is not None:
                transforms.append(envelope_transform)
            transforms.extend(component for component, _baseline in component_transforms)
            continue

        if len(component_transforms) != 2:
            raise ValueError(
                f"XPS template Origin processing requires exactly two fitted components for {record.sample}; found {len(component_transforms)}"
            )
        if background_transform is None:
            raise ValueError(f"XPS template Origin processing requires a real background curve for {record.sample}")
        if envelope_transform is None:
            raise ValueError(f"XPS template Origin processing requires a real envelope curve for {record.sample}")
        if in_situ:
            transforms.append(measured_transform)
            for component_transform, baseline_transform in component_transforms:
                transforms.extend((component_transform, baseline_transform))
            transforms.extend((background_transform, envelope_transform))
        else:
            for component_transform, baseline_transform in component_transforms:
                component_header = str(component_transform["header"])
                transforms.extend(
                    (
                        {**component_transform, "header": f"{component_header}_fill_upper"},
                        baseline_transform,
                        {**component_transform, "header": f"{component_header}_line"},
                    )
                )
            transforms.extend((measured_transform, background_transform, envelope_transform))
    raw_csv = type_root / "processed_data" / f"{slug}_origin_raw_input.csv"
    plan_path = type_root / "metadata" / "origin_processing_plan.json"
    final_csv = type_root / f"{slug}.csv" if compact_output else type_root / "processed_data" / f"{slug}.csv"
    if not compact_output:
        raw_rows = [
            [column[row_index] for column in raw_columns]
            for row_index in range(len(row_indices))
        ]
        _write_csv(raw_csv, raw_headers, raw_rows)
    plan = {
        "product_key": pairing.product_key,
        "processing_location": "Origin workbook LabTalk after fitted XPS source data import",
        "processing_kind": "origin_xps_normalize_offset_fill",
        "raw_origin_input_csv": "" if compact_output else _helpers_mod._template_plan_relative_path(plan_path, raw_csv),
        "final_product_processed_csv": _helpers_mod._template_plan_relative_path(plan_path, final_csv),
        "raw_headers": raw_headers,
        "final_headers": [str(item["header"]) for item in transforms],
        "raw_column_count": len(raw_headers),
        "transforms": transforms,
        "xps_component_fill_mode": xps_component_fill_mode,
        "source_files": [str(record.source_file) for record in records],
        "sheets": [record.sheet_name for record in records],
        "review_policy": "Origin computes XPS normalization, vertical offsets, and component fill helper columns from imported fitted-source curves.",
    }
    if not compact_output and write_plan:
        plan_path.parent.mkdir(parents=True, exist_ok=True)
        plan_path.write_text(
            json.dumps(_helpers_mod._safe_metadata_payload(plan), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return plan


def _xps_rows_matched_by_binding_energy(records: list[XpsFitRecord]) -> list[list[int]]:
    """Per-record row indices of the energies every record shares (first record's grid)."""

    def energy_key(row: dict[str, object]) -> float | None:
        value = _models_mod._to_float(row.get("binding_energy_eV"))
        return None if value is None else round(value, 6)

    lookups = [
        {key: index for index, row in enumerate(record.data) if (key := energy_key(row)) is not None}
        for record in records[1:]
    ]
    matched: list[list[int]] = []
    for index, row in enumerate(records[0].data):
        key = energy_key(row)
        if key is None and len(records) > 1:
            continue
        others = [lookup.get(key) for lookup in lookups]
        if any(other is None for other in others):
            continue
        matched.append([index, *others])  # type: ignore[list-item]
    return matched


def _xps_raw_component_peak_binding_energy(
    record: XpsFitRecord,
    label: str,
    point_count: int,
) -> float:
    values = _xps_raw_series_any(record, (_component_key(label), label), point_count)
    points = [
        (
            _models_mod._to_float(record.data[index].get("binding_energy_eV")),
            value,
        )
        for index, value in enumerate(values)
        if value is not None and math.isfinite(value)
    ]
    finite = [
        (float(x_value), float(y_value))
        for x_value, y_value in points
        if x_value is not None and math.isfinite(x_value)
    ]
    if not finite:
        raise ValueError(f"XPS component curve is empty for {record.sample}")
    return max(finite, key=lambda point: point[1])[0]


def _select_template_xps_records_for_origin_processing(pairing: TargetPairing) -> list[XpsFitRecord]:
    if pairing.product_key == "XPS_in_situ":
        sample_files = _xps_in_situ_sample_files(pairing.data_paths)
        records, issues = _xps_heterojunction_mod.load_xps_fit_workbooks(sample_files)
        selected = _select_best_records(records)
        wanted_samples = ("BOBC", "BC Dark", "BC Light")
        common_elements = sorted(set.intersection(*(set(key[1] for key in selected if key[0] == sample) for sample in wanted_samples)))
        if not common_elements:
            raise ValueError(f"No complete in-situ XPS element found for Origin processing; issues={issues}")
        element = "Bi" if "Bi" in common_elements else common_elements[0]
        return [selected[(sample, element)] for sample in wanted_samples]
    if pairing.product_key == "XPS_non_in_situ":
        sample_files = _xps_non_in_situ_sample_files(pairing.data_paths)
        records, issues = _xps_heterojunction_mod.load_xps_fit_workbooks(sample_files)
        plan = build_comparison_plan(records, issues, XpsHeterojunctionOptions(output_dir=Path("_unused"), with_origin=False))
        if not plan.comparisons:
            raise ValueError(f"No non-in-situ XPS comparison was planned for Origin processing; issues={plan.issues}")
        comparison = next((item for item in plan.comparisons if item.name == "XPS_Bi_BOBC_vs_BC_stacked"), plan.comparisons[0])
        return [comparison.record_a, comparison.record_b]
    raise ValueError(f"Unsupported XPS product key for Origin processing: {pairing.product_key}")


def _xps_raw_series(record: XpsFitRecord, key: str, point_count: int) -> list[float | None]:
    return [_models_mod._to_float(row.get(key)) for row in record.data[:point_count]]


def _xps_raw_series_any(record: XpsFitRecord, keys: tuple[str, ...], point_count: int) -> list[float | None]:
    for key in keys:
        values = _xps_raw_series(record, key, point_count)
        if any(value is not None for value in values):
            return values
    return [None] * point_count
