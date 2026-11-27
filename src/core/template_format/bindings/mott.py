from __future__ import annotations

from pathlib import Path
from src.core.template_numeric import _finite_numeric_value
from src.core.template_numeric import _paired_numeric_row_bounds
from src.core.template_product_common import ProductContext
from src.core.template_format.constants import VERIFIED_MOTT_DESTINATION_PAIRS
from src.core.template_format.bindings.common import (
    _binding_failure,
    _load_verified_contract,
    _parse_single_sheet_plot_references,
    _schema_matches,
    _sorted_contract_plots,
    _validate_layer1_sequential_plots,
)


def _prepare_verified_mott_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    contract, failure = _load_verified_contract(
        product,
        {"Mott-Schottky"},
        "mott_schottky",
        contract_path,
        wrong_product_message="Verified Mott-Schottky binding received a different product.",
        unavailable_message="The reviewed Mott-Schottky template binding contract is unavailable.",
    )
    if failure is not None:
        return failure
    source_schema = dict(contract.source_schema)
    if not _schema_matches(
        source_schema,
        {
            "layout": "shared_x_y_columns",
            "x_header": "potential_v",
            "y_header_suffix": "_one_over_c_squared",
            "source_csv_indices": [0, 1, 2, 3, 4, 5],
        },
    ):
        return _binding_failure(
            "Mott-Schottky contract must bind potential_v plus five Y columns "
            "as one ungrouped shared-X source table."
        )

    contracted_plots = _sorted_contract_plots(contract)
    if not _validate_layer1_sequential_plots(
        contract,
        contracted_plots,
        5,
        expected_datasets=[("E", "D"), ("E", "F"), ("G", "H"), ("I", "J"), ("K", "L")],
        column_letters_only=True,
    ):
        return _binding_failure(
            "Mott-Schottky contract must contain ordered layer-1 E-D, E-F, "
            "G-H, I-J, and K-L plots."
        )
    if len(headers) != 6 or not rows or str(headers[0]).strip() != "potential_v":
        return {
            "ok": False,
            "message": (
                "Mott-Schottky processed CSV must contain potential_v and exactly five Y columns."
            ),
        }
    y_headers = [str(value).strip() for value in headers[1:]]
    y_suffix = "_one_over_c_squared"
    identities = [
        value[: -len(y_suffix)] if value.endswith(y_suffix) else ""
        for value in y_headers
    ]
    if (
        any(not value for value in identities)
        or len({value.casefold() for value in identities}) != 5
    ):
        return {
            "ok": False,
            "message": (
                "Mott-Schottky Y headers must have five unique identities and the "
                "_one_over_c_squared suffix."
            ),
        }
    legend_entries = [str(value).strip() for value in product.legend_entries]
    if len(legend_entries) != 5 or any(not value for value in legend_entries):
        return {
            "ok": False,
            "message": (
                "Mott-Schottky fixed template requires one current legend label "
                "for each of its five bound source series."
            ),
        }

    _refs, reference_book_name, failure = _parse_single_sheet_plot_references(
        contracted_plots,
        invalid_mapping_message="Mott-Schottky contract contains an unparseable Origin dataset reference.",
        single_sheet_message=(
            "Mott-Schottky fixed template requires one reviewed workbook "
            "and worksheet identity across all plots."
        ),
    )
    if failure is not None:
        return failure

    xy_ranges: list[dict[str, object]] = []
    for fixed_index, (plot, (x_col, y_col)) in enumerate(zip(
        contracted_plots,
        VERIFIED_MOTT_DESTINATION_PAIRS,
    ), start=1):
        source_y_index = int(plot.source_series_index)
        bounds = _paired_numeric_row_bounds(rows, 0, source_y_index)
        if bounds is None:
            return {
                "ok": False,
                "message": (
                    f"Mott-Schottky source trace {source_y_index} must contain one "
                    "contiguous finite potential/Y run."
                ),
            }
        row_from, row_to = bounds
        expected_masked_rows = (
            [
                row_index
                for row_index in range(row_from, row_to + 1)
                if (x_value := _finite_numeric_value(rows[row_index - 1][0])) is not None
                and x_value < -1.0e-8
            ]
            if fixed_index <= 4
            else []
        )
        xy_ranges.append(
            {
                "x_col": x_col,
                "y_col": y_col,
                "book_name": reference_book_name,
                "sheet_index": 1,
                "layer_index": int(plot.layer_index),
                "expected_x_col_letter": chr(64 + x_col),
                "expected_y_col_letter": chr(64 + y_col),
                "row_from": row_from,
                "row_to": row_to,
                "source_x_index": 0,
                "source_y_index": source_y_index,
                "source_row_from": row_from,
                "source_row_to": row_to,
                "expected_y_masked_rows": expected_masked_rows,
            }
        )
    raw_plot_formats = source_schema.get("plot_format_contracts")
    plot_format_contracts = (
        [dict(value) for value in raw_plot_formats if isinstance(value, dict)]
        if isinstance(raw_plot_formats, list)
        else []
    )
    if len(plot_format_contracts) != 5 or any(
        int(value.get("connect", -1)) != 0 for value in plot_format_contracts
    ):
        return {
            "ok": False,
            "message": "Mott-Schottky contract must explicitly set connect=0 for all five plots.",
        }
    return {
        "ok": True,
        "message": (
            "Processed Mott-Schottky shared-X columns match the reviewed OTPU binding contract."
        ),
        "graph_page": contract.graph_page,
        "book_name": reference_book_name,
        "plot_type": str(source_schema.get("plot_type") or "line+symbol"),
        "group_plots": False,
        "page_mask_override": int(source_schema.get("page_mask_override", 0)),
        "plot_format_contracts": plot_format_contracts,
        "xy_ranges": xy_ranges,
        "contract": contract.to_dict(),
    }
