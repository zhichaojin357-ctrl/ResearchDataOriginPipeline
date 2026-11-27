from __future__ import annotations

from pathlib import Path
from src.core.template_product_common import ProductContext
from src.core.template_format import objects_io
from src.core.template_format.bindings.common import (
    _binding_failure,
    _build_paired_xy_ranges,
    _load_verified_contract,
    _parse_single_sheet_plot_references,
    _schema_matches,
)


def _prepare_verified_uvvis_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    """Bind explicit DRS or Tauc pairs to the reviewed detached graph page."""

    contract_key = "uv_vis_drs" if product.product_key == "UV-vis DRS" else "tauc"
    contract, failure = _load_verified_contract(
        product,
        {"UV-vis DRS", "Tauc"},
        contract_key,
        contract_path,
        wrong_product_message="UV-vis OTPU binding received a different product.",
        unavailable_message=f"The reviewed {product.product_key} template binding contract is unavailable.",
    )
    if failure is not None:
        return failure
    source_schema = dict(contract.source_schema)
    expected_x_suffix = "_wavelength_nm" if product.product_key == "UV-vis DRS" else "_photon_energy_eV"
    expected_y_suffix = "_drs_signal" if product.product_key == "UV-vis DRS" else "_tauc_y_direct_candidate"
    if not _schema_matches(
        source_schema,
        {
            "status": "ready",
            "layout": "paired_xy_columns",
            "x_header_suffix": expected_x_suffix,
            "y_header_suffix": expected_y_suffix,
            "plot_type": "line",
        },
    ):
        return _binding_failure(
            f"{product.product_key} contract must define ungrouped adjacent X/Y pairs "
            "using the current processor-output header suffixes."
        )
    source_pairs = objects_io._adjacent_independent_xy_pairs(
        headers,
        x_suffix=expected_x_suffix,
        y_suffix=expected_y_suffix,
    )
    if len(source_pairs) != contract.source_series_count or not rows:
        return {
            "ok": False,
            "message": (
                f"{product.product_key} processed CSV must contain exactly "
                f"{contract.source_series_count} contracted adjacent X/Y pairs."
            ),
        }
    contracted_plots = sorted(contract.plots, key=lambda plot: (plot.layer_index, plot.plot_index))
    if (
        len(contracted_plots) != contract.source_series_count
        or any(plot.layer_index != 1 for plot in contracted_plots)
        or [plot.plot_index for plot in contracted_plots]
        != list(range(1, contract.source_series_count + 1))
        or sorted(plot.source_series_index for plot in contracted_plots)
        != list(range(1, contract.source_series_count + 1))
    ):
        return {
            "ok": False,
            "message": f"{product.product_key} contract plot/source indices are incomplete or ambiguous.",
        }
    identities = [
        str(headers[x_index - 1]).strip()[: -len(expected_x_suffix)]
        for x_index, _y_index in source_pairs
    ]
    labels = [str(value).strip() for value in product.legend_entries]
    expected_identities = [
        str(value).strip()
        for value in source_schema.get("source_identities", [])
    ]
    expected_labels = [
        str(value).strip()
        for value in source_schema.get("source_legend_entries", [])
    ]
    if (
        len(expected_identities) != contract.source_series_count
        or len(expected_labels) != contract.source_series_count
        or [value.casefold() for value in identities]
        != [value.casefold() for value in expected_identities]
        or len(labels) != len(expected_labels)
        or [value.casefold() for value in labels]
        != [value.casefold() for value in expected_labels]
    ):
        return {
            "ok": False,
            "message": (
                f"{product.product_key} fixed OTPU requires the reviewed hidden/visible source roles "
                "and legend sequence; ordinary current spectra must use adaptive OTH+JSON."
            ),
        }

    refs, book_name, failure = _parse_single_sheet_plot_references(
        contracted_plots,
        invalid_mapping_message=f"{product.product_key} contract contains an invalid same-sheet X/Y mapping.",
        single_sheet_message=f"{product.product_key} fixed template requires one reviewed workbook and worksheet.",
    )
    if failure is not None:
        return failure
    xy_ranges, failure = _build_paired_xy_ranges(
        rows,
        [
            (
                int(plot.source_series_index),
                source_pairs[plot.source_series_index - 1][0] - 1,
                source_pairs[plot.source_series_index - 1][1] - 1,
                x_reference.column_index + 1,
                y_reference.column_index + 1,
                int(plot.layer_index),
            )
            for plot, (x_reference, y_reference) in zip(contracted_plots, refs)
        ],
        bounds_error=lambda series_num: (
            f"{product.product_key} source series {series_num} must contain "
            "one contiguous finite X/Y run followed only by a blank tail."
        ),
        book_name=book_name,
        sheet_index=1,
    )
    if failure is not None:
        return failure
    return {
        "ok": True,
        "message": f"Processed {product.product_key} X/Y pairs match the reviewed OTPU binding contract.",
        "graph_page": contract.graph_page,
        "book_name": book_name,
        "plot_type": "line",
        "group_plots": False,
        "xy_ranges": xy_ranges,
        "contract": contract.to_dict(),
    }
