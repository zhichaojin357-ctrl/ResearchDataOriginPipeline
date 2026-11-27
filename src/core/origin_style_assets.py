"""Compatibility re-export facade for :mod:`src.core.style_assets`."""
from __future__ import annotations

import json
import hashlib
import math
import re
import shutil
import tempfile
import csv
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from src.core.file_utils import file_sha256
from src.core.image_artifacts import expected_raster_pixels, validate_tif_physical_resolution
from src.core.output_sanitizer import render_output_path, scrub_output_text
from src.origin.conformance import compare_style_snapshots
from src.origin import operations as _origin_operations_mod
from src.origin.operations import connect_origin, quote_labtalk, safe_origin_name
from src.origin import style_mimic as _style_mimic_mod
from src.origin.style_mimic import apply_style_snapshot, read_graph_style_snapshot
from src.origin import style_registry as _style_registry_mod
from src.origin.style_registry import load_origin_style_manifest, resolve_origin_style_asset
from src.origin.template_binding import resolve_template_binding_contract
from src.origin.template_format import parse_origin_dataset_reference
from src.origin.xrd_annotations import (
    _create_reviewed_text,
    _finite_number,
    _graph_layer,
    _graph_object,
    _hide_layer_legend,
    _positive_int,
    _safe_object_name,
)

from src.core.style_assets.models import (
    DEFAULT_STYLE_ASSET_ROOT,
    PLOT_STYLE_READBACK_OPTIONS,
    PREVIEW_MANIFEST_FIELDS,
    DIRECT_TEMPLATE_CLEARABLE_FIELDS,
    OriginStyleAssetExportItem,
    OriginStyleAssetExportPlan,
    OriginStyleAssetReplayItem,
    OriginStyleAssetReplayPlan,
    _manifest_snapshot_counts,
    _load_template_plan_items,
    _export_item_from_template_plan_row,
    _style_source_theme_from_plan,
    TEMPLATE_PRESERVABLE_FILL_COLOR_OPTIONS,
    _origin_column_letters,
    _format_origin_dataset_reference,
    _stable_json_sha256,
    _json_safe_value,
    _merge_origin_style_manifest_entries,
    _origin_style_manifest_schema_version_for_write,
    _origin_style_manifest_for_write,
    _preview_fields_should_clear,
    _entry_key,
    _accepted_comparison_items,
    _metadata_for_product,
    _product_dir_for_type,
    _graph_page_from_metadata,
    _theme_graph_page_from_metadata,
    _theme_source_opju_from_metadata,
    _type_key,
    _existing_path,
    _metadata_artifact_path,
    _run_artifact_path,
    _copy_preview,
    _relative_or_absolute,
    _to_float,
)
from src.core.style_assets.data_snapshot import (
    read_graph_data_snapshot,
    compare_graph_data_snapshots,
    _graph_plot_data_record,
    _read_dataset_mask_rows,
    _read_dataset_mask_rows_uncached,
    _read_mask_rows_in_blocks,
    _read_mask_rows_individually,
    _read_explicit_plot_mappings,
    _cached_worksheet_data,
    _resolve_corresponding_x_column,
    _x_column_from_designations,
    _normalized_column_designation,
    _x_column_from_origin_findx,
    _read_worksheet_data_with_fallback,
    _activate_graph_layer_for_style_readback,
    _read_plot_style_properties,
)
from src.core.style_assets.replay_helpers import (
    _read_plot_labtalk_options,
    _read_fresh_template_filled_plot_colors,
    _build_clobbered_template_fill_contracts,
    _replay_xrd_standard_card_annotations,
    _create_replay_reviewed_line,
    _merge_replay_worksheet_column_record,
    _replay_column_values_equal,
    _fresh_template_axis_title_gate,
    _fresh_template_reference_axis_titles_bold,
    _write_fresh_template_replay_failure,
    _export_replay_graph,
    _export_replay_tif_with_physical_validation,
    _compare_replay_pngs,
    _write_replay_summary,
)
from src.core.style_assets.export import (
    build_origin_style_asset_export_plan,
    export_origin_style_assets,
)
from src.core.style_assets.replay import (
    run_origin_style_asset_replay,
    build_origin_style_asset_replay_plan,
    _replay_compare_one_item,
    _replay_fresh_graph_template_same_data,
)
