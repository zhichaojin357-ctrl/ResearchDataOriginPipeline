from __future__ import annotations

from pathlib import Path
from src.core.template_numeric import _paired_numeric_row_bounds
from src.core.template_product_common import ProductContext
from src.origin.template_binding import validate_template_source_bindings
from src.origin.text_format import origin_bold_text
from src.core.template_format import objects_io
from src.core.template_format import spectroscopy_policies
from src.core.template_format.bindings.common import (
    _load_verified_contract,
    _sorted_contract_plots,
)


def _prepare_verified_bet_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    contract, failure = _load_verified_contract(
        product,
        {"BET"},
        "bet",
        contract_path,
        wrong_product_message="Verified OTPU runtime dispatch is currently enabled only for BET.",
        unavailable_message="The reviewed BET template binding contract is unavailable.",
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
                or "Processed BET source binding validation failed."
            ),
            "source_binding": source_validation,
            "contract": contract.to_dict(),
        }
    contracted_plots = _sorted_contract_plots(contract)
    if any(plot.layer_index != 1 for plot in contracted_plots):
        return {
            "ok": False,
            "message": "Verified BET OTPU requires all contracted plots in layer 1.",
            "contract": contract.to_dict(),
        }

    xy_ranges: list[dict[str, int]] = []
    metadata_by_column: dict[int, dict[str, object]] = {}
    legend_entries = [str(value).strip() for value in product.legend_entries]
    source_schema = dict(contract.source_schema)
    x_suffix = str(source_schema.get("x_header_suffix") or "")
    for plot in contracted_plots:
        source_index = plot.source_series_index - 1
        x_index, y_index = source_pairs[source_index]
        row_bounds = _paired_numeric_row_bounds(rows, x_index, y_index)
        if row_bounds is None:
            return {
                "ok": False,
                "message": (
                    f"BET source series {plot.source_series_index} has no paired numeric X/Y rows."
                ),
                "source_binding": source_validation,
                "contract": contract.to_dict(),
            }
        row_from, row_to = row_bounds
        xy_ranges.append(
            {
                "x_col": x_index + 1,
                "y_col": y_index + 1,
                "row_from": row_from,
                "row_to": row_to,
            }
        )
        role_is_desorption = "desorption" in plot.semantic_role.casefold()
        x_long_name = (
            "Relative Pressure (P/Po)"
            if plot.plot_index <= 2
            else f"Relative Pressure ({'Desorption' if role_is_desorption else 'Adsorption'})"
        )
        metadata_by_column[x_index + 1] = {
            "column_index": x_index + 1,
            "long_name": x_long_name,
            "unit": "" if plot.plot_index <= 2 else "P/P0",
            "comment": "",
            "type": 4,
        }
        # Every branch is named after its sample.  The reviewed reference keeps
        # the instrument's "Quantity Adsorbed/Desorption" column names for its
        # first material; with other data that would leave a curve unnamed.
        fallback = str(headers[y_index])
        if x_suffix and fallback.endswith(str(source_schema.get("y_header_suffix") or "")):
            fallback = fallback[: -len(str(source_schema.get("y_header_suffix") or ""))]
        label = (
            legend_entries[source_index]
            if source_index < len(legend_entries) and legend_entries[source_index]
            else fallback.replace("_", " ").strip()
        )
        y_long_name = origin_bold_text(
            spectroscopy_policies._bet_template_legend_label(
                label or f"Series {plot.source_series_index}",
                is_desorption=role_is_desorption,
            )
        )
        metadata_by_column[y_index + 1] = {
            "column_index": y_index + 1,
            "long_name": y_long_name,
            "unit": "cm3/g STP",
            "comment": "",
            "type": 1,
        }
    return {
        "ok": True,
        "message": "Processed BET columns match the reviewed OTPU binding contract.",
        "graph_page": contract.graph_page,
        "book_name": "Isotherm",
        "plot_type": "line+symbol",
        "group_plots": False,
        "xy_ranges": xy_ranges,
        "column_metadata": [
            metadata_by_column[index] for index in sorted(metadata_by_column)
        ],
        "source_pairs": [list(pair) for pair in source_pairs],
        "source_binding": source_validation,
        "contract": contract.to_dict(),
    }
