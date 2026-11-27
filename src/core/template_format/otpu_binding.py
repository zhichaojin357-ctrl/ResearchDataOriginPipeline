from __future__ import annotations

from pathlib import Path
import re

from src.core.template_inputs import current_template_inputs
from src.core.template_inputs import load_template_binding_contracts
from src.core.template_numeric import _finite_numeric_value
from src.core.template_numeric import _paired_numeric_row_bounds
from src.core.template_product_common import ProductContext
from src.core.template_product_common import XPS_IN_SITU_REVIEWED_VERTICAL_OFFSETS
from src.core.template_style_validation import REVIEWED_TEMPLATE_VISIBLE_PLOTS
from src.origin.template_binding import validate_template_source_bindings
from src.origin.template_format import parse_origin_dataset_reference
from src.origin.text_format import origin_bold_text
from src.processors.base import safe_name
from src.core.template_format import objects_io
from src.core.template_format import spectroscopy_policies
from src.core.template_format import xps_policies
from src.core.template_format import xrd_policies
from src.core.template_format.constants import (
    VERIFIED_FTIR_LAST_CURVE_TRANSLATE_ANNOTATIONS,
    VERIFIED_FTIR_RAW_TO_PLOTTED_OFFSETS,
    VERIFIED_FTIR_SERIES_LABELS,
    VERIFIED_MOTT_DESTINATION_PAIRS,
    VERIFIED_PHOTOCURRENT_DESTINATION_PAIRS,
    VERIFIED_XPS_IN_SITU_BOOKS,
    VERIFIED_XPS_IN_SITU_DESTINATION_Y_COLUMNS,
    VERIFIED_XPS_IN_SITU_ROLE_SUFFIXES,
    VERIFIED_XPS_NON_IN_SITU_DESTINATION_Y_COLUMNS,
    VERIFIED_XPS_NON_IN_SITU_ROLE_SUFFIXES,
    VERIFIED_XPS_NON_IN_SITU_VERTICAL_OFFSETS,
)

def _strict_adaptive_source_validation(
    contract: object,
    headers: list[str],
    rows: list[list[object]],
    source_pairs: list[tuple[int, int]],
) -> dict[str, object]:
    schema = dict(getattr(contract, "source_schema", {}) or {})
    layout = str(schema.get("layout") or "")
    failures: list[str] = []
    if not source_pairs:
        failures.append("processed CSV has no strictly recognized plot pairs")
    if layout == "paired_xy_columns":
        x_suffix = str(schema.get("x_header_suffix") or "")
        y_suffix = str(schema.get("y_header_suffix") or "")
        if not x_suffix or not y_suffix:
            failures.append("paired-X/Y contract lacks semantic header suffixes")
        identities: list[str] = []
        for series_index, (x_index, y_index) in enumerate(source_pairs, start=1):
            if min(x_index, y_index) < 0 or max(x_index, y_index) >= len(headers):
                failures.append(f"series {series_index} references unavailable columns")
                continue
            x_header = str(headers[x_index]).strip()
            y_header = str(headers[y_index]).strip()
            x_identity = (
                x_header[: -len(x_suffix)] if x_suffix and x_header.endswith(x_suffix) else ""
            )
            y_identity = (
                y_header[: -len(y_suffix)] if y_suffix and y_header.endswith(y_suffix) else ""
            )
            if not x_identity or x_identity != y_identity:
                failures.append(
                    f"series {series_index} X/Y headers do not match the contracted suffixes and identity"
                )
            identities.append(x_identity.casefold())
        nonempty = [value for value in identities if value]
        if len(nonempty) != len(set(nonempty)):
            failures.append("processed source series identities are not unique")
    elif layout == "shared_x_y_columns":
        expected_x = str(schema.get("x_header") or "")
        if expected_x and (not headers or str(headers[0]).strip() != expected_x):
            failures.append(f"shared X header must be {expected_x!r}")
        y_suffix = str(schema.get("y_header_suffix") or "")
        y_headers = [str(headers[y_index]).strip() for _x_index, y_index in source_pairs]
        if y_suffix and any(not value.endswith(y_suffix) for value in y_headers):
            failures.append(f"shared-X Y headers must end with {y_suffix!r}")
        if any(not value for value in y_headers) or len(
            {value.casefold() for value in y_headers}
        ) != len(y_headers):
            failures.append("shared-X Y headers must be nonempty and unique")
    elif layout == "three_sample_independent_x_with_seven_roles":
        x_suffix = str(schema.get("x_header_suffix") or "")
        if x_suffix != "_binding_energy_eV":
            failures.append("XPS adaptive contract lacks the reviewed sample-local X suffix")
        if len(headers) < 8 or len(headers) % 8 != 0:
            failures.append("XPS adaptive source must contain complete 8-column sample groups")
        sample_count = len(headers) // 8
        expected_pairs: list[tuple[int, int]] = []
        identities: list[str] = []
        for sample_index in range(sample_count):
            x_index = sample_index * 8
            first = x_index + 1
            x_header = str(headers[x_index]).strip()
            identity = (
                x_header[: -len(x_suffix)]
                if x_suffix and x_header.casefold().endswith(x_suffix.casefold())
                else ""
            )
            if not identity:
                failures.append(
                    f"XPS sample group {sample_index + 1} lacks a sample-local binding-energy header"
                )
            for role_index, role_suffix in enumerate(
                VERIFIED_XPS_IN_SITU_ROLE_SUFFIXES
            ):
                y_index = first + role_index
                expected_pairs.append((x_index, y_index))
                if y_index >= len(headers):
                    continue
                y_header = str(headers[y_index]).strip()
                expected_header = identity + role_suffix
                if not identity or y_header.casefold() != expected_header.casefold():
                    failures.append(
                        f"XPS sample group {sample_index + 1} role {role_index + 1} "
                        "does not match the reviewed sample identity and role order"
                    )
            identities.append(identity.casefold())
        if source_pairs != expected_pairs:
            failures.append("XPS adaptive plot pairs do not follow the reviewed seven-role order")
        nonempty = [value for value in identities if value]
        if len(nonempty) != len(set(nonempty)):
            failures.append("XPS adaptive sample identities must be nonempty and unique")
        for sample_index in range(sample_count):
            x_index = sample_index * 8
            first = x_index + 1
            bounds = _paired_numeric_row_bounds(rows, x_index, first)
            if bounds is None:
                continue
            row_from, row_to = bounds
            component_order = xps_policies._xps_in_situ_component_source_order(
                rows,
                x_index,
                first + 1,
                first + 3,
                row_from=row_from,
                row_to=row_to,
            )
            if component_order != (first + 1, first + 3):
                failures.append(
                    f"XPS sample group {sample_index + 1} components are not ordered higher-binding-energy first"
                )
            for row_index in range(row_from - 1, row_to):
                background_values = [
                    _finite_numeric_value(rows[row_index][column_index])
                    for column_index in (first + 2, first + 4, first + 5)
                ]
                if any(value is None for value in background_values) or len(
                    set(background_values)
                ) != 1:
                    failures.append(
                        f"XPS sample group {sample_index + 1} fill baselines and background differ"
                    )
                    break
    elif layout == "two_sample_shared_x_with_nine_roles":
        if str(schema.get("region_scope") or "") != "Bi 4f only":
            failures.append(
                "XPS non-in-situ adaptive contract is not explicitly scoped to the reviewed Bi 4f region"
            )
        if not headers or str(headers[0]).strip() != "binding_energy_eV":
            failures.append("XPS non-in-situ adaptive source requires shared binding_energy_eV")
        if len(headers) < 10 or (len(headers) - 1) % 9 != 0:
            failures.append("XPS non-in-situ adaptive source must contain complete nine-role sample groups")
        sample_count = max(0, (len(headers) - 1) // 9)
        expected_pairs = [(0, y_index) for y_index in range(1, len(headers))]
        if source_pairs != expected_pairs:
            failures.append("XPS non-in-situ adaptive plot pairs must use the shared X and reviewed role order")
        identities: list[str] = []
        for sample_index in range(sample_count):
            first = 1 + sample_index * 9
            identity = ""
            for role_index, role_suffix in enumerate(
                VERIFIED_XPS_NON_IN_SITU_ROLE_SUFFIXES
            ):
                y_index = first + role_index
                if y_index >= len(headers):
                    continue
                y_header = str(headers[y_index]).strip()
                current_identity = (
                    y_header[: -len(role_suffix)]
                    if y_header.casefold().endswith(role_suffix.casefold())
                    else ""
                )
                if not current_identity:
                    failures.append(
                        f"XPS non-in-situ sample group {sample_index + 1} role "
                        f"{role_index + 1} does not match {role_suffix!r}"
                    )
                elif not identity:
                    identity = current_identity
                elif current_identity.casefold() != identity.casefold():
                    failures.append(
                        f"XPS non-in-situ sample group {sample_index + 1} mixes sample identities"
                    )
            identities.append(identity.casefold())
            group_bounds = [
                _paired_numeric_row_bounds(rows, 0, first + role_index)
                for role_index in range(9)
            ]
            finite_bounds = [value for value in group_bounds if value is not None]
            if len(finite_bounds) != 9:
                failures.append(
                    f"XPS non-in-situ sample group {sample_index + 1} has an empty role curve"
                )
                continue
            if len(set(finite_bounds)) != 1:
                failures.append(
                    f"XPS non-in-situ sample group {sample_index + 1} role curves do not share row bounds"
                )
                continue
            row_from, row_to = finite_bounds[0]
            for row_index in range(row_from - 1, row_to):
                values = [
                    _finite_numeric_value(rows[row_index][column_index])
                    for column_index in range(first, first + 9)
                ]
                if any(value is None for value in values):
                    failures.append(
                        f"XPS non-in-situ sample group {sample_index + 1} has an incomplete role curve"
                    )
                    break
                component_1, baseline_1, line_1 = values[0:3]
                component_2, baseline_2, line_2 = values[3:6]
                background = values[7]
                if (
                    component_1 != line_1
                    or component_2 != line_2
                    or baseline_1 != background
                    or baseline_2 != background
                ):
                    failures.append(
                        f"XPS non-in-situ sample group {sample_index + 1} fill helpers do not match supplied components/background"
                    )
                    break
        nonempty = [value for value in identities if value]
        if len(nonempty) != len(set(nonempty)):
            failures.append("XPS non-in-situ sample identities must be nonempty and unique")
    elif (
        layout == "multi_book_xy_pairs"
        and str(getattr(contract, "product_key", "") or "").casefold() == "xrd"
    ):
        # The reviewed XRD OTPU contract owns multiple workbooks and layers.
        # The adaptive OTH+JSON route deliberately does not: it plots the
        # current shared-X CSV in one clean layer.  Its semantic contract is
        # therefore explicit here rather than pretending its columns satisfy
        # the fixed multi-book binding.
        semantic = xrd_policies._validate_adaptive_xrd_standard_card_headers(
            headers,
            [(x_index + 1, y_index + 1) for x_index, y_index in source_pairs],
        )
        if not semantic.get("ok"):
            failures.extend(str(value) for value in semantic.get("failures", []))
    else:
        failures.append(f"adaptive source layout is unsupported: {layout!r}")

    for series_index, (x_index, y_index) in enumerate(source_pairs, start=1):
        for row in rows:
            x_value = _finite_numeric_value(row[x_index]) if x_index < len(row) else None
            y_value = _finite_numeric_value(row[y_index]) if y_index < len(row) else None
            if layout == "shared_x_y_columns":
                if y_value is not None and x_value is None:
                    failures.append(
                        f"series {series_index} contains Y data without its shared X value"
                    )
                    break
            else:
                if (x_value is None) != (y_value is None):
                    failures.append(f"series {series_index} contains an unpaired X or Y value")
                    break
        bounds = _paired_numeric_row_bounds(rows, x_index, y_index)
        if bounds is None:
            failures.append(f"series {series_index} has no contiguous finite X/Y run")
    return {
        "ok": not failures,
        "status": "ready" if not failures else "invalid",
        "layout": layout,
        "source_series_count": len(source_pairs),
        "failures": failures,
        "message": (
            "Current CSV is semantically valid; only series cardinality differs from the fixed contract."
            if not failures
            else "; ".join(failures)
        ),
    }


def _prepare_verified_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    cache = current_template_inputs()
    cache_key = (id(product), str(contract_path or ""))
    if cache is not None and cache_key in cache.bindings:
        return cache.bindings[cache_key]
    preparers = {
        "BET": _prepare_verified_bet_otpu_binding,
        "EIS": _prepare_verified_eis_otpu_binding,
        "EPR": _prepare_verified_epr_otpu_binding,
        "Raman": _prepare_verified_raman_otpu_binding,
        "PL": _prepare_verified_pl_otpu_binding,
        "photocurrent": _prepare_verified_photocurrent_otpu_binding,
        "FTIR": _prepare_verified_ftir_otpu_binding,
        "Mott-Schottky": _prepare_verified_mott_otpu_binding,
        "UV-vis DRS": _prepare_verified_uvvis_otpu_binding,
        "Tauc": _prepare_verified_uvvis_otpu_binding,
        "XPS_in_situ": _prepare_verified_xps_in_situ_otpu_binding,
        "XPS_non_in_situ": _prepare_verified_xps_non_in_situ_otpu_binding,
    }
    prepare = preparers.get(product.product_key)
    if prepare is None:
        return {
            "ok": False,
            "message": (
                f"Verified OTPU runtime dispatch is not implemented for {product.product_key}."
            ),
        }
    result = prepare(
        product,
        headers,
        rows,
        contract_path=contract_path,
    )
    if cache is not None:
        cache.bindings[cache_key] = result
    return result


def _prepare_verified_xps_in_situ_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    if product.product_key != "XPS_in_situ":
        return {
            "ok": False,
            "message": "Verified XPS in-situ binding received a different product type.",
        }
    contracts = load_template_binding_contracts(contract_path)
    contract = contracts.get("xps_in_situ")
    if contract is None or not contract.ready:
        return {
            "ok": False,
            "message": "The reviewed XPS in-situ template binding contract is unavailable.",
        }
    source_schema = dict(contract.source_schema)
    expected_indices = list(range(24))
    if (
        str(source_schema.get("layout") or "")
        != "three_sample_independent_x_with_seven_roles"
        or str(source_schema.get("x_header_suffix") or "") != "_binding_energy_eV"
        or source_schema.get("source_csv_indices") != expected_indices
        or str(source_schema.get("worksheet_layout") or "")
        != "three_workbooks_shared_x_six_destination_columns"
        or list(source_schema.get("reviewed_vertical_offsets") or [])
        != list(XPS_IN_SITU_REVIEWED_VERTICAL_OFFSETS)
        or str(source_schema.get("component_order") or "")
        != "higher_binding_energy_peak_first"
        or bool(source_schema.get("group_plots", True))
    ):
        return {
            "ok": False,
            "message": "XPS in-situ contract must use the reviewed 24-column independent-X, three-workbook layout.",
        }
    if len(headers) != 24:
        return {
            "ok": False,
            "message": "XPS in-situ processed CSV must contain three sample-local binding-energy columns plus 21 fitted-role columns.",
        }
    if re.search(
        r"\bBi\s*4f\b",
        str(product.graph_title),
        re.IGNORECASE,
    ) is None:
        return {
            "ok": False,
            "message": "The reviewed Bi 4f fixed template cannot be used for a non-Bi XPS region.",
        }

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

    contracted_plots = sorted(
        contract.plots,
        key=lambda plot: (plot.layer_index, plot.plot_index),
    )
    expected_datasets = [
        (f"{book_name}_A", f"{book_name}_{chr(64 + y_col)}")
        for book_name in VERIFIED_XPS_IN_SITU_BOOKS
        for y_col in VERIFIED_XPS_IN_SITU_DESTINATION_Y_COLUMNS
    ]
    actual_datasets = [
        (str(plot.x_dataset), str(plot.y_dataset)) for plot in contracted_plots
    ]
    if (
        len(contracted_plots) != 21
        or contract.source_series_count != 21
        or any(plot.layer_index != 1 for plot in contracted_plots)
        or [plot.plot_index for plot in contracted_plots] != list(range(1, 22))
        or [plot.source_series_index for plot in contracted_plots] != list(range(1, 22))
        or actual_datasets != expected_datasets
    ):
        return {
            "ok": False,
            "message": "XPS in-situ contract must contain the reviewed ordered Book2/Book3/Book4 21-plot topology.",
        }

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
    if product.product_key != "XPS_non_in_situ":
        return {
            "ok": False,
            "message": "Verified XPS non-in-situ binding received a different product type.",
        }
    contracts = load_template_binding_contracts(contract_path)
    contract = contracts.get("xps_non_in_situ")
    if contract is None or not contract.ready:
        return {
            "ok": False,
            "message": "The reviewed XPS non-in-situ template binding contract is unavailable.",
        }
    source_schema = dict(contract.source_schema)
    raw_plot_formats = source_schema.get("plot_format_contracts")
    plot_format_contracts = (
        [dict(value) for value in raw_plot_formats if isinstance(value, dict)]
        if isinstance(raw_plot_formats, list)
        else []
    )
    if (
        str(source_schema.get("status") or "") != "ready"
        or str(source_schema.get("layout") or "")
        != "two_sample_shared_x_with_nine_roles"
        or str(source_schema.get("x_header") or "") != "binding_energy_eV"
        or str(source_schema.get("region_scope") or "") != "Bi 4f only"
        or source_schema.get("source_csv_indices") != list(range(19))
        or str(source_schema.get("worksheet_layout") or "")
        != "one_workbook_shared_x_eighteen_destination_columns"
        or list(source_schema.get("reviewed_vertical_offsets") or [])
        != list(VERIFIED_XPS_NON_IN_SITU_VERTICAL_OFFSETS)
        or str(source_schema.get("component_order") or "")
        != "source_workbook_order"
        or str(source_schema.get("plot_type") or "") != "line"
        or bool(source_schema.get("group_plots", True))
        or len(plot_format_contracts) != 18
    ):
        return {
            "ok": False,
            "message": "XPS non-in-situ contract must use the reviewed shared-X 19-column/18-plot layout.",
        }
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
        return {
            "ok": False,
            "message": "XPS non-in-situ contract lacks the reviewed persistent component-fill colour sequence.",
        }
    if len(headers) != 19:
        return {
            "ok": False,
            "message": "XPS non-in-situ fixed OTPU requires shared X plus two complete nine-role sample groups.",
        }
    if re.search(
        r"\bBi\s*4f\b",
        str(product.graph_title),
        re.IGNORECASE,
    ) is None:
        return {
            "ok": False,
            "message": "The reviewed Bi 4f fixed template cannot be used for a non-Bi XPS region.",
        }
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
    contracted_plots = sorted(
        contract.plots,
        key=lambda plot: (plot.layer_index, plot.plot_index),
    )
    expected_datasets = [
        ("Book2_A", f"Book2_{chr(64 + y_col)}")
        for y_col in VERIFIED_XPS_NON_IN_SITU_DESTINATION_Y_COLUMNS
    ]
    if (
        len(contracted_plots) != 18
        or contract.source_series_count != 18
        or any(plot.layer_index != 1 for plot in contracted_plots)
        or [plot.plot_index for plot in contracted_plots] != list(range(1, 19))
        or [plot.source_series_index for plot in contracted_plots]
        != list(range(1, 19))
        or [
            (str(plot.x_dataset), str(plot.y_dataset))
            for plot in contracted_plots
        ]
        != expected_datasets
    ):
        return {
            "ok": False,
            "message": "XPS non-in-situ contract must contain the reviewed ordered Book2 A/S 18-plot topology.",
        }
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


def _prepare_verified_bet_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    if product.product_key != "BET":
        return {
            "ok": False,
            "message": "Verified OTPU runtime dispatch is currently enabled only for BET.",
        }
    contracts = load_template_binding_contracts(contract_path)
    contract = contracts.get("bet")
    if contract is None or not contract.ready:
        return {
            "ok": False,
            "message": "The reviewed BET template binding contract is unavailable.",
        }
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
    contracted_plots = sorted(
        contract.plots,
        key=lambda plot: (plot.layer_index, plot.plot_index),
    )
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
        if plot.plot_index == 1:
            y_long_name = "Quantity Adsorbed"
        elif plot.plot_index == 2:
            y_long_name = "Quantity Desorption"
        else:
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


def _prepare_verified_eis_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    if product.product_key != "EIS":
        return {"ok": False, "message": "Verified EIS binding received a non-EIS product."}
    contracts = load_template_binding_contracts(contract_path)
    contract = contracts.get("eis")
    if contract is None or not contract.ready:
        return {"ok": False, "message": "The reviewed EIS binding contract is unavailable."}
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
    contracted_plots = sorted(
        contract.plots,
        key=lambda plot: (plot.layer_index, plot.plot_index),
    )
    if (
        len(contracted_plots) != 8
        or any(plot.layer_index != 1 for plot in contracted_plots)
        or [plot.plot_index for plot in contracted_plots] != list(range(1, 9))
        or [plot.source_series_index for plot in contracted_plots] != list(range(1, 9))
    ):
        return {"ok": False, "message": "EIS contract must contain eight ordered layer-1 plots."}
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


def _prepare_verified_epr_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    if product.product_key != "EPR":
        return {"ok": False, "message": "Verified EPR binding received a non-EPR product."}
    contracts = load_template_binding_contracts(contract_path)
    contract = contracts.get("epr")
    if contract is None or not contract.ready:
        return {"ok": False, "message": "The reviewed EPR template binding contract is unavailable."}
    source_schema = dict(contract.source_schema)
    if (
        str(source_schema.get("layout") or "") != "shared_x_y_columns"
        or bool(source_schema.get("group_plots", True))
    ):
        return {
            "ok": False,
            "message": "EPR contract must use one shared-X worksheet with ungrouped plots.",
        }
    expected_indices = [0, 1, 2, 3]
    contract_indices = source_schema.get("source_csv_indices", expected_indices)
    if not isinstance(contract_indices, list) or contract_indices != expected_indices:
        return {
            "ok": False,
            "message": "EPR contract must bind processed CSV columns 0/1,2,3.",
        }
    contracted_plots = sorted(
        contract.plots,
        key=lambda plot: (plot.layer_index, plot.plot_index),
    )
    if (
        len(contracted_plots) != 3
        or contract.source_series_count != 3
        or any(plot.layer_index != 1 for plot in contracted_plots)
        or [plot.plot_index for plot in contracted_plots] != [1, 2, 3]
        or [plot.source_series_index for plot in contracted_plots] != [1, 2, 3]
    ):
        return {"ok": False, "message": "EPR contract must contain three ordered layer-1 plots."}
    if len(headers) != 4 or any(not str(value).strip() for value in headers):
        return {
            "ok": False,
            "message": "EPR processed CSV must contain exactly one X column and three Y columns.",
        }
    if str(headers[0]).strip().casefold() != "magnetic_field":
        return {"ok": False, "message": "EPR shared X column must be magnetic_field."}
    legend_entries = [str(value).strip() for value in product.legend_entries]
    if (
        len(legend_entries) != 3
        or any(not value for value in legend_entries)
        or len({value.casefold() for value in legend_entries}) != 3
    ):
        return {"ok": False, "message": "EPR requires three nonempty unique current labels."}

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


def _prepare_verified_pl_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    if product.product_key != "PL":
        return {"ok": False, "message": "Verified PL binding received a non-PL product."}
    contracts = load_template_binding_contracts(contract_path)
    contract = contracts.get("pl")
    if contract is None or not contract.ready:
        return {"ok": False, "message": "The reviewed PL template binding contract is unavailable."}
    source_schema = dict(contract.source_schema)
    if (
        str(source_schema.get("layout") or "") != "shared_x_y_columns"
        or bool(source_schema.get("group_plots", True))
        or source_schema.get("source_csv_indices", [0, 1, 2, 3]) != [0, 1, 2, 3]
    ):
        return {
            "ok": False,
            "message": "PL contract must use CSV columns 0/1,2,3 on one ungrouped shared-X worksheet.",
        }
    contracted_plots = sorted(
        contract.plots,
        key=lambda plot: (plot.layer_index, plot.plot_index),
    )
    expected_datasets = [("A", "B"), ("A", "D"), ("A", "F")]
    actual_datasets = [
        (
            str(plot.x_dataset).rsplit("_", 1)[-1].upper(),
            str(plot.y_dataset).rsplit("_", 1)[-1].upper(),
        )
        for plot in contracted_plots
    ]
    if (
        len(contracted_plots) != 3
        or contract.source_series_count != 3
        or any(plot.layer_index != 1 for plot in contracted_plots)
        or [plot.plot_index for plot in contracted_plots] != [1, 2, 3]
        or [plot.source_series_index for plot in contracted_plots] != [1, 2, 3]
        or actual_datasets != expected_datasets
    ):
        return {
            "ok": False,
            "message": "PL contract must contain ordered A-B, A-D, and A-F layer-1 plots.",
        }
    if (
        len(headers) != 4
        or str(headers[0]).strip().casefold() != "wavelength_nm"
        or not rows
    ):
        return {
            "ok": False,
            "message": "PL processed CSV must contain wavelength_nm and exactly three Y columns.",
        }
    legend_entries = [str(value).strip() for value in product.legend_entries]
    if (
        len(legend_entries) != 3
        or any(not value for value in legend_entries)
        or len({value.casefold() for value in legend_entries}) != 3
    ):
        return {"ok": False, "message": "PL requires three nonempty unique current labels."}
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


def _prepare_verified_raman_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    """Bind three independent Raman X/Y pairs to the reviewed two-layer OTPU."""

    if product.product_key != "Raman":
        return {"ok": False, "message": "Verified Raman binding received a non-Raman product."}
    contracts = load_template_binding_contracts(contract_path)
    contract = contracts.get("raman")
    if contract is None or not contract.ready:
        return {
            "ok": False,
            "message": "The reviewed Raman template binding contract is unavailable.",
        }
    source_schema = dict(contract.source_schema)
    if (
        str(source_schema.get("status") or "") != "ready"
        or str(source_schema.get("layout") or "") != "paired_xy_columns"
        or str(source_schema.get("worksheet_layout") or "")
        != "one_sheet_three_independent_xy_pairs"
        or source_schema.get("source_csv_indices") != [0, 1, 2, 3, 4, 5]
        or str(source_schema.get("x_header_suffix") or "")
        != "_raman_shift_cm-1"
        or str(source_schema.get("y_header_suffix") or "") != "_intensity"
        or str(source_schema.get("transform") or "")
        != "independent_raman_xy_pairs_without_sorting_interpolation_smoothing_normalization_or_added_offsets"
        or str(source_schema.get("plot_type") or "") != "line"
        or bool(source_schema.get("group_plots", True))
    ):
        return {
            "ok": False,
            "message": (
                "Raman contract must define three independent adjacent X/Y pairs "
                "without interpolation or other numeric transformation."
            ),
        }

    contracted_plots = sorted(
        contract.plots,
        key=lambda plot: (plot.layer_index, plot.plot_index),
    )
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

    xy_ranges: list[dict[str, object]] = []
    reference_books: set[str] = set()
    reference_sheets: set[int] = set()
    for plot in contracted_plots:
        x_reference = parse_origin_dataset_reference(str(plot.x_dataset))
        y_reference = parse_origin_dataset_reference(str(plot.y_dataset))
        if (
            x_reference is None
            or y_reference is None
            or x_reference.book_name != y_reference.book_name
            or x_reference.sheet_index != y_reference.sheet_index
        ):
            return {
                "ok": False,
                "message": "Raman contract contains an invalid same-sheet Origin X/Y mapping.",
            }
        reference_books.add(x_reference.book_name)
        reference_sheets.add(x_reference.sheet_index)
        source_x_index = (int(plot.source_series_index) - 1) * 2
        source_y_index = source_x_index + 1
        bounds = _paired_numeric_row_bounds(rows, source_x_index, source_y_index)
        if bounds is None or bounds[0] != 1:
            return {
                "ok": False,
                "message": (
                    f"Raman source series {plot.source_series_index} must contain one "
                    "contiguous finite X/Y run followed only by a blank tail."
                ),
            }
        row_from, row_to = bounds
        xy_ranges.append(
            {
                "book_name": x_reference.book_name,
                "sheet_index": x_reference.sheet_index,
                "layer_index": int(plot.layer_index),
                "x_col": x_reference.column_index + 1,
                "y_col": y_reference.column_index + 1,
                "expected_x_col_letter": chr(65 + x_reference.column_index),
                "expected_y_col_letter": chr(65 + y_reference.column_index),
                "row_from": row_from,
                "row_to": row_to,
                "source_x_index": source_x_index,
                "source_y_index": source_y_index,
                "source_row_from": row_from,
                "source_row_to": row_to,
            }
        )
    if reference_books != {"Book2"} or reference_sheets != {1}:
        return {
            "ok": False,
            "message": "Raman fixed template requires reviewed workbook Book2 sheet 1.",
        }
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


def _prepare_verified_mott_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    if product.product_key != "Mott-Schottky":
        return {
            "ok": False,
            "message": "Verified Mott-Schottky binding received a different product.",
        }
    contracts = load_template_binding_contracts(contract_path)
    contract = contracts.get("mott_schottky")
    if contract is None or not contract.ready:
        return {
            "ok": False,
            "message": "The reviewed Mott-Schottky template binding contract is unavailable.",
        }
    source_schema = dict(contract.source_schema)
    expected_source_indices = [0, 1, 2, 3, 4, 5]
    if (
        str(source_schema.get("layout") or "") != "shared_x_y_columns"
        or str(source_schema.get("x_header") or "") != "potential_v"
        or str(source_schema.get("y_header_suffix") or "")
        != "_one_over_c_squared"
        or source_schema.get("source_csv_indices") != expected_source_indices
        or bool(source_schema.get("group_plots", True))
    ):
        return {
            "ok": False,
            "message": (
                "Mott-Schottky contract must bind potential_v plus five Y columns "
                "as one ungrouped shared-X source table."
            ),
        }

    contracted_plots = sorted(
        contract.plots,
        key=lambda plot: (plot.layer_index, plot.plot_index),
    )
    expected_datasets = [("E", "D"), ("E", "F"), ("G", "H"), ("I", "J"), ("K", "L")]
    actual_datasets = [
        (
            str(plot.x_dataset).rsplit("_", 1)[-1].upper(),
            str(plot.y_dataset).rsplit("_", 1)[-1].upper(),
        )
        for plot in contracted_plots
    ]
    if (
        len(contracted_plots) != 5
        or contract.source_series_count != 5
        or any(plot.layer_index != 1 for plot in contracted_plots)
        or [plot.plot_index for plot in contracted_plots] != [1, 2, 3, 4, 5]
        or [plot.source_series_index for plot in contracted_plots] != [1, 2, 3, 4, 5]
        or actual_datasets != expected_datasets
    ):
        return {
            "ok": False,
            "message": (
                "Mott-Schottky contract must contain ordered layer-1 E-D, E-F, "
                "G-H, I-J, and K-L plots."
            ),
        }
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

    reference_books: set[str] = set()
    reference_sheets: set[int] = set()
    for plot in contracted_plots:
        for dataset in (plot.x_dataset, plot.y_dataset):
            parsed = parse_origin_dataset_reference(dataset)
            if parsed is None:
                return {
                    "ok": False,
                    "message": (
                        "Mott-Schottky contract contains an unparseable Origin "
                        f"dataset reference: {dataset}"
                    ),
                }
            reference_books.add(parsed.book_name)
            reference_sheets.add(parsed.sheet_index)
    if len(reference_books) != 1 or reference_sheets != {1}:
        return {
            "ok": False,
            "message": (
                "Mott-Schottky fixed template requires one reviewed workbook "
                "and worksheet identity across all plots."
            ),
        }
    reference_book_name = next(iter(reference_books))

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


def _prepare_verified_photocurrent_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    if product.product_key != "photocurrent":
        return {
            "ok": False,
            "message": "Verified photocurrent binding received a non-photocurrent product.",
        }
    contracts = load_template_binding_contracts(contract_path)
    contract = contracts.get("photocurrent")
    if contract is None or not contract.ready:
        return {
            "ok": False,
            "message": "The reviewed photocurrent template binding contract is unavailable.",
        }
    source_schema = dict(contract.source_schema)
    if (
        str(source_schema.get("status") or "") != "ready"
        or str(source_schema.get("layout") or "") != "paired_xy_columns"
        or str(source_schema.get("worksheet_layout") or "")
        != "one_sheet_three_independent_xy_pairs_at_i_j_m_n_q_r"
        or source_schema.get("source_csv_indices") != [0, 1, 2, 3, 4, 5]
        or str(source_schema.get("x_header_suffix") or "") != "_time_s"
        or str(source_schema.get("y_header_suffix") or "") != "_current_a"
        or str(source_schema.get("transform") or "")
        != "independent_photocurrent_xy_pairs_without_interpolation_smoothing_or_normalization"
        or str(source_schema.get("plot_type") or "") != "line"
        or bool(source_schema.get("group_plots", True))
    ):
        return {
            "ok": False,
            "message": (
                "Photocurrent contract must use six adjacent independent X/Y columns "
                "as three ungrouped plots sourced from I/J, M/N, and Q/R."
            ),
        }

    contracted_plots = sorted(
        contract.plots,
        key=lambda plot: (plot.layer_index, plot.plot_index),
    )
    expected_datasets = [
        ("Book1_I", "Book1_J"),
        ("Book1_M", "Book1_N"),
        ("Book1_Q", "Book1_R"),
    ]
    actual_datasets = [
        (str(plot.x_dataset), str(plot.y_dataset))
        for plot in contracted_plots
    ]
    if (
        len(contracted_plots) != 3
        or contract.source_series_count != 3
        or any(plot.layer_index != 1 for plot in contracted_plots)
        or [plot.plot_index for plot in contracted_plots] != [1, 2, 3]
        or [plot.source_series_index for plot in contracted_plots] != [1, 2, 3]
        or actual_datasets != expected_datasets
    ):
        return {
            "ok": False,
            "message": (
                "Photocurrent contract must contain ordered Book1 I/J, M/N, and Q/R "
                "layer-1 plots."
            ),
        }

    legend_entries = [str(value).strip() for value in product.legend_entries]
    if (
        len(legend_entries) != 3
        or any(not value for value in legend_entries)
        or len({value.casefold() for value in legend_entries}) != 3
    ):
        return {
            "ok": False,
            "message": "Photocurrent requires three nonempty unique current labels.",
        }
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
    if (
        len(headers) != 6
        or [str(value).strip() for value in headers] != expected_headers
        or not rows
        or any(len(row) != 6 for row in rows)
    ):
        return {
            "ok": False,
            "message": (
                "Photocurrent processed CSV must contain exactly the six contracted "
                "current-label X/Y columns."
            ),
        }

    xy_ranges: list[dict[str, int]] = []
    for pair_index, (x_index, y_index) in enumerate(((0, 1), (2, 3), (4, 5))):
        for row in rows:
            x_value = _finite_numeric_value(row[x_index])
            y_value = _finite_numeric_value(row[y_index])
            if (x_value is None) != (y_value is None):
                return {
                    "ok": False,
                    "message": (
                        f"Photocurrent source pair {pair_index + 1} contains an "
                        "unpaired X or Y value."
                    ),
                }
        bounds = _paired_numeric_row_bounds(rows, x_index, y_index)
        if bounds is None or bounds[0] != 1:
            return {
                "ok": False,
                "message": (
                    f"Photocurrent source pair {pair_index + 1} must contain one "
                    "contiguous finite run followed only by blank tail rows."
                ),
            }
        row_from, row_to = bounds
        x_col, y_col = VERIFIED_PHOTOCURRENT_DESTINATION_PAIRS[pair_index]
        xy_ranges.append(
            {
                "x_col": x_col,
                "y_col": y_col,
                "expected_x_col_letter": chr(64 + x_col),
                "expected_y_col_letter": chr(64 + y_col),
                "row_from": row_from,
                "row_to": row_to,
                "source_x_index": x_index,
                "source_y_index": y_index,
                "source_row_from": row_from,
                "source_row_to": row_to,
            }
        )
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


def _prepare_verified_ftir_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    if product.product_key != "FTIR":
        return {"ok": False, "message": "Verified FTIR binding received a non-FTIR product."}
    contracts = load_template_binding_contracts(contract_path)
    contract = contracts.get("ftir")
    if contract is None or not contract.ready:
        return {
            "ok": False,
            "message": "The reviewed FTIR template binding contract is unavailable.",
        }
    source_schema = dict(contract.source_schema)
    raw_offsets = source_schema.get("raw_to_plotted_vertical_offsets")
    annotation_offsets = source_schema.get("last_origin_curve_translate_annotations")
    contract_labels = source_schema.get("source_series_labels")
    raw_offsets_match = (
        isinstance(raw_offsets, list)
        and tuple(raw_offsets) == VERIFIED_FTIR_RAW_TO_PLOTTED_OFFSETS
    )
    if (
        str(source_schema.get("status") or "") != "ready"
        or str(source_schema.get("layout") or "") != "paired_xy_columns"
        or str(source_schema.get("worksheet_layout") or "")
        != "one_sheet_three_independent_xy_pairs_with_reserved_cd"
        or source_schema.get("source_csv_indices") != [0, 1, 2, 3, 4, 5]
        or str(source_schema.get("x_header_suffix") or "") != "_wavenumber_cm-1"
        or str(source_schema.get("y_header_suffix") or "") != "_transmittance"
        or str(source_schema.get("transform") or "")
        != "independent_ftir_xy_pairs_with_explicit_reference_vertical_offsets_without_interpolation_smoothing_or_normalization"
        or not raw_offsets_match
    ):
        return {
            "ok": False,
            "message": (
                "FTIR contract must define the reviewed independent paired-XY layout "
                "and exact raw-to-plotted net offsets."
            ),
        }
    if (
        not isinstance(annotation_offsets, list)
        or tuple(annotation_offsets) != VERIFIED_FTIR_LAST_CURVE_TRANSLATE_ANNOTATIONS
        or not isinstance(contract_labels, list)
        or tuple(str(value) for value in contract_labels) != VERIFIED_FTIR_SERIES_LABELS
        or str(source_schema.get("plot_type") or "") != "line"
        or bool(source_schema.get("group_plots", True))
    ):
        return {
            "ok": False,
            "message": (
                "FTIR contract must preserve the reviewed curve-translate annotations, "
                "fixed series labels, and ungrouped line policy."
            ),
        }

    contracted_plots = sorted(
        contract.plots,
        key=lambda plot: (plot.layer_index, plot.plot_index),
    )
    expected_datasets = [
        ("Book2_A", "Book2_B"),
        ("Book2_E", "Book2_F"),
        ("Book2_G", "Book2_H"),
    ]
    actual_datasets = [
        (str(plot.x_dataset), str(plot.y_dataset))
        for plot in contracted_plots
    ]
    if (
        len(contracted_plots) != 3
        or contract.source_series_count != 3
        or contract.graph_page != "Graph3"
        or any(plot.layer_index != 1 for plot in contracted_plots)
        or [plot.plot_index for plot in contracted_plots] != [1, 2, 3]
        or [plot.source_series_index for plot in contracted_plots] != [1, 2, 3]
        or actual_datasets != expected_datasets
    ):
        return {
            "ok": False,
            "message": "FTIR contract must contain ordered Book2 A/B, E/F, and G/H Graph3 plots.",
        }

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
    if (
        len(headers) != 6
        or [str(value).strip() for value in headers] != expected_headers
        or not rows
        or any(len(row) != 6 for row in rows)
    ):
        return {
            "ok": False,
            "message": "FTIR processed CSV must contain exactly the six contracted final plotted X/Y columns.",
        }

    destination_pairs = ((1, 2), (5, 6), (7, 8))
    xy_ranges: list[dict[str, int]] = []
    for pair_index, ((source_x, source_y), (x_col, y_col)) in enumerate(
        zip(((0, 1), (2, 3), (4, 5)), destination_pairs),
        start=1,
    ):
        for row in rows:
            x_value = _finite_numeric_value(row[source_x])
            y_value = _finite_numeric_value(row[source_y])
            if (x_value is None) != (y_value is None):
                return {
                    "ok": False,
                    "message": f"FTIR source pair {pair_index} contains an unpaired X or Y value.",
                }
        bounds = _paired_numeric_row_bounds(rows, source_x, source_y)
        if bounds is None or bounds[0] != 1:
            return {
                "ok": False,
                "message": (
                    f"FTIR source pair {pair_index} must contain one contiguous finite run "
                    "followed only by blank tail rows."
                ),
            }
        row_from, row_to = bounds
        xy_ranges.append(
            {
                "x_col": x_col,
                "y_col": y_col,
                "expected_x_col_letter": chr(64 + x_col),
                "expected_y_col_letter": chr(64 + y_col),
                "row_from": row_from,
                "row_to": row_to,
                "source_x_index": source_x,
                "source_y_index": source_y,
                "source_row_from": row_from,
                "source_row_to": row_to,
            }
        )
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


def _prepare_verified_uvvis_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    """Bind explicit DRS or Tauc pairs to the reviewed detached graph page."""

    if product.product_key not in {"UV-vis DRS", "Tauc"}:
        return {"ok": False, "message": "UV-vis OTPU binding received a different product."}
    contracts = load_template_binding_contracts(contract_path)
    contract_key = "uv_vis_drs" if product.product_key == "UV-vis DRS" else "tauc"
    contract = contracts.get(contract_key)
    if contract is None or not contract.ready:
        return {
            "ok": False,
            "message": f"The reviewed {product.product_key} template binding contract is unavailable.",
        }
    source_schema = dict(contract.source_schema)
    expected_x_suffix = "_wavelength_nm" if product.product_key == "UV-vis DRS" else "_photon_energy_eV"
    expected_y_suffix = "_drs_signal" if product.product_key == "UV-vis DRS" else "_tauc_y_direct_candidate"
    if (
        str(source_schema.get("status") or "") != "ready"
        or str(source_schema.get("layout") or "") != "paired_xy_columns"
        or str(source_schema.get("x_header_suffix") or "") != expected_x_suffix
        or str(source_schema.get("y_header_suffix") or "") != expected_y_suffix
        or str(source_schema.get("plot_type") or "") != "line"
        or bool(source_schema.get("group_plots", True))
    ):
        return {
            "ok": False,
            "message": (
                f"{product.product_key} contract must define ungrouped adjacent X/Y pairs "
                "using the current processor-output header suffixes."
            ),
        }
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

    reference_books: set[str] = set()
    reference_sheets: set[int] = set()
    xy_ranges: list[dict[str, object]] = []
    for plot in contracted_plots:
        x_reference = parse_origin_dataset_reference(str(plot.x_dataset))
        y_reference = parse_origin_dataset_reference(str(plot.y_dataset))
        if (
            x_reference is None
            or y_reference is None
            or x_reference.book_name != y_reference.book_name
            or x_reference.sheet_index != y_reference.sheet_index
        ):
            return {
                "ok": False,
                "message": f"{product.product_key} contract contains an invalid same-sheet X/Y mapping.",
            }
        reference_books.add(x_reference.book_name)
        reference_sheets.add(x_reference.sheet_index)
        source_x_index, source_y_index = source_pairs[plot.source_series_index - 1]
        source_x_index -= 1
        source_y_index -= 1
        bounds = _paired_numeric_row_bounds(rows, source_x_index, source_y_index)
        if bounds is None or bounds[0] != 1:
            return {
                "ok": False,
                "message": (
                    f"{product.product_key} source series {plot.source_series_index} must contain "
                    "one contiguous finite X/Y run followed only by a blank tail."
                ),
            }
        row_from, row_to = bounds
        xy_ranges.append(
            {
                "book_name": x_reference.book_name,
                "sheet_index": x_reference.sheet_index,
                "layer_index": int(plot.layer_index),
                "x_col": x_reference.column_index + 1,
                "y_col": y_reference.column_index + 1,
                "expected_x_col_letter": chr(65 + x_reference.column_index),
                "expected_y_col_letter": chr(65 + y_reference.column_index),
                "row_from": row_from,
                "row_to": row_to,
                "source_x_index": source_x_index,
                "source_y_index": source_y_index,
                "source_row_from": row_from,
                "source_row_to": row_to,
            }
        )
    if len(reference_books) != 1 or reference_sheets != {1}:
        return {
            "ok": False,
            "message": f"{product.product_key} fixed template requires one reviewed workbook and worksheet.",
        }
    return {
        "ok": True,
        "message": f"Processed {product.product_key} X/Y pairs match the reviewed OTPU binding contract.",
        "graph_page": contract.graph_page,
        "book_name": next(iter(reference_books)),
        "plot_type": "line",
        "group_plots": False,
        "xy_ranges": xy_ranges,
        "contract": contract.to_dict(),
    }
