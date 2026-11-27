"""Compatibility re-export facade for :mod:`src.core.template_format`."""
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
from dataclasses import (
    dataclass,
    replace,
)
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
from src.core.output_sanitizer import (
    render_output_path,
    scrub_output_text,
)
from src.core.origin_runtime import cleanup_origin_runtime_directory as _cleanup_origin_runtime_directory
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
from src.origin.template_binding import validate_template_source_bindings
from src.origin.template_format import (
    build_template_dataset_updates,
    build_template_format_plan,
    parse_origin_dataset_reference,
)
from src.origin.text_format import origin_bold_text
from src.origin.user_style import (
    ResolvedPlotStyle,
    apply_resolved_style_overrides,
)
from src.processors.base import safe_name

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
from src.core.template_format.otpu_binding import (
    _strict_adaptive_source_validation,
    _prepare_verified_otpu_binding,
    _prepare_verified_xps_in_situ_otpu_binding,
    _prepare_verified_xps_non_in_situ_otpu_binding,
    _prepare_verified_bet_otpu_binding,
    _prepare_verified_eis_otpu_binding,
    _prepare_verified_epr_otpu_binding,
    _prepare_verified_pl_otpu_binding,
    _prepare_verified_raman_otpu_binding,
    _prepare_verified_mott_otpu_binding,
    _prepare_verified_photocurrent_otpu_binding,
    _prepare_verified_ftir_otpu_binding,
    _prepare_verified_uvvis_otpu_binding,
)
from src.core.template_format.otpu_workbook import (
    _populate_verified_otpu_workbook,
    _apply_verified_otpu_post_plot_style,
)
from src.core.template_format.routing import (
    _normalize_origin_style_mode,
    _style_asset_display_path,
    _style_execution_decision,
    _style_execution_metadata,
    _attach_style_execution_decision,
    _saved_theme_reference_policy,
    _binding_contract_for_asset,
    _adaptive_asset_complete,
    _resolve_origin_style_execution_route,
)
from src.core.template_format.export_oth_json import (
    _export_saved_format_theme_product_with_origin,
    _export_external_reference_preview_if_requested,
    _apply_external_reference_plot_sequence,
)
from src.core.template_format.export_fallback import _export_template_snapshot_fallback_product_with_origin
from src.core.template_format.export_otpu import _export_verified_graph_template_product_with_origin
from src.core.template_format.export_base import (
    apply_template_base_data_replacement,
    export_template_base_product_with_origin,
    _export_template_base_product_with_origin_impl,
)
from src.core.template_format.dispatch import (
    build_template_product_builder_options,
    run_template_format_executor,
    _with_default_xps_non_in_situ_template_root,
    _write_template_format_docs,
)
