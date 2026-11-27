"""Per-type calculation helpers, split into one module per data type.

The public import path ``src.processors.calculations`` is unchanged; every name
that other code or tests import is re-exported here.
"""

from __future__ import annotations

from .bet import bet_numeric, bet_processed_table
from .common import linear_r_squared, linear_regression, local_peak_positions, scipy_peak_positions
from .condition_screening import condition_screening_numeric
from .dispatch import build_processed_table, type_specific_results
from .epr import (
    epr_frequency_for_field,
    epr_frequency_lookup,
    epr_g_candidate,
    epr_g_candidate_blocked_reason,
    epr_numeric,
    normalize_epr_magnetic_field_unit,
)
from .hplc_lc import (
    build_hplc_lc_manual_review_reason,
    build_hplc_lc_plot_intent,
    classify_hplc_lc_exported_table,
    extract_hplc_lc_calibration_candidate,
    extract_hplc_lc_chromatogram_candidate,
    extract_hplc_lc_peak_table_candidate,
    lc_export_mode,
)
from .mott_schottky import mott_schottky_numeric
from .spectral import spectral_package_baseline_records
from .uvvis import uvvis_processed_table, uvvis_transmittance_percent_processed_table
from .xps import xps_export_results, xps_numeric_curves, xps_package_results
