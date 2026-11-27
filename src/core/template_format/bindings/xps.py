from __future__ import annotations

from pathlib import Path
from src.core.template_numeric import _finite_numeric_value
from src.core.template_numeric import _paired_numeric_row_bounds
from src.core.template_product_common import ProductContext
from src.core.template_product_common import XPS_IN_SITU_REVIEWED_VERTICAL_OFFSETS
from src.core.template_format import xps_policies
from src.core.template_format.constants import (
    VERIFIED_XPS_IN_SITU_BOOKS,
    VERIFIED_XPS_IN_SITU_DESTINATION_Y_COLUMNS,
    VERIFIED_XPS_IN_SITU_ROLE_SUFFIXES,
    VERIFIED_XPS_NON_IN_SITU_DESTINATION_Y_COLUMNS,
    VERIFIED_XPS_NON_IN_SITU_ROLE_SUFFIXES,
    VERIFIED_XPS_NON_IN_SITU_VERTICAL_OFFSETS,
)
from src.core.template_format.bindings.common import (
    _bi4f_title_failure,
    _binding_failure,
    _load_verified_contract,
    _schema_matches,
    _sorted_contract_plots,
    _strict_adaptive_source_validation,
    _validate_layer1_sequential_plots,
)


def _prepare_verified_xps_in_situ_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    contract, failure = _load_verified_contract(
        product,
        {"XPS_in_situ"},
        "xps_in_situ",
        contract_path,
        wrong_product_message="Verified XPS in-situ binding received a different product type.",
        unavailable_message="The reviewed XPS in-situ template binding contract is unavailable.",
    )
    if failure is not None:
        return failure
    source_schema = dict(contract.source_schema)
    if not _schema_matches(
        source_schema,
        {
            "layout": "three_sample_independent_x_with_seven_roles",
            "x_header_suffix": "_binding_energy_eV",
            "source_csv_indices": list(range(24)),
            "worksheet_layout": "three_workbooks_shared_x_six_destination_columns",
            "component_order": "higher_binding_energy_peak_first",
        },
    ) or list(source_schema.get("reviewed_vertical_offsets") or []) != list(
        XPS_IN_SITU_REVIEWED_VERTICAL_OFFSETS
    ):
        return _binding_failure(
            "XPS in-situ contract must use the reviewed 24-column independent-X, three-workbook layout."
        )
    if len(headers) != 24:
        return _binding_failure(
            "XPS in-situ processed CSV must contain three sample-local binding-energy columns plus 21 fitted-role columns."
        )
    title_failure = _bi4f_title_failure(product)
    if title_failure is not None:
        return title_failure

    sample_identities: list[str] = []
    for sample_index in range(3):
        x_index = sample_index * 8
        first = x_index + 1
        x_header = str(headers[x_index]).strip()
        x_suffix = "_binding_energy_eV"
        if not x_header.casefold().endswith(x_suffix.casefold()):
            return {
                "ok": False,
                "message": f"XPS in-situ sample group {sample_index + 1} lacks its sample-local binding-energy column.",
            }
        x_identity = x_header[: -len(x_suffix)]
        identities: list[str] = []
        for header, suffix in zip(
            headers[first : first + 7],
            VERIFIED_XPS_IN_SITU_ROLE_SUFFIXES,
        ):
            text = str(header).strip()
            if not text.casefold().endswith(suffix.casefold()):
                return {
                    "ok": False,
                    "message": (
                        f"XPS in-situ sample group {sample_index + 1} does not follow the reviewed "
                        f"seven-role order at {text!r}; expected suffix {suffix!r}."
                    ),
                }
            identities.append(text[: -len(suffix)])
        if (
            not x_identity
            or any(not identity for identity in identities)
            or {identity.casefold() for identity in identities} != {x_identity.casefold()}
        ):
            return {
                "ok": False,
                "message": f"XPS in-situ sample group {sample_index + 1} mixes different sample identities.",
            }
        sample_identities.append(x_identity)
    if len({identity.casefold() for identity in sample_identities}) != 3:
        return {
            "ok": False,
            "message": "XPS in-situ requires three nonempty unique current sample identities.",
        }

    contracted_plots = _sorted_contract_plots(contract)
    expected_datasets = [
        (f"{book_name}_A", f"{book_name}_{chr(64 + y_col)}")
        for book_name in VERIFIED_XPS_IN_SITU_BOOKS
        for y_col in VERIFIED_XPS_IN_SITU_DESTINATION_Y_COLUMNS
    ]
    if not _validate_layer1_sequential_plots(
        contract,
        contracted_plots,
        21,
        expected_datasets=expected_datasets,
    ):
        return _binding_failure(
            "XPS in-situ contract must contain the reviewed ordered Book2/Book3/Book4 21-plot topology."
        )

    bounds_by_sample: list[tuple[int, int]] = []
    for sample_index in range(3):
        x_index = sample_index * 8
        first = x_index + 1
        group_bounds: list[tuple[int, int]] = []
        for source_y_index in range(first, first + 7):
            bounds = _paired_numeric_row_bounds(rows, x_index, source_y_index)
            if bounds is None:
                return {
                    "ok": False,
                    "message": (
                        f"XPS in-situ sample group {sample_index + 1} role column "
                        f"{source_y_index + 1} must contain one contiguous finite sample-local X/Y run."
                    ),
                }
            group_bounds.append(bounds)
        if len(set(group_bounds)) != 1:
            return {
                "ok": False,
                "message": f"XPS in-situ sample group {sample_index + 1} fitted roles do not share row bounds.",
            }
        bounds_by_sample.append(group_bounds[0])

    for sample_index in range(3):
        first = sample_index * 8 + 1
        row_from, row_to = bounds_by_sample[sample_index]
        shared_background_columns = (first + 2, first + 4, first + 5)
        for row_index in range(row_from - 1, row_to):
            values = [
                _finite_numeric_value(rows[row_index][column_index])
                for column_index in shared_background_columns
            ]
            if any(value is None for value in values) or len(set(values)) != 1:
                return {
                    "ok": False,
                    "message": (
                        f"XPS in-situ sample group {sample_index + 1} requires component baselines "
                        "and background to be the same supplied curve before sharing destination column E."
                    ),
                }

    runtime_sources_by_sample: list[list[int]] = []
    for sample_index in range(3):
        x_index = sample_index * 8
        first = x_index + 1
        row_from, row_to = bounds_by_sample[sample_index]
        component_order = xps_policies._xps_in_situ_component_source_order(
            rows,
            x_index,
            first + 1,
            first + 3,
            row_from=row_from,
            row_to=row_to,
        )
        if component_order is None:
            return {
                "ok": False,
                "message": (
                    f"XPS in-situ sample group {sample_index + 1} component peak order is ambiguous; "
                    "the fixed Bi 4f template requires distinct higher/lower-binding-energy components."
                ),
            }
        high_binding_component, low_binding_component = component_order
        runtime_sources_by_sample.append(
            [
                first,
                high_binding_component,
                first + 2,
                low_binding_component,
                first + 4,
                first + 5,
                first + 6,
            ]
        )

    xy_ranges: list[dict[str, object]] = []
    for flat_index, (plot, y_col, source_y_index) in enumerate(zip(
        contracted_plots,
        VERIFIED_XPS_IN_SITU_DESTINATION_Y_COLUMNS * 3,
        (source for sources in runtime_sources_by_sample for source in sources),
    )):
        sample_index = flat_index // 7
        book_name = VERIFIED_XPS_IN_SITU_BOOKS[sample_index]
        x_index = sample_index * 8
        row_from, row_to = bounds_by_sample[sample_index]
        xy_ranges.append(
            {
                "book_name": book_name,
                "sheet_index": 1,
                "layer_index": 1,
                "x_col": 1,
                "y_col": y_col,
                "row_from": row_from,
                "row_to": row_to,
                "source_x_index": x_index,
                "source_y_index": source_y_index,
            }
        )
    workbooks = []
    for sample_index, book_name in enumerate(VERIFIED_XPS_IN_SITU_BOOKS):
        x_index = sample_index * 8
        first = x_index + 1
        high_binding_component = runtime_sources_by_sample[sample_index][1]
        low_binding_component = runtime_sources_by_sample[sample_index][3]
        workbooks.append(
            {
                "book_name": book_name,
                "sheet_name": "Sheet1",
                "sample_identity": sample_identities[sample_index],
                "source_indices": [
                    x_index,
                    first,
                    high_binding_component,
                    low_binding_component,
                    first + 5,
                    first + 6,
                ],
                "normalization_source_index": first,
                "reviewed_vertical_offset": XPS_IN_SITU_REVIEWED_VERTICAL_OFFSETS[sample_index],
            }
        )
    return {
        "ok": True,
        "message": "Processed XPS in-situ columns match the reviewed 21-role OTPU binding contract.",
        "graph_page": contract.graph_page,
        "book_name": VERIFIED_XPS_IN_SITU_BOOKS[0],
        "plot_type": "line",
        "group_plots": False,
        "xy_ranges": xy_ranges,
        "workbooks": workbooks,
        "sample_identities": sample_identities,
        "source_binding": {
            "ok": True,
            "status": "ready",
            "layout": "three_sample_independent_x_with_seven_roles",
            "source_series_count": 21,
            "row_bounds_by_sample": [list(value) for value in bounds_by_sample],
        },
        "contract": contract.to_dict(),
    }


def _prepare_verified_xps_non_in_situ_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    contract, failure = _load_verified_contract(
        product,
        {"XPS_non_in_situ"},
        "xps_non_in_situ",
        contract_path,
        wrong_product_message="Verified XPS non-in-situ binding received a different product type.",
        unavailable_message="The reviewed XPS non-in-situ template binding contract is unavailable.",
    )
    if failure is not None:
        return failure
    source_schema = dict(contract.source_schema)
    raw_plot_formats = source_schema.get("plot_format_contracts")
    plot_format_contracts = (
        [dict(value) for value in raw_plot_formats if isinstance(value, dict)]
        if isinstance(raw_plot_formats, list)
        else []
    )
    if (
        not _schema_matches(
            source_schema,
            {
                "status": "ready",
                "layout": "two_sample_shared_x_with_nine_roles",
                "x_header": "binding_energy_eV",
                "region_scope": "Bi 4f only",
                "source_csv_indices": list(range(19)),
                "worksheet_layout": "one_workbook_shared_x_eighteen_destination_columns",
                "component_order": "source_workbook_order",
                "plot_type": "line",
            },
        )
        or list(source_schema.get("reviewed_vertical_offsets") or [])
        != list(VERIFIED_XPS_NON_IN_SITU_VERTICAL_OFFSETS)
        or len(plot_format_contracts) != 18
    ):
        return _binding_failure(
            "XPS non-in-situ contract must use the reviewed shared-X 19-column/18-plot layout."
        )
    expected_fill_above = [
        30972633,
        1,
        1,
        25540850,
        1,
        1,
        1,
        1,
        1,
    ] * 2
    if any(
        int(value.get("layer_index", 0)) != 1
        or int(value.get("plot_index", 0)) != plot_index
        or int(value.get("fill_above_color", -1)) != expected_fill_above[plot_index - 1]
        for plot_index, value in enumerate(plot_format_contracts, start=1)
    ):
        return _binding_failure(
            "XPS non-in-situ contract lacks the reviewed persistent component-fill colour sequence."
        )
    if len(headers) != 19:
        return _binding_failure(
            "XPS non-in-situ fixed OTPU requires shared X plus two complete nine-role sample groups."
        )
    title_failure = _bi4f_title_failure(product)
    if title_failure is not None:
        return title_failure
    source_pairs = [(0, source_y_index) for source_y_index in range(1, 19)]
    source_validation = _strict_adaptive_source_validation(
        contract,
        headers,
        rows,
        source_pairs,
    )
    if not source_validation.get("ok"):
        return {
            "ok": False,
            "message": str(
                source_validation.get("message")
                or "XPS non-in-situ fixed source binding is invalid."
            ),
            "source_binding": source_validation,
        }
    sample_identities = [
        str(headers[1 + sample_index * 9])[
            : -len(VERIFIED_XPS_NON_IN_SITU_ROLE_SUFFIXES[0])
        ]
        for sample_index in range(2)
    ]
    contracted_plots = _sorted_contract_plots(contract)
    expected_datasets = [
        ("Book2_A", f"Book2_{chr(64 + y_col)}")
        for y_col in VERIFIED_XPS_NON_IN_SITU_DESTINATION_Y_COLUMNS
    ]
    if not _validate_layer1_sequential_plots(
        contract,
        contracted_plots,
        18,
        expected_datasets=expected_datasets,
    ):
        return _binding_failure(
            "XPS non-in-situ contract must contain the reviewed ordered Book2 A/S 18-plot topology."
        )
    bounds = [
        _paired_numeric_row_bounds(rows, 0, source_y_index)
        for source_y_index in range(1, 19)
    ]
    finite_bounds = [value for value in bounds if value is not None]
    if len(finite_bounds) != 18 or len(set(finite_bounds)) != 1:
        return {
            "ok": False,
            "message": "XPS non-in-situ fixed curves must share one contiguous finite row range.",
        }
    row_from, row_to = finite_bounds[0]
    xy_ranges = [
        {
            "book_name": "Book2",
            "sheet_index": 1,
            "layer_index": 1,
            "x_col": 1,
            "y_col": y_col,
            "row_from": row_from,
            "row_to": row_to,
            "source_x_index": 0,
            "source_y_index": source_y_index,
        }
        for y_col, source_y_index in zip(
            VERIFIED_XPS_NON_IN_SITU_DESTINATION_Y_COLUMNS,
            range(1, 19),
        )
    ]
    return {
        "ok": True,
        "message": "Processed XPS non-in-situ columns match the reviewed 18-role OTPU binding contract.",
        "graph_page": contract.graph_page,
        "book_name": "Book2",
        "plot_type": "line",
        "group_plots": False,
        "plot_format_contracts": plot_format_contracts,
        "xy_ranges": xy_ranges,
        "sample_identities": sample_identities,
        "source_binding": source_validation,
        "contract": contract.to_dict(),
    }
