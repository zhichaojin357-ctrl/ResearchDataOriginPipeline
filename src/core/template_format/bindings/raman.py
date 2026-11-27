from __future__ import annotations

from pathlib import Path
from src.core.template_product_common import ProductContext
from src.processors.base import safe_name
from src.core.template_format import objects_io
from src.core.template_format.bindings.common import (
    _binding_failure,
    _build_paired_xy_ranges,
    _load_verified_contract,
    _parse_single_sheet_plot_references,
    _schema_matches,
    _sorted_contract_plots,
)


def _prepare_verified_raman_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    """Bind three independent Raman X/Y pairs to the reviewed two-layer OTPU."""

    contract, failure = _load_verified_contract(
        product,
        {"Raman"},
        "raman",
        contract_path,
        wrong_product_message="Verified Raman binding received a non-Raman product.",
        unavailable_message="The reviewed Raman template binding contract is unavailable.",
    )
    if failure is not None:
        return failure
    source_schema = dict(contract.source_schema)
    if not _schema_matches(
        source_schema,
        {
            "status": "ready",
            "layout": "paired_xy_columns",
            "worksheet_layout": "one_sheet_three_independent_xy_pairs",
            "source_csv_indices": [0, 1, 2, 3, 4, 5],
            "x_header_suffix": "_raman_shift_cm-1",
            "y_header_suffix": "_intensity",
            "transform": "independent_raman_xy_pairs_without_sorting_interpolation_smoothing_normalization_or_added_offsets",
            "plot_type": "line",
        },
    ):
        return _binding_failure(
            "Raman contract must define three independent adjacent X/Y pairs "
            "without interpolation or other numeric transformation."
        )

    contracted_plots = _sorted_contract_plots(contract)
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

    refs, _book_name, failure = _parse_single_sheet_plot_references(
        contracted_plots,
        invalid_mapping_message="Raman contract contains an invalid same-sheet Origin X/Y mapping.",
        single_sheet_message="Raman fixed template requires reviewed workbook Book2 sheet 1.",
        expected_book="Book2",
    )
    if failure is not None:
        return failure
    xy_ranges, failure = _build_paired_xy_ranges(
        rows,
        [
            (
                int(plot.source_series_index),
                (int(plot.source_series_index) - 1) * 2,
                (int(plot.source_series_index) - 1) * 2 + 1,
                x_reference.column_index + 1,
                y_reference.column_index + 1,
                int(plot.layer_index),
            )
            for plot, (x_reference, y_reference) in zip(contracted_plots, refs)
        ],
        bounds_error=lambda series_num: (
            f"Raman source series {series_num} must contain one "
            "contiguous finite X/Y run followed only by a blank tail."
        ),
        book_name="Book2",
        sheet_index=1,
    )
    if failure is not None:
        return failure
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
