from __future__ import annotations

from pathlib import Path
from src.core.template_product_common import ProductContext
from src.processors.base import safe_name
from src.core.template_format.constants import (
    VERIFIED_FTIR_LAST_CURVE_TRANSLATE_ANNOTATIONS,
    VERIFIED_FTIR_RAW_TO_PLOTTED_OFFSETS,
    VERIFIED_FTIR_SERIES_LABELS,
)
from src.core.template_format.bindings.common import (
    _binding_failure,
    _build_paired_xy_ranges,
    _load_verified_contract,
    _schema_matches,
    _sorted_contract_plots,
    _validate_exact_paired_headers_and_rows,
    _validate_layer1_sequential_plots,
)


def _prepare_verified_ftir_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    contract, failure = _load_verified_contract(
        product,
        {"FTIR"},
        "ftir",
        contract_path,
        wrong_product_message="Verified FTIR binding received a non-FTIR product.",
        unavailable_message="The reviewed FTIR template binding contract is unavailable.",
    )
    if failure is not None:
        return failure
    source_schema = dict(contract.source_schema)
    raw_offsets = source_schema.get("raw_to_plotted_vertical_offsets")
    annotation_offsets = source_schema.get("last_origin_curve_translate_annotations")
    contract_labels = source_schema.get("source_series_labels")
    raw_offsets_match = (
        isinstance(raw_offsets, list)
        and tuple(raw_offsets) == VERIFIED_FTIR_RAW_TO_PLOTTED_OFFSETS
    )
    if (
        not _schema_matches(
            source_schema,
            {
                "status": "ready",
                "layout": "paired_xy_columns",
                "worksheet_layout": "one_sheet_three_independent_xy_pairs_with_reserved_cd",
                "source_csv_indices": [0, 1, 2, 3, 4, 5],
                "x_header_suffix": "_wavenumber_cm-1",
                "y_header_suffix": "_transmittance",
                "transform": "independent_ftir_xy_pairs_with_explicit_reference_vertical_offsets_without_interpolation_smoothing_or_normalization",
            },
            require_ungrouped=False,
        )
        or not raw_offsets_match
    ):
        return _binding_failure(
            "FTIR contract must define the reviewed independent paired-XY layout "
            "and exact raw-to-plotted net offsets."
        )
    if (
        not isinstance(annotation_offsets, list)
        or tuple(annotation_offsets) != VERIFIED_FTIR_LAST_CURVE_TRANSLATE_ANNOTATIONS
        or not isinstance(contract_labels, list)
        or tuple(str(value) for value in contract_labels) != VERIFIED_FTIR_SERIES_LABELS
        or not _schema_matches(source_schema, {"plot_type": "line"})
    ):
        return _binding_failure(
            "FTIR contract must preserve the reviewed curve-translate annotations, "
            "fixed series labels, and ungrouped line policy."
        )

    contracted_plots = _sorted_contract_plots(contract)
    expected_datasets = [
        ("Book2_A", "Book2_B"),
        ("Book2_E", "Book2_F"),
        ("Book2_G", "Book2_H"),
    ]
    if contract.graph_page != "Graph3" or not _validate_layer1_sequential_plots(
        contract,
        contracted_plots,
        3,
        expected_datasets=expected_datasets,
    ):
        return _binding_failure(
            "FTIR contract must contain ordered Book2 A/B, E/F, and G/H Graph3 plots."
        )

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
    header_failure = _validate_exact_paired_headers_and_rows(
        headers,
        rows,
        expected_headers,
        error_message="FTIR processed CSV must contain exactly the six contracted final plotted X/Y columns.",
    )
    if header_failure is not None:
        return header_failure

    destination_pairs = ((1, 2), (5, 6), (7, 8))
    xy_ranges, failure = _build_paired_xy_ranges(
        rows,
        [
            (pair_index, source_x, source_y, x_col, y_col, None)
            for pair_index, ((source_x, source_y), (x_col, y_col)) in enumerate(
                zip(((0, 1), (2, 3), (4, 5)), destination_pairs),
                start=1,
            )
        ],
        unpaired_error=lambda pair_index: (
            f"FTIR source pair {pair_index} contains an unpaired X or Y value."
        ),
        bounds_error=lambda pair_index: (
            f"FTIR source pair {pair_index} must contain one contiguous finite run "
            "followed only by blank tail rows."
        ),
    )
    if failure is not None:
        return failure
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
