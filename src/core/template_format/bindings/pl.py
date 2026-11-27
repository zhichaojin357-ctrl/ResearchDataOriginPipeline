from __future__ import annotations

from pathlib import Path
from src.core.template_numeric import _paired_numeric_row_bounds
from src.core.template_product_common import ProductContext
from src.processors.base import safe_name
from src.core.template_format.bindings.common import (
    _binding_failure,
    _load_verified_contract,
    _schema_matches,
    _sorted_contract_plots,
    _validate_layer1_sequential_plots,
    _validated_unique_legend_entries,
)


def _prepare_verified_pl_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    contract, failure = _load_verified_contract(
        product,
        {"PL"},
        "pl",
        contract_path,
        wrong_product_message="Verified PL binding received a non-PL product.",
        unavailable_message="The reviewed PL template binding contract is unavailable.",
    )
    if failure is not None:
        return failure
    source_schema = dict(contract.source_schema)
    if (
        not _schema_matches(source_schema, {"layout": "shared_x_y_columns"})
        or source_schema.get("source_csv_indices", [0, 1, 2, 3]) != [0, 1, 2, 3]
    ):
        return _binding_failure(
            "PL contract must use CSV columns 0/1,2,3 on one ungrouped shared-X worksheet."
        )
    contracted_plots = _sorted_contract_plots(contract)
    if not _validate_layer1_sequential_plots(
        contract,
        contracted_plots,
        3,
        expected_datasets=[("A", "B"), ("A", "D"), ("A", "F")],
        column_letters_only=True,
    ):
        return _binding_failure(
            "PL contract must contain ordered A-B, A-D, and A-F layer-1 plots."
        )
    if (
        len(headers) != 4
        or str(headers[0]).strip().casefold() != "wavelength_nm"
        or not rows
    ):
        return _binding_failure(
            "PL processed CSV must contain wavelength_nm and exactly three Y columns."
        )
    legend_entries, failure = _validated_unique_legend_entries(
        product,
        3,
        error_message="PL requires three nonempty unique current labels.",
    )
    if failure is not None:
        return failure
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
