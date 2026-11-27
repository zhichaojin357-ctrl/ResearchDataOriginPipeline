"""Instrument processed table dispatch and compatibility re-exports."""
from __future__ import annotations

from src.core.template_product_common import TargetPairing, _build_processed_plot_table
from src.core.remaining_template_products import _build_remaining_processed_plot_table
from src.core.xps_heterojunction import XpsFitRecord

from . import models as _models_mod
from . import helpers as _helpers_mod

from . import tables_bet_uvvis as _tables_bet_uvvis_mod
from . import tables_xrd as _tables_xrd_mod
from . import tables_ftir_xy as _tables_ftir_xy_mod


def _build_template_aligned_first_batch_table(
    pairing: TargetPairing,
    template: _models_mod.TemplateCandidate,
    *,
    xps_component_fill_mode: str,
    origin_style_mode: str = "auto",
    xps_records: list[XpsFitRecord] | None = None,
) -> dict[str, object]:
    if pairing.product_key == "BET":
        aligned = _tables_bet_uvvis_mod._build_template_bet_multisource_table(
            pairing,
            template,
            origin_style_mode=origin_style_mode,
        )
        if aligned is not None:
            return aligned
    if pairing.product_key == "XRD":
        aligned = _tables_xrd_mod._build_template_xrd_multisource_table(pairing, template)
        if aligned is not None:
            return aligned
    headers, rows, labels = _build_processed_plot_table(
        pairing,
        xps_component_fill_mode=xps_component_fill_mode,
        xps_records=xps_records,
    )
    plotted_series_count = (
        sum(
            1
            for header in headers
            if not str(header).casefold().endswith("_binding_energy_ev")
        )
        if pairing.product_key == "XPS_in_situ"
        else len(headers) - 1
    )
    return {
        "headers": headers,
        "rows": rows,
        "labels": labels,
        "alignment": _helpers_mod._template_alignment_payload(pairing, template, pairing.data_paths, plotted_series_count, "fallback_existing_first_batch_builder"),
    }


def _build_template_aligned_remaining_table(
    pairing: TargetPairing,
    template: _models_mod.TemplateCandidate,
    *,
    origin_style_mode: str = "otpu",
    uvvis_cache: _models_mod.UvvisProcessedCache | None = None,
) -> dict[str, object]:
    if pairing.product_key in {"UV-vis DRS", "Tauc"}:
        return _tables_bet_uvvis_mod._build_template_uvvis_table(pairing, template, origin_style_mode=origin_style_mode, processed_cache=uvvis_cache)
    if pairing.product_key in {"Raman", "PL", "photocurrent", "FTIR", "Mott-Schottky"}:
        aligned = _tables_ftir_xy_mod._build_template_xy_multisource_table(
            pairing,
            template,
            origin_style_mode=origin_style_mode,
        )
        if aligned is not None:
            return aligned
    headers, rows, labels = _build_remaining_processed_plot_table(pairing)
    return {
        "headers": headers,
        "rows": rows,
        "labels": labels,
        "alignment": _helpers_mod._template_alignment_payload(pairing, template, pairing.data_paths, len(headers) - 1, "fallback_existing_remaining_builder"),
    }

from .tables_common import (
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
    _template_xy_labels,
    _template_series_label_from_path,
    _template_pairing_display_labels,
)
from .tables_bet_uvvis import (
    _build_template_bet_multisource_table,
    _build_template_uvvis_table,
    _template_explicit_bet_files,
    _template_bet_generic_isotherm_rows,
    _template_bet_contract_sort_key,
    _template_bet_series_label_from_path,
    _select_template_bet_candidate_cohort,
)
from .tables_xrd import (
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
)
from .tables_ftir_xy import (
    _build_template_xy_multisource_table,
    _project_ftir_binding_contract_path,
    _load_ftir_verified_binding_contract,
    _template_ftir_series_label,
    _template_ftir_candidate_files,
    _build_template_ftir_multisource_table,
    _template_mott_candidate_files,
    _template_mott_schottky_rows,
    _template_mott_schottky_legend_label,
)
from .tables_eis_epr import (
    _build_template_eis_table,
    _build_template_eis_overlay_table,
    _build_template_eis_explicit_overlay_table,
    _build_template_epr_table,
    _template_explicit_epr_traces,
    _template_epr_explicit_label,
    _validate_template_epr_common_x,
    _select_template_epr_group,
    _infer_template_epr_reference_dir,
)
