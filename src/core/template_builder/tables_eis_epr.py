"""EIS Nyquist and EPR overlay processed table builders."""
from __future__ import annotations

import json
import re
from pathlib import Path

from src.core.template_product_common import TargetPairing, _write_csv
from src.core import epr_jeol as _epr_jeol_mod
from src.core import epr_overlay as _epr_overlay_mod
from src.processors.base import safe_name
from src.processors import eis as _eis_mod

from . import models as _models_mod
from . import helpers as _helpers_mod

from . import tables_common as _tables_common_mod


def _build_template_eis_table(
    pairing: TargetPairing,
    type_root: Path,
    template: _models_mod.TemplateCandidate | None = None,
    *,
    strict_semicircle_branch: bool = False,
    compact_output: bool = False,
    origin_style_mode: str = "auto",
) -> tuple[list[str], list[list[float | None]], dict[str, str], dict[str, object]]:
    origin_style_mode = _models_mod._normalized_origin_style_mode(origin_style_mode)
    expected_plot_count = int(template.plot_count or 0) if template is not None else 0
    # The pairing is the complete source authority for every route: multi-curve
    # templates, adaptive OTH+JSON and multi-file pairings all plot exactly the
    # explicitly paired files in their supplied order.  Only a single explicit
    # file against a one/two-plot template keeps the formal single-curve table.
    if (
        origin_style_mode == "oth-json"
        or expected_plot_count > 2
        or len(pairing.data_paths) != 1
    ):
        return _build_template_eis_explicit_overlay_table(
            pairing,
            type_root,
            expected_plot_count=expected_plot_count,
            strict_semicircle_branch_requested=strict_semicircle_branch,
            compact_output=compact_output,
        )
    display_labels = _tables_common_mod._template_pairing_display_labels(pairing, 1)
    cleaning = _eis_mod.clean_eis_file(pairing.data_paths[0])
    measured_points = list(cleaning.raw_points)
    if len(measured_points) < 2:
        raise ValueError("EIS template product requires at least two measured Nyquist points")
    plot_scale = 0.001
    plot_headers = ["measured_z_real_kohm", "measured_minus_z_imag_kohm"]
    plot_labels = {
        "x_label": "Z' (kOhm)",
        "y_label": "-Z'' (kOhm)",
        "title": "EIS measured data",
        "plot_type": "line+symbol",
        "notes": (
            "Formal template product retains every parsed measured Nyquist point. "
            "Equivalent-circuit fitting, semicircle-branch selection, and automatic point exclusion are not run."
        ),
    }
    if display_labels is not None:
        plot_labels["legend_entries"] = display_labels
    eis_metadata = {
        "mode": "formal_measured_points_only",
        "cleaning": {
            **cleaning.to_metadata(),
            "used_for_formal_plot": False,
            "purpose": "parse diagnostics only",
        },
        "fit": {
            "status": "not_run",
            "reason": "Formal template-format-products requires an explicit diagnostic opt-in before equivalent-circuit fitting.",
        },
        "full_fit": {},
        "raw_data": "",
        "cleaned_data": "",
        "ignored_points": "",
        "fit_curve": "",
        "fit_parameters": "",
        "ignored_points_report": "",
        "full_fit_curve_debug": "",
        "strict_semicircle_branch": False,
        "strict_semicircle_branch_requested": bool(strict_semicircle_branch),
        "raw_point_count": len(measured_points),
        "plotted_point_count": len(measured_points),
        "main_plot_curve_policy": "Retain all parsed measured sweep points in source order; do not select a branch or generate a fit curve.",
        "equivalent_circuit_policy": "No automatic equivalent-circuit fit or mechanistic interpretation is generated.",
    }
    return (
        plot_headers,
        [
            [point.z_real_ohm * plot_scale, point.minus_z_imag_ohm * plot_scale]
            for point in measured_points
        ],
        plot_labels,
        {"eis_cleaning": eis_metadata},
    )


def _build_template_eis_overlay_table(
    pairing: TargetPairing,
    type_root: Path,
    *,
    source_files: list[Path],
    expected_plot_count: int,
    strict_semicircle_branch_requested: bool,
    compact_output: bool,
) -> tuple[list[str], list[list[float | None]], dict[str, str], dict[str, object]]:
    source_files = list(source_files)
    display_labels = _tables_common_mod._template_pairing_display_labels(pairing, len(source_files))
    cleanings = []
    for path in source_files:
        try:
            cleanings.append((path, _eis_mod.clean_eis_file(path)))
        except Exception as exc:
            raise ValueError(f"EIS overlay contains an unreadable source file: {path}: {exc}") from exc
    if any(len(cleaning.raw_points) < 2 for _path, cleaning in cleanings):
        raise ValueError("EIS template overlay contains a source with fewer than two measured points")

    headers: list[str] = []
    columns: list[list[float | None]] = []
    legend_entries: list[str] = []
    used_labels: set[str] = set()
    scale = 0.001
    for index, (path, cleaning) in enumerate(cleanings):
        # Header identities stay filesystem/Origin safe and unique; the legend
        # keeps the pairing's sample names verbatim.
        base = (
            safe_name(display_labels[index])[:42]
            if display_labels is not None
            else _tables_common_mod._template_series_label_from_path(path)
        ) or "series"
        label = base
        suffix = 2
        while label.casefold() in used_labels:
            label = f"{base[: max(1, 42 - len(str(suffix)) - 1)]}_{suffix}"
            suffix += 1
        used_labels.add(label.casefold())
        headers.extend((f"{label}_z_real_kohm", f"{label}_minus_z_imag_kohm"))
        columns.extend(
            (
                [point.z_real_ohm * scale for point in cleaning.raw_points],
                [point.minus_z_imag_ohm * scale for point in cleaning.raw_points],
            )
        )
        legend_entries.append(
            display_labels[index] if display_labels is not None else label.replace("_", " ")
        )
    row_count = max((len(column) for column in columns), default=0)
    rows = [
        [column[row_index] if row_index < len(column) else None for column in columns]
        for row_index in range(row_count)
    ]

    sidecar_root = type_root / "debug" if compact_output else type_root / "processed_data"
    metadata_root = type_root / "debug" if compact_output else type_root / "metadata"
    report_root = type_root / "debug" if compact_output else type_root / "reports"
    raw_path = sidecar_root / "raw_eis_data.csv"
    cleaned_path = sidecar_root / "cleaned_eis_data.csv"
    ignored_path = sidecar_root / "ignored_eis_points.csv"
    metadata_path = metadata_root / "eis_cleaning_and_fit_metadata.json"
    fit_parameters_path = metadata_root / "eis_fit_parameters.json"
    ignored_report_path = report_root / "ignored_points_report.md"
    _write_csv(raw_path, headers, rows)

    cleaned_columns: list[list[float | None]] = []
    for _path, cleaning in cleanings:
        cleaned_columns.extend(
            (
                [point.z_real_ohm * scale for point in cleaning.cleaned_points],
                [point.minus_z_imag_ohm * scale for point in cleaning.cleaned_points],
            )
        )
    cleaned_row_count = max((len(column) for column in cleaned_columns), default=0)
    cleaned_rows = [
        [column[row_index] if row_index < len(column) else None for column in cleaned_columns]
        for row_index in range(cleaned_row_count)
    ]
    _write_csv(cleaned_path, headers, cleaned_rows)

    ignored_headers = ["source_file", "source_index", "frequency_hz", "z_real_ohm", "minus_z_imag_ohm", "reason"]
    ignored_rows: list[list[float | str | None]] = []
    for path, cleaning in cleanings:
        for ignored in cleaning.ignored_points:
            point = ignored.point
            ignored_rows.append(
                [path.name, point.source_index, point.frequency_hz, point.z_real_ohm, point.minus_z_imag_ohm, ignored.reason]
            )
    _write_csv(ignored_path, ignored_headers, ignored_rows)

    series_metadata = [
        {
            "source_file": str(path),
            "plot_label": legend_entries[index],
            "raw_point_count": len(cleaning.raw_points),
            "cleaned_point_count": len(cleaning.cleaned_points),
            "ignored_point_count": len(cleaning.ignored_points),
            "cleaning": cleaning.to_metadata(),
        }
        for index, (path, cleaning) in enumerate(cleanings)
    ]
    aggregate_cleaning = {
        "source_count": len(cleanings),
        "raw_point_count": sum(len(cleaning.raw_points) for _path, cleaning in cleanings),
        "cleaned_point_count": sum(len(cleaning.cleaned_points) for _path, cleaning in cleanings),
        "ignored_point_count": sum(len(cleaning.ignored_points) for _path, cleaning in cleanings),
    }
    eis_metadata = {
        "mode": "reviewed_template_multi_source_overlay",
        "cleaning": aggregate_cleaning,
        "series": series_metadata,
        "fit": {"status": "not_run", "reason": "The reviewed EIS template is a measured multi-source overlay, not a fitted-curve product."},
        "full_fit": {},
        "raw_data": _helpers_mod._template_run_relative_path(type_root, raw_path),
        "cleaned_data": _helpers_mod._template_run_relative_path(type_root, cleaned_path),
        "ignored_points": _helpers_mod._template_run_relative_path(type_root, ignored_path),
        "fit_curve": "",
        "fit_parameters": _helpers_mod._template_run_relative_path(type_root, fit_parameters_path),
        "ignored_points_report": _helpers_mod._template_run_relative_path(type_root, ignored_report_path),
        "full_fit_curve_debug": "",
        "strict_semicircle_branch": False,
        "strict_semicircle_branch_requested": bool(strict_semicircle_branch_requested),
        "expected_plot_count": expected_plot_count,
        "plotted_source_count": len(source_files),
        "main_plot_curve_policy": "All real measured sweep points are retained because the reviewed template overlays measured Nyquist curves without a draft fit.",
        "equivalent_circuit_policy": "No equivalent-circuit fit or mechanistic interpretation is generated for this template overlay.",
    }
    metadata_path.parent.mkdir(parents=True, exist_ok=True)
    metadata_path.write_text(json.dumps(eis_metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    fit_parameters_path.write_text(json.dumps(eis_metadata["fit"], ensure_ascii=False, indent=2), encoding="utf-8")
    ignored_report_path.parent.mkdir(parents=True, exist_ok=True)
    ignored_lines = [
        "# EIS ignored points report",
        "",
        f"- Source curves: {len(source_files)}",
        f"- Raw points: {aggregate_cleaning['raw_point_count']}",
        f"- Cleaned diagnostic points: {aggregate_cleaning['cleaned_point_count']}",
        f"- Ignored diagnostic points: {aggregate_cleaning['ignored_point_count']}",
        "- Main plot policy: retain all real measured sweep points to match the reviewed multi-source template.",
        "",
        "| source_file | source_index | frequency_hz | z_real_ohm | minus_z_imag_ohm | reason |",
        "|---|---:|---:|---:|---:|---|",
    ]
    ignored_lines.extend(
        f"| {row[0]} | {row[1]} | {row[2]} | {row[3]} | {row[4]} | {row[5]} |"
        for row in ignored_rows
    )
    ignored_report_path.write_text("\n".join(ignored_lines).rstrip() + "\n", encoding="utf-8")

    labels = {
        "x_label": "Z' (kOhm)",
        "y_label": "-Z'' (kOhm)",
        "title": "EIS measured overlay",
        "plot_type": "line+symbol",
        "legend_entries": legend_entries,
        "notes": "Measured multi-source Nyquist overlay; equivalent-circuit interpretation requires manual review.",
    }
    overlay = {
        "source_files": [str(path) for path in source_files],
        "expected_plot_count": expected_plot_count,
        "plotted_source_count": len(source_files),
        "series_labels": legend_entries,
        "legend_label_source": (
            "pairing.legend_entries" if display_labels is not None else "source_file_stem"
        ),
        "selection_policy": (
            "Use exactly pairing.data_paths in supplied order; never scan neighbouring files, "
            "duplicate curves, or synthesize missing points. The Origin style route decides "
            "plot visibility (reviewed fixed-OTPU slots or every adaptive plot)."
        ),
        "source_selection_mode": "explicit_pairing_data_paths",
    }
    return headers, rows, labels, {"eis_cleaning": eis_metadata, "eis_overlay": overlay}


def _build_template_eis_explicit_overlay_table(
    pairing: TargetPairing,
    type_root: Path,
    *,
    expected_plot_count: int,
    strict_semicircle_branch_requested: bool,
    compact_output: bool,
) -> tuple[list[str], list[list[float | None]], dict[str, str], dict[str, object]]:
    """Build the EIS overlay table from only the explicitly paired sources.

    The pairing is the complete authority for every Origin route (fixed OTPU
    and adaptive OTH+JSON): no neighbouring data directory, reference-OPJU
    folder or project template folder is scanned, and curves are never
    substituted, duplicated or fabricated.
    """

    paths = list(pairing.data_paths)
    if not paths:
        raise ValueError("EIS template product requires at least one explicitly paired source file.")
    seen: set[str] = set()
    allowed_suffixes = {".txt", ".csv", ".xls", ".xlsx", ".xlsm"}
    for path in paths:
        if not path.is_file():
            raise ValueError(f"EIS explicit pairing contains a missing source file: {path}")
        key = str(path.resolve()).casefold()
        if key in seen:
            raise ValueError(f"EIS explicit pairing contains a duplicate source file: {path}")
        seen.add(key)
        if path.suffix.casefold() not in allowed_suffixes:
            raise ValueError(f"EIS explicit pairing contains a non-tabular source file: {path}")
    return _build_template_eis_overlay_table(
        pairing,
        type_root,
        source_files=paths,
        expected_plot_count=expected_plot_count,
        strict_semicircle_branch_requested=strict_semicircle_branch_requested,
        compact_output=compact_output,
    )


def _build_template_epr_table(
    pairing: TargetPairing,
    type_root: Path,
    template: _models_mod.TemplateCandidate,
    slug: str,
    *,
    compact_output: bool = False,
    origin_style_mode: str = "auto",
) -> tuple[list[str], list[list[float | str | None]], dict[str, str], dict[str, object]]:
    origin_style_mode = _models_mod._normalized_origin_style_mode(origin_style_mode)
    group_name = _select_template_epr_group(pairing, template)
    reference_dir: Path | None = None
    if origin_style_mode == "oth-json":
        traces = _template_explicit_epr_traces(pairing)
        selected_group_rule = "explicit oth-json pairing.data_paths only; no neighbouring directory scan"
        source_selection_mode = "explicit_pairing_adaptive_oth_json"
    else:
        reference_dir = _infer_template_epr_reference_dir(pairing.data_paths, group_name)
        entries = _epr_overlay_mod.DEFAULT_EPR_GROUPS[group_name]
        traces = []
        for label, file_name in entries:
            path = reference_dir / file_name
            if not path.is_file():
                raise FileNotFoundError(f"EPR overlay input missing for {group_name}: {path}")
            export = _epr_jeol_mod.read_verified_jeol_export_series(path)
            traces.append(
                {
                    "label": label,
                    "file_name": file_name,
                    "path": path,
                    "x": export.x_values,
                    "y": export.y_values,
                    "field_unit": export.x_unit,
                    "field_axis_source": export.axis_source,
                    "raw_source": export.raw_source,
                }
            )
        selected_group_rule = "template graph page takes priority over the single seed pairing file"
        source_selection_mode = "reviewed_template_group_fixed_three_trace"
    _validate_template_epr_common_x([trace["x"] for trace in traces])
    field_units = {str(trace["field_unit"]) for trace in traces if str(trace["field_unit"]).strip()}
    if len(field_units) > 1:
        raise ValueError(f"EPR template inputs use inconsistent field units: {sorted(field_units)}")
    field_unit = next(iter(field_units), "G")
    sidecar_root = type_root / "debug" if compact_output else type_root / "processed_data"
    plan_root = type_root / "debug" if compact_output else type_root / "metadata"
    file_token = group_name.lower() if origin_style_mode != "oth-json" else "adaptive"
    raw_csv = sidecar_root / f"epr_{file_token}_overlay_origin_raw_input.csv"
    detail_csv = sidecar_root / f"epr_{file_token}_overlay_origin_detail.csv"
    plan_path = plan_root / "epr_origin_processing_plan.json"
    final_csv = type_root / f"{slug}.csv" if compact_output else type_root / "processed_data" / f"{slug}.csv"
    raw_headers = ["magnetic_field", *[f"{trace['label']}_raw" for trace in traces]]
    raw_rows = [
        [x_value, *[trace["y"][row_index] for trace in traces]]
        for row_index, x_value in enumerate(traces[0]["x"])
    ]
    _write_csv(raw_csv, raw_headers, raw_rows)
    trace_count = len(traces)
    final_start = 3 * trace_count + 2
    output_column_layout = {
        "magnetic_field": 1,
        "raw_columns": list(range(2, trace_count + 2)),
        "baseline_corrected_columns": list(range(trace_count + 2, 2 * trace_count + 2)),
        "smoothed_columns": list(range(2 * trace_count + 2, 3 * trace_count + 2)),
        "final_offset_columns": list(range(final_start, final_start + trace_count)),
        "baseline_edge_columns": list(range(4 * trace_count + 2, 5 * trace_count + 2)),
    }
    processing_plan = {
        "processing_location": "Origin LabTalk workbook after raw data import",
        "raw_origin_input_csv": _helpers_mod._template_plan_relative_path(plan_path, raw_csv),
        "origin_detail_csv": _helpers_mod._template_plan_relative_path(plan_path, detail_csv),
        "final_product_processed_csv": _helpers_mod._template_plan_relative_path(plan_path, final_csv),
        "group": group_name,
        "origin_style_mode_requested": origin_style_mode,
        "source_selection_mode": source_selection_mode,
        "trace_count": trace_count,
        "input_files": [str(trace["path"]) for trace in traces],
        "labels": [str(trace["label"]) for trace in traces],
        "raw_headers": raw_headers,
        "final_headers": ["magnetic_field", *[str(trace["label"]) for trace in traces]],
        "output_column_layout": output_column_layout,
        "field_unit": field_unit,
        "field_axis_sources": {str(trace["label"]): str(trace["field_axis_source"]) for trace in traces},
        "verified_raw_sources": {
            str(trace["label"]): Path(str(trace["raw_source"])).name
            for trace in traces
            if trace["raw_source"] is not None
        },
        "baseline_correction": "Origin LabTalk edge-region median baseline subtraction",
        "smoothing": "Origin smooth X-Function, adjacent averaging, npts=7",
        "normalization": "none",
        "background_subtraction": "none",
        "offset_rule": (
            "Origin LabTalk median peak-to-peak range * 0.85 rounded to readable step; input trace order is top-to-bottom"
            if origin_style_mode == "oth-json"
            else "Origin LabTalk median peak-to-peak range * 0.85 rounded to readable step; BC top, CWO middle, BOBC bottom"
        ),
        "review_policy": "processed in Origin for visualization/manual review only; no radical assignment or mechanism conclusion",
    }
    plan_path.parent.mkdir(parents=True, exist_ok=True)
    plan_path.write_text(
        json.dumps(_helpers_mod._safe_metadata_payload(processing_plan), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    headers = ["magnetic_field", *[str(trace["label"]) for trace in traces]]
    rows = [[row[0], *row[1:]] for row in raw_rows]
    labels = {
        "x_label": f"Magnetic Field ({field_unit})",
        "y_label": "Intensity (a.u.)",
        "title": f"EPR {group_name} overlay exemplar",
        "plot_type": "line",
        "notes": (
            "EPR overlay imports all template-matched raw trace groups into Origin, then applies edge-region median baseline "
            "correction, Origin adjacent-average smoothing, and offset inside Origin. No radical assignment or mechanism conclusion is emitted."
        ),
    }
    return headers, rows, labels, {
        "epr_overlay": {
            **processing_plan,
            "selected_group_rule": selected_group_rule,
            "template_graph_page": template.graph_page,
            "reference_dir": str(reference_dir) if reference_dir is not None else "",
            "point_count": len(raw_rows),
            "x_min": min(traces[0]["x"]),
            "x_max": max(traces[0]["x"]),
            "draft_processing_warning": "Baseline correction and smoothing are executed in Origin for visualization/manual review only.",
            "forbidden_claims": ["no radical species assignment", "no mechanism conclusion"],
        }
    }


def _template_explicit_epr_traces(pairing: TargetPairing) -> list[dict[str, object]]:
    """Read only the EPR files the caller explicitly paired for adaptive mode."""

    paths = _tables_common_mod._template_unique_paths(list(pairing.data_paths))
    if not paths:
        raise ValueError("EPR adaptive oth-json mode requires at least one explicitly paired source file")
    traces: list[dict[str, object]] = []
    used_labels: set[str] = set()
    for index, path in enumerate(paths, start=1):
        if not path.is_file():
            raise ValueError(f"EPR adaptive oth-json pairing contains a missing source file: {path}")
        try:
            export = _epr_jeol_mod.read_verified_jeol_export_series(path)
        except Exception as exc:
            raise ValueError(f"EPR adaptive oth-json pairing contains an unreadable EPR export: {path}") from exc
        label = _template_epr_explicit_label(path, used_labels, index)
        traces.append(
            {
                "label": label,
                "file_name": path.name,
                "path": path,
                "x": export.x_values,
                "y": export.y_values,
                "field_unit": export.x_unit,
                "field_axis_source": export.axis_source,
                "raw_source": export.raw_source,
            }
        )
    return traces


def _template_epr_explicit_label(path: Path, used_labels: set[str], index: int) -> str:
    """Derive a CSV/Origin-safe, non-empty and case-insensitively unique label."""

    base = safe_name(path.stem) or f"trace_{index}"
    condition_suffix = re.compile(
        r"[-_](?:O3|OH)[-_](?:light\d*|dark(?:\d*|[-_]none)?)$",
        flags=re.IGNORECASE,
    )
    sample_only = condition_suffix.sub("", base).strip("-_")
    candidate = (sample_only or base)[:42] or f"trace_{index}"
    if candidate.casefold() in used_labels:
        candidate = base[:42] or f"trace_{index}"
    suffix = 2
    while candidate.casefold() in used_labels:
        suffix_text = f"_{suffix}"
        candidate = f"{base[: max(1, 42 - len(suffix_text))]}{suffix_text}"
        suffix += 1
    used_labels.add(candidate.casefold())
    return candidate


def _validate_template_epr_common_x(series: list[list[float]]) -> None:
    first = series[0]
    for values in series[1:]:
        if len(values) != len(first):
            raise ValueError("EPR overlay traces have different row counts")
        max_delta = max(abs(a - b) for a, b in zip(first, values))
        if max_delta > 0.0001:
            raise ValueError(f"EPR overlay traces have different magnetic field grids; max delta={max_delta}")


def _select_template_epr_group(pairing: TargetPairing, template: _models_mod.TemplateCandidate) -> str:
    candidates = [template.graph_page, template.path.stem, " ".join(path.stem for path in pairing.data_paths)]
    joined = " ".join(value for value in candidates if value).casefold()
    if "oh" in joined:
        return "OH"
    if "o3" in joined or "o_3" in joined:
        return "O3"
    return "OH"


def _infer_template_epr_reference_dir(data_paths: list[Path], group_name: str) -> Path:
    candidate_dirs: list[Path] = []
    for path in data_paths:
        base = path.parent if path.suffix else path
        candidate_dirs.append(base)
        for parent in [base, *base.parents]:
            if parent.name.casefold() == "epr":
                candidate_dirs.append(parent / "导出后的数据")
                export_roots = sorted(parent.glob("EPR_Excel*"), key=lambda item: item.name)
                for export_root in export_roots:
                    if export_root.is_dir():
                        candidate_dirs.extend(item for item in export_root.rglob("*") if item.is_dir())
                break
    required = [file_name for _label, file_name in _epr_overlay_mod.DEFAULT_EPR_GROUPS[group_name]]
    seen: set[str] = set()
    for candidate in candidate_dirs:
        key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        if candidate.is_dir() and all((candidate / file_name).is_file() for file_name in required):
            return candidate
    raise FileNotFoundError(
        f"Could not find EPR {group_name} reference directory containing all required files: {', '.join(required)}"
    )
