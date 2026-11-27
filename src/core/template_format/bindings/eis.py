from __future__ import annotations

from pathlib import Path
from src.core.template_numeric import _paired_numeric_row_bounds
from src.core.template_product_common import ProductContext
from src.core.template_style_validation import REVIEWED_TEMPLATE_VISIBLE_PLOTS
from src.origin.template_binding import validate_template_source_bindings
from src.core.template_format import objects_io
from src.core.template_format.bindings.common import (
    _binding_failure,
    _load_verified_contract,
    _sorted_contract_plots,
    _validate_layer1_sequential_plots,
)


def _prepare_verified_eis_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    contract, failure = _load_verified_contract(
        product,
        {"EIS"},
        "eis",
        contract_path,
        wrong_product_message="Verified EIS binding received a non-EIS product.",
        unavailable_message="The reviewed EIS binding contract is unavailable.",
    )
    if failure is not None:
        return failure
    source_pairs = objects_io._processed_csv_template_source_pairs(product, headers)
    source_validation = validate_template_source_bindings(
        contract,
        headers,
        source_pairs,
    )
    if not bool(source_validation.get("ok")):
        return {
            "ok": False,
            "message": str(
                source_validation.get("message")
                or "Processed EIS source binding validation failed."
            ),
            "source_binding": source_validation,
        }
    contracted_plots = _sorted_contract_plots(contract)
    if not _validate_layer1_sequential_plots(contract, contracted_plots, 8):
        return _binding_failure("EIS contract must contain eight ordered layer-1 plots.")
    source_schema = dict(contract.source_schema)
    if (
        str(source_schema.get("worksheet_layout") or "")
        != "one_source_series_per_sheet"
        or bool(source_schema.get("group_plots", True))
    ):
        return {"ok": False, "message": "EIS contract must use eight ungrouped worksheets."}

    legend_entries = [str(value).strip() for value in product.legend_entries]
    visible_indices = REVIEWED_TEMPLATE_VISIBLE_PLOTS["EIS"]
    if len(legend_entries) == len(visible_indices):
        visible_legend_entries = legend_entries
    elif len(legend_entries) >= max(visible_indices):
        visible_legend_entries = [legend_entries[index - 1] for index in visible_indices]
    else:
        return {"ok": False, "message": "EIS requires current legend labels for slots 3-5."}
    if (
        any(not value for value in visible_legend_entries)
        or len({value.casefold() for value in visible_legend_entries})
        != len(visible_legend_entries)
    ):
        return {"ok": False, "message": "EIS slot-3-to-5 legend labels must be nonempty and unique."}

    xy_ranges: list[dict[str, int]] = []
    sheets: list[dict[str, object]] = []
    for plot in contracted_plots:
        source_index = plot.source_series_index - 1
        x_index, y_index = source_pairs[source_index]
        source_bounds = _paired_numeric_row_bounds(rows, x_index, y_index)
        if source_bounds is None:
            return {
                "ok": False,
                "message": (
                    f"EIS source series {plot.source_series_index} must contain one "
                    "contiguous run of finite X/Y rows."
                ),
            }
        source_row_from, source_row_to = source_bounds
        row_count = source_row_to - source_row_from + 1
        xy_ranges.append(
            {
                "x_col": 5,
                "y_col": 7,
                "row_from": 1,
                "row_to": row_count,
                "sheet_index": plot.source_series_index,
                "source_x_index": x_index,
                "source_y_index": y_index,
                "source_row_from": source_row_from,
                "source_row_to": source_row_to,
            }
        )
        sheets.append({
            "sheet_index": plot.source_series_index,
            "source_x_index": x_index,
            "source_y_index": y_index,
            "source_row_from": source_row_from,
            "source_row_to": source_row_to,
        })
    return {
        "ok": True,
        "message": "Processed EIS columns match the reviewed OTPU binding contract.",
        "graph_page": contract.graph_page,
        "book_name": "Book1",
        "plot_type": str(source_schema.get("plot_type") or "scatter"),
        "group_plots": False,
        "xy_ranges": xy_ranges,
        "sheets": sheets,
        "visible_plot_indices": list(visible_indices),
        "visible_legend_entries": visible_legend_entries,
        "source_pairs": [list(pair) for pair in source_pairs],
        "source_binding": source_validation,
        "contract": contract.to_dict(),
    }
