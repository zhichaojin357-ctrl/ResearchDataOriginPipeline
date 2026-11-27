from __future__ import annotations

from pathlib import Path
from src.core.template_product_common import ProductContext
from src.processors.base import safe_name
from src.core.template_format.constants import VERIFIED_PHOTOCURRENT_DESTINATION_PAIRS
from src.core.template_format.bindings.common import (
    _binding_failure,
    _build_paired_xy_ranges,
    _load_verified_contract,
    _schema_matches,
    _sorted_contract_plots,
    _validate_exact_paired_headers_and_rows,
    _validate_layer1_sequential_plots,
    _validated_unique_legend_entries,
)


def _prepare_verified_photocurrent_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    contract, failure = _load_verified_contract(
        product,
        {"photocurrent"},
        "photocurrent",
        contract_path,
        wrong_product_message="Verified photocurrent binding received a non-photocurrent product.",
        unavailable_message="The reviewed photocurrent template binding contract is unavailable.",
    )
    if failure is not None:
        return failure
    source_schema = dict(contract.source_schema)
    if not _schema_matches(
        source_schema,
        {
            "status": "ready",
            "layout": "paired_xy_columns",
            "worksheet_layout": "one_sheet_three_independent_xy_pairs_at_i_j_m_n_q_r",
            "source_csv_indices": [0, 1, 2, 3, 4, 5],
            "x_header_suffix": "_time_s",
            "y_header_suffix": "_current_a",
            "transform": "independent_photocurrent_xy_pairs_without_interpolation_smoothing_or_normalization",
            "plot_type": "line",
        },
    ):
        return _binding_failure(
            "Photocurrent contract must use six adjacent independent X/Y columns "
            "as three ungrouped plots sourced from I/J, M/N, and Q/R."
        )

    contracted_plots = _sorted_contract_plots(contract)
    if not _validate_layer1_sequential_plots(
        contract,
        contracted_plots,
        3,
        expected_datasets=[("Book1_I", "Book1_J"), ("Book1_M", "Book1_N"), ("Book1_Q", "Book1_R")],
    ):
        return _binding_failure(
            "Photocurrent contract must contain ordered Book1 I/J, M/N, and Q/R "
            "layer-1 plots."
        )

    legend_entries, failure = _validated_unique_legend_entries(
        product,
        3,
        error_message="Photocurrent requires three nonempty unique current labels.",
    )
    if failure is not None:
        return failure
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
    header_failure = _validate_exact_paired_headers_and_rows(
        headers,
        rows,
        expected_headers,
        error_message=(
            "Photocurrent processed CSV must contain exactly the six contracted "
            "current-label X/Y columns."
        ),
    )
    if header_failure is not None:
        return header_failure

    xy_ranges, failure = _build_paired_xy_ranges(
        rows,
        [
            (
                pair_index,
                x_index,
                y_index,
                VERIFIED_PHOTOCURRENT_DESTINATION_PAIRS[pair_index - 1][0],
                VERIFIED_PHOTOCURRENT_DESTINATION_PAIRS[pair_index - 1][1],
                None,
            )
            for pair_index, (x_index, y_index) in enumerate(((0, 1), (2, 3), (4, 5)), start=1)
        ],
        unpaired_error=lambda pair_index: (
            f"Photocurrent source pair {pair_index} contains an unpaired X or Y value."
        ),
        bounds_error=lambda pair_index: (
            f"Photocurrent source pair {pair_index} must contain one "
            "contiguous finite run followed only by blank tail rows."
        ),
    )
    if failure is not None:
        return failure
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
