from __future__ import annotations

from pathlib import Path
from src.core.template_numeric import _paired_numeric_row_bounds
from src.core.template_product_common import ProductContext
from src.core.template_format.bindings.common import (
    _binding_failure,
    _load_verified_contract,
    _schema_matches,
    _sorted_contract_plots,
    _validate_layer1_sequential_plots,
    _validated_unique_legend_entries,
)


def _prepare_verified_epr_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    contract, failure = _load_verified_contract(
        product,
        {"EPR"},
        "epr",
        contract_path,
        wrong_product_message="Verified EPR binding received a non-EPR product.",
        unavailable_message="The reviewed EPR template binding contract is unavailable.",
    )
    if failure is not None:
        return failure
    source_schema = dict(contract.source_schema)
    if not _schema_matches(source_schema, {"layout": "shared_x_y_columns"}):
        return _binding_failure(
            "EPR contract must use one shared-X worksheet with ungrouped plots."
        )
    expected_indices = [0, 1, 2, 3]
    contract_indices = source_schema.get("source_csv_indices", expected_indices)
    if not isinstance(contract_indices, list) or contract_indices != expected_indices:
        return _binding_failure("EPR contract must bind processed CSV columns 0/1,2,3.")
    contracted_plots = _sorted_contract_plots(contract)
    if not _validate_layer1_sequential_plots(contract, contracted_plots, 3):
        return _binding_failure("EPR contract must contain three ordered layer-1 plots.")
    if len(headers) != 4 or any(not str(value).strip() for value in headers):
        return _binding_failure(
            "EPR processed CSV must contain exactly one X column and three Y columns."
        )
    if str(headers[0]).strip().casefold() != "magnetic_field":
        return _binding_failure("EPR shared X column must be magnetic_field.")
    _legend_entries, failure = _validated_unique_legend_entries(
        product,
        3,
        error_message="EPR requires three nonempty unique current labels.",
    )
    if failure is not None:
        return failure

    xy_ranges: list[dict[str, int]] = []
    source_bindings: list[dict[str, object]] = []
    expected_bounds: tuple[int, int] | None = None
    for plot in contracted_plots:
        source_y_index = plot.source_series_index
        bounds = _paired_numeric_row_bounds(rows, 0, source_y_index)
        if bounds is None:
            return {
                "ok": False,
                "message": f"EPR source trace {plot.source_series_index} must contain one contiguous finite X/Y run.",
            }
        if expected_bounds is None:
            expected_bounds = bounds
        elif bounds != expected_bounds:
            return {"ok": False, "message": "EPR shared-X traces must have identical finite row bounds."}
        row_from, row_to = bounds
        xy_ranges.append(
            {
                "x_col": 1,
                "y_col": 10 + plot.source_series_index,
                "row_from": row_from,
                "row_to": row_to,
                "source_x_index": 0,
                "source_y_index": source_y_index,
                "source_row_from": row_from,
                "source_row_to": row_to,
            }
        )
        source_bindings.append(
            {
                "source_series_index": plot.source_series_index,
                "source_x_column_index": 0,
                "source_y_column_index": source_y_index,
                "source_x_header": str(headers[0]),
                "source_y_header": str(headers[source_y_index]),
            }
        )
    return {
        "ok": True,
        "message": "Processed EPR shared-X columns match the reviewed OTPU binding contract.",
        "graph_page": contract.graph_page,
        "book_name": "EPR",
        "plot_type": str(source_schema.get("plot_type") or "line"),
        "group_plots": False,
        "xy_ranges": xy_ranges,
        "source_binding": {
            "ok": True,
            "status": "ready",
            "layout": "shared_x_y_columns",
            "source_bindings": source_bindings,
        },
        "contract": contract.to_dict(),
    }
