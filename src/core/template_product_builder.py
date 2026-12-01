"""Compatibility re-export facade for :mod:`src.core.template_builder`."""
from __future__ import annotations

import csv
import json
import math
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Callable
from src.core.file_utils import file_sha256
from src.core.image_artifacts import expected_raster_pixels, validate_tif_physical_resolution
from src.core.output_sanitizer import render_output_path, scrub_output_text
from src.core.plot_labels import XRD_X_AXIS_TITLE, XRD_Y_AXIS_TITLE
from src.core.template_product_common import (
    FORBIDDEN_LABELS,
    ProductContext,
    TargetPairing,
    XPS_IN_SITU_REVIEWED_VERTICAL_OFFSETS,
    _build_processed_plot_table,
    _copy_inputs,
    _copy_reference,
    _csv_header,
    _forbidden_claims,
    _load_pairing_items,
    _manual_items,
    _reference_policy_notes,
    _relative_to_run,
    _selected_relative_paths,
    _series_sample_name,
    _write_csv,
    _xps_in_situ_sample_files,
    _xps_non_in_situ_sample_files,
    extract_xrd_raw_data_rows,
    build_default_root_map,
    load_target_pairings,
)
from src.core import epr_jeol as _epr_jeol_mod
from src.core.epr_jeol import read_verified_jeol_export_series
from src.core import epr_overlay as _epr_overlay_mod
from src.core.epr_overlay import DEFAULT_EPR_GROUPS
from src.core.remaining_template_products import (
    _build_remaining_processed_plot_table,
    _coerced_xy_rows,
    load_remaining_pairings,
)
from src.core.project import ensure_output_path_separate_from_inputs
from src.core.runtime_paths import create_run_output_layout, resolve_output_root
from src.core import table_reader as _table_reader_mod
from src.core.table_reader import coerce_numeric_rows, read_table
from src.core.template_product_tables import interpolate_sorted_grid
from src.core.template_product_previews import (
    _make_template_preview_side_by_side,
    _resize_template_preview_to_height,
    _resize_template_preview_to_width,
    _template_preview_difference_metrics,
    make_template_preview_comparison,
)
from src.core.xrd_no_card_overlay import xrd_no_card_offset_for_index
from src.core import xrd_jade as _xrd_jade_mod
from src.core.xrd_jade import DEFAULT_DATABASE_STEM, JadeIndex
from src.core import xps_heterojunction as _xps_heterojunction_mod
from src.core.xps_heterojunction import (
    XpsFitRecord,
    XpsHeterojunctionOptions,
    _component_key,
    _select_best_records,
    build_comparison_plan,
    load_xps_fit_workbooks,
)
from src.origin import conformance as _origin_conformance_mod
from src.origin.conformance import compare_style_snapshots
from src.origin.embedded_template_snapshots import (
    embedded_template_path,
    embedded_template_snapshot_dict,
)
from src.origin import operations as _origin_operations_mod
from src.origin.operations import (
    avoid_native_legend_overlap,
    auto_origin_workers,
    connect_origin,
    quote_labtalk,
    run_origin_jobs,
)
from src.origin import style_registry as _style_registry_mod
from src.origin.style_registry import (
    load_origin_style_manifest,
    origin_style_asset_read_scope,
    origin_style_asset_runtime_validated,
    origin_style_manifest_path,
    read_origin_style_json,
    resolve_origin_style_asset,
    resolve_origin_runtime_style_asset,
)
from src.origin import style_mimic as _style_mimic_mod
from src.origin.style_mimic import (
    OpjuStyleSnapshot,
    apply_style_snapshot,
    extract_style_snapshot,
    read_graph_style_snapshot,
)
from src.origin.text_format import origin_bold_text
from src.origin.user_style import (
    ResolvedPlotStyle,
    load_user_plot_style,
    resolve_user_plot_style,
)
from src.processors.base import safe_name
from src.processors.calculations import (
    bet_processed_table,
    mott_schottky_numeric,
    uvvis_processed_table,
    uvvis_transmittance_percent_processed_table,
)
from src.processors import eis as _eis_mod
from src.processors.eis import EisPoint, clean_eis_file

from src.core.template_builder.models import (
    TEMPLATE_TARGET_TYPES,
    TEMPLATE_ACCEPTED_TYPES,
    TEMPLATE_EXEMPLAR_DRIVEN_TARGET_TYPES,
    UvvisProcessedTable,
    UvvisProcessedCache,
    TEMPLATE_TYPE_DIRS,
    TEMPLATE_STATUS_NAMES,
    TEMPLATE_PRODUCT_SLUGS,
    FIRST_BATCH_TYPES,
    SKIPPED_TEMPLATE_TYPES,
    PREFERRED_EPR_TEMPLATE_DIR_PARTS,
    OriginExporter,
    PROJECT_LOCAL_TEMPLATE_SOURCES,
    TemplateCandidate,
    TemplateSelection,
    TemplateAcceptance,
    TemplateProductBuilderOptions,
    ORIGIN_STYLE_MODES,
    _normalized_origin_style_mode,
    template_plot_type_for_header,
    is_template_xrd_reference_stick_header,
    is_template_xps_component_curve_header,
    is_template_xps_component_fill_upper_header,
    is_template_xps_component_fill_baseline_header,
    template_xps_component_fill_pairs,
    _coerce_csv_cell,
    _number_matches,
    _to_float,
    _list_value,
)
from src.core.template_builder.helpers import (
    _style_asset_snapshot_counts,
    _manifest_positive_int,
    _safe_manifest_entry,
    _preferred_template_xps_graph_name,
    _normalized_xps_graph_key,
    _template_target_types,
    _template_type_root,
    _relative_to_root,
    _versioned_template_slug,
    _template_alignment_payload,
    _template_style_shape_payload,
    _template_epr_origin_processing_plan_path,
    _template_plan_relative_path,
    _resolve_template_plan_path,
    _write_columns_csv,
    _strict_style_readback,
    _font_is_arial_or_unreported,
    _axis_title_bold_readback,
    _legend_no_frame_readback,
    _legend_bold_readback,
    _template_xps_sample_display_label,
    _read_template_csv_table,
    _xps_spin_orbit_suffix,
    _xps_element_from_title,
    _xps_default_region_label,
    _style_snapshot_payload,
    _visible_legend_frame_fields,
    _legend_frame_effectively_invisible,
    _legend_frame_matches_exemplar,
    _reported_numeric_fields_match,
    _reported_string_fields_match,
    _template_source_files_for_completeness,
    _read_template_product_metadata,
    _resolve_run_relative_artifact,
    _template_plot_count,
    _template_product_plot_count,
    _template_product_conformance,
    _template_style_match_ratio,
    _template_text_only_legend_policy,
    _metadata_product_key,
    _product_key_from_f_drive_path,
    _is_f_drive_xps_path,
    _has_in_situ_token,
    _template_path_score,
    _xps_reference_path_score_bonus,
    _xps_non_in_situ_stacked_path_bonus,
    _cleanup_empty_run_layout_dirs,
    _cleanup_compact_transient_dirs,
    _is_relative_to,
    _ensure_template_type_dirs,
    _candidate_to_dict,
    _line_widths_accepted,
    _csv_y_bounds,
    _csv_bounds_for_columns,
    _safe_metadata_paths,
    _template_run_relative_path,
    _template_display_path,
    _safe_metadata_path,
    _safe_metadata_payload,
    _safe_metadata_text,
    _path_for_summary,
)
from src.core.template_builder.discovery import (
    classify_template_candidates,
    classify_template_xps_reference_candidates,
    classify_template_xps_non_in_situ_candidates,
    build_template_candidate_pool,
    build_external_reference_candidate_pool,
    classify_template_f_drive_xps_reference_candidates,
    classify_template_project_style_asset_candidates,
    scan_template_f_drive_template_paths,
    scan_template_optional_template_paths,
    validate_template_candidates,
    select_template,
    _select_external_reference_template,
    _external_reference_source_path,
    _select_template_xps_template_for_product,
    _merge_global_style_override,
    _build_pairing_template_candidates,
    _embedded_template_candidate,
    _extract_template_product_reference_snapshot,
    _copy_template_for_scan,
    _candidate_status_from_snapshot_payload,
    _candidate_reason_from_payload,
    _prioritized_template_validation_targets,
    _extract_template_snapshot_in_isolated_process,
    _snapshot_helper_owned_pids,
)
from src.core.template_builder.tables import (
    _build_template_aligned_first_batch_table,
    _build_template_aligned_remaining_table,
    _build_template_bet_multisource_table,
    _build_template_uvvis_table,
    _template_explicit_bet_files,
    _template_bet_generic_isotherm_rows,
    _template_bet_contract_sort_key,
    _template_bet_series_label_from_path,
    _select_template_bet_candidate_cohort,
    _build_template_xrd_multisource_table,
    _template_xrd_target_sample_series_count,
    _template_xrd_normalized_offset_rows,
    _template_xrd_reference_stick_series,
    _template_xrd_has_reference_card,
    _template_xrd_explicit_jade_card_config,
    _template_xrd_explicit_jade_database_dirs,
    _template_xrd_explicit_jade_reference_stick_series,
    _template_xrd_reference_card_files,
    _template_xrd_reference_card_peaks,
    _template_xrd_reference_stick_values,
    _xrd_legend_label,
    _build_template_xy_multisource_table,
    _project_ftir_binding_contract_path,
    _load_ftir_verified_binding_contract,
    _template_ftir_series_label,
    _template_ftir_candidate_files,
    _build_template_ftir_multisource_table,
    _template_same_x_overlay_table,
    _template_exact_shared_x_overlay_table,
    _template_independent_xy_table,
    _numeric_xy_points,
    _interpolated_series_y,
    _template_candidate_files,
    _template_ordered_candidate_paths,
    _template_data_hint_paths,
    _template_unique_paths,
    _template_xy_suffixes,
    _template_explicit_raman_files,
    _template_pl_candidate_files,
    _template_explicit_pl_files,
    _template_photocurrent_candidate_files,
    _template_explicit_photocurrent_files,
    _template_numbered_series_sort_key,
    _template_xy_series_label,
    _template_photocurrent_series_sort_key,
    _template_photocurrent_series_label,
    _canonical_material_label,
    _template_mott_candidate_files,
    _template_mott_schottky_rows,
    _template_mott_schottky_legend_label,
    _template_xy_labels,
    _template_series_label_from_path,
    _build_template_eis_table,
    _template_pairing_display_labels,
    _build_template_eis_overlay_table,
    _build_template_eis_explicit_overlay_table,
    _build_template_epr_table,
    _template_explicit_epr_traces,
    _template_epr_explicit_label,
    _validate_template_epr_common_x,
    _select_template_epr_group,
    _infer_template_epr_reference_dir,
)
from src.core.template_builder.plans import (
    prepare_template_product,
    _write_template_origin_processing_plan,
    _write_template_identity_origin_processing_plan,
    _write_template_ftir_origin_processing_plan,
    _write_template_xrd_origin_processing_plan,
    _write_template_xps_origin_processing_plan,
    _xps_raw_component_peak_binding_energy,
    _select_template_xps_records_for_origin_processing,
    _xps_raw_series,
    _xps_raw_series_any,
)
from src.core.template_builder.origin_export import (
    _export_native_tif_with_physical_validation,
    _OriginLifecycleFinalizationError,
    _prepare_template_epr_origin_processed_workbook,
    _template_epr_origin_processing_script_legacy_three_trace,
    _template_epr_origin_processing_script,
    _xps_peak_annotations_from_processed_data,
    _assign_xps_peak_text,
)
from src.core.template_builder.acceptance import (
    template_acceptance_status,
    _require_asset_only_style_integrity,
    _adaptive_oth_json_detached_acceptance,
    _native_600dpi_evidence_passes,
    _build_template_acceptance,
    _has_independent_reference_preview,
    _independent_preview_path_available,
    _is_template_base_origin_status,
    _export_exemplar_axis_title_bold_required,
    _style_snapshot_axis_title_bold_required,
    _is_cached_style_package_origin_status,
    _is_saved_format_theme_origin_status,
    _is_verified_graph_template_origin_status,
    _relevant_strict_readback_values,
    _adaptive_oth_json_strict_readback_values,
    _line_widths_match_exemplar_conformance,
    _saved_style_asset_exemplar_readback,
    _template_conformance_acceptance_reasons,
    _write_template_product_metadata,
    _external_reference_template_metadata,
    _write_template_per_type_report,
    _template_origin_processing_report_summary,
    _template_product_summary,
    _blocked_product_record,
    _failed_product_record,
    _with_label_audit_status,
    _label_audit_passes,
    _append_template_acceptance_note,
    _is_verified_graph_template_preview_product,
    _is_saved_style_asset_preview_product,
    _style_replay_key,
    _load_independent_style_replay_evidence,
    _load_manifest_bound_otpu_replay_evidence,
    _validate_independent_style_replay_item,
    _validate_manifest_bound_graph_template_evidence,
    _is_embedded_template_snapshot_preview_product,
    _is_xrd_clean_rebuild_preview_product,
    _template_strict_visual_reasons,
    _template_style_data_binding_reasons,
    _template_preview_review_reasons,
    _embedded_template_snapshot_strict_visual_reasons,
)
from src.core.template_builder.reports import (
    _unfinished_or_unpaired_exemplar_report_items,
    _write_template_preview_comparison,
    _synchronize_template_product_acceptance_artifacts,
    _merged_template_acceptance_notes,
    _synchronize_template_product_report,
    _write_template_data_completeness,
    _write_template_run_reports,
    _write_template_final_summary,
    _write_template_manual_review,
    _write_template_per_type_status,
    _write_template_selection_summary,
    _write_template_visual_acceptance_summary,
    _write_template_conformance_summary,
    _write_template_root_cause_audit,
    _write_template_visual_contract,
    _write_template_root_cause_fix_summary,
    _write_template_discovery_doc,
    _write_template_no_label_audit,
)
from src.core.template_builder.runner import (
    run_template_product_builder_all_types,
    _repair_exemplar_driven_pairings,
    _repair_mott_pairings,
    _select_preferred_epr_exemplar_pairing,
    _preferred_epr_exemplar_score,
    _mott_pairing_needs_repair,
    _select_mott_exemplar_pairing,
    _mott_exemplar_score,
    _mott_adjacent_data_files,
    _skipped_template_types,
)
