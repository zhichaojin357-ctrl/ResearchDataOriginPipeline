"""Data models, constants, and header classifiers for template product building."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from src.core.template_product_common import ProductContext
from src.origin.user_style import ResolvedPlotStyle


TEMPLATE_TARGET_TYPES = (
    "BET",
    "XPS_in_situ",
    "XPS_non_in_situ",
    "XRD",
    "EPR",
    "EIS",
    "Raman",
    "UV-vis DRS",
    "Tauc",
    "PL",
    "photocurrent",
    "FTIR",
    "Mott-Schottky",
)

TEMPLATE_ACCEPTED_TYPES = TEMPLATE_TARGET_TYPES

TEMPLATE_EXEMPLAR_DRIVEN_TARGET_TYPES = TEMPLATE_TARGET_TYPES

UvvisProcessedTable = tuple[list[str], list[list[float | str | None]]]

UvvisProcessedCache = dict[tuple[Path, str], UvvisProcessedTable]

TEMPLATE_TYPE_DIRS = {
    "BET": "BET",
    "XPS_in_situ": "XPS_in_situ",
    "XPS_non_in_situ": "XPS_non_in_situ",
    "XRD": "XRD",
    "EPR": "EPR",
    "EIS": "EIS",
    "Raman": "Raman",
    "UV-vis DRS": "UV_vis_DRS",
    "Tauc": "Tauc",
    "PL": "PL",
    "photocurrent": "photocurrent",
    "FTIR": "FTIR",
    "Mott-Schottky": "Mott_Schottky",
}

TEMPLATE_STATUS_NAMES = ("accepted", "blocked", "skipped", "failed")

TEMPLATE_PRODUCT_SLUGS = {
    "BET": "BET_BOBC_exemplar",
    "XPS_in_situ": "XPS_in_situ_BOBC_exemplar",
    "XPS_non_in_situ": "XPS_non_in_situ_BOBC_BC_exemplar",
    "XRD": "XRD_BOBC_exemplar",
    "EPR": "EPR_OH_overlay_exemplar",
    "EIS": "EIS_BOBC_exemplar",
    "Raman": "Raman_BOBC_exemplar",
    "UV-vis DRS": "UV_vis_DRS_BOBC_exemplar",
    "Tauc": "Tauc_BOBC_exemplar",
    "PL": "PL_BOBC_exemplar",
    "photocurrent": "photocurrent_BOBC_exemplar",
    "FTIR": "FTIR_BOBC_CWO_exemplar",
    "Mott-Schottky": "Mott_Schottky_exemplar",
}

FIRST_BATCH_TYPES = {"BET", "XPS_in_situ", "XPS_non_in_situ", "XRD", "EPR"}

SKIPPED_TEMPLATE_TYPES = (
    {
        "type": "HPLC/LC",
        "status": "skipped",
        "reason": "No reviewed OPJU exemplar is available; conversion/selectivity/yield and product identity remain deferred.",
    },
    {
        "type": "reaction_condition_screening",
        "status": "skipped",
        "reason": "No clear reviewed data table plus OPJU pair is available for final template product generation.",
    },
)

PREFERRED_EPR_TEMPLATE_DIR_PARTS = (
    "\u7ed3\u679c\u6c47\u603b",
    "EPR",
    "final_EPR_OPJU_package_20260602",
    "origin_files",
)

OriginExporter = Callable[[ProductContext, ResolvedPlotStyle], dict[str, object]]

PROJECT_LOCAL_TEMPLATE_SOURCES = frozenset({"project_origin_style_asset", "embedded_template_snapshot"})


@dataclass(frozen=True)
class TemplateCandidate:
    product_key: str
    path: Path
    source: str
    path_score: int = 0
    status: str = "unvalidated"
    graph_page: str = ""
    layer_count: int = 0
    plot_count: int = 0
    reason: str = ""
    metadata: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class TemplateSelection:
    product_key: str
    status: str
    selected: TemplateCandidate | None = None
    candidates: tuple[TemplateCandidate, ...] = ()
    reason: str = ""


@dataclass(frozen=True)
class TemplateAcceptance:
    status: str
    visual_acceptance: bool
    line_width_acceptance: bool
    axis_title_acceptance: bool
    exemplar_similarity: bool
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class TemplateProductBuilderOptions:
    pairing_path: Path
    output_root: Path | None = None
    with_origin: bool = False
    timestamp: str | None = None
    f_drive_template_root: Path | None = None
    xps_reference_template_root: Path | None = None
    xps_non_in_situ_template_root: Path | None = None
    user_style_path: Path | None = None
    run_scope: str = "template_product_builder_all_types"
    command_name: str = "template-product-builder-all-types"
    product_slug_version: str = "template"
    global_style_override: dict[str, object] | None = None
    eis_strict_semicircle_branch: bool = False
    xps_reference_templates_for_all_xps: bool = False
    xps_templates_from_reference_only: bool = False
    xps_smooth_gradient_fill: bool = False
    cleanup_empty_run_layout_dirs: bool = False
    project_style_asset_fallback: bool = False
    prefer_project_style_assets: bool = False
    external_reference_preview_comparison: bool = False
    asset_only: bool = False
    exemplar_driven: bool = False
    compact_output: bool = False
    only_type: str | None = None
    style_replay_report: Path | None = None
    origin_style_mode: str = "auto"
    # Parallel task-owned Origin processes for product export; 1 keeps the
    # historical in-thread sequence and 0 chooses automatically.  The
    # machine-wide slot limit still applies.
    origin_workers: int = 1


ORIGIN_STYLE_MODES = frozenset({"auto", "otpu", "oth-json"})


def _normalized_origin_style_mode(value: str) -> str:
    normalized = str(value or "auto").strip().casefold()
    if normalized not in ORIGIN_STYLE_MODES:
        allowed = ", ".join(sorted(ORIGIN_STYLE_MODES))
        raise ValueError(f"origin_style_mode must be one of: {allowed}")
    return normalized


def template_plot_type_for_header(product_key: str, header: str, default_plot_type: str) -> str:
    if product_key.startswith("XPS") and "_component_" in header:
        return default_plot_type
    if product_key == "XRD" and is_template_xrd_reference_stick_header(header):
        return "column"
    return default_plot_type


def is_template_xrd_reference_stick_header(header: str) -> bool:
    text = str(header).casefold()
    return "jcpds" in text or "pdf" in text or "card_sticks" in text or "reference_sticks" in text


def is_template_xps_component_curve_header(header: str) -> bool:
    return (
        "_component_" in header
        and not header.endswith("_fill_baseline")
        and not header.endswith("_fill_upper")
    )


def is_template_xps_component_fill_upper_header(header: str) -> bool:
    return "_component_" in header and header.endswith("_fill_upper")


def is_template_xps_component_fill_baseline_header(header: str) -> bool:
    return header.endswith("_fill_baseline")


def template_xps_component_fill_pairs(headers: list[str]) -> list[tuple[int, int]]:
    pairs: list[tuple[int, int]] = []
    series_headers = headers[1:]
    for plot_index, header in enumerate(series_headers, start=1):
        if not (
            is_template_xps_component_curve_header(header)
            or is_template_xps_component_fill_upper_header(header)
        ):
            continue
        baseline_plot_index = plot_index + 1
        baseline_header_index = baseline_plot_index - 1
        if baseline_header_index < len(series_headers) and is_template_xps_component_fill_baseline_header(series_headers[baseline_header_index]):
            pairs.append((plot_index, baseline_plot_index))
    return pairs


def _coerce_csv_cell(value: str) -> float | str | None:
    text = str(value).strip()
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        return text
    return number if math.isfinite(number) else text


def _number_matches(value: object, expected: float, tolerance: float = 0.01) -> bool:
    try:
        return abs(float(value) - expected) <= tolerance
    except (TypeError, ValueError):
        return False


def _to_float(value: object) -> float | None:
    try:
        if value is None or value == "":
            return None
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _list_value(values: list[float], index: int) -> float | None:
    if index < 0 or index >= len(values):
        return None
    value = values[index]
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None
