from __future__ import annotations

import csv
import heapq
import json
import math
import re
import shutil
import tempfile
import traceback
from contextlib import nullcontext
from dataclasses import dataclass, replace
from pathlib import Path
from statistics import median

from src.core.file_utils import file_sha256
from src.core.template_inputs import (
    current_template_inputs,
    invalidate_processed_table,
    load_template_binding_contracts,
    template_input_scope,
)
from src.core.template_style_validation import (
    REVIEWED_TEMPLATE_VISIBLE_PLOTS,
    _adaptive_eis_style_cycle_snapshot,
    _validate_adaptive_eis_reopened_plot_styles,
    _validate_adaptive_epr_reopened_plot_styles,
    _validate_adaptive_reopened_plot_style_cycle,
    _validate_adaptive_xps_in_situ_reopened_plot_styles,
    _validate_adaptive_xps_non_in_situ_reopened_plot_styles,
    _validate_raman_reopened_plot_styles,
    _validate_xps_in_situ_reopened_plot_styles,
    _validate_xps_non_in_situ_reopened_plot_styles,
    _xps_non_in_situ_adaptive_plot_format_contracts,
)
from src.core.template_numeric import (
    _finite_float,
    _finite_numeric_value,
    _linear_fit,
    _mott_schottky_candidate_guides,
    _padded_axis_bounds,
    _paired_numeric_row_bounds,
    _photocurrent_axis_series_match,
    _photocurrent_reference_xy_series,
    _photocurrent_xy_series,
    _shared_x_contiguous_y_series,
    _shared_x_intercept_fit,
    _validate_verified_current_data,
)
from src.core.origin_style_assets import (
    compare_graph_data_snapshots,
    read_graph_data_snapshot,
)
from src.core.template_product_common import (
    ProductContext,
    XPS_IN_SITU_REVIEWED_VERTICAL_OFFSETS,
    _product_output_path,
)
from src.core.output_sanitizer import render_output_path, scrub_output_text
from src.core.origin_runtime import (
    cleanup_origin_runtime_directory as _cleanup_origin_runtime_directory,
)
from src.core.origin_runtime import copy_runtime_artifact as _copy_runtime_artifact
from src.core.origin_runtime import neutral_origin_runtime_root as _neutral_origin_runtime_root
from src.core.template_product_builder import (
    TemplateProductBuilderOptions,
    _csv_bounds_for_columns,
    _export_native_tif_with_physical_validation,
    _prepare_template_epr_origin_processed_workbook,
    _style_snapshot_axis_title_bold_required,
    _strict_style_readback,
    _template_xps_sample_display_label,
    _xps_peak_annotations_from_processed_data,
    is_template_xrd_reference_stick_header,
    run_template_product_builder_all_types,
    template_plot_type_for_header,
)
from src.origin.conformance import compare_style_snapshots
from src.origin.embedded_template_snapshots import embedded_template_snapshot
from src.origin.operations import (
    avoid_native_legend_overlap,
    connect_origin,
    quote_labtalk,
    shared_origin_session,
    update_native_legend,
)
from src.origin.style_registry import (
    origin_style_asset_read_scope,
    origin_style_file_sha256,
    read_origin_style_json,
    resolve_origin_adaptive_style_asset,
    resolve_origin_runtime_style_asset,
)
from src.origin.style_mimic import (
    _origin_color_value_for_labtalk,
    _origin_plot_color_for_labtalk,
    apply_style_snapshot,
    extract_style_snapshot,
    read_graph_style_snapshot,
)
from src.origin.template_binding import (
    validate_template_source_bindings,
)
from src.origin.template_format import (
    build_template_dataset_updates,
    build_template_format_plan,
    parse_origin_dataset_reference,
)
from src.origin.text_format import origin_bold_text
from src.origin.user_style import ResolvedPlotStyle, apply_resolved_style_overrides
from src.processors.base import safe_name
from src.core import origin_runtime as _origin_runtime_mod
from src.core import origin_style_assets as _origin_style_assets_mod
from src.core import template_numeric as _template_numeric_mod
from src.core import template_product_builder as _template_product_builder_mod
from src.origin import conformance as _origin_conformance_mod
from src.origin import operations as _origin_operations_mod
from src.origin import style_mimic as _origin_style_mimic_mod
from src.origin import style_registry as _origin_style_registry_mod
from src.origin import user_style as _origin_user_style_mod

from src.core.template_format import constants
from src.core.template_format import objects_io
from src.core.template_format import xrd_policies
from src.core.template_format import legends_styles
from src.core.template_format import axis_ranges
from src.core.template_format import xps_policies
from src.core.template_format import spectroscopy_policies
from src.core.template_format import conformance as _conformance_mod
from src.core.template_format.constants import (
    TEMPLATE_FORMAT_SCOPE,
    TEMPLATE_FORMAT_COMMAND,
    FINAL_TEMPLATE_STYLE_OVERRIDE,
    XRD_STANDARD_CARD_SAMPLE_COLOR_SEQUENCE,
    XRD_STANDARD_CARD_ADAPTIVE_SAMPLE_COLORS,
    XRD_STANDARD_CARD_ADAPTIVE_CARD_COLOR,
    XRD_STANDARD_CARD_ADAPTIVE_STICK_COLOR,
    XRD_STANDARD_CARD_STICK_COLOR_EXPR,
    XRD_STANDARD_CARD_STICK_WIDTH,
    XRD_STANDARD_CARD_STICK_WIDTH_PT,
    VERIFIED_GRAPH_TEMPLATE_PRODUCTS,
    VERIFIED_FTIR_SERIES_LABELS,
    VERIFIED_FTIR_RAW_TO_PLOTTED_OFFSETS,
    VERIFIED_FTIR_LAST_CURVE_TRANSLATE_ANNOTATIONS,
    VERIFIED_PHOTOCURRENT_DESTINATION_PAIRS,
    VERIFIED_RAMAN_DESTINATION_PAIRS,
    VERIFIED_MOTT_DESTINATION_PAIRS,
    VERIFIED_XPS_IN_SITU_BOOKS,
    VERIFIED_XPS_IN_SITU_DESTINATION_Y_COLUMNS,
    VERIFIED_XPS_IN_SITU_ROLE_SUFFIXES,
    VERIFIED_XPS_NON_IN_SITU_ROLE_SUFFIXES,
    VERIFIED_XPS_NON_IN_SITU_DESTINATION_Y_COLUMNS,
    VERIFIED_XPS_NON_IN_SITU_VERTICAL_OFFSETS,
    VERIFIED_PHOTOCURRENT_X_TITLE,
    VERIFIED_BET_X_TITLE,
    VERIFIED_BET_Y_TITLE,
    TAUC_REFERENCE_GUIDE_OBJECTS,
    TAUC_REFERENCE_INTERCEPT_LABELS,
    BET_ADAPTIVE_Y_TITLE_OBJECT,
    BET_ADAPTIVE_Y_TITLE_LEFT,
    BET_ADAPTIVE_Y_TITLE_TOP,
    TemplateFormatExecutorOptions,
    _OriginLifecycleFailure,
)
from src.core.template_format.objects_io import (
    _template_base_ordered_processed_table,
    _processed_csv_template_source_pairs,
    _read_template_plot_dataset_names,
    _compact_graph_data_snapshot,
    _record_origin_runtime_cleanup_failure,
    _can_use_template_snapshot_fallback,
    _verified_otpu_failure,
    _uvvis_current_data_matches_reference,
    _load_saved_style_snapshot,
    _load_saved_data_snapshot,
    _load_json_object,
    _refresh_graph_for_export,
    _to_int,
    _saved_format_theme_xps_fill_intent,
    _snapshot_axis_value,
    _snapshot_axis_span,
    _origin_number,
    _processed_csv_plot_pairs,
    _adjacent_independent_xy_pairs,
    _legacy_shared_x_pairs,
    _xrd_plotted_y_headers,
    _apply_saved_template_legend_anchor,
    _restore_graph_object_geometry,
    _format_preserved_line_sample_legend,
    _read_plot_style_options,
    _quote_origin_rich_text,
    _style_graph_object,
    _find_origin_graph_object,
    _find_unique_origin_graph_object,
    _set_origin_graph_object_text,
    _origin_font_code,
    _origin_rich_text_for_labtalk,
    _strip_raster_metadata,
    _apply_template_base_global_policies,
    _bold_template_axis_title_commands,
    _bold_axis_title_message,
    _template_base_xps_fill_intent,
    _read_processed_csv,
    _write_processed_csv,
    _coerce_csv_cell,
)
from src.core.template_format.xrd_policies import (
    _position_adaptive_xrd_axis_titles,
    _validate_xrd_axis_title_page_bounds,
    _xrd_standard_card_sample_color_sequence,
    _validate_adaptive_xrd_standard_card_headers,
    _apply_adaptive_xrd_standard_card_plot_styles,
    _adaptive_xrd_plot_style_specs,
    _validate_adaptive_xrd_plot_styles,
    _adaptive_xrd_standard_card_conformance_reference,
    _apply_xrd_template_plain_legend_labels,
    _xrd_direct_label_positions,
    _plain_label_for_length,
    _apply_xrd_standard_card_legend_and_label,
    _update_existing_xrd_card_label_object,
    _xrd_standard_card_legend_y,
    _xrd_standard_card_label_y,
    _xrd_card_label_from_header,
    _xrd_standard_card_keeps_line_sample_legend,
    _position_xrd_plain_legend_objects,
    _xrd_plain_label_text,
)
from src.core.template_format.legends_styles import (
    _apply_mott_schottky_source_masks,
    _apply_reviewed_template_plot_policy,
    _reviewed_template_legend_rich_text,
    _ftir_native_legend_labels,
    _refresh_reviewed_template_legend_com_text,
    _update_eis_native_legend,
    _validate_reopened_adaptive_eis_legend,
    _reviewed_template_legend_font_size,
    _finalize_reviewed_template_legend,
    _apply_reviewed_template_plot_styles,
    _apply_adaptive_oth_json_plot_styles,
    _apply_adaptive_dynamic_legend_policy,
    _bold_native_linked_legend,
    _apply_mott_schottky_candidate_guides,
    _apply_cached_style_rich_text_policies,
    _apply_exemplar_axis_title_text,
    _update_template_native_legend,
    _plain_text_legend_policy,
    _plain_text_legend_entries,
    _strip_redundant_measurement_suffixes,
    _xps_measured_legend_entries,
    _legend_entries_for_product,
    _legend_entries_from_exemplar_snapshot,
    _clean_exemplar_legend_entry,
)
from src.core.template_format.axis_ranges import (
    _validate_adaptive_epr_direct_labels,
    _validate_adaptive_epr_axis_bounds,
    _apply_adaptive_epr_data_axis_range,
    _position_adaptive_epr_axis_titles,
    _apply_adaptive_epr_direct_labels,
    _apply_xps_non_in_situ_data_axis_range,
    _apply_embedded_snapshot_data_axis_range,
    _apply_bet_data_axis_range,
)
from src.core.template_format.xps_policies import (
    _xps_in_situ_component_source_order,
    _transform_verified_xps_in_situ_rows,
    _xps_in_situ_current_data_matches_reference,
    _update_verified_xps_in_situ_annotations,
    _update_verified_xps_non_in_situ_annotations,
    _update_verified_xps_native_annotations,
    _populate_adaptive_xps_in_situ_workbooks,
    _restore_adaptive_xps_native_graph_objects,
    _apply_adaptive_xps_in_situ_text_policy,
    _apply_adaptive_xps_non_in_situ_text_policy,
)
from src.core.template_format.spectroscopy_policies import (
    _validate_bet_axis_titles,
    _validate_photocurrent_axis_titles,
    _update_verified_uvvis_fixed_legend,
    _apply_verified_uvvis_fixed_visibility,
    _apply_uvvis_current_axis_titles,
    _uvvis_axis_title_rich_text,
    _remove_tauc_reference_candidate_guides,
    _validate_tauc_reference_guides_removed,
    _bet_template_legend_label,
    _validate_verified_bet_current_data,
    _apply_adaptive_bet_oth_json_text_policy,
    _replace_adaptive_bet_y_axis_title,
    _read_adaptive_bet_y_title_overlay,
    _effective_bet_style_with_y_title_overlay,
    _apply_adaptive_ftir_oth_json_text_policy,
    _apply_adaptive_photocurrent_oth_json_text_policy,
    _update_verified_epr_label_objects,
    _update_verified_pl_legend,
    _update_verified_raman_label_objects,
    _update_verified_photocurrent_legend,
    _update_verified_ftir_legend,
)
from src.core.template_format.conformance import (
    _verified_otpu_conformance_reference,
    _verified_otpu_style_contract,
    _verified_otpu_required_line_width_pt,
    _verified_otpu_axis_title_bold_policy,
    _adaptive_oth_json_readback_validation,
    _adaptive_photocurrent_validation_ranges,
    _adaptive_series_count_conformance,
    _adaptive_uvvis_conformance_reference,
    _adaptive_epr_conformance_reference,
    _adaptive_eis_conformance_reference,
    _adaptive_pl_conformance_reference,
    _adaptive_raman_conformance_reference,
)

def build_template_product_builder_options(options: TemplateFormatExecutorOptions) -> TemplateProductBuilderOptions:
    return TemplateProductBuilderOptions(
        pairing_path=options.pairing_path,
        output_root=options.output_root,
        with_origin=options.with_origin,
        timestamp=options.timestamp,
        f_drive_template_root=None if options.asset_only else options.f_drive_template_root,
        xps_reference_template_root=None if options.asset_only else options.xps_reference_template_root,
        xps_non_in_situ_template_root=None if options.asset_only else options.xps_non_in_situ_template_root,
        user_style_path=options.user_style_path,
        run_scope=TEMPLATE_FORMAT_SCOPE,
        command_name=TEMPLATE_FORMAT_COMMAND,
        product_slug_version="template_format",
        global_style_override={} if options.exemplar_driven else FINAL_TEMPLATE_STYLE_OVERRIDE,
        eis_strict_semicircle_branch=True,
        xps_reference_templates_for_all_xps=True,
        xps_templates_from_reference_only=True,
        xps_smooth_gradient_fill=True,
        cleanup_empty_run_layout_dirs=True,
        project_style_asset_fallback=True,
        prefer_project_style_assets=not options.exemplar_driven,
        external_reference_preview_comparison=not options.exemplar_driven and not options.asset_only,
        asset_only=options.asset_only,
        exemplar_driven=options.exemplar_driven,
        compact_output=options.compact_output,
        only_type=options.only_type,
        style_replay_report=options.style_replay_report,
        origin_style_mode=options.origin_style_mode,
        origin_workers=max(0, int(options.origin_workers or 0)),
    )


def run_template_format_executor(project_root: Path, options: TemplateFormatExecutorOptions) -> dict[str, object]:
    if options.uvvis_bundle and not options.with_origin:
        raise ValueError("--uvvis-bundle requires --with-origin")
    if options.asset_only and options.exemplar_driven:
        raise ValueError("--asset-only and --exemplar-driven are mutually exclusive")
    _normalize_origin_style_mode(options.origin_style_mode)
    options = _with_default_xps_non_in_situ_template_root(project_root, options)
    # All products of one command share a single task-owned Origin process;
    # every product still starts from, and returns to, a fresh project.
    with shared_origin_session() as origin_session:
        with origin_style_asset_read_scope():
            result = run_template_product_builder_all_types(
                project_root,
                build_template_product_builder_options(options),
                origin_exporter=lambda product, style: export_template_base_product_with_origin(
                    product,
                    style,
                    project_root=project_root,
                    prefer_project_style_asset=not options.exemplar_driven,
                    preserve_exemplar_style=options.exemplar_driven,
                    asset_only=options.asset_only,
                    origin_style_mode=options.origin_style_mode,
                ),
            )
        _write_template_format_docs(project_root, Path(str(result["run_root"])), result)
        summary = dict(result.get("summary", {}))
        summary["success_count"] = int(summary.get("accepted_count", 0))
        result["summary"] = summary
        if options.uvvis_bundle:
            from src.core.uvvis_bundle import export_uvvis_bundle

            result["uvvis_bundle"] = export_uvvis_bundle(project_root, result, options.pairing_path)
    result["origin_session"] = origin_session.summary()
    return result


def _with_default_xps_non_in_situ_template_root(
    project_root: Path,
    options: TemplateFormatExecutorOptions,
) -> TemplateFormatExecutorOptions:
    if options.asset_only:
        return options
    if options.xps_non_in_situ_template_root is not None:
        return options
    if options.f_drive_template_root is None and options.xps_reference_template_root is None:
        return options
    default_root = (
        project_root.resolve().parent
        / "26.6.3\u7ec4\u4f1a\u6570\u636e"
        / "\u7ed3\u679c\u6c47\u603b"
        / "XPS"
        / "xps_heterojunction_stacked"
        / "origin_projects"
    )
    if default_root.exists():
        return replace(options, xps_non_in_situ_template_root=default_root)
    return options


def _normalize_origin_style_mode(value: object) -> str:
    mode = str(value or "auto").strip().casefold()
    if mode not in {"auto", "otpu", "oth-json"}:
        raise ValueError(
            "origin_style_mode must be one of: auto, otpu, oth-json"
        )
    return mode


def _style_asset_display_path(product: ProductContext, path: object) -> str:
    if path is None:
        return ""
    text = str(path).strip()
    if not text:
        return ""
    return _product_output_path(product.type_root.parent, Path(text))


def _style_execution_decision(
    product: ProductContext,
    *,
    requested_mode: str,
    selected_mode: str,
    reason_code: str,
    message: str,
    current_series_count: int,
    contract_series_count: int,
    asset: object | None,
    ok: bool = True,
    fixed_binding_match: bool = False,
    candidate_assets_allowed: bool = False,
) -> dict[str, object]:
    runtime_kind = str(getattr(asset, "runtime_asset_kind", "") or "")
    selected_path = (
        getattr(asset, "runtime_asset_path", None)
        if runtime_kind == "otpu"
        else getattr(asset, "format_theme_path", None)
    )
    return {
        "ok": ok,
        "requested_mode": requested_mode,
        "selected_mode": selected_mode,
        "style_execution_mode": (
            "exact_contract_otpu"
            if selected_mode == "otpu"
            else (
                "variable_structure_oth_json"
                if selected_mode == "oth-json"
                else "existing_template_resolution"
            )
        ),
        "reason_code": reason_code,
        "message": message,
        "current_series_count": current_series_count,
        "contract_series_count": contract_series_count,
        "series_count_matches_contract": (
            contract_series_count > 0
            and current_series_count == contract_series_count
        ),
        "selected_asset_kind": runtime_kind,
        "selected_asset_path": _style_asset_display_path(product, selected_path),
        "selected_style_snapshot_path": _style_asset_display_path(
            product,
            getattr(asset, "style_snapshot_path", None),
        ),
        "selected_data_snapshot_path": _style_asset_display_path(
            product,
            getattr(asset, "data_snapshot_path", None),
        ),
        "automatic_error_fallback": False,
        "otpu_one_to_one_allowed": bool(
            selected_mode == "otpu" and fixed_binding_match
        ),
        "fixed_binding_match": bool(fixed_binding_match),
        "candidate_assets_allowed": bool(candidate_assets_allowed),
        "adaptive_series_cardinality": bool(
            selected_mode == "oth-json"
            and contract_series_count > 0
            and current_series_count != contract_series_count
        ),
    }


def _style_execution_metadata(decision: dict[str, object] | None) -> dict[str, object]:
    if not isinstance(decision, dict):
        return {}
    return {
        "style_execution_mode": decision.get("style_execution_mode", ""),
        "style_execution_reason_code": decision.get("reason_code", ""),
        "origin_style_mode_requested": decision.get("requested_mode", "auto"),
        "current_series_count": decision.get("current_series_count", 0),
        "contract_series_count": decision.get("contract_series_count", 0),
        "selected_style_asset_kind": decision.get("selected_asset_kind", ""),
        "selected_style_asset_path": decision.get("selected_asset_path", ""),
        "selected_style_snapshot_path": decision.get(
            "selected_style_snapshot_path", ""
        ),
        "selected_data_snapshot_path": decision.get(
            "selected_data_snapshot_path", ""
        ),
        "automatic_error_fallback": False,
        "otpu_one_to_one_allowed": bool(
            decision.get("otpu_one_to_one_allowed")
        ),
        "adaptive_series_cardinality": bool(
            decision.get("adaptive_series_cardinality")
        ),
    }


def _attach_style_execution_decision(
    result: dict[str, object],
    decision: dict[str, object] | None,
) -> dict[str, object]:
    if not isinstance(decision, dict):
        return result
    payload = dict(result)
    payload["origin_style_decision"] = dict(decision)
    processing = (
        dict(payload.get("origin_processing", {}))
        if isinstance(payload.get("origin_processing"), dict)
        else {}
    )
    processing.update(_style_execution_metadata(decision))
    payload["origin_processing"] = processing
    return payload


def _saved_theme_reference_policy(
    style_asset: object | None,
    decision: dict[str, object] | None,
    *,
    asset_only: bool,
) -> tuple[Path | None, str, bool]:
    if str((decision or {}).get("selected_mode") or "") == "oth-json":
        return None, "", False
    return (
        getattr(style_asset, "template_opju_path", None),
        str(getattr(style_asset, "graph_page", "") or ""),
        bool(asset_only),
    )


def _binding_contract_for_asset(
    product_key: str,
    asset: object | None,
) -> tuple[object | None, str]:
    contract_path = getattr(asset, "binding_contract_path", None)
    if contract_path is None:
        return None, "binding contract path is missing"
    try:
        contracts = load_template_binding_contracts(contract_path)
    except (OSError, ValueError) as exc:
        return None, str(exc)
    key = (
        str(product_key)
        .strip()
        .casefold()
        .replace("-", "_")
        .replace(" ", "_")
        .replace("/", "_")
    )
    contract = contracts.get(key)
    if contract is None:
        return None, f"binding contract does not contain {product_key}"
    if not bool(getattr(contract, "ready", False)):
        return None, str(getattr(contract, "reason", "") or "binding contract is not ready")
    return contract, ""


def _adaptive_asset_complete(asset: object | None) -> tuple[bool, str]:
    if asset is None:
        return False, "adaptive OTH+JSON asset is unavailable"
    if str(getattr(asset, "runtime_asset_kind", "") or "") != "oth_json":
        return False, "adaptive style resolver did not return runtime_asset_kind=oth_json"
    required = {
        "format_theme": getattr(asset, "format_theme_path", None),
        "style_snapshot": getattr(asset, "style_snapshot_path", None),
        "data_snapshot": getattr(asset, "data_snapshot_path", None),
    }
    missing = [
        name
        for name, value in required.items()
        if value is None or not Path(value).is_file()
    ]
    if missing:
        return False, "adaptive OTH+JSON asset is incomplete: " + ", ".join(missing)
    return True, ""


def _strict_adaptive_source_validation(
    contract: object,
    headers: list[str],
    rows: list[list[object]],
    source_pairs: list[tuple[int, int]],
) -> dict[str, object]:
    schema = dict(getattr(contract, "source_schema", {}) or {})
    layout = str(schema.get("layout") or "")
    failures: list[str] = []
    if not source_pairs:
        failures.append("processed CSV has no strictly recognized plot pairs")
    if layout == "paired_xy_columns":
        x_suffix = str(schema.get("x_header_suffix") or "")
        y_suffix = str(schema.get("y_header_suffix") or "")
        if not x_suffix or not y_suffix:
            failures.append("paired-X/Y contract lacks semantic header suffixes")
        identities: list[str] = []
        for series_index, (x_index, y_index) in enumerate(source_pairs, start=1):
            if min(x_index, y_index) < 0 or max(x_index, y_index) >= len(headers):
                failures.append(f"series {series_index} references unavailable columns")
                continue
            x_header = str(headers[x_index]).strip()
            y_header = str(headers[y_index]).strip()
            x_identity = (
                x_header[: -len(x_suffix)] if x_suffix and x_header.endswith(x_suffix) else ""
            )
            y_identity = (
                y_header[: -len(y_suffix)] if y_suffix and y_header.endswith(y_suffix) else ""
            )
            if not x_identity or x_identity != y_identity:
                failures.append(
                    f"series {series_index} X/Y headers do not match the contracted suffixes and identity"
                )
            identities.append(x_identity.casefold())
        nonempty = [value for value in identities if value]
        if len(nonempty) != len(set(nonempty)):
            failures.append("processed source series identities are not unique")
    elif layout == "shared_x_y_columns":
        expected_x = str(schema.get("x_header") or "")
        if expected_x and (not headers or str(headers[0]).strip() != expected_x):
            failures.append(f"shared X header must be {expected_x!r}")
        y_suffix = str(schema.get("y_header_suffix") or "")
        y_headers = [str(headers[y_index]).strip() for _x_index, y_index in source_pairs]
        if y_suffix and any(not value.endswith(y_suffix) for value in y_headers):
            failures.append(f"shared-X Y headers must end with {y_suffix!r}")
        if any(not value for value in y_headers) or len(
            {value.casefold() for value in y_headers}
        ) != len(y_headers):
            failures.append("shared-X Y headers must be nonempty and unique")
    elif layout == "three_sample_independent_x_with_seven_roles":
        x_suffix = str(schema.get("x_header_suffix") or "")
        if x_suffix != "_binding_energy_eV":
            failures.append("XPS adaptive contract lacks the reviewed sample-local X suffix")
        if len(headers) < 8 or len(headers) % 8 != 0:
            failures.append("XPS adaptive source must contain complete 8-column sample groups")
        sample_count = len(headers) // 8
        expected_pairs: list[tuple[int, int]] = []
        identities: list[str] = []
        for sample_index in range(sample_count):
            x_index = sample_index * 8
            first = x_index + 1
            x_header = str(headers[x_index]).strip()
            identity = (
                x_header[: -len(x_suffix)]
                if x_suffix and x_header.casefold().endswith(x_suffix.casefold())
                else ""
            )
            if not identity:
                failures.append(
                    f"XPS sample group {sample_index + 1} lacks a sample-local binding-energy header"
                )
            for role_index, role_suffix in enumerate(
                VERIFIED_XPS_IN_SITU_ROLE_SUFFIXES
            ):
                y_index = first + role_index
                expected_pairs.append((x_index, y_index))
                if y_index >= len(headers):
                    continue
                y_header = str(headers[y_index]).strip()
                expected_header = identity + role_suffix
                if not identity or y_header.casefold() != expected_header.casefold():
                    failures.append(
                        f"XPS sample group {sample_index + 1} role {role_index + 1} "
                        "does not match the reviewed sample identity and role order"
                    )
            identities.append(identity.casefold())
        if source_pairs != expected_pairs:
            failures.append("XPS adaptive plot pairs do not follow the reviewed seven-role order")
        nonempty = [value for value in identities if value]
        if len(nonempty) != len(set(nonempty)):
            failures.append("XPS adaptive sample identities must be nonempty and unique")
        for sample_index in range(sample_count):
            x_index = sample_index * 8
            first = x_index + 1
            bounds = _paired_numeric_row_bounds(rows, x_index, first)
            if bounds is None:
                continue
            row_from, row_to = bounds
            component_order = xps_policies._xps_in_situ_component_source_order(
                rows,
                x_index,
                first + 1,
                first + 3,
                row_from=row_from,
                row_to=row_to,
            )
            if component_order != (first + 1, first + 3):
                failures.append(
                    f"XPS sample group {sample_index + 1} components are not ordered higher-binding-energy first"
                )
            for row_index in range(row_from - 1, row_to):
                background_values = [
                    _finite_numeric_value(rows[row_index][column_index])
                    for column_index in (first + 2, first + 4, first + 5)
                ]
                if any(value is None for value in background_values) or len(
                    set(background_values)
                ) != 1:
                    failures.append(
                        f"XPS sample group {sample_index + 1} fill baselines and background differ"
                    )
                    break
    elif layout == "two_sample_shared_x_with_nine_roles":
        if str(schema.get("region_scope") or "") != "Bi 4f only":
            failures.append(
                "XPS non-in-situ adaptive contract is not explicitly scoped to the reviewed Bi 4f region"
            )
        if not headers or str(headers[0]).strip() != "binding_energy_eV":
            failures.append("XPS non-in-situ adaptive source requires shared binding_energy_eV")
        if len(headers) < 10 or (len(headers) - 1) % 9 != 0:
            failures.append("XPS non-in-situ adaptive source must contain complete nine-role sample groups")
        sample_count = max(0, (len(headers) - 1) // 9)
        expected_pairs = [(0, y_index) for y_index in range(1, len(headers))]
        if source_pairs != expected_pairs:
            failures.append("XPS non-in-situ adaptive plot pairs must use the shared X and reviewed role order")
        identities: list[str] = []
        for sample_index in range(sample_count):
            first = 1 + sample_index * 9
            identity = ""
            for role_index, role_suffix in enumerate(
                VERIFIED_XPS_NON_IN_SITU_ROLE_SUFFIXES
            ):
                y_index = first + role_index
                if y_index >= len(headers):
                    continue
                y_header = str(headers[y_index]).strip()
                current_identity = (
                    y_header[: -len(role_suffix)]
                    if y_header.casefold().endswith(role_suffix.casefold())
                    else ""
                )
                if not current_identity:
                    failures.append(
                        f"XPS non-in-situ sample group {sample_index + 1} role "
                        f"{role_index + 1} does not match {role_suffix!r}"
                    )
                elif not identity:
                    identity = current_identity
                elif current_identity.casefold() != identity.casefold():
                    failures.append(
                        f"XPS non-in-situ sample group {sample_index + 1} mixes sample identities"
                    )
            identities.append(identity.casefold())
            group_bounds = [
                _paired_numeric_row_bounds(rows, 0, first + role_index)
                for role_index in range(9)
            ]
            finite_bounds = [value for value in group_bounds if value is not None]
            if len(finite_bounds) != 9:
                failures.append(
                    f"XPS non-in-situ sample group {sample_index + 1} has an empty role curve"
                )
                continue
            if len(set(finite_bounds)) != 1:
                failures.append(
                    f"XPS non-in-situ sample group {sample_index + 1} role curves do not share row bounds"
                )
                continue
            row_from, row_to = finite_bounds[0]
            for row_index in range(row_from - 1, row_to):
                values = [
                    _finite_numeric_value(rows[row_index][column_index])
                    for column_index in range(first, first + 9)
                ]
                if any(value is None for value in values):
                    failures.append(
                        f"XPS non-in-situ sample group {sample_index + 1} has an incomplete role curve"
                    )
                    break
                component_1, baseline_1, line_1 = values[0:3]
                component_2, baseline_2, line_2 = values[3:6]
                background = values[7]
                if (
                    component_1 != line_1
                    or component_2 != line_2
                    or baseline_1 != background
                    or baseline_2 != background
                ):
                    failures.append(
                        f"XPS non-in-situ sample group {sample_index + 1} fill helpers do not match supplied components/background"
                    )
                    break
        nonempty = [value for value in identities if value]
        if len(nonempty) != len(set(nonempty)):
            failures.append("XPS non-in-situ sample identities must be nonempty and unique")
    elif (
        layout == "multi_book_xy_pairs"
        and str(getattr(contract, "product_key", "") or "").casefold() == "xrd"
    ):
        # The reviewed XRD OTPU contract owns multiple workbooks and layers.
        # The adaptive OTH+JSON route deliberately does not: it plots the
        # current shared-X CSV in one clean layer.  Its semantic contract is
        # therefore explicit here rather than pretending its columns satisfy
        # the fixed multi-book binding.
        semantic = xrd_policies._validate_adaptive_xrd_standard_card_headers(
            headers,
            [(x_index + 1, y_index + 1) for x_index, y_index in source_pairs],
        )
        if not semantic.get("ok"):
            failures.extend(str(value) for value in semantic.get("failures", []))
    else:
        failures.append(f"adaptive source layout is unsupported: {layout!r}")

    for series_index, (x_index, y_index) in enumerate(source_pairs, start=1):
        for row in rows:
            x_value = _finite_numeric_value(row[x_index]) if x_index < len(row) else None
            y_value = _finite_numeric_value(row[y_index]) if y_index < len(row) else None
            if layout == "shared_x_y_columns":
                if y_value is not None and x_value is None:
                    failures.append(
                        f"series {series_index} contains Y data without its shared X value"
                    )
                    break
            else:
                if (x_value is None) != (y_value is None):
                    failures.append(f"series {series_index} contains an unpaired X or Y value")
                    break
        bounds = _paired_numeric_row_bounds(rows, x_index, y_index)
        if bounds is None:
            failures.append(f"series {series_index} has no contiguous finite X/Y run")
    return {
        "ok": not failures,
        "status": "ready" if not failures else "invalid",
        "layout": layout,
        "source_series_count": len(source_pairs),
        "failures": failures,
        "message": (
            "Current CSV is semantically valid; only series cardinality differs from the fixed contract."
            if not failures
            else "; ".join(failures)
        ),
    }


def _resolve_origin_style_execution_route(
    project_root: Path,
    product: ProductContext,
    *,
    requested_mode: str,
    asset_only: bool = False,
) -> tuple[dict[str, object], object | None]:
    mode = _normalize_origin_style_mode(requested_mode)
    try:
        headers, rows = objects_io._read_processed_csv(product.processed_data)
    except (OSError, ValueError) as exc:
        return (
            _style_execution_decision(
                product,
                requested_mode=mode,
                selected_mode="blocked",
                reason_code="processed_csv_invalid",
                message=str(exc),
                current_series_count=0,
                contract_series_count=0,
                asset=None,
                ok=False,
            ),
            None,
        )
    plot_pairs = objects_io._processed_csv_plot_pairs(product, headers)
    current_count = len(plot_pairs)
    if current_count <= 0:
        return (
            _style_execution_decision(
                product,
                requested_mode=mode,
                selected_mode="blocked",
                reason_code="processed_csv_binding_invalid",
                message="Processed CSV headers do not form valid plot pairs.",
                current_series_count=0,
                contract_series_count=0,
                asset=None,
                ok=False,
            ),
            None,
        )

    try:
        exact_asset = _origin_style_registry_mod.resolve_origin_runtime_style_asset(
            project_root,
            product.product_key,
        )
    except (OSError, ValueError) as exc:
        return (
            _style_execution_decision(
                product,
                requested_mode=mode,
                selected_mode="blocked",
                reason_code="runtime_asset_registry_invalid",
                message=str(exc),
                current_series_count=current_count,
                contract_series_count=0,
                asset=None,
                ok=False,
            ),
            None,
        )
    legacy_oth_asset = None
    if exact_asset is not None and str(
        getattr(exact_asset, "runtime_asset_kind", "") or ""
    ) != "otpu":
        if str(getattr(exact_asset, "runtime_asset_kind", "") or "") == "oth":
            legacy_oth_asset = exact_asset
        exact_asset = None

    adaptive_asset = None
    adaptive_resolved = False
    adaptive_error = ""

    def get_adaptive_asset():
        nonlocal adaptive_asset, adaptive_resolved, adaptive_error
        if not adaptive_resolved:
            adaptive_resolved = True
            try:
                adaptive_asset = _origin_style_registry_mod.resolve_origin_adaptive_style_asset(
                    project_root,
                    product.product_key,
                    allow_candidate=mode == "oth-json",
                )
            except (OSError, ValueError) as exc:
                adaptive_error = str(exc)
        return adaptive_asset

    # A matching fixed binding has no dependency on the adaptive candidate.
    if mode == "oth-json" or (mode == "auto" and exact_asset is None):
        get_adaptive_asset()
        if mode == "oth-json" and adaptive_error:
            return (
                _style_execution_decision(
                    product,
                    requested_mode=mode,
                    selected_mode="blocked",
                    reason_code="adaptive_asset_registry_invalid",
                    message=adaptive_error,
                    current_series_count=current_count,
                    contract_series_count=0,
                    asset=None,
                    ok=False,
                    candidate_assets_allowed=True,
                ),
                None,
            )

    contract_asset = exact_asset or adaptive_asset
    contract, contract_error = _binding_contract_for_asset(
        product.product_key,
        contract_asset,
    )
    contract_count = int(getattr(contract, "source_series_count", 0) or 0)
    xps_non_in_situ_bi4f_scope = bool(
        product.product_key != "XPS_non_in_situ"
        or re.search(r"\bBi\s*4f\b", str(product.graph_title), re.IGNORECASE)
    )

    if mode == "otpu":
        if exact_asset is None:
            decision = _style_execution_decision(
                product,
                requested_mode=mode,
                selected_mode="blocked",
                reason_code="verified_otpu_unavailable",
                message="A verified OTPU runtime asset is not available.",
                current_series_count=current_count,
                contract_series_count=contract_count,
                asset=None,
                ok=False,
            )
            return decision, None
        try:
            binding = _prepare_verified_otpu_binding(
                product,
                headers,
                rows,
                contract_path=getattr(exact_asset, "binding_contract_path", None),
            )
        except (OSError, ValueError) as exc:
            binding = {"ok": False, "message": str(exc)}
        if not bool(binding.get("ok")):
            return (
                _style_execution_decision(
                    product,
                    requested_mode=mode,
                    selected_mode="blocked",
                    reason_code="verified_otpu_binding_mismatch",
                    message=str(binding.get("message") or "OTPU binding failed."),
                    current_series_count=current_count,
                    contract_series_count=contract_count,
                    asset=exact_asset,
                    ok=False,
                ),
                None,
            )
        return (
            _style_execution_decision(
                product,
                requested_mode=mode,
                selected_mode="otpu",
                reason_code="explicit_verified_otpu",
                message="Explicit OTPU mode selected the exact fixed binding.",
                current_series_count=current_count,
                contract_series_count=contract_count,
                asset=exact_asset,
                fixed_binding_match=True,
            ),
            exact_asset,
        )

    if mode == "oth-json":
        if not xps_non_in_situ_bi4f_scope:
            return (
                _style_execution_decision(
                    product,
                    requested_mode=mode,
                    selected_mode="blocked",
                    reason_code="xps_non_in_situ_bi4f_scope_mismatch",
                    message=(
                        "The accepted XPS non-in-situ OTH+JSON asset is reviewed for Bi 4f only; "
                        "a different XPS region requires its own reviewed style and annotation contract."
                    ),
                    current_series_count=current_count,
                    contract_series_count=contract_count,
                    asset=adaptive_asset,
                    ok=False,
                    candidate_assets_allowed=True,
                ),
                None,
            )
        complete, message = _adaptive_asset_complete(get_adaptive_asset())
        if not complete:
            return (
                _style_execution_decision(
                    product,
                    requested_mode=mode,
                    selected_mode="blocked",
                    reason_code="adaptive_oth_json_unavailable",
                    message=message,
                    current_series_count=current_count,
                    contract_series_count=contract_count,
                    asset=adaptive_asset,
                    ok=False,
                    candidate_assets_allowed=True,
                ),
                None,
            )
        if contract is None:
            return (
                _style_execution_decision(
                    product,
                    requested_mode=mode,
                    selected_mode="blocked",
                    reason_code="adaptive_binding_contract_invalid",
                    message=contract_error,
                    current_series_count=current_count,
                    contract_series_count=0,
                    asset=adaptive_asset,
                    ok=False,
                    candidate_assets_allowed=True,
                ),
                None,
            )
        explicit_source_validation = _strict_adaptive_source_validation(
            contract,
            headers,
            rows,
            [(x_col - 1, y_col - 1) for x_col, y_col in plot_pairs],
        )
        if not bool(explicit_source_validation.get("ok")):
            return (
                _style_execution_decision(
                    product,
                    requested_mode=mode,
                    selected_mode="blocked",
                    reason_code="adaptive_source_binding_invalid",
                    message=str(
                        explicit_source_validation.get("message")
                        or "Adaptive CSV binding is invalid."
                    ),
                    current_series_count=current_count,
                    contract_series_count=contract_count,
                    asset=adaptive_asset,
                    ok=False,
                    candidate_assets_allowed=True,
                ),
                None,
            )
        return (
            _style_execution_decision(
                product,
                requested_mode=mode,
                selected_mode="oth-json",
                reason_code="explicit_adaptive_oth_json",
                message="Explicit OTH+JSON mode selected the adaptive style path.",
                current_series_count=current_count,
                contract_series_count=contract_count,
                asset=adaptive_asset,
                candidate_assets_allowed=True,
            ),
            adaptive_asset,
        )

    if exact_asset is None:
        complete, _message = _adaptive_asset_complete(get_adaptive_asset())
        if complete:
            if not xps_non_in_situ_bi4f_scope:
                return (
                    _style_execution_decision(
                        product,
                        requested_mode=mode,
                        selected_mode="blocked",
                        reason_code="xps_non_in_situ_bi4f_scope_mismatch",
                        message=(
                            "The accepted XPS non-in-situ adaptive asset is reviewed for Bi 4f only."
                        ),
                        current_series_count=current_count,
                        contract_series_count=contract_count,
                        asset=adaptive_asset,
                        ok=False,
                    ),
                    None,
                )
            return (
                _style_execution_decision(
                    product,
                    requested_mode=mode,
                    selected_mode="oth-json",
                    reason_code="accepted_adaptive_asset_without_fixed_otpu",
                    message="No fixed OTPU runtime exists; accepted adaptive OTH+JSON was selected.",
                    current_series_count=current_count,
                    contract_series_count=contract_count,
                    asset=adaptive_asset,
                ),
                adaptive_asset,
            )
        if legacy_oth_asset is not None:
            return (
                _style_execution_decision(
                    product,
                    requested_mode=mode,
                    selected_mode="legacy-oth",
                    reason_code="accepted_legacy_oth_runtime",
                    message="Accepted legacy OTH runtime behavior was preserved.",
                    current_series_count=current_count,
                    contract_series_count=0,
                    asset=legacy_oth_asset,
                ),
                legacy_oth_asset,
            )
        if not asset_only:
            return (
                _style_execution_decision(
                    product,
                    requested_mode=mode,
                    selected_mode="existing-template",
                    reason_code="no_project_runtime_asset",
                    message="No project runtime asset was selected; existing template resolution remains active.",
                    current_series_count=current_count,
                    contract_series_count=0,
                    asset=None,
                ),
                None,
            )
        return (
            _style_execution_decision(
                product,
                requested_mode=mode,
                selected_mode="blocked",
                reason_code="asset_only_runtime_asset_unavailable",
                message="Asset-only mode requires a verified OTPU or accepted adaptive OTH+JSON asset.",
                current_series_count=current_count,
                contract_series_count=0,
                asset=None,
                ok=False,
            ),
            None,
        )
    if contract is None:
        return (
            _style_execution_decision(
                product,
                requested_mode=mode,
                selected_mode="blocked",
                reason_code="fixed_binding_contract_invalid",
                message=contract_error,
                current_series_count=current_count,
                contract_series_count=0,
                asset=exact_asset,
                ok=False,
            ),
            None,
        )
    if current_count == contract_count:
        try:
            binding = _prepare_verified_otpu_binding(
                product,
                headers,
                rows,
                contract_path=getattr(exact_asset, "binding_contract_path", None),
            )
        except (OSError, ValueError) as exc:
            binding = {"ok": False, "message": str(exc)}
        if not bool(binding.get("ok")):
            if product.product_key in {"UV-vis DRS", "Tauc", "XRD"}:
                source_validation = _strict_adaptive_source_validation(
                    contract,
                    headers,
                    rows,
                    [(x_col - 1, y_col - 1) for x_col, y_col in plot_pairs],
                )
                adaptive_complete, adaptive_error = _adaptive_asset_complete(get_adaptive_asset())
                if source_validation.get("ok") and adaptive_complete:
                    return (
                        _style_execution_decision(
                            product,
                            requested_mode=mode,
                            selected_mode="oth-json",
                            reason_code=(
                                "fixed_cardinality_semantics_select_adaptive_xrd"
                                if product.product_key == "XRD"
                                else "fixed_cardinality_semantics_select_adaptive_uvvis"
                            ),
                            message=(
                                "Current XRD shared-X columns carry one final reference-card role but "
                                "do not carry the reviewed fixed multi-book/layer binding; accepted OTH+JSON was selected."
                                if product.product_key == "XRD"
                                else "Current UV-vis columns are valid spectra but do not carry the "
                                "reviewed hidden/visible fixed-template roles; accepted OTH+JSON was selected."
                            ),
                            current_series_count=current_count,
                            contract_series_count=contract_count,
                            asset=adaptive_asset,
                        ),
                        adaptive_asset,
                    )
                if source_validation.get("ok") and not adaptive_complete:
                    binding = {
                        **binding,
                        "message": str(binding.get("message") or "OTPU binding failed.")
                        + f" Adaptive route unavailable: {adaptive_error}",
                    }
            return (
                _style_execution_decision(
                    product,
                    requested_mode=mode,
                    selected_mode="blocked",
                    reason_code="fixed_cardinality_semantic_binding_mismatch",
                    message=str(binding.get("message") or "OTPU binding failed."),
                    current_series_count=current_count,
                    contract_series_count=contract_count,
                    asset=exact_asset,
                    ok=False,
                ),
                None,
            )
        return (
            _style_execution_decision(
                product,
                requested_mode=mode,
                selected_mode="otpu",
                reason_code="auto_exact_fixed_binding_match",
                message="Current CSV exactly matches the fixed OTPU binding contract.",
                current_series_count=current_count,
                contract_series_count=contract_count,
                asset=exact_asset,
                fixed_binding_match=True,
            ),
            exact_asset,
        )

    source_pairs = [
        (x_col - 1, y_col - 1) for x_col, y_col in plot_pairs
    ]
    if not xps_non_in_situ_bi4f_scope:
        return (
            _style_execution_decision(
                product,
                requested_mode=mode,
                selected_mode="blocked",
                reason_code="xps_non_in_situ_bi4f_scope_mismatch",
                message=(
                    "The accepted XPS non-in-situ adaptive asset is reviewed for Bi 4f only."
                ),
                current_series_count=current_count,
                contract_series_count=contract_count,
                asset=adaptive_asset,
                ok=False,
            ),
            None,
        )
    source_validation = _strict_adaptive_source_validation(
        contract,
        headers,
        rows,
        source_pairs,
    )
    if not bool(source_validation.get("ok")):
        return (
            _style_execution_decision(
                product,
                requested_mode=mode,
                selected_mode="blocked",
                reason_code="cardinality_and_semantic_binding_mismatch",
                message=str(source_validation.get("message") or "CSV binding is invalid."),
                current_series_count=current_count,
                contract_series_count=contract_count,
                asset=exact_asset,
                ok=False,
            ),
            None,
        )
    complete, adaptive_error = _adaptive_asset_complete(get_adaptive_asset())
    if not complete:
        return (
            _style_execution_decision(
                product,
                requested_mode=mode,
                selected_mode="blocked",
                reason_code="cardinality_mismatch_without_accepted_adaptive_asset",
                message=adaptive_error,
                current_series_count=current_count,
                contract_series_count=contract_count,
                asset=exact_asset,
                ok=False,
            ),
            None,
        )
    return (
        _style_execution_decision(
            product,
            requested_mode=mode,
            selected_mode="oth-json",
            reason_code="auto_series_cardinality_mismatch_only",
            message=(
                "The current CSV is semantically valid and differs from the fixed OTPU "
                "contract only in series cardinality; accepted adaptive OTH+JSON was selected."
            ),
            current_series_count=current_count,
            contract_series_count=contract_count,
            asset=adaptive_asset,
        ),
        adaptive_asset,
    )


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
            style_decision, style_asset = _resolve_origin_style_execution_route(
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
                    "origin_processing": _style_execution_metadata(style_decision),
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
                result = _export_verified_graph_template_product_with_origin(
                    operations,
                    product,
                    style,
                    style_asset,
                    runtime_dir=runtime,
                )
                return _attach_style_execution_decision(result, style_decision)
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
                    _saved_theme_reference_policy(
                        style_asset,
                        style_decision,
                        asset_only=asset_only,
                    )
                )
                if product.product_key == "XRD" and str(style_decision.get("selected_mode")) == "oth-json":
                    project_reference_opju = getattr(style_asset, "template_opju_path", None)
                    project_reference_graph = str(getattr(style_asset, "graph_page", "") or "")
                    require_project_reference = bool(asset_only)
                result = _export_saved_format_theme_product_with_origin(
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
                return _attach_style_execution_decision(result, style_decision)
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
    plot_sequence = _apply_external_reference_plot_sequence(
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


def _export_verified_graph_template_product_with_origin(
    operations: object,
    product: ProductContext,
    style: ResolvedPlotStyle,
    style_asset: object,
    *,
    runtime_dir: Path,
) -> dict[str, object]:
    template_path = Path(str(getattr(style_asset, "runtime_asset_path", "") or ""))
    template_sha256 = str(getattr(style_asset, "runtime_asset_sha256", "") or "")
    if (
        product.product_key not in VERIFIED_GRAPH_TEMPLATE_PRODUCTS
        or str(getattr(style_asset, "runtime_asset_kind", "")) != "otpu"
        or not template_path.is_file()
        or template_path.suffix.casefold() != ".otpu"
    ):
        return {
            "ok": False,
            "message": "Verified graph-template export received an unsupported or missing runtime asset.",
        }
    if origin_style_file_sha256(template_path) != template_sha256:
        return {
            "ok": False,
            "message": "Verified graph-template asset hash changed before Origin execution.",
        }
    headers, rows = objects_io._read_processed_csv(product.processed_data)
    binding = _prepare_verified_otpu_binding(
        product,
        headers,
        rows,
        contract_path=getattr(style_asset, "binding_contract_path", None),
    )
    plan_payload = {
        "data_type": product.product_key,
        "status": "ready" if binding.get("ok") else "blocked",
        "mode": "verified_graph_template",
        "graph_page": binding.get("graph_page") or getattr(style_asset, "graph_page", ""),
        "style_package_path": _product_output_path(
            product.type_root.parent,
            template_path,
        ),
        "can_execute": bool(binding.get("ok")),
        "one_to_one_claim_allowed": False,
        "warnings": [] if binding.get("ok") else [binding.get("message")],
    }
    if not binding.get("ok"):
        return {
            "ok": False,
            "message": str(
                binding.get("message")
                or f"{product.product_key} OTPU binding is blocked."
            ),
            "template_format_plan": plan_payload,
            "template_binding": binding,
        }

    runtime = Path(runtime_dir)
    runtime_template = runtime / template_path.name
    runtime_origin = runtime / product.origin_file.name
    runtime_png = runtime / product.preview_png.name
    runtime_tif = runtime / product.figure_tif.name
    shutil.copy2(template_path, runtime_template)
    reference_style_path = getattr(style_asset, "style_snapshot_path", None)
    reference_style = objects_io._load_json_object(reference_style_path)
    if not isinstance(reference_style, dict) or reference_style.get("status") != "extracted":
        return {
            "ok": False,
            "message": (
                f"Verified {product.product_key} OTPU export requires its saved style snapshot."
            ),
            "template_format_plan": plan_payload,
        }
    reference_data_path = getattr(style_asset, "data_snapshot_path", None)
    reference_data = objects_io._load_json_object(reference_data_path)
    if product.product_key in {"Raman", "photocurrent", "Mott-Schottky", "UV-vis DRS", "Tauc", "XPS_in_situ", "XPS_non_in_situ"} and (
        not isinstance(reference_data, dict)
        or str(reference_data.get("status") or "") != "ready"
    ):
        return {
            "ok": False,
            "message": (
                f"Verified {product.product_key} OTPU export requires its saved data snapshot."
            ),
            "template_format_plan": plan_payload,
        }
    reference_axis_titles: dict[str, object] | None = None
    if product.product_key == "photocurrent":
        reference_axis_titles = spectroscopy_policies._validate_photocurrent_axis_titles(
            reference_style,
            headers,
        )
        if not reference_axis_titles.get("ok"):
            return {
                "ok": False,
                "message": str(reference_axis_titles["message"]),
                "template_format_plan": plan_payload,
                "photocurrent_axis_titles": reference_axis_titles,
            }
    runtime_theme: Path | None = None
    if product.product_key in {"EIS", "EPR", "PL", "photocurrent"}:
        theme_path = Path(str(getattr(style_asset, "format_theme_path", "") or ""))
        if not theme_path.is_file() or theme_path.suffix.casefold() != ".oth":
            return {
                "ok": False,
                "message": f"Verified {product.product_key} OTPU export requires its reviewed OTH asset.",
                "template_format_plan": plan_payload,
            }
        runtime_theme = runtime / theme_path.name
        shutil.copy2(theme_path, runtime_theme)
    runtime_reference = {
        "ok": True,
        "reference_kind": "validated_project_style_snapshot",
        "style_snapshot_path": _product_output_path(
            product.type_root.parent,
            Path(reference_style_path),
        ),
        "reference_opju_loaded": False,
        "used_as_product_base": False,
    }

    reset = operations.new_project()
    if not getattr(reset, "ok", False):
        return {
            "ok": False,
            "message": getattr(reset, "message", "Could not start a fresh Origin project."),
            "template_format_plan": plan_payload,
        }
    workbook = _populate_verified_otpu_workbook(
        operations,
        product,
        headers,
        rows,
        binding,
    )
    if not workbook.get("ok"):
        return {
            "ok": False,
            "message": str(
                workbook.get("message")
                or f"Processed {product.product_key} workbook preparation failed."
            ),
            "template_format_plan": plan_payload,
            "template_binding": binding,
        }
    # EPR writes through the shared Origin processor; XPS writes through
    # _write_processed_csv below.  Later readback must use the transformed data.
    if product.product_key == "EPR":
        invalidate_processed_table(product.processed_data)
    _validation_headers, validation_rows = objects_io._read_processed_csv(product.processed_data)
    book_name = str(workbook["book_name"])
    created = operations.create_graph_from_xy_pairs_template(
        str(binding["graph_page"]),
        runtime_template,
        book_name,
        list(binding["xy_ranges"]),
        plot_type=str(binding["plot_type"]),
        rescale=False,
        legend=False,
        group_plots=bool(binding.get("group_plots", False)),
        plot_format_contracts=list(binding.get("plot_format_contracts") or []),
    )
    if not getattr(created, "ok", False):
        return {
            "ok": False,
            "message": getattr(
                created,
                "message",
                f"Verified {product.product_key} OTPU plot failed.",
            ),
            "template_format_plan": plan_payload,
        }
    graph_name = str(created.payload.get("graph_name") or binding["graph_page"])
    page_mask_override = binding.get("page_mask_override")
    if page_mask_override is not None:
        mask_display = operations.run_labtalk(
            f'win -a "{quote_labtalk(graph_name)}"; page.mask={int(page_mask_override)};'
        )
        if not getattr(mask_display, "ok", False):
            return {
                "ok": False,
                "message": f"Verified {product.product_key} masked-point display policy failed.",
                "template_format_plan": plan_payload,
            }
    post_plot_style = _apply_verified_otpu_post_plot_style(
        operations,
        product,
        graph_name,
        reference_style,
        style,
        runtime_theme=runtime_theme,
        reference_data=reference_data,
    )
    if not post_plot_style.get("ok"):
        return {
            "ok": False,
            "message": str(
                post_plot_style.get("message")
                or f"Verified {product.product_key} detached style replay failed."
            ),
            "template_format_plan": plan_payload,
            "template_binding": binding,
            "post_plot_style": post_plot_style,
        }
    render_refresh = objects_io._refresh_graph_for_export(operations, graph_name)
    legend_layout = _origin_operations_mod.avoid_native_legend_overlap(operations, graph_name)
    if not getattr(legend_layout, "ok", False):
        return {
            "ok": False,
            "message": getattr(legend_layout, "message", "native legend layout failed"),
            "template_format_plan": plan_payload,
            "native_legend_layout": getattr(legend_layout, "payload", {}),
        }
    saved = operations.save_project(runtime_origin)
    if not getattr(saved, "ok", False) or not runtime_origin.is_file():
        return {
            "ok": False,
            "message": getattr(
                saved,
                "message",
                f"Verified {product.product_key} OPJU save failed.",
            ),
            "template_format_plan": plan_payload,
        }
    operations.new_project()
    reopened = operations.load_project(runtime_origin)
    if not getattr(reopened, "ok", False):
        return {
            "ok": False,
            "message": getattr(
                reopened,
                "message",
                f"Verified {product.product_key} OPJU reopen failed.",
            ),
            "template_format_plan": plan_payload,
        }
    pages_result = operations.list_worksheets()
    pages = getattr(pages_result, "payload", {}).get("pages", [])
    graph_pages = [
        str(page.get("name"))
        for page in pages
        if isinstance(page, dict) and page.get("type") == "graph"
    ]
    if graph_pages.count(graph_name) != 1:
        return {
            "ok": False,
            "message": (
                f"Saved {product.product_key} graph page {graph_name!r} was not uniquely "
                "present after reopen."
            ),
            "template_format_plan": plan_payload,
            "available_graph_pages": graph_pages,
        }
    product_snapshot = _origin_style_mimic_mod.read_graph_style_snapshot(
        operations,
        graph_name,
        source_label=product.origin_file.name,
        graph_pages=graph_pages,
        prefer_custom_rgb=product.product_key == "Mott-Schottky",
    )
    product_style = product_snapshot.to_dict()
    tauc_guide_cleanup_validation: dict[str, object] = {
        "ok": True,
        "status": "not_required",
    }
    if (
        product.product_key == "Tauc"
        and not bool(post_plot_style.get("reference_fit_guides_preserved"))
    ):
        tauc_guide_cleanup_validation = spectroscopy_policies._validate_tauc_reference_guides_removed(
            operations,
            graph_name,
            product_style,
        )
        if not tauc_guide_cleanup_validation.get("ok"):
            return {
                "ok": False,
                "message": "Changed-data Tauc reference guides remained after save/reopen.",
                "template_format_plan": plan_payload,
                "product_style": product_style,
                "tauc_guide_cleanup_validation": tauc_guide_cleanup_validation,
            }
    product_axis_titles: dict[str, object] | None = None
    if product.product_key == "photocurrent":
        product_axis_titles = spectroscopy_policies._validate_photocurrent_axis_titles(
            product_style,
            headers,
        )
        if not product_axis_titles.get("ok"):
            return {
                "ok": False,
                "message": str(product_axis_titles["message"]),
                "template_format_plan": plan_payload,
                "photocurrent_axis_titles": product_axis_titles,
            }
    strict_readback = _strict_style_readback(product_style)
    conformance = _origin_conformance_mod.compare_style_snapshots(
        _conformance_mod._verified_otpu_conformance_reference(product.product_key, reference_style, product_style),
        product_snapshot,
        required_line_width_pt=_conformance_mod._verified_otpu_required_line_width_pt(
            product.product_key,
            style,
        ),
        require_axis_title_bold=_conformance_mod._verified_otpu_axis_title_bold_policy(
            product.product_key,
            reference_style,
        ),
    ).to_dict()
    conformance["reference_source"] = runtime_reference["reference_kind"]
    if (
        product.product_key in {"Raman", "Mott-Schottky", "UV-vis DRS", "Tauc", "XPS_in_situ", "XPS_non_in_situ"}
        and str(conformance.get("status") or "").casefold() == "fail"
    ):
        return {
            "ok": False,
            "message": (
                f"Verified {product.product_key} style conformance failed after save/reopen."
            ),
            "template_format_plan": plan_payload,
            "conformance": conformance,
            "product_style": product_style,
        }
    current_data_snapshot = _origin_style_assets_mod.read_graph_data_snapshot(
        operations,
        graph_name,
        source_label=product.origin_file.name,
    )
    current_data_validation = _template_numeric_mod._validate_verified_current_data(
        product.product_key,
        validation_rows,
        list(binding["xy_ranges"]),
        current_data_snapshot,
    )
    if not current_data_validation.get("ok"):
        return {
            "ok": False,
            "message": str(
                current_data_validation.get("message")
                or f"Reopened {product.product_key} graph data did not match the processed CSV."
            ),
            "template_format_plan": plan_payload,
            "current_data_validation": current_data_validation,
        }
    raman_plot_style_validation = (
        _validate_raman_reopened_plot_styles(reference_data, current_data_snapshot)
        if product.product_key == "Raman"
        else {"ok": True, "status": "not_required"}
    )
    if not raman_plot_style_validation.get("ok"):
        return {
            "ok": False,
            "message": str(
                raman_plot_style_validation.get("message")
                or "Reopened Raman per-layer plot styles differ from the reviewed snapshot."
            ),
            "template_format_plan": plan_payload,
            "raman_plot_style_validation": raman_plot_style_validation,
        }
    xps_plot_style_validation = (
        _validate_xps_in_situ_reopened_plot_styles(reference_data, current_data_snapshot)
        if product.product_key == "XPS_in_situ"
        else _validate_xps_non_in_situ_reopened_plot_styles(
            reference_data,
            current_data_snapshot,
        )
        if product.product_key == "XPS_non_in_situ"
        else {"ok": True, "status": "not_required"}
    )
    if not xps_plot_style_validation.get("ok"):
        return {
            "ok": False,
            "message": str(
                xps_plot_style_validation.get("message")
                or "Reopened XPS plot styles differ from the reviewed snapshot."
            ),
            "template_format_plan": plan_payload,
            "xps_plot_style_validation": xps_plot_style_validation,
        }
    png = operations.export_graph(graph_name, runtime_png, "png", dpi=style.export_dpi)
    tif = _template_product_builder_mod._export_native_tif_with_physical_validation(
        operations,
        graph_name,
        runtime_tif,
        dpi=style.export_dpi,
    )
    metadata_warning = (
        objects_io._strip_raster_metadata(runtime_png, dpi=style.export_dpi)
        if runtime_png.exists()
        else ""
    )
    if (
        not getattr(png, "ok", False)
        or not bool(tif.get("ok"))
        or any(
            not path.is_file() or path.stat().st_size == 0
            for path in (runtime_origin, runtime_png, runtime_tif)
        )
    ):
        return {
            "ok": False,
            "message": f"Verified {product.product_key} Origin artifact export failed.",
            "template_format_plan": plan_payload,
            "tif_resolution_evidence": tif.get("evidence", {}),
        }
    if file_sha256(template_path) != template_sha256:
        return {
            "ok": False,
            "message": (
                f"Verified {product.product_key} OTPU source changed during Origin execution."
            ),
            "template_format_plan": plan_payload,
        }
    operations.new_project()
    _copy_runtime_artifact(runtime_origin, product.origin_file)
    _copy_runtime_artifact(runtime_png, product.preview_png)
    _copy_runtime_artifact(runtime_tif, product.figure_tif)
    return {
        "ok": True,
        "message": (
            f"Origin verified-OTPU {product.product_key} export succeeded without loading "
            "a reference OPJU."
        ),
        "template_format_plan": plan_payload,
        "origin_processing": {
            "required": True,
            "applied": True,
            "method": "fresh_graph_verified_otpu_explicit_xy",
            "processing_location": "Origin fresh project with verified project-local OTPU and explicit current-data X/Y ranges",
            "style_contract": _conformance_mod._verified_otpu_style_contract(product.product_key),
            "runtime_asset_kind": "otpu",
            "runtime_asset_path": _product_output_path(
                product.type_root.parent,
                template_path,
            ),
            "runtime_asset_sha256": template_sha256,
            "graph_page": graph_name,
            "neutral_runtime": True,
            "reference_opju_used_as_product_base": False,
            "reference_opju_loaded": False,
            "current_data_validation": current_data_validation,
            "raman_plot_style_validation": raman_plot_style_validation,
            "xps_plot_style_validation": xps_plot_style_validation,
            "template_binding": binding,
            "workbook_preparation": workbook,
            "post_plot_style": post_plot_style,
            "tauc_guide_cleanup_validation": tauc_guide_cleanup_validation,
            "photocurrent_axis_titles": product_axis_titles,
            "render_refresh": render_refresh,
            "raster_metadata_stripped": not bool(metadata_warning),
            "metadata_warnings": [metadata_warning] if metadata_warning else [],
            "tif_resolution_evidence": tif.get("evidence", {}),
        },
        "external_reference_preview": runtime_reference,
        "exemplar_style": reference_style,
        "product_style": product_style,
        "strict_style_readback": strict_readback,
        "conformance": conformance,
        "current_data_snapshot": current_data_snapshot,
        "current_data_validation": current_data_validation,
        "raman_plot_style_validation": raman_plot_style_validation,
        "xps_plot_style_validation": xps_plot_style_validation,
        "reopened_graph": graph_name,
        "tif_resolution_evidence": tif.get("evidence", {}),
        "line_width_policy_pt": _conformance_mod._verified_otpu_required_line_width_pt(
            product.product_key,
            style,
        ),
        "axis_title_bold_policy": _conformance_mod._verified_otpu_axis_title_bold_policy(
            product.product_key,
            reference_style,
        ),
        "photocurrent_axis_titles": product_axis_titles,
        "xps_component_fill": {
            "required": product.product_key in {"XPS_in_situ", "XPS_non_in_situ"},
            "applied": product.product_key in {"XPS_in_situ", "XPS_non_in_situ"} and bool(xps_plot_style_validation.get("ok")),
            "method": (
                "verified_otpu_native_component_fill_with_shared_background_helpers"
                if product.product_key in {"XPS_in_situ", "XPS_non_in_situ"}
                else "not_required"
            ),
        },
    }


def _prepare_verified_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    cache = current_template_inputs()
    cache_key = (id(product), str(contract_path or ""))
    if cache is not None and cache_key in cache.bindings:
        return cache.bindings[cache_key]
    preparers = {
        "BET": _prepare_verified_bet_otpu_binding,
        "EIS": _prepare_verified_eis_otpu_binding,
        "EPR": _prepare_verified_epr_otpu_binding,
        "Raman": _prepare_verified_raman_otpu_binding,
        "PL": _prepare_verified_pl_otpu_binding,
        "photocurrent": _prepare_verified_photocurrent_otpu_binding,
        "FTIR": _prepare_verified_ftir_otpu_binding,
        "Mott-Schottky": _prepare_verified_mott_otpu_binding,
        "UV-vis DRS": _prepare_verified_uvvis_otpu_binding,
        "Tauc": _prepare_verified_uvvis_otpu_binding,
        "XPS_in_situ": _prepare_verified_xps_in_situ_otpu_binding,
        "XPS_non_in_situ": _prepare_verified_xps_non_in_situ_otpu_binding,
    }
    prepare = preparers.get(product.product_key)
    if prepare is None:
        return {
            "ok": False,
            "message": (
                f"Verified OTPU runtime dispatch is not implemented for {product.product_key}."
            ),
        }
    result = prepare(
        product,
        headers,
        rows,
        contract_path=contract_path,
    )
    if cache is not None:
        cache.bindings[cache_key] = result
    return result


def _prepare_verified_xps_in_situ_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    if product.product_key != "XPS_in_situ":
        return {
            "ok": False,
            "message": "Verified XPS in-situ binding received a different product type.",
        }
    contracts = load_template_binding_contracts(contract_path)
    contract = contracts.get("xps_in_situ")
    if contract is None or not contract.ready:
        return {
            "ok": False,
            "message": "The reviewed XPS in-situ template binding contract is unavailable.",
        }
    source_schema = dict(contract.source_schema)
    expected_indices = list(range(24))
    if (
        str(source_schema.get("layout") or "")
        != "three_sample_independent_x_with_seven_roles"
        or str(source_schema.get("x_header_suffix") or "") != "_binding_energy_eV"
        or source_schema.get("source_csv_indices") != expected_indices
        or str(source_schema.get("worksheet_layout") or "")
        != "three_workbooks_shared_x_six_destination_columns"
        or list(source_schema.get("reviewed_vertical_offsets") or [])
        != list(XPS_IN_SITU_REVIEWED_VERTICAL_OFFSETS)
        or str(source_schema.get("component_order") or "")
        != "higher_binding_energy_peak_first"
        or bool(source_schema.get("group_plots", True))
    ):
        return {
            "ok": False,
            "message": "XPS in-situ contract must use the reviewed 24-column independent-X, three-workbook layout.",
        }
    if len(headers) != 24:
        return {
            "ok": False,
            "message": "XPS in-situ processed CSV must contain three sample-local binding-energy columns plus 21 fitted-role columns.",
        }
    if re.search(
        r"\bBi\s*4f\b",
        str(product.graph_title),
        re.IGNORECASE,
    ) is None:
        return {
            "ok": False,
            "message": "The reviewed Bi 4f fixed template cannot be used for a non-Bi XPS region.",
        }

    sample_identities: list[str] = []
    for sample_index in range(3):
        x_index = sample_index * 8
        first = x_index + 1
        x_header = str(headers[x_index]).strip()
        x_suffix = "_binding_energy_eV"
        if not x_header.casefold().endswith(x_suffix.casefold()):
            return {
                "ok": False,
                "message": f"XPS in-situ sample group {sample_index + 1} lacks its sample-local binding-energy column.",
            }
        x_identity = x_header[: -len(x_suffix)]
        identities: list[str] = []
        for header, suffix in zip(
            headers[first : first + 7],
            VERIFIED_XPS_IN_SITU_ROLE_SUFFIXES,
        ):
            text = str(header).strip()
            if not text.casefold().endswith(suffix.casefold()):
                return {
                    "ok": False,
                    "message": (
                        f"XPS in-situ sample group {sample_index + 1} does not follow the reviewed "
                        f"seven-role order at {text!r}; expected suffix {suffix!r}."
                    ),
                }
            identities.append(text[: -len(suffix)])
        if (
            not x_identity
            or any(not identity for identity in identities)
            or {identity.casefold() for identity in identities} != {x_identity.casefold()}
        ):
            return {
                "ok": False,
                "message": f"XPS in-situ sample group {sample_index + 1} mixes different sample identities.",
            }
        sample_identities.append(x_identity)
    if len({identity.casefold() for identity in sample_identities}) != 3:
        return {
            "ok": False,
            "message": "XPS in-situ requires three nonempty unique current sample identities.",
        }

    contracted_plots = sorted(
        contract.plots,
        key=lambda plot: (plot.layer_index, plot.plot_index),
    )
    expected_datasets = [
        (f"{book_name}_A", f"{book_name}_{chr(64 + y_col)}")
        for book_name in VERIFIED_XPS_IN_SITU_BOOKS
        for y_col in VERIFIED_XPS_IN_SITU_DESTINATION_Y_COLUMNS
    ]
    actual_datasets = [
        (str(plot.x_dataset), str(plot.y_dataset)) for plot in contracted_plots
    ]
    if (
        len(contracted_plots) != 21
        or contract.source_series_count != 21
        or any(plot.layer_index != 1 for plot in contracted_plots)
        or [plot.plot_index for plot in contracted_plots] != list(range(1, 22))
        or [plot.source_series_index for plot in contracted_plots] != list(range(1, 22))
        or actual_datasets != expected_datasets
    ):
        return {
            "ok": False,
            "message": "XPS in-situ contract must contain the reviewed ordered Book2/Book3/Book4 21-plot topology.",
        }

    bounds_by_sample: list[tuple[int, int]] = []
    for sample_index in range(3):
        x_index = sample_index * 8
        first = x_index + 1
        group_bounds: list[tuple[int, int]] = []
        for source_y_index in range(first, first + 7):
            bounds = _paired_numeric_row_bounds(rows, x_index, source_y_index)
            if bounds is None:
                return {
                    "ok": False,
                    "message": (
                        f"XPS in-situ sample group {sample_index + 1} role column "
                        f"{source_y_index + 1} must contain one contiguous finite sample-local X/Y run."
                    ),
                }
            group_bounds.append(bounds)
        if len(set(group_bounds)) != 1:
            return {
                "ok": False,
                "message": f"XPS in-situ sample group {sample_index + 1} fitted roles do not share row bounds.",
            }
        bounds_by_sample.append(group_bounds[0])

    for sample_index in range(3):
        first = sample_index * 8 + 1
        row_from, row_to = bounds_by_sample[sample_index]
        shared_background_columns = (first + 2, first + 4, first + 5)
        for row_index in range(row_from - 1, row_to):
            values = [
                _finite_numeric_value(rows[row_index][column_index])
                for column_index in shared_background_columns
            ]
            if any(value is None for value in values) or len(set(values)) != 1:
                return {
                    "ok": False,
                    "message": (
                        f"XPS in-situ sample group {sample_index + 1} requires component baselines "
                        "and background to be the same supplied curve before sharing destination column E."
                    ),
                }

    runtime_sources_by_sample: list[list[int]] = []
    for sample_index in range(3):
        x_index = sample_index * 8
        first = x_index + 1
        row_from, row_to = bounds_by_sample[sample_index]
        component_order = xps_policies._xps_in_situ_component_source_order(
            rows,
            x_index,
            first + 1,
            first + 3,
            row_from=row_from,
            row_to=row_to,
        )
        if component_order is None:
            return {
                "ok": False,
                "message": (
                    f"XPS in-situ sample group {sample_index + 1} component peak order is ambiguous; "
                    "the fixed Bi 4f template requires distinct higher/lower-binding-energy components."
                ),
            }
        high_binding_component, low_binding_component = component_order
        runtime_sources_by_sample.append(
            [
                first,
                high_binding_component,
                first + 2,
                low_binding_component,
                first + 4,
                first + 5,
                first + 6,
            ]
        )

    xy_ranges: list[dict[str, object]] = []
    for flat_index, (plot, y_col, source_y_index) in enumerate(zip(
        contracted_plots,
        VERIFIED_XPS_IN_SITU_DESTINATION_Y_COLUMNS * 3,
        (source for sources in runtime_sources_by_sample for source in sources),
    )):
        sample_index = flat_index // 7
        book_name = VERIFIED_XPS_IN_SITU_BOOKS[sample_index]
        x_index = sample_index * 8
        row_from, row_to = bounds_by_sample[sample_index]
        xy_ranges.append(
            {
                "book_name": book_name,
                "sheet_index": 1,
                "layer_index": 1,
                "x_col": 1,
                "y_col": y_col,
                "row_from": row_from,
                "row_to": row_to,
                "source_x_index": x_index,
                "source_y_index": source_y_index,
            }
        )
    workbooks = []
    for sample_index, book_name in enumerate(VERIFIED_XPS_IN_SITU_BOOKS):
        x_index = sample_index * 8
        first = x_index + 1
        high_binding_component = runtime_sources_by_sample[sample_index][1]
        low_binding_component = runtime_sources_by_sample[sample_index][3]
        workbooks.append(
            {
                "book_name": book_name,
                "sheet_name": "Sheet1",
                "sample_identity": sample_identities[sample_index],
                "source_indices": [
                    x_index,
                    first,
                    high_binding_component,
                    low_binding_component,
                    first + 5,
                    first + 6,
                ],
                "normalization_source_index": first,
                "reviewed_vertical_offset": XPS_IN_SITU_REVIEWED_VERTICAL_OFFSETS[sample_index],
            }
        )
    return {
        "ok": True,
        "message": "Processed XPS in-situ columns match the reviewed 21-role OTPU binding contract.",
        "graph_page": contract.graph_page,
        "book_name": VERIFIED_XPS_IN_SITU_BOOKS[0],
        "plot_type": "line",
        "group_plots": False,
        "xy_ranges": xy_ranges,
        "workbooks": workbooks,
        "sample_identities": sample_identities,
        "source_binding": {
            "ok": True,
            "status": "ready",
            "layout": "three_sample_independent_x_with_seven_roles",
            "source_series_count": 21,
            "row_bounds_by_sample": [list(value) for value in bounds_by_sample],
        },
        "contract": contract.to_dict(),
    }


def _prepare_verified_xps_non_in_situ_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    if product.product_key != "XPS_non_in_situ":
        return {
            "ok": False,
            "message": "Verified XPS non-in-situ binding received a different product type.",
        }
    contracts = load_template_binding_contracts(contract_path)
    contract = contracts.get("xps_non_in_situ")
    if contract is None or not contract.ready:
        return {
            "ok": False,
            "message": "The reviewed XPS non-in-situ template binding contract is unavailable.",
        }
    source_schema = dict(contract.source_schema)
    raw_plot_formats = source_schema.get("plot_format_contracts")
    plot_format_contracts = (
        [dict(value) for value in raw_plot_formats if isinstance(value, dict)]
        if isinstance(raw_plot_formats, list)
        else []
    )
    if (
        str(source_schema.get("status") or "") != "ready"
        or str(source_schema.get("layout") or "")
        != "two_sample_shared_x_with_nine_roles"
        or str(source_schema.get("x_header") or "") != "binding_energy_eV"
        or str(source_schema.get("region_scope") or "") != "Bi 4f only"
        or source_schema.get("source_csv_indices") != list(range(19))
        or str(source_schema.get("worksheet_layout") or "")
        != "one_workbook_shared_x_eighteen_destination_columns"
        or list(source_schema.get("reviewed_vertical_offsets") or [])
        != list(VERIFIED_XPS_NON_IN_SITU_VERTICAL_OFFSETS)
        or str(source_schema.get("component_order") or "")
        != "source_workbook_order"
        or str(source_schema.get("plot_type") or "") != "line"
        or bool(source_schema.get("group_plots", True))
        or len(plot_format_contracts) != 18
    ):
        return {
            "ok": False,
            "message": "XPS non-in-situ contract must use the reviewed shared-X 19-column/18-plot layout.",
        }
    expected_fill_above = [
        30972633,
        1,
        1,
        25540850,
        1,
        1,
        1,
        1,
        1,
    ] * 2
    if any(
        int(value.get("layer_index", 0)) != 1
        or int(value.get("plot_index", 0)) != plot_index
        or int(value.get("fill_above_color", -1)) != expected_fill_above[plot_index - 1]
        for plot_index, value in enumerate(plot_format_contracts, start=1)
    ):
        return {
            "ok": False,
            "message": "XPS non-in-situ contract lacks the reviewed persistent component-fill colour sequence.",
        }
    if len(headers) != 19:
        return {
            "ok": False,
            "message": "XPS non-in-situ fixed OTPU requires shared X plus two complete nine-role sample groups.",
        }
    if re.search(
        r"\bBi\s*4f\b",
        str(product.graph_title),
        re.IGNORECASE,
    ) is None:
        return {
            "ok": False,
            "message": "The reviewed Bi 4f fixed template cannot be used for a non-Bi XPS region.",
        }
    source_pairs = [(0, source_y_index) for source_y_index in range(1, 19)]
    source_validation = _strict_adaptive_source_validation(
        contract,
        headers,
        rows,
        source_pairs,
    )
    if not source_validation.get("ok"):
        return {
            "ok": False,
            "message": str(
                source_validation.get("message")
                or "XPS non-in-situ fixed source binding is invalid."
            ),
            "source_binding": source_validation,
        }
    sample_identities = [
        str(headers[1 + sample_index * 9])[
            : -len(VERIFIED_XPS_NON_IN_SITU_ROLE_SUFFIXES[0])
        ]
        for sample_index in range(2)
    ]
    contracted_plots = sorted(
        contract.plots,
        key=lambda plot: (plot.layer_index, plot.plot_index),
    )
    expected_datasets = [
        ("Book2_A", f"Book2_{chr(64 + y_col)}")
        for y_col in VERIFIED_XPS_NON_IN_SITU_DESTINATION_Y_COLUMNS
    ]
    if (
        len(contracted_plots) != 18
        or contract.source_series_count != 18
        or any(plot.layer_index != 1 for plot in contracted_plots)
        or [plot.plot_index for plot in contracted_plots] != list(range(1, 19))
        or [plot.source_series_index for plot in contracted_plots]
        != list(range(1, 19))
        or [
            (str(plot.x_dataset), str(plot.y_dataset))
            for plot in contracted_plots
        ]
        != expected_datasets
    ):
        return {
            "ok": False,
            "message": "XPS non-in-situ contract must contain the reviewed ordered Book2 A/S 18-plot topology.",
        }
    bounds = [
        _paired_numeric_row_bounds(rows, 0, source_y_index)
        for source_y_index in range(1, 19)
    ]
    finite_bounds = [value for value in bounds if value is not None]
    if len(finite_bounds) != 18 or len(set(finite_bounds)) != 1:
        return {
            "ok": False,
            "message": "XPS non-in-situ fixed curves must share one contiguous finite row range.",
        }
    row_from, row_to = finite_bounds[0]
    xy_ranges = [
        {
            "book_name": "Book2",
            "sheet_index": 1,
            "layer_index": 1,
            "x_col": 1,
            "y_col": y_col,
            "row_from": row_from,
            "row_to": row_to,
            "source_x_index": 0,
            "source_y_index": source_y_index,
        }
        for y_col, source_y_index in zip(
            VERIFIED_XPS_NON_IN_SITU_DESTINATION_Y_COLUMNS,
            range(1, 19),
        )
    ]
    return {
        "ok": True,
        "message": "Processed XPS non-in-situ columns match the reviewed 18-role OTPU binding contract.",
        "graph_page": contract.graph_page,
        "book_name": "Book2",
        "plot_type": "line",
        "group_plots": False,
        "plot_format_contracts": plot_format_contracts,
        "xy_ranges": xy_ranges,
        "sample_identities": sample_identities,
        "source_binding": source_validation,
        "contract": contract.to_dict(),
    }


def _prepare_verified_bet_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    if product.product_key != "BET":
        return {
            "ok": False,
            "message": "Verified OTPU runtime dispatch is currently enabled only for BET.",
        }
    contracts = load_template_binding_contracts(contract_path)
    contract = contracts.get("bet")
    if contract is None or not contract.ready:
        return {
            "ok": False,
            "message": "The reviewed BET template binding contract is unavailable.",
        }
    source_pairs = objects_io._processed_csv_template_source_pairs(product, headers)
    source_validation = validate_template_source_bindings(
        contract,
        headers,
        source_pairs,
    )
    if not bool(source_validation.get("ok")):
        return {
            "ok": False,
            "message": str(
                source_validation.get("message")
                or "Processed BET source binding validation failed."
            ),
            "source_binding": source_validation,
            "contract": contract.to_dict(),
        }
    contracted_plots = sorted(
        contract.plots,
        key=lambda plot: (plot.layer_index, plot.plot_index),
    )
    if any(plot.layer_index != 1 for plot in contracted_plots):
        return {
            "ok": False,
            "message": "Verified BET OTPU requires all contracted plots in layer 1.",
            "contract": contract.to_dict(),
        }

    xy_ranges: list[dict[str, int]] = []
    metadata_by_column: dict[int, dict[str, object]] = {}
    legend_entries = [str(value).strip() for value in product.legend_entries]
    source_schema = dict(contract.source_schema)
    x_suffix = str(source_schema.get("x_header_suffix") or "")
    for plot in contracted_plots:
        source_index = plot.source_series_index - 1
        x_index, y_index = source_pairs[source_index]
        row_bounds = _paired_numeric_row_bounds(rows, x_index, y_index)
        if row_bounds is None:
            return {
                "ok": False,
                "message": (
                    f"BET source series {plot.source_series_index} has no paired numeric X/Y rows."
                ),
                "source_binding": source_validation,
                "contract": contract.to_dict(),
            }
        row_from, row_to = row_bounds
        xy_ranges.append(
            {
                "x_col": x_index + 1,
                "y_col": y_index + 1,
                "row_from": row_from,
                "row_to": row_to,
            }
        )
        role_is_desorption = "desorption" in plot.semantic_role.casefold()
        x_long_name = (
            "Relative Pressure (P/Po)"
            if plot.plot_index <= 2
            else f"Relative Pressure ({'Desorption' if role_is_desorption else 'Adsorption'})"
        )
        metadata_by_column[x_index + 1] = {
            "column_index": x_index + 1,
            "long_name": x_long_name,
            "unit": "" if plot.plot_index <= 2 else "P/P0",
            "comment": "",
            "type": 4,
        }
        if plot.plot_index == 1:
            y_long_name = "Quantity Adsorbed"
        elif plot.plot_index == 2:
            y_long_name = "Quantity Desorption"
        else:
            fallback = str(headers[y_index])
            if x_suffix and fallback.endswith(str(source_schema.get("y_header_suffix") or "")):
                fallback = fallback[: -len(str(source_schema.get("y_header_suffix") or ""))]
            label = (
                legend_entries[source_index]
                if source_index < len(legend_entries) and legend_entries[source_index]
                else fallback.replace("_", " ").strip()
            )
            y_long_name = origin_bold_text(
                spectroscopy_policies._bet_template_legend_label(
                    label or f"Series {plot.source_series_index}",
                    is_desorption=role_is_desorption,
                )
            )
        metadata_by_column[y_index + 1] = {
            "column_index": y_index + 1,
            "long_name": y_long_name,
            "unit": "cm3/g STP",
            "comment": "",
            "type": 1,
        }
    return {
        "ok": True,
        "message": "Processed BET columns match the reviewed OTPU binding contract.",
        "graph_page": contract.graph_page,
        "book_name": "Isotherm",
        "plot_type": "line+symbol",
        "group_plots": False,
        "xy_ranges": xy_ranges,
        "column_metadata": [
            metadata_by_column[index] for index in sorted(metadata_by_column)
        ],
        "source_pairs": [list(pair) for pair in source_pairs],
        "source_binding": source_validation,
        "contract": contract.to_dict(),
    }


def _prepare_verified_eis_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    if product.product_key != "EIS":
        return {"ok": False, "message": "Verified EIS binding received a non-EIS product."}
    contracts = load_template_binding_contracts(contract_path)
    contract = contracts.get("eis")
    if contract is None or not contract.ready:
        return {"ok": False, "message": "The reviewed EIS binding contract is unavailable."}
    source_pairs = objects_io._processed_csv_template_source_pairs(product, headers)
    source_validation = validate_template_source_bindings(
        contract,
        headers,
        source_pairs,
    )
    if not bool(source_validation.get("ok")):
        return {
            "ok": False,
            "message": str(
                source_validation.get("message")
                or "Processed EIS source binding validation failed."
            ),
            "source_binding": source_validation,
        }
    contracted_plots = sorted(
        contract.plots,
        key=lambda plot: (plot.layer_index, plot.plot_index),
    )
    if (
        len(contracted_plots) != 8
        or any(plot.layer_index != 1 for plot in contracted_plots)
        or [plot.plot_index for plot in contracted_plots] != list(range(1, 9))
        or [plot.source_series_index for plot in contracted_plots] != list(range(1, 9))
    ):
        return {"ok": False, "message": "EIS contract must contain eight ordered layer-1 plots."}
    source_schema = dict(contract.source_schema)
    if (
        str(source_schema.get("worksheet_layout") or "")
        != "one_source_series_per_sheet"
        or bool(source_schema.get("group_plots", True))
    ):
        return {"ok": False, "message": "EIS contract must use eight ungrouped worksheets."}

    legend_entries = [str(value).strip() for value in product.legend_entries]
    visible_indices = REVIEWED_TEMPLATE_VISIBLE_PLOTS["EIS"]
    if len(legend_entries) == len(visible_indices):
        visible_legend_entries = legend_entries
    elif len(legend_entries) >= max(visible_indices):
        visible_legend_entries = [legend_entries[index - 1] for index in visible_indices]
    else:
        return {"ok": False, "message": "EIS requires current legend labels for slots 3-5."}
    if (
        any(not value for value in visible_legend_entries)
        or len({value.casefold() for value in visible_legend_entries})
        != len(visible_legend_entries)
    ):
        return {"ok": False, "message": "EIS slot-3-to-5 legend labels must be nonempty and unique."}

    xy_ranges: list[dict[str, int]] = []
    sheets: list[dict[str, object]] = []
    for plot in contracted_plots:
        source_index = plot.source_series_index - 1
        x_index, y_index = source_pairs[source_index]
        source_bounds = _paired_numeric_row_bounds(rows, x_index, y_index)
        if source_bounds is None:
            return {
                "ok": False,
                "message": (
                    f"EIS source series {plot.source_series_index} must contain one "
                    "contiguous run of finite X/Y rows."
                ),
            }
        source_row_from, source_row_to = source_bounds
        row_count = source_row_to - source_row_from + 1
        xy_ranges.append(
            {
                "x_col": 5,
                "y_col": 7,
                "row_from": 1,
                "row_to": row_count,
                "sheet_index": plot.source_series_index,
                "source_x_index": x_index,
                "source_y_index": y_index,
                "source_row_from": source_row_from,
                "source_row_to": source_row_to,
            }
        )
        sheets.append({
            "sheet_index": plot.source_series_index,
            "source_x_index": x_index,
            "source_y_index": y_index,
            "source_row_from": source_row_from,
            "source_row_to": source_row_to,
        })
    return {
        "ok": True,
        "message": "Processed EIS columns match the reviewed OTPU binding contract.",
        "graph_page": contract.graph_page,
        "book_name": "Book1",
        "plot_type": str(source_schema.get("plot_type") or "scatter"),
        "group_plots": False,
        "xy_ranges": xy_ranges,
        "sheets": sheets,
        "visible_plot_indices": list(visible_indices),
        "visible_legend_entries": visible_legend_entries,
        "source_pairs": [list(pair) for pair in source_pairs],
        "source_binding": source_validation,
        "contract": contract.to_dict(),
    }


def _prepare_verified_epr_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    if product.product_key != "EPR":
        return {"ok": False, "message": "Verified EPR binding received a non-EPR product."}
    contracts = load_template_binding_contracts(contract_path)
    contract = contracts.get("epr")
    if contract is None or not contract.ready:
        return {"ok": False, "message": "The reviewed EPR template binding contract is unavailable."}
    source_schema = dict(contract.source_schema)
    if (
        str(source_schema.get("layout") or "") != "shared_x_y_columns"
        or bool(source_schema.get("group_plots", True))
    ):
        return {
            "ok": False,
            "message": "EPR contract must use one shared-X worksheet with ungrouped plots.",
        }
    expected_indices = [0, 1, 2, 3]
    contract_indices = source_schema.get("source_csv_indices", expected_indices)
    if not isinstance(contract_indices, list) or contract_indices != expected_indices:
        return {
            "ok": False,
            "message": "EPR contract must bind processed CSV columns 0/1,2,3.",
        }
    contracted_plots = sorted(
        contract.plots,
        key=lambda plot: (plot.layer_index, plot.plot_index),
    )
    if (
        len(contracted_plots) != 3
        or contract.source_series_count != 3
        or any(plot.layer_index != 1 for plot in contracted_plots)
        or [plot.plot_index for plot in contracted_plots] != [1, 2, 3]
        or [plot.source_series_index for plot in contracted_plots] != [1, 2, 3]
    ):
        return {"ok": False, "message": "EPR contract must contain three ordered layer-1 plots."}
    if len(headers) != 4 or any(not str(value).strip() for value in headers):
        return {
            "ok": False,
            "message": "EPR processed CSV must contain exactly one X column and three Y columns.",
        }
    if str(headers[0]).strip().casefold() != "magnetic_field":
        return {"ok": False, "message": "EPR shared X column must be magnetic_field."}
    legend_entries = [str(value).strip() for value in product.legend_entries]
    if (
        len(legend_entries) != 3
        or any(not value for value in legend_entries)
        or len({value.casefold() for value in legend_entries}) != 3
    ):
        return {"ok": False, "message": "EPR requires three nonempty unique current labels."}

    xy_ranges: list[dict[str, int]] = []
    source_bindings: list[dict[str, object]] = []
    expected_bounds: tuple[int, int] | None = None
    for plot in contracted_plots:
        source_y_index = plot.source_series_index
        bounds = _paired_numeric_row_bounds(rows, 0, source_y_index)
        if bounds is None:
            return {
                "ok": False,
                "message": f"EPR source trace {plot.source_series_index} must contain one contiguous finite X/Y run.",
            }
        if expected_bounds is None:
            expected_bounds = bounds
        elif bounds != expected_bounds:
            return {"ok": False, "message": "EPR shared-X traces must have identical finite row bounds."}
        row_from, row_to = bounds
        xy_ranges.append(
            {
                "x_col": 1,
                "y_col": 10 + plot.source_series_index,
                "row_from": row_from,
                "row_to": row_to,
                "source_x_index": 0,
                "source_y_index": source_y_index,
                "source_row_from": row_from,
                "source_row_to": row_to,
            }
        )
        source_bindings.append(
            {
                "source_series_index": plot.source_series_index,
                "source_x_column_index": 0,
                "source_y_column_index": source_y_index,
                "source_x_header": str(headers[0]),
                "source_y_header": str(headers[source_y_index]),
            }
        )
    return {
        "ok": True,
        "message": "Processed EPR shared-X columns match the reviewed OTPU binding contract.",
        "graph_page": contract.graph_page,
        "book_name": "EPR",
        "plot_type": str(source_schema.get("plot_type") or "line"),
        "group_plots": False,
        "xy_ranges": xy_ranges,
        "source_binding": {
            "ok": True,
            "status": "ready",
            "layout": "shared_x_y_columns",
            "source_bindings": source_bindings,
        },
        "contract": contract.to_dict(),
    }


def _prepare_verified_pl_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    if product.product_key != "PL":
        return {"ok": False, "message": "Verified PL binding received a non-PL product."}
    contracts = load_template_binding_contracts(contract_path)
    contract = contracts.get("pl")
    if contract is None or not contract.ready:
        return {"ok": False, "message": "The reviewed PL template binding contract is unavailable."}
    source_schema = dict(contract.source_schema)
    if (
        str(source_schema.get("layout") or "") != "shared_x_y_columns"
        or bool(source_schema.get("group_plots", True))
        or source_schema.get("source_csv_indices", [0, 1, 2, 3]) != [0, 1, 2, 3]
    ):
        return {
            "ok": False,
            "message": "PL contract must use CSV columns 0/1,2,3 on one ungrouped shared-X worksheet.",
        }
    contracted_plots = sorted(
        contract.plots,
        key=lambda plot: (plot.layer_index, plot.plot_index),
    )
    expected_datasets = [("A", "B"), ("A", "D"), ("A", "F")]
    actual_datasets = [
        (
            str(plot.x_dataset).rsplit("_", 1)[-1].upper(),
            str(plot.y_dataset).rsplit("_", 1)[-1].upper(),
        )
        for plot in contracted_plots
    ]
    if (
        len(contracted_plots) != 3
        or contract.source_series_count != 3
        or any(plot.layer_index != 1 for plot in contracted_plots)
        or [plot.plot_index for plot in contracted_plots] != [1, 2, 3]
        or [plot.source_series_index for plot in contracted_plots] != [1, 2, 3]
        or actual_datasets != expected_datasets
    ):
        return {
            "ok": False,
            "message": "PL contract must contain ordered A-B, A-D, and A-F layer-1 plots.",
        }
    if (
        len(headers) != 4
        or str(headers[0]).strip().casefold() != "wavelength_nm"
        or not rows
    ):
        return {
            "ok": False,
            "message": "PL processed CSV must contain wavelength_nm and exactly three Y columns.",
        }
    legend_entries = [str(value).strip() for value in product.legend_entries]
    if (
        len(legend_entries) != 3
        or any(not value for value in legend_entries)
        or len({value.casefold() for value in legend_entries}) != 3
    ):
        return {"ok": False, "message": "PL requires three nonempty unique current labels."}
    expected_y_headers = [
        f"{safe_name(label)}_counts".casefold()
        for label in legend_entries
    ]
    if [str(value).strip().casefold() for value in headers[1:]] != expected_y_headers:
        return {
            "ok": False,
            "message": "PL Y headers must match the three current labels with the _counts suffix.",
        }

    destination_y_columns = (2, 4, 6)
    xy_ranges: list[dict[str, int]] = []
    for plot, y_col in zip(contracted_plots, destination_y_columns):
        source_y_index = plot.source_series_index
        bounds = _paired_numeric_row_bounds(rows, 0, source_y_index)
        if bounds is None:
            return {
                "ok": False,
                "message": f"PL source trace {source_y_index} must contain one contiguous finite X/Y run.",
            }
        row_from, row_to = bounds
        xy_ranges.append(
            {
                "x_col": 1,
                "y_col": y_col,
                "expected_x_col_letter": "A",
                "expected_y_col_letter": chr(64 + y_col),
                "row_from": row_from,
                "row_to": row_to,
                "source_x_index": 0,
                "source_y_index": source_y_index,
                "source_row_from": row_from,
                "source_row_to": row_to,
            }
        )
    return {
        "ok": True,
        "message": "Processed PL shared-X columns match the reviewed OTPU binding contract.",
        "graph_page": contract.graph_page,
        "book_name": "PL",
        "plot_type": str(source_schema.get("plot_type") or "line"),
        "group_plots": False,
        "xy_ranges": xy_ranges,
        "contract": contract.to_dict(),
    }


def _prepare_verified_raman_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    """Bind three independent Raman X/Y pairs to the reviewed two-layer OTPU."""

    if product.product_key != "Raman":
        return {"ok": False, "message": "Verified Raman binding received a non-Raman product."}
    contracts = load_template_binding_contracts(contract_path)
    contract = contracts.get("raman")
    if contract is None or not contract.ready:
        return {
            "ok": False,
            "message": "The reviewed Raman template binding contract is unavailable.",
        }
    source_schema = dict(contract.source_schema)
    if (
        str(source_schema.get("status") or "") != "ready"
        or str(source_schema.get("layout") or "") != "paired_xy_columns"
        or str(source_schema.get("worksheet_layout") or "")
        != "one_sheet_three_independent_xy_pairs"
        or source_schema.get("source_csv_indices") != [0, 1, 2, 3, 4, 5]
        or str(source_schema.get("x_header_suffix") or "")
        != "_raman_shift_cm-1"
        or str(source_schema.get("y_header_suffix") or "") != "_intensity"
        or str(source_schema.get("transform") or "")
        != "independent_raman_xy_pairs_without_sorting_interpolation_smoothing_normalization_or_added_offsets"
        or str(source_schema.get("plot_type") or "") != "line"
        or bool(source_schema.get("group_plots", True))
    ):
        return {
            "ok": False,
            "message": (
                "Raman contract must define three independent adjacent X/Y pairs "
                "without interpolation or other numeric transformation."
            ),
        }

    contracted_plots = sorted(
        contract.plots,
        key=lambda plot: (plot.layer_index, plot.plot_index),
    )
    expected_datasets = [
        ("Book2_A", "Book2_B"),
        ("Book2_E", "Book2_F"),
        ("Book2_C", "Book2_D"),
    ]
    if (
        len(contracted_plots) != 3
        or contract.source_series_count != 3
        or contract.graph_page != "Graph2"
        or [(plot.layer_index, plot.plot_index) for plot in contracted_plots]
        != [(1, 1), (1, 2), (2, 1)]
        or [plot.source_series_index for plot in contracted_plots] != [1, 3, 2]
        or [
            (str(plot.x_dataset), str(plot.y_dataset))
            for plot in contracted_plots
        ]
        != expected_datasets
    ):
        return {
            "ok": False,
            "message": (
                "Raman contract must bind Graph2 A/B, E/F, and C/D in the "
                "reviewed two-layer plot order while preserving source order 1/3/2."
            ),
        }
    if len(headers) != 6 or not rows:
        return {
            "ok": False,
            "message": "Raman processed CSV must contain exactly three adjacent X/Y pairs.",
        }
    source_pairs = objects_io._adjacent_independent_xy_pairs(
        headers,
        x_suffix="_raman_shift_cm-1",
        y_suffix="_intensity",
    )
    if source_pairs != [(1, 2), (3, 4), (5, 6)]:
        return {
            "ok": False,
            "message": "Raman processed CSV headers do not form three unique paired spectra.",
        }
    identities = [
        str(headers[index]).strip()[: -len("_raman_shift_cm-1")]
        for index in (0, 2, 4)
    ]
    labels = [str(value).strip() for value in product.legend_entries]
    if (
        len(labels) != 3
        or any(not value for value in labels)
        or [safe_name(value).casefold() for value in labels]
        != [value.casefold() for value in identities]
    ):
        return {
            "ok": False,
            "message": "Raman current labels must match the three processed paired-spectrum identities.",
        }

    xy_ranges: list[dict[str, object]] = []
    reference_books: set[str] = set()
    reference_sheets: set[int] = set()
    for plot in contracted_plots:
        x_reference = parse_origin_dataset_reference(str(plot.x_dataset))
        y_reference = parse_origin_dataset_reference(str(plot.y_dataset))
        if (
            x_reference is None
            or y_reference is None
            or x_reference.book_name != y_reference.book_name
            or x_reference.sheet_index != y_reference.sheet_index
        ):
            return {
                "ok": False,
                "message": "Raman contract contains an invalid same-sheet Origin X/Y mapping.",
            }
        reference_books.add(x_reference.book_name)
        reference_sheets.add(x_reference.sheet_index)
        source_x_index = (int(plot.source_series_index) - 1) * 2
        source_y_index = source_x_index + 1
        bounds = _paired_numeric_row_bounds(rows, source_x_index, source_y_index)
        if bounds is None or bounds[0] != 1:
            return {
                "ok": False,
                "message": (
                    f"Raman source series {plot.source_series_index} must contain one "
                    "contiguous finite X/Y run followed only by a blank tail."
                ),
            }
        row_from, row_to = bounds
        xy_ranges.append(
            {
                "book_name": x_reference.book_name,
                "sheet_index": x_reference.sheet_index,
                "layer_index": int(plot.layer_index),
                "x_col": x_reference.column_index + 1,
                "y_col": y_reference.column_index + 1,
                "expected_x_col_letter": chr(65 + x_reference.column_index),
                "expected_y_col_letter": chr(65 + y_reference.column_index),
                "row_from": row_from,
                "row_to": row_to,
                "source_x_index": source_x_index,
                "source_y_index": source_y_index,
                "source_row_from": row_from,
                "source_row_to": row_to,
            }
        )
    if reference_books != {"Book2"} or reference_sheets != {1}:
        return {
            "ok": False,
            "message": "Raman fixed template requires reviewed workbook Book2 sheet 1.",
        }
    return {
        "ok": True,
        "message": (
            "Processed Raman independent X/Y pairs match the reviewed two-layer OTPU binding contract."
        ),
        "graph_page": contract.graph_page,
        "book_name": "Book2",
        "plot_type": "line",
        "group_plots": False,
        "xy_ranges": xy_ranges,
        "contract": contract.to_dict(),
    }


def _prepare_verified_mott_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    if product.product_key != "Mott-Schottky":
        return {
            "ok": False,
            "message": "Verified Mott-Schottky binding received a different product.",
        }
    contracts = load_template_binding_contracts(contract_path)
    contract = contracts.get("mott_schottky")
    if contract is None or not contract.ready:
        return {
            "ok": False,
            "message": "The reviewed Mott-Schottky template binding contract is unavailable.",
        }
    source_schema = dict(contract.source_schema)
    expected_source_indices = [0, 1, 2, 3, 4, 5]
    if (
        str(source_schema.get("layout") or "") != "shared_x_y_columns"
        or str(source_schema.get("x_header") or "") != "potential_v"
        or str(source_schema.get("y_header_suffix") or "")
        != "_one_over_c_squared"
        or source_schema.get("source_csv_indices") != expected_source_indices
        or bool(source_schema.get("group_plots", True))
    ):
        return {
            "ok": False,
            "message": (
                "Mott-Schottky contract must bind potential_v plus five Y columns "
                "as one ungrouped shared-X source table."
            ),
        }

    contracted_plots = sorted(
        contract.plots,
        key=lambda plot: (plot.layer_index, plot.plot_index),
    )
    expected_datasets = [("E", "D"), ("E", "F"), ("G", "H"), ("I", "J"), ("K", "L")]
    actual_datasets = [
        (
            str(plot.x_dataset).rsplit("_", 1)[-1].upper(),
            str(plot.y_dataset).rsplit("_", 1)[-1].upper(),
        )
        for plot in contracted_plots
    ]
    if (
        len(contracted_plots) != 5
        or contract.source_series_count != 5
        or any(plot.layer_index != 1 for plot in contracted_plots)
        or [plot.plot_index for plot in contracted_plots] != [1, 2, 3, 4, 5]
        or [plot.source_series_index for plot in contracted_plots] != [1, 2, 3, 4, 5]
        or actual_datasets != expected_datasets
    ):
        return {
            "ok": False,
            "message": (
                "Mott-Schottky contract must contain ordered layer-1 E-D, E-F, "
                "G-H, I-J, and K-L plots."
            ),
        }
    if len(headers) != 6 or not rows or str(headers[0]).strip() != "potential_v":
        return {
            "ok": False,
            "message": (
                "Mott-Schottky processed CSV must contain potential_v and exactly five Y columns."
            ),
        }
    y_headers = [str(value).strip() for value in headers[1:]]
    y_suffix = "_one_over_c_squared"
    identities = [
        value[: -len(y_suffix)] if value.endswith(y_suffix) else ""
        for value in y_headers
    ]
    if (
        any(not value for value in identities)
        or len({value.casefold() for value in identities}) != 5
    ):
        return {
            "ok": False,
            "message": (
                "Mott-Schottky Y headers must have five unique identities and the "
                "_one_over_c_squared suffix."
            ),
        }
    legend_entries = [str(value).strip() for value in product.legend_entries]
    if len(legend_entries) != 5 or any(not value for value in legend_entries):
        return {
            "ok": False,
            "message": (
                "Mott-Schottky fixed template requires one current legend label "
                "for each of its five bound source series."
            ),
        }

    reference_books: set[str] = set()
    reference_sheets: set[int] = set()
    for plot in contracted_plots:
        for dataset in (plot.x_dataset, plot.y_dataset):
            parsed = parse_origin_dataset_reference(dataset)
            if parsed is None:
                return {
                    "ok": False,
                    "message": (
                        "Mott-Schottky contract contains an unparseable Origin "
                        f"dataset reference: {dataset}"
                    ),
                }
            reference_books.add(parsed.book_name)
            reference_sheets.add(parsed.sheet_index)
    if len(reference_books) != 1 or reference_sheets != {1}:
        return {
            "ok": False,
            "message": (
                "Mott-Schottky fixed template requires one reviewed workbook "
                "and worksheet identity across all plots."
            ),
        }
    reference_book_name = next(iter(reference_books))

    xy_ranges: list[dict[str, object]] = []
    for fixed_index, (plot, (x_col, y_col)) in enumerate(zip(
        contracted_plots,
        VERIFIED_MOTT_DESTINATION_PAIRS,
    ), start=1):
        source_y_index = int(plot.source_series_index)
        bounds = _paired_numeric_row_bounds(rows, 0, source_y_index)
        if bounds is None:
            return {
                "ok": False,
                "message": (
                    f"Mott-Schottky source trace {source_y_index} must contain one "
                    "contiguous finite potential/Y run."
                ),
            }
        row_from, row_to = bounds
        expected_masked_rows = (
            [
                row_index
                for row_index in range(row_from, row_to + 1)
                if (x_value := _finite_numeric_value(rows[row_index - 1][0])) is not None
                and x_value < -1.0e-8
            ]
            if fixed_index <= 4
            else []
        )
        xy_ranges.append(
            {
                "x_col": x_col,
                "y_col": y_col,
                "book_name": reference_book_name,
                "sheet_index": 1,
                "layer_index": int(plot.layer_index),
                "expected_x_col_letter": chr(64 + x_col),
                "expected_y_col_letter": chr(64 + y_col),
                "row_from": row_from,
                "row_to": row_to,
                "source_x_index": 0,
                "source_y_index": source_y_index,
                "source_row_from": row_from,
                "source_row_to": row_to,
                "expected_y_masked_rows": expected_masked_rows,
            }
        )
    raw_plot_formats = source_schema.get("plot_format_contracts")
    plot_format_contracts = (
        [dict(value) for value in raw_plot_formats if isinstance(value, dict)]
        if isinstance(raw_plot_formats, list)
        else []
    )
    if len(plot_format_contracts) != 5 or any(
        int(value.get("connect", -1)) != 0 for value in plot_format_contracts
    ):
        return {
            "ok": False,
            "message": "Mott-Schottky contract must explicitly set connect=0 for all five plots.",
        }
    return {
        "ok": True,
        "message": (
            "Processed Mott-Schottky shared-X columns match the reviewed OTPU binding contract."
        ),
        "graph_page": contract.graph_page,
        "book_name": reference_book_name,
        "plot_type": str(source_schema.get("plot_type") or "line+symbol"),
        "group_plots": False,
        "page_mask_override": int(source_schema.get("page_mask_override", 0)),
        "plot_format_contracts": plot_format_contracts,
        "xy_ranges": xy_ranges,
        "contract": contract.to_dict(),
    }


def _prepare_verified_photocurrent_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    if product.product_key != "photocurrent":
        return {
            "ok": False,
            "message": "Verified photocurrent binding received a non-photocurrent product.",
        }
    contracts = load_template_binding_contracts(contract_path)
    contract = contracts.get("photocurrent")
    if contract is None or not contract.ready:
        return {
            "ok": False,
            "message": "The reviewed photocurrent template binding contract is unavailable.",
        }
    source_schema = dict(contract.source_schema)
    if (
        str(source_schema.get("status") or "") != "ready"
        or str(source_schema.get("layout") or "") != "paired_xy_columns"
        or str(source_schema.get("worksheet_layout") or "")
        != "one_sheet_three_independent_xy_pairs_at_i_j_m_n_q_r"
        or source_schema.get("source_csv_indices") != [0, 1, 2, 3, 4, 5]
        or str(source_schema.get("x_header_suffix") or "") != "_time_s"
        or str(source_schema.get("y_header_suffix") or "") != "_current_a"
        or str(source_schema.get("transform") or "")
        != "independent_photocurrent_xy_pairs_without_interpolation_smoothing_or_normalization"
        or str(source_schema.get("plot_type") or "") != "line"
        or bool(source_schema.get("group_plots", True))
    ):
        return {
            "ok": False,
            "message": (
                "Photocurrent contract must use six adjacent independent X/Y columns "
                "as three ungrouped plots sourced from I/J, M/N, and Q/R."
            ),
        }

    contracted_plots = sorted(
        contract.plots,
        key=lambda plot: (plot.layer_index, plot.plot_index),
    )
    expected_datasets = [
        ("Book1_I", "Book1_J"),
        ("Book1_M", "Book1_N"),
        ("Book1_Q", "Book1_R"),
    ]
    actual_datasets = [
        (str(plot.x_dataset), str(plot.y_dataset))
        for plot in contracted_plots
    ]
    if (
        len(contracted_plots) != 3
        or contract.source_series_count != 3
        or any(plot.layer_index != 1 for plot in contracted_plots)
        or [plot.plot_index for plot in contracted_plots] != [1, 2, 3]
        or [plot.source_series_index for plot in contracted_plots] != [1, 2, 3]
        or actual_datasets != expected_datasets
    ):
        return {
            "ok": False,
            "message": (
                "Photocurrent contract must contain ordered Book1 I/J, M/N, and Q/R "
                "layer-1 plots."
            ),
        }

    legend_entries = [str(value).strip() for value in product.legend_entries]
    if (
        len(legend_entries) != 3
        or any(not value for value in legend_entries)
        or len({value.casefold() for value in legend_entries}) != 3
    ):
        return {
            "ok": False,
            "message": "Photocurrent requires three nonempty unique current labels.",
        }
    safe_labels = [safe_name(label) for label in legend_entries]
    if any(not value for value in safe_labels) or len(
        {value.casefold() for value in safe_labels}
    ) != 3:
        return {
            "ok": False,
            "message": (
                "Photocurrent current labels must remain unique after safe CSV header "
                "normalization."
            ),
        }
    expected_headers = [
        header
        for label in safe_labels
        for header in (
            f"{label}_time_s",
            f"{label}_current_a",
        )
    ]
    if (
        len(headers) != 6
        or [str(value).strip() for value in headers] != expected_headers
        or not rows
        or any(len(row) != 6 for row in rows)
    ):
        return {
            "ok": False,
            "message": (
                "Photocurrent processed CSV must contain exactly the six contracted "
                "current-label X/Y columns."
            ),
        }

    xy_ranges: list[dict[str, int]] = []
    for pair_index, (x_index, y_index) in enumerate(((0, 1), (2, 3), (4, 5))):
        for row in rows:
            x_value = _finite_numeric_value(row[x_index])
            y_value = _finite_numeric_value(row[y_index])
            if (x_value is None) != (y_value is None):
                return {
                    "ok": False,
                    "message": (
                        f"Photocurrent source pair {pair_index + 1} contains an "
                        "unpaired X or Y value."
                    ),
                }
        bounds = _paired_numeric_row_bounds(rows, x_index, y_index)
        if bounds is None or bounds[0] != 1:
            return {
                "ok": False,
                "message": (
                    f"Photocurrent source pair {pair_index + 1} must contain one "
                    "contiguous finite run followed only by blank tail rows."
                ),
            }
        row_from, row_to = bounds
        x_col, y_col = VERIFIED_PHOTOCURRENT_DESTINATION_PAIRS[pair_index]
        xy_ranges.append(
            {
                "x_col": x_col,
                "y_col": y_col,
                "expected_x_col_letter": chr(64 + x_col),
                "expected_y_col_letter": chr(64 + y_col),
                "row_from": row_from,
                "row_to": row_to,
                "source_x_index": x_index,
                "source_y_index": y_index,
                "source_row_from": row_from,
                "source_row_to": row_to,
            }
        )
    return {
        "ok": True,
        "message": (
            "Processed photocurrent independent X/Y pairs match the reviewed OTPU "
            "I/J, M/N, and Q/R binding contract with current per-pair row bounds."
        ),
        "graph_page": contract.graph_page,
        "book_name": "Book1",
        "plot_type": str(source_schema.get("plot_type") or "line"),
        "group_plots": False,
        "xy_ranges": xy_ranges,
        "contract": contract.to_dict(),
    }


def _prepare_verified_ftir_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    if product.product_key != "FTIR":
        return {"ok": False, "message": "Verified FTIR binding received a non-FTIR product."}
    contracts = load_template_binding_contracts(contract_path)
    contract = contracts.get("ftir")
    if contract is None or not contract.ready:
        return {
            "ok": False,
            "message": "The reviewed FTIR template binding contract is unavailable.",
        }
    source_schema = dict(contract.source_schema)
    raw_offsets = source_schema.get("raw_to_plotted_vertical_offsets")
    annotation_offsets = source_schema.get("last_origin_curve_translate_annotations")
    contract_labels = source_schema.get("source_series_labels")
    raw_offsets_match = (
        isinstance(raw_offsets, list)
        and tuple(raw_offsets) == VERIFIED_FTIR_RAW_TO_PLOTTED_OFFSETS
    )
    if (
        str(source_schema.get("status") or "") != "ready"
        or str(source_schema.get("layout") or "") != "paired_xy_columns"
        or str(source_schema.get("worksheet_layout") or "")
        != "one_sheet_three_independent_xy_pairs_with_reserved_cd"
        or source_schema.get("source_csv_indices") != [0, 1, 2, 3, 4, 5]
        or str(source_schema.get("x_header_suffix") or "") != "_wavenumber_cm-1"
        or str(source_schema.get("y_header_suffix") or "") != "_transmittance"
        or str(source_schema.get("transform") or "")
        != "independent_ftir_xy_pairs_with_explicit_reference_vertical_offsets_without_interpolation_smoothing_or_normalization"
        or not raw_offsets_match
    ):
        return {
            "ok": False,
            "message": (
                "FTIR contract must define the reviewed independent paired-XY layout "
                "and exact raw-to-plotted net offsets."
            ),
        }
    if (
        not isinstance(annotation_offsets, list)
        or tuple(annotation_offsets) != VERIFIED_FTIR_LAST_CURVE_TRANSLATE_ANNOTATIONS
        or not isinstance(contract_labels, list)
        or tuple(str(value) for value in contract_labels) != VERIFIED_FTIR_SERIES_LABELS
        or str(source_schema.get("plot_type") or "") != "line"
        or bool(source_schema.get("group_plots", True))
    ):
        return {
            "ok": False,
            "message": (
                "FTIR contract must preserve the reviewed curve-translate annotations, "
                "fixed series labels, and ungrouped line policy."
            ),
        }

    contracted_plots = sorted(
        contract.plots,
        key=lambda plot: (plot.layer_index, plot.plot_index),
    )
    expected_datasets = [
        ("Book2_A", "Book2_B"),
        ("Book2_E", "Book2_F"),
        ("Book2_G", "Book2_H"),
    ]
    actual_datasets = [
        (str(plot.x_dataset), str(plot.y_dataset))
        for plot in contracted_plots
    ]
    if (
        len(contracted_plots) != 3
        or contract.source_series_count != 3
        or contract.graph_page != "Graph3"
        or any(plot.layer_index != 1 for plot in contracted_plots)
        or [plot.plot_index for plot in contracted_plots] != [1, 2, 3]
        or [plot.source_series_index for plot in contracted_plots] != [1, 2, 3]
        or actual_datasets != expected_datasets
    ):
        return {
            "ok": False,
            "message": "FTIR contract must contain ordered Book2 A/B, E/F, and G/H Graph3 plots.",
        }

    labels = tuple(str(value).strip() for value in product.legend_entries)
    if labels != VERIFIED_FTIR_SERIES_LABELS:
        return {
            "ok": False,
            "message": "FTIR current labels must exactly match the reviewed three-series order.",
        }
    expected_headers = [
        header
        for label in labels
        for header in (
            f"{safe_name(label)}_wavenumber_cm-1",
            f"{safe_name(label)}_transmittance",
        )
    ]
    if (
        len(headers) != 6
        or [str(value).strip() for value in headers] != expected_headers
        or not rows
        or any(len(row) != 6 for row in rows)
    ):
        return {
            "ok": False,
            "message": "FTIR processed CSV must contain exactly the six contracted final plotted X/Y columns.",
        }

    destination_pairs = ((1, 2), (5, 6), (7, 8))
    xy_ranges: list[dict[str, int]] = []
    for pair_index, ((source_x, source_y), (x_col, y_col)) in enumerate(
        zip(((0, 1), (2, 3), (4, 5)), destination_pairs),
        start=1,
    ):
        for row in rows:
            x_value = _finite_numeric_value(row[source_x])
            y_value = _finite_numeric_value(row[source_y])
            if (x_value is None) != (y_value is None):
                return {
                    "ok": False,
                    "message": f"FTIR source pair {pair_index} contains an unpaired X or Y value.",
                }
        bounds = _paired_numeric_row_bounds(rows, source_x, source_y)
        if bounds is None or bounds[0] != 1:
            return {
                "ok": False,
                "message": (
                    f"FTIR source pair {pair_index} must contain one contiguous finite run "
                    "followed only by blank tail rows."
                ),
            }
        row_from, row_to = bounds
        xy_ranges.append(
            {
                "x_col": x_col,
                "y_col": y_col,
                "expected_x_col_letter": chr(64 + x_col),
                "expected_y_col_letter": chr(64 + y_col),
                "row_from": row_from,
                "row_to": row_to,
                "source_x_index": source_x,
                "source_y_index": source_y,
                "source_row_from": row_from,
                "source_row_to": row_to,
            }
        )
    return {
        "ok": True,
        "message": "Processed FTIR final plotted X/Y pairs match the reviewed OTPU binding contract.",
        "graph_page": "Graph3",
        "book_name": "Book2",
        "plot_type": "line",
        "group_plots": False,
        "xy_ranges": xy_ranges,
        "raw_to_plotted_vertical_offsets": list(VERIFIED_FTIR_RAW_TO_PLOTTED_OFFSETS),
        "last_origin_curve_translate_annotations": list(
            VERIFIED_FTIR_LAST_CURVE_TRANSLATE_ANNOTATIONS
        ),
        "reserved_columns": [3, 4],
        "contract": contract.to_dict(),
    }


def _prepare_verified_uvvis_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    """Bind explicit DRS or Tauc pairs to the reviewed detached graph page."""

    if product.product_key not in {"UV-vis DRS", "Tauc"}:
        return {"ok": False, "message": "UV-vis OTPU binding received a different product."}
    contracts = load_template_binding_contracts(contract_path)
    contract_key = "uv_vis_drs" if product.product_key == "UV-vis DRS" else "tauc"
    contract = contracts.get(contract_key)
    if contract is None or not contract.ready:
        return {
            "ok": False,
            "message": f"The reviewed {product.product_key} template binding contract is unavailable.",
        }
    source_schema = dict(contract.source_schema)
    expected_x_suffix = "_wavelength_nm" if product.product_key == "UV-vis DRS" else "_photon_energy_eV"
    expected_y_suffix = "_drs_signal" if product.product_key == "UV-vis DRS" else "_tauc_y_direct_candidate"
    if (
        str(source_schema.get("status") or "") != "ready"
        or str(source_schema.get("layout") or "") != "paired_xy_columns"
        or str(source_schema.get("x_header_suffix") or "") != expected_x_suffix
        or str(source_schema.get("y_header_suffix") or "") != expected_y_suffix
        or str(source_schema.get("plot_type") or "") != "line"
        or bool(source_schema.get("group_plots", True))
    ):
        return {
            "ok": False,
            "message": (
                f"{product.product_key} contract must define ungrouped adjacent X/Y pairs "
                "using the current processor-output header suffixes."
            ),
        }
    source_pairs = objects_io._adjacent_independent_xy_pairs(
        headers,
        x_suffix=expected_x_suffix,
        y_suffix=expected_y_suffix,
    )
    if len(source_pairs) != contract.source_series_count or not rows:
        return {
            "ok": False,
            "message": (
                f"{product.product_key} processed CSV must contain exactly "
                f"{contract.source_series_count} contracted adjacent X/Y pairs."
            ),
        }
    contracted_plots = sorted(contract.plots, key=lambda plot: (plot.layer_index, plot.plot_index))
    if (
        len(contracted_plots) != contract.source_series_count
        or any(plot.layer_index != 1 for plot in contracted_plots)
        or [plot.plot_index for plot in contracted_plots]
        != list(range(1, contract.source_series_count + 1))
        or sorted(plot.source_series_index for plot in contracted_plots)
        != list(range(1, contract.source_series_count + 1))
    ):
        return {
            "ok": False,
            "message": f"{product.product_key} contract plot/source indices are incomplete or ambiguous.",
        }
    identities = [
        str(headers[x_index - 1]).strip()[: -len(expected_x_suffix)]
        for x_index, _y_index in source_pairs
    ]
    labels = [str(value).strip() for value in product.legend_entries]
    expected_identities = [
        str(value).strip()
        for value in source_schema.get("source_identities", [])
    ]
    expected_labels = [
        str(value).strip()
        for value in source_schema.get("source_legend_entries", [])
    ]
    if (
        len(expected_identities) != contract.source_series_count
        or len(expected_labels) != contract.source_series_count
        or [value.casefold() for value in identities]
        != [value.casefold() for value in expected_identities]
        or len(labels) != len(expected_labels)
        or [value.casefold() for value in labels]
        != [value.casefold() for value in expected_labels]
    ):
        return {
            "ok": False,
            "message": (
                f"{product.product_key} fixed OTPU requires the reviewed hidden/visible source roles "
                "and legend sequence; ordinary current spectra must use adaptive OTH+JSON."
            ),
        }

    reference_books: set[str] = set()
    reference_sheets: set[int] = set()
    xy_ranges: list[dict[str, object]] = []
    for plot in contracted_plots:
        x_reference = parse_origin_dataset_reference(str(plot.x_dataset))
        y_reference = parse_origin_dataset_reference(str(plot.y_dataset))
        if (
            x_reference is None
            or y_reference is None
            or x_reference.book_name != y_reference.book_name
            or x_reference.sheet_index != y_reference.sheet_index
        ):
            return {
                "ok": False,
                "message": f"{product.product_key} contract contains an invalid same-sheet X/Y mapping.",
            }
        reference_books.add(x_reference.book_name)
        reference_sheets.add(x_reference.sheet_index)
        source_x_index, source_y_index = source_pairs[plot.source_series_index - 1]
        source_x_index -= 1
        source_y_index -= 1
        bounds = _paired_numeric_row_bounds(rows, source_x_index, source_y_index)
        if bounds is None or bounds[0] != 1:
            return {
                "ok": False,
                "message": (
                    f"{product.product_key} source series {plot.source_series_index} must contain "
                    "one contiguous finite X/Y run followed only by a blank tail."
                ),
            }
        row_from, row_to = bounds
        xy_ranges.append(
            {
                "book_name": x_reference.book_name,
                "sheet_index": x_reference.sheet_index,
                "layer_index": int(plot.layer_index),
                "x_col": x_reference.column_index + 1,
                "y_col": y_reference.column_index + 1,
                "expected_x_col_letter": chr(65 + x_reference.column_index),
                "expected_y_col_letter": chr(65 + y_reference.column_index),
                "row_from": row_from,
                "row_to": row_to,
                "source_x_index": source_x_index,
                "source_y_index": source_y_index,
                "source_row_from": row_from,
                "source_row_to": row_to,
            }
        )
    if len(reference_books) != 1 or reference_sheets != {1}:
        return {
            "ok": False,
            "message": f"{product.product_key} fixed template requires one reviewed workbook and worksheet.",
        }
    return {
        "ok": True,
        "message": f"Processed {product.product_key} X/Y pairs match the reviewed OTPU binding contract.",
        "graph_page": contract.graph_page,
        "book_name": next(iter(reference_books)),
        "plot_type": "line",
        "group_plots": False,
        "xy_ranges": xy_ranges,
        "contract": contract.to_dict(),
    }


def _populate_verified_otpu_workbook(
    operations: object,
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    binding: dict[str, object],
) -> dict[str, object]:
    if product.product_key == "XPS_in_situ":
        raw_workbooks = binding.get("workbooks")
        if not isinstance(raw_workbooks, list) or len(raw_workbooks) != 3:
            return {
                "ok": False,
                "message": "XPS in-situ workbook adapter requires exactly three reviewed workbooks.",
            }
        transformed = xps_policies._transform_verified_xps_in_situ_rows(headers, rows, binding)
        if not transformed.get("ok"):
            return transformed
        # The transform already owns a new table; writing it and constructing
        # Origin columns do not mutate those rows.
        transformed_rows = transformed["rows"]
        if len(transformed_rows) != len(rows):
            return {
                "ok": False,
                "message": "XPS in-situ reviewed normalization did not preserve the source row count.",
            }
        objects_io._write_processed_csv(product.processed_data, headers, transformed_rows)
        created_books: list[str] = []
        for raw_workbook in raw_workbooks:
            if not isinstance(raw_workbook, dict):
                return {"ok": False, "message": "XPS in-situ workbook binding is malformed."}
            requested_book = str(raw_workbook.get("book_name") or "")
            sheet_name = str(raw_workbook.get("sheet_name") or "Sheet1")
            source_indices = raw_workbook.get("source_indices")
            if (
                requested_book not in VERIFIED_XPS_IN_SITU_BOOKS
                or not isinstance(source_indices, list)
                or len(source_indices) != 6
            ):
                return {
                    "ok": False,
                    "message": "XPS in-situ workbook binding lacks its reviewed six destination roles.",
                }
            created = operations.create_worksheet(requested_book, sheet_name)
            if not getattr(created, "ok", False):
                return objects_io._verified_otpu_failure(
                    created,
                    f"XPS in-situ workbook {requested_book} creation failed.",
                )
            actual_book = str(getattr(created, "payload", {}).get("book_name") or "")
            actual_sheet = str(
                getattr(created, "payload", {}).get("sheet_name") or sheet_name
            )
            if actual_book != requested_book:
                return {
                    "ok": False,
                    "message": (
                        f"Origin did not preserve reviewed XPS workbook identity {requested_book}; "
                        f"actual name was {actual_book or '<empty>'}."
                    ),
                }
            columns: list[list[float]] = []
            for raw_source_index in source_indices:
                source_index = int(raw_source_index)
                columns.append(
                    [
                        float(value)
                        if source_index < len(row)
                        and (value := _finite_numeric_value(row[source_index])) is not None
                        else math.nan
                        for row in transformed_rows
                    ]
                )
            written = operations.set_worksheet_data(
                actual_book,
                actual_sheet,
                columns,
            )
            if not getattr(written, "ok", False):
                return objects_io._verified_otpu_failure(
                    written,
                    f"XPS in-situ workbook {requested_book} data write failed.",
                )
            metadata = [
                {
                    "column_index": destination_index,
                    "long_name": headers[int(source_index)],
                    "unit": "eV" if destination_index == 1 else "a.u.",
                    "comment": str(raw_workbook.get("sample_identity") or ""),
                    "type": 4 if destination_index == 1 else 1,
                }
                for destination_index, source_index in enumerate(source_indices, start=1)
            ]
            metadata_write = operations.set_worksheet_column_metadata(
                actual_book,
                metadata,
            )
            if not getattr(metadata_write, "ok", False):
                return objects_io._verified_otpu_failure(
                    metadata_write,
                    f"XPS in-situ workbook {requested_book} metadata write failed.",
                )
            created_books.append(actual_book)
        return {
            "ok": True,
            "method": "xps_in_situ_three_native_shared_x_six_column_workbooks",
            "book_name": created_books[0],
            "book_names": created_books,
            "sheet_count": 3,
            "destination_columns_per_book": 6,
            "origin_processing": {
                "required": True,
                "applied": True,
                "processing_location": "Current-data normalization before native Origin workbook/graph creation",
                "processing_kind": "xps_minmax_normalize_reviewed_vertical_stack_high_binding_component_first",
                "reviewed_vertical_offsets": list(XPS_IN_SITU_REVIEWED_VERTICAL_OFFSETS),
                "component_order": "higher_binding_energy_peak_first",
                "interpolation": "not_applied",
                "smoothing": "not_applied",
                "refitting": "not_applied",
            },
        }

    if product.product_key == "XPS_non_in_situ":
        imported = operations.import_csv_to_worksheet(
            product.processed_data,
            book_name=str(binding["book_name"]),
        )
        if not getattr(imported, "ok", False):
            return objects_io._verified_otpu_failure(
                imported,
                "Processed XPS non-in-situ CSV import failed.",
            )
        book_name = str(getattr(imported, "payload", {}).get("book_name") or "")
        if book_name != str(binding["book_name"]):
            return {
                "ok": False,
                "message": (
                    "Origin did not preserve the reviewed XPS non-in-situ workbook identity: "
                    f"expected {binding['book_name']}, actual {book_name or '<empty>'}."
                ),
            }
        metadata_write = operations.set_worksheet_column_metadata(
            book_name,
            [
                {
                    "column_index": column_index,
                    "long_name": header,
                    "unit": "eV" if column_index == 1 else "a.u.",
                    "comment": "",
                    "type": 4 if column_index == 1 else 1,
                }
                for column_index, header in enumerate(headers, start=1)
            ],
        )
        if not getattr(metadata_write, "ok", False):
            return objects_io._verified_otpu_failure(
                metadata_write,
                "XPS non-in-situ worksheet metadata write failed.",
            )
        return {
            "ok": True,
            "method": "xps_non_in_situ_shared_x_eighteen_role_native_workbook",
            "book_name": book_name,
            "sheet_count": 1,
            "destination_column_count": 19,
            "origin_processing": {
                "required": True,
                "applied": True,
                "processing_location": "Processed current-data CSV before native Origin graph creation",
                "processing_kind": "xps_common_raw_intensity_scale_with_reviewed_vertical_offsets",
                "reviewed_vertical_offsets": list(
                    VERIFIED_XPS_NON_IN_SITU_VERTICAL_OFFSETS
                ),
                "component_order": "source_workbook_order",
                "interpolation": "not_applied",
                "smoothing": "not_applied",
                "refitting": "not_applied",
            },
        }

    if product.product_key == "BET":
        imported = operations.import_csv_to_worksheet(
            product.processed_data,
            book_name=str(binding["book_name"]),
        )
        if not getattr(imported, "ok", False):
            return objects_io._verified_otpu_failure(imported, "Processed BET CSV import failed.")
        book_name = str(getattr(imported, "payload", {}).get("book_name") or "")
        metadata_write = operations.set_worksheet_column_metadata(
            book_name,
            list(binding["column_metadata"]),
        )
        if not getattr(metadata_write, "ok", False):
            return objects_io._verified_otpu_failure(metadata_write, "BET worksheet metadata write failed.")
        return {
            "ok": True,
            "method": "processed_csv_single_sheet_import",
            "book_name": book_name,
            "sheet_count": 1,
        }

    if product.product_key in {"UV-vis DRS", "Tauc"}:
        created = operations.create_worksheet(str(binding["book_name"]), "Sheet1")
        if not getattr(created, "ok", False):
            return objects_io._verified_otpu_failure(created, f"{product.product_key} workbook creation failed.")
        book_name = str(getattr(created, "payload", {}).get("book_name") or "")
        sheet_name = str(getattr(created, "payload", {}).get("sheet_name") or "Sheet1")
        if book_name != str(binding["book_name"]):
            return {
                "ok": False,
                "message": (
                    f"Origin did not preserve the reviewed {product.product_key} workbook identity: "
                    f"expected {binding['book_name']}, actual {book_name or '<empty>'}."
                ),
            }
        xy_ranges = [dict(value) for value in binding.get("xy_ranges", []) if isinstance(value, dict)]
        destination_count = max(
            (max(int(value["x_col"]), int(value["y_col"])) for value in xy_ranges),
            default=0,
        )
        if destination_count <= 0:
            return {"ok": False, "message": f"{product.product_key} destination columns are unavailable."}
        columns = [[math.nan] * len(rows) for _index in range(destination_count)]
        metadata: list[dict[str, object]] = []
        for plot_index, value in enumerate(xy_ranges, start=1):
            x_col = int(value["x_col"])
            y_col = int(value["y_col"])
            source_x_index = int(value["source_x_index"])
            source_y_index = int(value["source_y_index"])
            columns[x_col - 1] = [
                float(current)
                if source_x_index < len(row)
                and (current := _finite_numeric_value(row[source_x_index])) is not None
                else math.nan
                for row in rows
            ]
            columns[y_col - 1] = [
                float(current)
                if source_y_index < len(row)
                and (current := _finite_numeric_value(row[source_y_index])) is not None
                else math.nan
                for row in rows
            ]
            metadata.extend(
                (
                    {
                        "column_index": x_col,
                        "long_name": headers[source_x_index],
                        "unit": "nm" if product.product_key == "UV-vis DRS" else "eV",
                        "comment": "",
                        "type": 4,
                    },
                    {
                        "column_index": y_col,
                        "long_name": headers[source_y_index],
                        "unit": "a.u.",
                        "comment": "",
                        "type": 1,
                    },
                )
            )
        written = operations.set_worksheet_data(book_name, sheet_name, columns)
        if not getattr(written, "ok", False):
            return objects_io._verified_otpu_failure(written, f"{product.product_key} worksheet data write failed.")
        metadata_write = operations.set_worksheet_column_metadata(book_name, metadata)
        if not getattr(metadata_write, "ok", False):
            return objects_io._verified_otpu_failure(metadata_write, f"{product.product_key} worksheet metadata write failed.")
        return {
            "ok": True,
            "method": "uvvis_explicit_processor_xy_pairs_to_reviewed_sparse_columns",
            "book_name": book_name,
            "sheet_count": 1,
            "destination_column_count": destination_count,
        }

    if product.product_key == "EPR":
        processed = _template_product_builder_mod._prepare_template_epr_origin_processed_workbook(operations, product)
        if not processed.get("ok"):
            return {
                "ok": False,
                "message": str(processed.get("message") or "EPR Origin processing failed."),
            }
        processed_headers = [str(value) for value in processed.get("headers", [])]
        if processed_headers != ["magnetic_field", *[str(value).strip() for value in product.legend_entries]]:
            return {
                "ok": False,
                "message": "EPR Origin processing did not produce the contracted current-label CSV.",
            }
        return {
            "ok": True,
            "method": "shared_epr_origin_baseline_aav7_offset_transform",
            "book_name": str(processed["book_name"]),
            "sheet_count": 1,
            "origin_processing": dict(processed["origin_processing"]),
        }

    if product.product_key == "PL":
        created = operations.create_worksheet(str(binding["book_name"]), "Sheet1")
        if not getattr(created, "ok", False):
            return objects_io._verified_otpu_failure(created, "PL workbook creation failed.")
        book_name = str(getattr(created, "payload", {}).get("book_name") or "")
        sheet_name = str(getattr(created, "payload", {}).get("sheet_name") or "Sheet1")
        if not book_name:
            return {"ok": False, "message": "Origin did not return the PL workbook name."}
        columns = [[math.nan] * len(rows) for _index in range(6)]
        columns[0] = [
            float(value) if (value := _finite_numeric_value(row[0])) is not None else math.nan
            for row in rows
        ]
        for source_index, destination_index in zip((1, 2, 3), (1, 3, 5)):
            columns[destination_index] = [
                float(value)
                if source_index < len(row)
                and (value := _finite_numeric_value(row[source_index])) is not None
                else math.nan
                for row in rows
            ]
        written = operations.set_worksheet_data(book_name, sheet_name, columns)
        if not getattr(written, "ok", False):
            return objects_io._verified_otpu_failure(written, "PL worksheet data write failed.")
        metadata_write = operations.set_worksheet_column_metadata(
            book_name,
            [
                {"column_index": 1, "long_name": headers[0], "unit": "nm", "comment": "", "type": 4},
                {"column_index": 2, "long_name": headers[1], "unit": "counts", "comment": "", "type": 1},
                {"column_index": 4, "long_name": headers[2], "unit": "counts", "comment": "", "type": 1},
                {"column_index": 6, "long_name": headers[3], "unit": "counts", "comment": "", "type": 1},
            ],
        )
        if not getattr(metadata_write, "ok", False):
            return objects_io._verified_otpu_failure(metadata_write, "PL worksheet metadata write failed.")
        return {
            "ok": True,
            "method": "pl_shared_x_explicit_a_b_d_f_copy",
            "book_name": book_name,
            "sheet_count": 1,
        }

    if product.product_key == "Raman":
        created = operations.create_worksheet(str(binding["book_name"]), "Sheet1")
        if not getattr(created, "ok", False):
            return objects_io._verified_otpu_failure(created, "Raman workbook creation failed.")
        book_name = str(getattr(created, "payload", {}).get("book_name") or "")
        sheet_name = str(getattr(created, "payload", {}).get("sheet_name") or "Sheet1")
        if book_name != "Book2":
            return {
                "ok": False,
                "message": (
                    "Origin did not preserve the reviewed Raman workbook identity: "
                    f"expected Book2, actual {book_name or '<empty>'}."
                ),
            }
        columns = [
            [
                float(value)
                if source_index < len(row)
                and (value := _finite_numeric_value(row[source_index])) is not None
                else math.nan
                for row in rows
            ]
            for source_index in range(6)
        ]
        written = operations.set_worksheet_data(book_name, sheet_name, columns)
        if not getattr(written, "ok", False):
            return objects_io._verified_otpu_failure(written, "Raman worksheet data write failed.")
        metadata = [
            {
                "column_index": column_index,
                "long_name": headers[column_index - 1],
                "unit": "cm^-1" if column_index % 2 else "a.u.",
                "comment": "",
                "type": 4 if column_index % 2 else 1,
            }
            for column_index in range(1, 7)
        ]
        metadata_write = operations.set_worksheet_column_metadata(book_name, metadata)
        if not getattr(metadata_write, "ok", False):
            return objects_io._verified_otpu_failure(metadata_write, "Raman worksheet metadata write failed.")
        return {
            "ok": True,
            "method": "raman_independent_a_b_c_d_e_f_copy_without_numeric_transform",
            "book_name": book_name,
            "sheet_count": 1,
            "destination_pairs": [
                {"x_col": x_col, "y_col": y_col}
                for x_col, y_col in VERIFIED_RAMAN_DESTINATION_PAIRS
            ],
        }

    if product.product_key == "FTIR":
        created = operations.create_worksheet(str(binding["book_name"]), "Sheet1")
        if not getattr(created, "ok", False):
            return objects_io._verified_otpu_failure(created, "FTIR workbook creation failed.")
        book_name = str(getattr(created, "payload", {}).get("book_name") or "")
        sheet_name = str(getattr(created, "payload", {}).get("sheet_name") or "Sheet1")
        if not book_name:
            return {"ok": False, "message": "Origin did not return the FTIR workbook name."}
        columns = [[math.nan] * len(rows) for _index in range(8)]
        for source_index, destination_index in zip(
            range(6),
            (0, 1, 4, 5, 6, 7),
        ):
            columns[destination_index] = [
                float(value)
                if source_index < len(row)
                and (value := _finite_numeric_value(row[source_index])) is not None
                else math.nan
                for row in rows
            ]
        written = operations.set_worksheet_data(book_name, sheet_name, columns)
        if not getattr(written, "ok", False):
            return objects_io._verified_otpu_failure(written, "FTIR worksheet data write failed.")
        annotation_offsets = list(binding["last_origin_curve_translate_annotations"])
        comments = {
            column_index: (
                f"curve translate:\r\n{column_letter} is moved vertically by {offset}"
            )
            for column_index, column_letter, offset in zip(
                (2, 6, 8),
                ("B", "F", "H"),
                annotation_offsets,
            )
        }
        metadata = []
        for column_index in (1, 2, 5, 6, 7, 8):
            column_type = 4 if column_index in {1, 5, 7} else 1
            metadata.append(
                {
                    "column_index": column_index,
                    "long_name": "",
                    "unit": "",
                    "comment": comments.get(column_index, ""),
                    "type": column_type,
                }
            )
        metadata_write = operations.set_worksheet_column_metadata(book_name, metadata)
        if not getattr(metadata_write, "ok", False):
            return objects_io._verified_otpu_failure(metadata_write, "FTIR worksheet metadata write failed.")
        return {
            "ok": True,
            "method": "ftir_independent_a_b_e_f_g_h_copy_with_reserved_c_d",
            "book_name": book_name,
            "sheet_count": 1,
            "reserved_columns": [3, 4],
            "raw_to_plotted_vertical_offsets": list(
                binding["raw_to_plotted_vertical_offsets"]
            ),
            "last_origin_curve_translate_annotations": annotation_offsets,
        }

    if product.product_key == "Mott-Schottky":
        created = operations.create_worksheet(str(binding["book_name"]), "Sheet1")
        if not getattr(created, "ok", False):
            return objects_io._verified_otpu_failure(
                created,
                "Mott-Schottky workbook creation failed.",
            )
        book_name = str(getattr(created, "payload", {}).get("book_name") or "")
        sheet_name = str(
            getattr(created, "payload", {}).get("sheet_name") or "Sheet1"
        )
        if not book_name:
            return {
                "ok": False,
                "message": "Origin did not return the Mott-Schottky workbook name.",
            }
        if book_name != str(binding["book_name"]):
            return {
                "ok": False,
                "message": (
                    "Origin did not preserve the reviewed Mott-Schottky workbook "
                    f"identity: expected {binding['book_name']}, actual {book_name}."
                ),
            }
        columns = [[math.nan] * len(rows) for _index in range(12)]
        shared_x = [
            float(value)
            if (value := _finite_numeric_value(row[0])) is not None
            else math.nan
            for row in rows
        ]
        for destination_x in sorted(
            {pair[0] for pair in VERIFIED_MOTT_DESTINATION_PAIRS}
        ):
            columns[destination_x - 1] = list(shared_x)
        for source_y, (_destination_x, destination_y) in enumerate(
            VERIFIED_MOTT_DESTINATION_PAIRS,
            start=1,
        ):
            columns[destination_y - 1] = [
                float(value)
                if source_y < len(row)
                and (value := _finite_numeric_value(row[source_y])) is not None
                else math.nan
                for row in rows
            ]
        written = operations.set_worksheet_data(
            book_name,
            sheet_name,
            columns,
        )
        if not getattr(written, "ok", False):
            return objects_io._verified_otpu_failure(
                written,
                "Mott-Schottky worksheet data write failed.",
            )
        metadata: list[dict[str, object]] = []
        x_headers_written: set[int] = set()
        for source_y, (x_col, y_col) in enumerate(
            VERIFIED_MOTT_DESTINATION_PAIRS,
            start=1,
        ):
            if x_col not in x_headers_written:
                metadata.append(
                    {
                        "column_index": x_col,
                        "long_name": headers[0],
                        "unit": "V",
                        "comment": "",
                        "type": 4,
                    }
                )
                x_headers_written.add(x_col)
            metadata.append(
                {
                    "column_index": y_col,
                    "long_name": headers[source_y],
                    "unit": "10^8 cm^4 F^-2",
                    "comment": "",
                    "type": 1,
                }
            )
        metadata_write = operations.set_worksheet_column_metadata(book_name, metadata)
        if not getattr(metadata_write, "ok", False):
            return objects_io._verified_otpu_failure(
                metadata_write,
                "Mott-Schottky worksheet metadata write failed.",
            )
        masked_rows = [
            row_index
            for row_index, value in enumerate(shared_x, start=1)
            if math.isfinite(value) and value < -1.0e-8
        ]
        mask_columns: list[int] = []
        for _x_col, y_col in VERIFIED_MOTT_DESTINATION_PAIRS[:4]:
            mask_write = operations.set_worksheet_column_mask_rows(
                book_name,
                y_col,
                masked_rows,
            )
            if not getattr(mask_write, "ok", False):
                return objects_io._verified_otpu_failure(
                    mask_write,
                    "Mott-Schottky worksheet mask-state write failed.",
                )
            mask_columns.append(y_col)
        return {
            "ok": True,
            "method": "mott_shared_x_to_reviewed_d_to_l_columns_with_native_masks",
            "book_name": book_name,
            "sheet_count": 1,
            "destination_pairs": [
                {"x_col": x_col, "y_col": y_col}
                for x_col, y_col in VERIFIED_MOTT_DESTINATION_PAIRS
            ],
            "masked_rows": masked_rows,
            "masked_y_columns": mask_columns,
        }

    if product.product_key == "photocurrent":
        created = operations.create_worksheet(str(binding["book_name"]), "Sheet1")
        if not getattr(created, "ok", False):
            return objects_io._verified_otpu_failure(created, "Photocurrent workbook creation failed.")
        book_name = str(getattr(created, "payload", {}).get("book_name") or "")
        sheet_name = str(getattr(created, "payload", {}).get("sheet_name") or "Sheet1")
        if not book_name:
            return {
                "ok": False,
                "message": "Origin did not return the photocurrent workbook name.",
            }
        # The reviewed Graph2 OTPU binds the three plots to Book1 I/J, M/N,
        # and Q/R.  Keep the intervening columns blank and copy each current
        # source pair verbatim; plot row ranges come from the per-pair binding,
        # so different positive row counts are preserved without padding data.
        columns = [[math.nan] * len(rows) for _index in range(18)]
        for (source_x, source_y), (destination_x, destination_y) in zip(
            ((0, 1), (2, 3), (4, 5)),
            VERIFIED_PHOTOCURRENT_DESTINATION_PAIRS,
        ):
            for source_index, destination_column in (
                (source_x, destination_x),
                (source_y, destination_y),
            ):
                columns[destination_column - 1] = [
                    float(value)
                    if source_index < len(row)
                    and (value := _finite_numeric_value(row[source_index])) is not None
                    else math.nan
                    for row in rows
                ]
        written = operations.set_worksheet_data(
            book_name,
            sheet_name,
            columns,
        )
        if not getattr(written, "ok", False):
            return objects_io._verified_otpu_failure(
                written,
                "Photocurrent worksheet data write failed.",
            )
        metadata = []
        for label, (x_col, y_col) in zip(
            product.legend_entries,
            VERIFIED_PHOTOCURRENT_DESTINATION_PAIRS,
        ):
            metadata.extend(
                (
                    {
                        "column_index": x_col,
                        "long_name": "",
                        "unit": "",
                        "comment": "",
                        "type": 4,
                    },
                    {
                        "column_index": y_col,
                        "long_name": "",
                        "unit": "",
                        "comment": str(label).strip(),
                        "type": 1,
                    },
                )
            )
        metadata_write = operations.set_worksheet_column_metadata(
            book_name,
            metadata,
        )
        if not getattr(metadata_write, "ok", False):
            return objects_io._verified_otpu_failure(
                metadata_write,
                "Photocurrent worksheet metadata write failed.",
            )
        return {
            "ok": True,
            "method": "photocurrent_independent_i_j_m_n_q_r_copy",
            "book_name": book_name,
            "sheet_count": 1,
            "destination_pairs": [
                {"x_col": x_col, "y_col": y_col}
                for x_col, y_col in VERIFIED_PHOTOCURRENT_DESTINATION_PAIRS
            ],
        }

    if product.product_key != "EIS":
        return {"ok": False, "message": f"No OTPU workbook adapter for {product.product_key}."}
    sheets = binding.get("sheets")
    if not isinstance(sheets, list) or len(sheets) != 8:
        return {"ok": False, "message": "EIS workbook requires exactly eight sheets."}
    created = operations.create_worksheet(str(binding["book_name"]), "Sheet1")
    if not getattr(created, "ok", False):
        return objects_io._verified_otpu_failure(created, "EIS workbook creation failed.")
    book_name = str(getattr(created, "payload", {}).get("book_name") or "")
    if not book_name:
        return {"ok": False, "message": "Origin did not return the EIS workbook name."}

    for sheet_offset, raw_sheet in enumerate(sheets):
        sheet = dict(raw_sheet)
        sheet_index = int(sheet["sheet_index"])
        requested_sheet_name = f"Sheet{sheet_index}"
        if sheet_offset == 0:
            sheet_name = str(
                getattr(created, "payload", {}).get("sheet_name")
                or requested_sheet_name
            )
        else:
            added = operations.add_worksheet(book_name, requested_sheet_name)
            if not getattr(added, "ok", False):
                return objects_io._verified_otpu_failure(added, f"EIS sheet {sheet_index} creation failed.")
            sheet_name = str(
                getattr(added, "payload", {}).get("sheet_name")
                or requested_sheet_name
            )
        x_index = int(sheet["source_x_index"])
        y_index = int(sheet["source_y_index"])
        source_row_from = int(sheet["source_row_from"])
        source_row_to = int(sheet["source_row_to"])
        selected = rows[source_row_from - 1 : source_row_to]
        x_values = [float(row[x_index]) for row in selected]
        y_values = [float(row[y_index]) for row in selected]
        blank = [math.nan] * len(x_values)
        columns = [list(blank) for _index in range(7)]
        columns[4] = x_values
        columns[6] = y_values
        written = operations.set_worksheet_data(
            book_name,
            sheet_name,
            columns,
        )
        if not getattr(written, "ok", False):
            return objects_io._verified_otpu_failure(written, f"EIS sheet {sheet_index} data write failed.")
        metadata_write = operations.set_worksheet_column_metadata(
            book_name,
            [
                {"column_index": 5, "long_name": headers[x_index], "unit": "kOhm", "comment": "", "type": 4},
                {"column_index": 7, "long_name": headers[y_index], "unit": "kOhm", "comment": "", "type": 1},
            ],
            sheet_index=sheet_index,
        )
        if not getattr(metadata_write, "ok", False):
            return objects_io._verified_otpu_failure(metadata_write, f"EIS sheet {sheet_index} metadata failed.")
    return {
        "ok": True,
        "method": "eis_eight_sheet_explicit_e_g_copy",
        "book_name": book_name,
        "sheet_count": 8,
    }


def _apply_verified_otpu_post_plot_style(
    operations: object,
    product: ProductContext,
    graph_name: str,
    reference_style: dict[str, object],
    style: ResolvedPlotStyle,
    *,
    runtime_theme: Path | None,
    reference_data: dict[str, object] | None = None,
) -> dict[str, object]:
    if product.product_key == "XPS_in_situ":
        if runtime_theme is not None:
            return {
                "ok": False,
                "message": "Verified XPS in-situ OTPU runtime must not apply an OTH asset.",
            }
        same_data = xps_policies._xps_in_situ_current_data_matches_reference(product, reference_data)
        if same_data.get("matches"):
            return {
                "ok": True,
                "method": "otpu_native_style_exact_same_data_with_native_xps_annotations",
                "same_data_reference_match": same_data,
                "format_theme_applied": False,
                "reference_annotations_preserved": True,
                "manual_check_required": True,
            }
        annotation_policy = xps_policies._update_verified_xps_in_situ_annotations(
            operations,
            graph_name,
            product,
        )
        if not annotation_policy.get("applied"):
            return {
                "ok": False,
                "message": "Verified XPS in-situ current sample/peak annotation replacement failed.",
                "same_data_reference_match": same_data,
                "annotation_policy": annotation_policy,
            }
        return {
            "ok": True,
            "method": "otpu_native_style_with_current_sample_and_peak_candidate_annotations",
            "same_data_reference_match": same_data,
            "annotation_policy": annotation_policy,
            "format_theme_applied": False,
            "reference_annotations_preserved": False,
            "manual_check_required": True,
        }
    if product.product_key == "XPS_non_in_situ":
        if runtime_theme is not None:
            return {
                "ok": False,
                "message": "Verified XPS non-in-situ OTPU runtime must not apply an OTH asset.",
            }
        same_data = objects_io._uvvis_current_data_matches_reference(product, reference_data)
        if same_data.get("matches"):
            return {
                "ok": True,
                "method": "otpu_native_style_exact_same_data_with_native_xps_annotations",
                "same_data_reference_match": same_data,
                "format_theme_applied": False,
                "reference_annotations_preserved": True,
                "manual_check_required": True,
            }
        annotation_policy = xps_policies._update_verified_xps_non_in_situ_annotations(
            operations,
            graph_name,
            product,
        )
        if not annotation_policy.get("applied"):
            return {
                "ok": False,
                "message": "Verified XPS non-in-situ current sample/peak annotation replacement failed.",
                "same_data_reference_match": same_data,
                "annotation_policy": annotation_policy,
            }
        return {
            "ok": True,
            "method": "otpu_native_style_with_current_sample_and_peak_candidate_annotations",
            "same_data_reference_match": same_data,
            "annotation_policy": annotation_policy,
            "format_theme_applied": False,
            "reference_annotations_preserved": False,
            "manual_check_required": True,
        }
    if product.product_key == "BET":
        return {"ok": True, "method": "otpu_native_style_only"}
    if product.product_key in {"UV-vis DRS", "Tauc"}:
        same_data = objects_io._uvvis_current_data_matches_reference(product, reference_data)
        plot_style_policy = legends_styles._apply_reviewed_template_plot_styles(
            operations,
            graph_name,
            reference_data or {},
        )
        if not plot_style_policy.get("applied"):
            return {
                "ok": False,
                "message": f"Verified {product.product_key} per-plot style restore failed.",
                "plot_style_policy": plot_style_policy,
            }
        visibility_policy = spectroscopy_policies._apply_verified_uvvis_fixed_visibility(
            operations,
            graph_name,
            reference_style,
        )
        if not visibility_policy.get("applied"):
            return {
                "ok": False,
                "message": f"Verified {product.product_key} reference visibility restore failed.",
                "visibility_policy": visibility_policy,
            }
        if same_data.get("matches"):
            legend_restored = spectroscopy_policies._update_verified_uvvis_fixed_legend(
                operations, graph_name, product,
            ).get("applied", False)
            if not legend_restored:
                return {
                    "ok": False,
                    "message": f"Verified {product.product_key} reference legend restore failed.",
                    "visibility_policy": visibility_policy,
                }
            return {
                "ok": True,
                "method": "otpu_native_style_exact_same_data_with_reviewed_visibility_and_legend",
                "same_data_reference_match": same_data,
                "plot_style_policy": plot_style_policy,
                "visibility_policy": visibility_policy,
                "legend_policy": {
                    "applied": True,
                    "method": "reviewed_reference_legend_text",
                },
                "reference_fit_guides_preserved": product.product_key == "Tauc",
            }
        legend_policy = spectroscopy_policies._update_verified_uvvis_fixed_legend(
            operations,
            graph_name,
            product,
        )
        if not legend_policy.get("applied"):
            return {
                "ok": False,
                "message": f"Verified {product.product_key} current-label legend replacement failed.",
                "legend_policy": legend_policy,
            }
        axis_title_policy = spectroscopy_policies._apply_uvvis_current_axis_titles(
            operations,
            graph_name,
            product.x_label,
            product.y_label,
        )
        if not axis_title_policy.get("applied"):
            return {
                "ok": False,
                "message": f"Verified {product.product_key} current scientific axis titles failed.",
                "axis_title_policy": axis_title_policy,
            }
        axis_range_policy = axis_ranges._apply_embedded_snapshot_data_axis_range(
            operations,
            graph_name,
            product,
        )
        if not axis_range_policy.get("applied"):
            return {
                "ok": False,
                "message": f"Verified {product.product_key} current-data axis range failed.",
                "axis_range_policy": axis_range_policy,
            }
        guide_policy = (
            spectroscopy_policies._remove_tauc_reference_candidate_guides(operations, graph_name)
            if product.product_key == "Tauc"
            else {"applied": False, "reason": "not_tauc"}
        )
        if product.product_key == "Tauc" and not guide_policy.get("applied"):
            return {
                "ok": False,
                "message": "Old Tauc fit guides or intercept labels could not be removed for changed data.",
                "guide_policy": guide_policy,
            }
        return {
            "ok": True,
            "method": "otpu_native_style_with_current_labels_axes_and_claim_cleanup",
            "same_data_reference_match": same_data,
            "plot_style_policy": plot_style_policy,
            "visibility_policy": visibility_policy,
            "legend_policy": legend_policy,
            "axis_title_policy": axis_title_policy,
            "axis_range_policy": axis_range_policy,
            "guide_policy": guide_policy,
            "reference_fit_guides_preserved": False,
            "manual_check_required": product.product_key == "Tauc",
        }
    if product.product_key == "Raman":
        if runtime_theme is not None:
            return {
                "ok": False,
                "message": "Verified Raman OTPU runtime must not apply an OTH asset.",
            }
        snapshot_applied = _origin_style_mimic_mod.apply_style_snapshot(
            operations,
            graph_name,
            reference_style,
            apply_default_font=False,
            apply_axis_titles=True,
        )
        if not snapshot_applied:
            return {
                "ok": False,
                "message": "Verified Raman style snapshot application failed.",
            }
        label_policy = spectroscopy_policies._update_verified_raman_label_objects(
            operations,
            graph_name,
            product.legend_entries,
        )
        if not label_policy.get("applied"):
            return {
                "ok": False,
                "message": "Verified Raman current-label object replacement failed.",
                "label_policy": label_policy,
            }
        return {
            "ok": True,
            "method": "otpu_then_snapshot_then_current_distributed_labels",
            "format_theme_applied": False,
            "style_snapshot_applied": True,
            "apply_default_font": False,
            "apply_axis_titles": True,
            "label_policy": label_policy,
        }
    if product.product_key == "FTIR":
        if runtime_theme is not None:
            return {
                "ok": False,
                "message": "Verified FTIR runtime must not apply an OTH asset.",
            }
        legend_policy = spectroscopy_policies._update_verified_ftir_legend(
            operations,
            graph_name,
            product.legend_entries,
        )
        if not legend_policy.get("applied"):
            return {
                "ok": False,
                "message": "Verified FTIR exact reference legend replacement failed.",
                "legend_policy": legend_policy,
            }
        return {
            "ok": True,
            "method": "otpu_native_style_then_exact_reference_legend",
            "format_theme_applied": False,
            "style_snapshot_applied": False,
            "legend_policy": legend_policy,
        }
    if product.product_key == "Mott-Schottky":
        if runtime_theme is not None:
            return {
                "ok": False,
                "message": "Verified Mott-Schottky OTPU runtime must not apply an OTH asset.",
            }
        if (
            not isinstance(reference_data, dict)
            or str(reference_data.get("status") or "") != "ready"
        ):
            return {
                "ok": False,
                "message": "Verified Mott-Schottky plot styles require the reviewed data snapshot.",
            }
        snapshot_applied = _origin_style_mimic_mod.apply_style_snapshot(
            operations,
            graph_name,
            reference_style,
            apply_default_font=False,
            apply_axis_titles=True,
            preserve_custom_rgb=True,
        )
        if not snapshot_applied:
            return {
                "ok": False,
                "message": "Verified Mott-Schottky style snapshot application failed.",
            }
        reviewed_policy = legends_styles._apply_reviewed_template_plot_policy(
            operations,
            graph_name,
            product,
            reference_style,
            style,
            data_snapshot=reference_data,
            restore_plot_styles=False,
        )
        if not reviewed_policy.get("applied"):
            return {
                "ok": False,
                "message": "Verified Mott-Schottky plot visibility, styles, legend, or guides failed.",
                "reviewed_plot_policy": reviewed_policy,
            }
        guide_policy = reviewed_policy.get("mott_schottky_candidate_guides")
        if not isinstance(guide_policy, dict) or not guide_policy.get("applied"):
            return {
                "ok": False,
                "message": "Verified Mott-Schottky candidate guide construction failed.",
                "reviewed_plot_policy": reviewed_policy,
            }
        legend_anchor_policy = objects_io._apply_saved_template_legend_anchor(
            operations,
            graph_name,
            reference_style,
            regenerate=False,
        )
        if not legend_anchor_policy.get("applied"):
            return {
                "ok": False,
                "message": "Verified Mott-Schottky template legend anchor could not be restored.",
                "reviewed_plot_policy": reviewed_policy,
                "legend_anchor_policy": legend_anchor_policy,
            }
        return {
            "ok": True,
            "method": "otpu_then_snapshot_then_reviewed_native_plot_policy_and_candidate_guides",
            "format_theme_applied": False,
            "style_snapshot_applied": True,
            "apply_default_font": False,
            "apply_axis_titles": True,
            "reviewed_plot_policy": reviewed_policy,
            "legend_anchor_policy": legend_anchor_policy,
        }
    if product.product_key == "photocurrent":
        if runtime_theme is None or not runtime_theme.is_file():
            return {
                "ok": False,
                "message": "Verified photocurrent runtime requires its reviewed OTH asset.",
            }
        theme = operations.apply_graph_theme(graph_name, runtime_theme)
        if not getattr(theme, "ok", False):
            return objects_io._verified_otpu_failure(
                theme,
                "Verified photocurrent OTH application failed.",
            )
        snapshot_applied = _origin_style_mimic_mod.apply_style_snapshot(
            operations,
            graph_name,
            reference_style,
            apply_default_font=False,
            apply_axis_titles=True,
        )
        if not snapshot_applied:
            return {
                "ok": False,
                "message": "Verified photocurrent style snapshot application failed.",
            }
        axis_range_policy = axis_ranges._apply_embedded_snapshot_data_axis_range(
            operations,
            graph_name,
            product,
            reference_style_snapshot=reference_style,
            reference_data_snapshot=reference_data,
        )
        if not axis_range_policy.get("applied"):
            return {
                "ok": False,
                "message": "Verified photocurrent current-data axis range application failed.",
                "axis_range_policy": axis_range_policy,
            }
        legend_anchor_policy = objects_io._apply_saved_template_legend_anchor(
            operations,
            graph_name,
            reference_style,
        )
        if not legend_anchor_policy.get("applied"):
            return {
                "ok": False,
                "message": "Verified photocurrent proportional legend anchoring failed.",
                "legend_anchor_policy": legend_anchor_policy,
            }
        legend_policy = spectroscopy_policies._update_verified_photocurrent_legend(
            operations,
            graph_name,
            product.legend_entries,
        )
        if not legend_policy.get("applied"):
            return {
                "ok": False,
                "message": "Verified photocurrent current-sample legend replacement failed.",
                "legend_policy": legend_policy,
            }
        return {
            "ok": True,
            "method": "otpu_then_oth_then_snapshot_then_current_legend",
            "format_theme_applied": True,
            "style_snapshot_applied": True,
            "apply_default_font": False,
            "apply_axis_titles": True,
            "axis_range_policy": axis_range_policy,
            "legend_anchor_policy": legend_anchor_policy,
            "legend_policy": legend_policy,
        }
    if product.product_key in {"EPR", "PL"}:
        if runtime_theme is None or not runtime_theme.is_file():
            return {
                "ok": False,
                "message": f"Verified {product.product_key} OTH runtime copy is unavailable.",
            }
        theme = operations.apply_graph_theme(graph_name, runtime_theme)
        if not getattr(theme, "ok", False):
            return objects_io._verified_otpu_failure(
                theme,
                f"Verified {product.product_key} OTH application failed.",
            )
        snapshot_applied = _origin_style_mimic_mod.apply_style_snapshot(
            operations,
            graph_name,
            reference_style,
            apply_default_font=False,
            apply_axis_titles=True,
        )
        if not snapshot_applied:
            return {
                "ok": False,
                "message": f"Verified {product.product_key} snapshot failed after OTH.",
            }
        if product.product_key == "PL":
            legend_policy = spectroscopy_policies._update_verified_pl_legend(
                operations,
                graph_name,
                product.legend_entries,
            )
            if not legend_policy.get("applied"):
                return {
                    "ok": False,
                    "message": "Verified PL current legend replacement failed.",
                    "legend_policy": legend_policy,
                }
            return {
                "ok": True,
                "method": "otpu_then_oth_then_snapshot_then_current_legend",
                "format_theme_applied": True,
                "style_snapshot_applied": True,
                "apply_default_font": False,
                "apply_axis_titles": True,
                "legend_policy": legend_policy,
            }
        axis_range_policy = axis_ranges._apply_embedded_snapshot_data_axis_range(
            operations,
            graph_name,
            product,
        )
        if not axis_range_policy.get("applied"):
            return {
                "ok": False,
                "message": "Verified EPR current magnetic-field range could not be applied.",
                "axis_range_policy": axis_range_policy,
            }
        label_policy = spectroscopy_policies._update_verified_epr_label_objects(
            operations,
            graph_name,
            product.legend_entries,
        )
        if not label_policy.get("applied"):
            return {
                "ok": False,
                "message": "Verified EPR current DL1/DL2/DL3 labels failed.",
                "label_policy": label_policy,
            }
        return {
            "ok": True,
            "method": "otpu_then_oth_then_snapshot_then_current_data_axis_and_dl_labels",
            "format_theme_applied": True,
            "style_snapshot_applied": True,
            "apply_default_font": False,
            "apply_axis_titles": True,
            "axis_range_policy": axis_range_policy,
            "label_policy": label_policy,
        }
    if product.product_key != "EIS":
        return {"ok": False, "message": f"No OTPU style adapter for {product.product_key}."}
    if runtime_theme is None or not runtime_theme.is_file():
        return {"ok": False, "message": "Verified EIS OTH runtime copy is unavailable."}

    theme = operations.apply_graph_theme(graph_name, runtime_theme)
    if not getattr(theme, "ok", False):
        return objects_io._verified_otpu_failure(theme, "Verified EIS OTH application failed.")
    snapshot_applied = _origin_style_mimic_mod.apply_style_snapshot(
        operations,
        graph_name,
        reference_style,
        apply_default_font=False,
        apply_axis_titles=True,
    )
    if not snapshot_applied:
        return {"ok": False, "message": "Verified EIS snapshot failed after OTH."}
    axis_range_policy = axis_ranges._apply_embedded_snapshot_data_axis_range(
        operations,
        graph_name,
        product,
        reference_style_snapshot=reference_style if isinstance(reference_style, dict) else None,
    )
    if not axis_range_policy.get("applied"):
        return {
            "ok": False,
            "message": "Verified EIS current-data axis range could not be applied.",
            "axis_range_policy": axis_range_policy,
        }
    legend_anchor_policy = objects_io._apply_saved_template_legend_anchor(
        operations,
        graph_name,
        reference_style,
    )
    if not legend_anchor_policy.get("applied"):
        return {
            "ok": False,
            "message": "Verified EIS template legend anchor could not be restored.",
            "legend_anchor_policy": legend_anchor_policy,
        }
    anchor_refresh = objects_io._refresh_graph_for_export(operations, graph_name)
    legend_policy = legends_styles._finalize_reviewed_template_legend(
        operations,
        graph_name,
        product,
        reference_style,
        style,
    )
    if not legend_policy.get("applied"):
        return {
            "ok": False,
            "message": "Verified EIS current legend for slots 3-5 failed.",
            "legend_policy": legend_policy,
        }
    return {
        "ok": True,
        "method": "otpu_then_oth_then_snapshot_then_current_data_axis_and_legend",
        "format_theme_applied": True,
        "style_snapshot_applied": True,
        "apply_default_font": False,
        "apply_axis_titles": True,
        "axis_range_policy": axis_range_policy,
        "legend_anchor_policy": legend_anchor_policy,
        "legend_anchor_refresh": anchor_refresh,
        "legend_policy": legend_policy,
    }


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


def _write_template_format_docs(project_root: Path, run_root: Path, result: dict[str, object]) -> None:
    reports = run_root / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    products = result.get("products") if isinstance(result.get("products"), list) else []
    summary = result.get("summary") if isinstance(result.get("summary"), dict) else {}
    payload = {
        "policy": "Each product records its selected Origin route. Verified fixed bindings use the accepted OTPU asset; adaptive bindings use the accepted OTH+JSON bundle. Explicit exemplar-driven mode uses an isolated reference OPJU copy. Asset registry, data, style and export acceptance gates remain required.",
        "one_to_one_policy": "No product may claim one-to-one replication unless reference and generated graphs use identical per-plot X/Y data and mappings, then pass save/reopen readback, native 600 dpi export, exact decoded-pixel comparison, and manual preview.",
        "summary": summary,
        "products": products,
    }
    (reports / "template_format_executor_summary.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    lines = [
        "# Template-format product executor",
        "",
        "- Origin route: each product below reports the actual selected route and decision; skipped or blocked exports do not claim a completed route.",
        "- Fixed route: a verified `.otpu` asset with the matching fixed data-binding contract.",
        "- Adaptive route: the accepted `.oth` + JSON bundle and the current product's validated data bindings.",
        "- Explicit exemplar-driven mode: an isolated reference OPJU copy with mapped worksheet replacement.",
        "- Asset rule: registry validation and the existing data, style and export acceptance gates apply to the selected route.",
        "- Exactness rule: compare only graphs built from identical per-plot X/Y data and mappings; one-to-one replication is not claimed until save/reopen readback, native 600 dpi export, zero decoded-pixel difference, and manual preview all pass.",
        "- Style rule: line width, fonts, axes, layers, plot types, legend geometry, and other graph formatting are compared with the selected exemplar rather than forced to global constants.",
        "",
        f"- Run root: {render_output_path(run_root, project_root=project_root)}",
        f"- Product count: {summary.get('product_count', '')}",
        f"- Accepted/success count: {summary.get('accepted_count', summary.get('success_count', ''))}",
        f"- Blocked count: {summary.get('blocked_count', '')}",
        f"- Failed count: {summary.get('failed_count', '')}",
    ]
    for product in products:
        if not isinstance(product, dict):
            continue
        decision = product.get("origin_style_decision")
        decision = decision if isinstance(decision, dict) else {}
        selected_mode = decision.get("selected_mode") or product.get("template_format_mode") or "not executed"
        reason = str(decision.get("reason_code") or "")
        lines.append(
            f"- {product.get('product_key') or product.get('type') or 'Product'}: "
            f"{selected_mode}" + (f" ({reason})" if reason else "")
        )
    (reports / "template_format_executor_summary.md").write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
