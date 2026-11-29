from __future__ import annotations

from pathlib import Path
import re
from typing import Callable
from src.core.template_inputs import load_template_binding_contracts
from src.core.template_numeric import _finite_numeric_value
from src.core.template_numeric import _paired_numeric_row_bounds
from src.core.template_product_common import ProductContext
from src.origin.template_format import parse_origin_dataset_reference
from src.core.template_format import xps_policies
from src.core.template_format import xrd_policies
from src.core.template_format.constants import (
    VERIFIED_XPS_IN_SITU_ROLE_SUFFIXES,
    VERIFIED_XPS_NON_IN_SITU_ROLE_SUFFIXES,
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
        _adaptive_paired_xy_failures(schema, headers, source_pairs, failures)
    elif layout == "shared_x_y_columns":
        _adaptive_shared_x_failures(schema, headers, source_pairs, failures)
    elif layout == "three_sample_independent_x_with_seven_roles":
        _adaptive_xps_in_situ_header_failures(schema, headers, source_pairs, failures)
        _adaptive_xps_in_situ_row_failures(headers, rows, failures)
    elif layout == "two_sample_shared_x_with_nine_roles":
        _adaptive_xps_non_in_situ_failures(schema, headers, rows, source_pairs, failures)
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

    _adaptive_series_value_failures(layout, rows, source_pairs, failures)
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


def _adaptive_paired_xy_failures(
    schema: dict[str, object],
    headers: list[str],
    source_pairs: list[tuple[int, int]],
    failures: list[str],
) -> None:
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


def _adaptive_shared_x_failures(
    schema: dict[str, object],
    headers: list[str],
    source_pairs: list[tuple[int, int]],
    failures: list[str],
) -> None:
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


def _adaptive_xps_in_situ_header_failures(
    schema: dict[str, object],
    headers: list[str],
    source_pairs: list[tuple[int, int]],
    failures: list[str],
) -> None:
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


def _adaptive_xps_in_situ_row_failures(
    headers: list[str],
    rows: list[list[object]],
    failures: list[str],
) -> None:
    sample_count = len(headers) // 8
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


def _adaptive_xps_non_in_situ_failures(
    schema: dict[str, object],
    headers: list[str],
    rows: list[list[object]],
    source_pairs: list[tuple[int, int]],
    failures: list[str],
) -> None:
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
        identity = _adaptive_xps_non_in_situ_group_identity(
            headers, sample_index, first, failures
        )
        identities.append(identity.casefold())
        _adaptive_xps_non_in_situ_group_row_failures(
            rows, sample_index, first, failures
        )
    nonempty = [value for value in identities if value]
    if len(nonempty) != len(set(nonempty)):
        failures.append("XPS non-in-situ sample identities must be nonempty and unique")


def _adaptive_xps_non_in_situ_group_identity(
    headers: list[str],
    sample_index: int,
    first: int,
    failures: list[str],
) -> str:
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
    return identity


def _adaptive_xps_non_in_situ_group_row_failures(
    rows: list[list[object]],
    sample_index: int,
    first: int,
    failures: list[str],
) -> None:
    group_bounds = [
        _paired_numeric_row_bounds(rows, 0, first + role_index)
        for role_index in range(9)
    ]
    finite_bounds = [value for value in group_bounds if value is not None]
    if len(finite_bounds) != 9:
        failures.append(
            f"XPS non-in-situ sample group {sample_index + 1} has an empty role curve"
        )
        return
    if len(set(finite_bounds)) != 1:
        failures.append(
            f"XPS non-in-situ sample group {sample_index + 1} role curves do not share row bounds"
        )
        return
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


def _adaptive_series_value_failures(
    layout: str,
    rows: list[list[object]],
    source_pairs: list[tuple[int, int]],
    failures: list[str],
) -> None:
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


def _binding_failure(message: str, **extra: object) -> dict[str, object]:
    return {"ok": False, "message": message, **extra}


def _schema_matches(
    source_schema: dict[str, object],
    expected_fields: dict[str, object],
    *,
    require_ungrouped: bool = True,
) -> bool:
    if require_ungrouped and bool(source_schema.get("group_plots", True)):
        return False
    for key, expected in expected_fields.items():
        actual = source_schema.get(key)
        if isinstance(expected, str):
            if str(actual or "") != expected:
                return False
        elif actual != expected:
            return False
    return True


def _bi4f_title_failure(product: ProductContext) -> dict[str, object] | None:
    if re.search(r"\bBi\s*4f\b", str(product.graph_title), re.IGNORECASE) is None:
        return _binding_failure(
            "The reviewed Bi 4f fixed template cannot be used for a non-Bi XPS region."
        )
    return None


def _validate_exact_paired_headers_and_rows(
    headers: list[str],
    rows: list[list[object]],
    expected_headers: list[str],
    *,
    error_message: str,
) -> dict[str, object] | None:
    column_count = len(expected_headers)
    if (
        len(headers) != column_count
        or [str(value).strip() for value in headers] != expected_headers
        or not rows
        or any(len(row) != column_count for row in rows)
    ):
        return _binding_failure(error_message)
    return None


def _build_paired_xy_ranges(
    rows: list[list[object]],
    entries: list[tuple[int, int, int, int, int, int | None]],
    *,
    bounds_error: Callable[[int], str],
    unpaired_error: Callable[[int], str] | None = None,
    book_name: str | None = None,
    sheet_index: int | None = None,
) -> tuple[list[dict[str, object]], dict[str, object] | None]:
    xy_ranges: list[dict[str, object]] = []
    for series_num, source_x, source_y, x_col, y_col, layer_index in entries:
        if unpaired_error is not None:
            unpaired = _check_unpaired_xy_rows(
                rows,
                source_x,
                source_y,
                error_message=unpaired_error(series_num),
            )
            if unpaired is not None:
                return [], unpaired
        bounds = _paired_numeric_row_bounds(rows, source_x, source_y)
        if bounds is None or bounds[0] != 1:
            return [], _binding_failure(bounds_error(series_num))
        row_from, row_to = bounds
        item: dict[str, object] = {}
        if book_name is not None:
            item["book_name"] = book_name
        if sheet_index is not None:
            item["sheet_index"] = sheet_index
        if layer_index is not None:
            item["layer_index"] = layer_index
        item.update(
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
        xy_ranges.append(item)
    return xy_ranges, None


def _load_verified_contract(
    product: ProductContext,
    expected_product_keys: set[str] | tuple[str, ...],
    contract_key: str,
    contract_path: str | Path | None,
    *,
    wrong_product_message: str,
    unavailable_message: str,
) -> tuple[object | None, dict[str, object] | None]:
    if product.product_key not in expected_product_keys:
        return None, _binding_failure(wrong_product_message)
    contracts = load_template_binding_contracts(contract_path)
    contract = contracts.get(contract_key)
    if contract is None or not contract.ready:
        return None, _binding_failure(unavailable_message)
    return contract, None


def _sorted_contract_plots(contract: object) -> list[object]:
    return sorted(
        contract.plots,
        key=lambda plot: (plot.layer_index, plot.plot_index),
    )


def _validate_layer1_sequential_plots(
    contract: object,
    contracted_plots: list[object],
    expected_count: int,
    *,
    expected_datasets: list[tuple[str, str]] | None = None,
    column_letters_only: bool = False,
) -> bool:
    if (
        len(contracted_plots) != expected_count
        or contract.source_series_count != expected_count
        or any(plot.layer_index != 1 for plot in contracted_plots)
        or [plot.plot_index for plot in contracted_plots] != list(range(1, expected_count + 1))
        or [plot.source_series_index for plot in contracted_plots] != list(range(1, expected_count + 1))
    ):
        return False
    if expected_datasets is None:
        return True
    if column_letters_only:
        actual = [
            (
                str(plot.x_dataset).rsplit("_", 1)[-1].upper(),
                str(plot.y_dataset).rsplit("_", 1)[-1].upper(),
            )
            for plot in contracted_plots
        ]
    else:
        actual = [(str(plot.x_dataset), str(plot.y_dataset)) for plot in contracted_plots]
    return actual == expected_datasets


def _validated_unique_legend_entries(
    product: ProductContext,
    expected_count: int,
    *,
    error_message: str,
) -> tuple[list[str] | None, dict[str, object] | None]:
    legend_entries = [str(value).strip() for value in product.legend_entries]
    if (
        len(legend_entries) != expected_count
        or any(not value for value in legend_entries)
        or len({value.casefold() for value in legend_entries}) != expected_count
    ):
        return None, _binding_failure(error_message)
    return legend_entries, None


def _check_unpaired_xy_rows(
    rows: list[list[object]],
    source_x: int,
    source_y: int,
    *,
    error_message: str,
) -> dict[str, object] | None:
    for row in rows:
        x_value = _finite_numeric_value(row[source_x])
        y_value = _finite_numeric_value(row[source_y])
        if (x_value is None) != (y_value is None):
            return _binding_failure(error_message)
    return None


def _parse_single_sheet_plot_references(
    contracted_plots: list[object],
    *,
    invalid_mapping_message: str,
    single_sheet_message: str,
    expected_book: str | None = None,
) -> tuple[list[tuple[object, object]], str, dict[str, object] | None]:
    refs: list[tuple[object, object]] = []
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
            return [], "", _binding_failure(invalid_mapping_message)
        reference_books.add(x_reference.book_name)
        reference_sheets.add(x_reference.sheet_index)
        refs.append((x_reference, y_reference))
    expected_books = {expected_book} if expected_book is not None else None
    if (
        (expected_books is not None and reference_books != expected_books)
        or len(reference_books) != 1
        or reference_sheets != {1}
    ):
        return [], "", _binding_failure(single_sheet_message)
    return refs, next(iter(reference_books)), None
