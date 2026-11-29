from __future__ import annotations

import math
from pathlib import Path

from src.core import template_product_builder as _template_product_builder_mod
from src.core.template_format import axis_ranges
from src.core.template_format import legends_styles
from src.core.template_format import objects_io
from src.core.template_format import spectroscopy_policies
from src.core.template_format import xps_policies
from src.core.template_format.constants import (
    VERIFIED_BET_Y_TITLE,
    VERIFIED_MOTT_DESTINATION_PAIRS,
    VERIFIED_PHOTOCURRENT_DESTINATION_PAIRS,
    VERIFIED_RAMAN_DESTINATION_PAIRS,
    VERIFIED_XPS_IN_SITU_BOOKS,
    VERIFIED_XPS_NON_IN_SITU_VERTICAL_OFFSETS,
)
from src.core.template_numeric import _finite_numeric_value
from src.origin.text_format import origin_bold_text
from src.core.template_product_common import ProductContext
from src.core.template_product_common import XPS_IN_SITU_REVIEWED_VERTICAL_OFFSETS
from src.origin import style_mimic as _origin_style_mimic_mod
from src.origin.user_style import ResolvedPlotStyle


def _extract_finite_column(rows: list[list[object]], source_index: int) -> list[float]:
    return [
        float(value)
        if source_index < len(row)
        and (value := _finite_numeric_value(row[source_index])) is not None
        else math.nan
        for row in rows
    ]


def _create_verified_workbook(
    operations: object,
    requested_book: str,
    *,
    sheet_name: str = "Sheet1",
    creation_failure_message: str,
    missing_name_message: str | None = None,
    expected_book: str | None = None,
    mismatch_message_template: str | None = None,
) -> tuple[str, str, dict[str, object] | None]:
    created = operations.create_worksheet(requested_book, sheet_name)
    if not getattr(created, "ok", False):
        return "", "", objects_io._verified_otpu_failure(created, creation_failure_message)
    payload = getattr(created, "payload", {})
    book_name = str(payload.get("book_name") or "")
    actual_sheet = str(payload.get("sheet_name") or sheet_name)
    if missing_name_message and not book_name:
        return "", "", {"ok": False, "message": missing_name_message}
    if expected_book is not None and book_name != expected_book:
        msg = (mismatch_message_template or "Origin workbook mismatch: {actual}").format(
            expected=expected_book,
            actual=book_name or "<empty>",
            actual_raw=book_name,
        )
        return "", "", {"ok": False, "message": msg}
    return book_name, actual_sheet, None


def _populate_xps_in_situ_workbook(
    operations: object,
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    binding: dict[str, object],
) -> dict[str, object]:
    raw_workbooks = binding.get("workbooks")
    if not isinstance(raw_workbooks, list) or len(raw_workbooks) != 3:
        return {
            "ok": False,
            "message": "XPS in-situ workbook adapter requires exactly three reviewed workbooks.",
        }
    transformed = xps_policies._transform_verified_xps_in_situ_rows(headers, rows, binding)
    if not transformed.get("ok"):
        return transformed
    # The transform already owns a new table; writing it and constructing
    # Origin columns do not mutate those rows.
    transformed_rows = transformed["rows"]
    if len(transformed_rows) != len(rows):
        return {
            "ok": False,
            "message": "XPS in-situ reviewed normalization did not preserve the source row count.",
        }
    objects_io._write_processed_csv(product.processed_data, headers, transformed_rows)
    created_books: list[str] = []
    for raw_workbook in raw_workbooks:
        if not isinstance(raw_workbook, dict):
            return {"ok": False, "message": "XPS in-situ workbook binding is malformed."}
        requested_book = str(raw_workbook.get("book_name") or "")
        sheet_name = str(raw_workbook.get("sheet_name") or "Sheet1")
        source_indices = raw_workbook.get("source_indices")
        if (
            requested_book not in VERIFIED_XPS_IN_SITU_BOOKS
            or not isinstance(source_indices, list)
            or len(source_indices) != 6
        ):
            return {
                "ok": False,
                "message": "XPS in-situ workbook binding lacks its reviewed six destination roles.",
            }
        actual_book, actual_sheet, failure = _create_verified_workbook(
            operations,
            requested_book,
            sheet_name=sheet_name,
            creation_failure_message=f"XPS in-situ workbook {requested_book} creation failed.",
            expected_book=requested_book,
            mismatch_message_template=(
                f"Origin did not preserve reviewed XPS workbook identity {requested_book}; "
                "actual name was {actual}."
            ),
        )
        if failure is not None:
            return failure
        columns = [
            _extract_finite_column(transformed_rows, int(raw_source_index))
            for raw_source_index in source_indices
        ]
        written = operations.set_worksheet_data(actual_book, actual_sheet, columns)
        if not getattr(written, "ok", False):
            return objects_io._verified_otpu_failure(
                written,
                f"XPS in-situ workbook {requested_book} data write failed.",
            )
        metadata = [
            {
                "column_index": destination_index,
                "long_name": headers[int(source_index)],
                "unit": "eV" if destination_index == 1 else "a.u.",
                "comment": str(raw_workbook.get("sample_identity") or ""),
                "type": 4 if destination_index == 1 else 1,
            }
            for destination_index, source_index in enumerate(source_indices, start=1)
        ]
        metadata_write = operations.set_worksheet_column_metadata(actual_book, metadata)
        if not getattr(metadata_write, "ok", False):
            return objects_io._verified_otpu_failure(
                metadata_write,
                f"XPS in-situ workbook {requested_book} metadata write failed.",
            )
        created_books.append(actual_book)
    return {
        "ok": True,
        "method": "xps_in_situ_three_native_shared_x_six_column_workbooks",
        "book_name": created_books[0],
        "book_names": created_books,
        "sheet_count": 3,
        "destination_columns_per_book": 6,
        "origin_processing": {
            "required": True,
            "applied": True,
            "processing_location": "Current-data normalization before native Origin workbook/graph creation",
            "processing_kind": "xps_minmax_normalize_reviewed_vertical_stack_high_binding_component_first",
            "reviewed_vertical_offsets": list(XPS_IN_SITU_REVIEWED_VERTICAL_OFFSETS),
            "component_order": "higher_binding_energy_peak_first",
            "interpolation": "not_applied",
            "smoothing": "not_applied",
            "refitting": "not_applied",
        },
    }


def _populate_xps_non_in_situ_workbook(
    operations: object,
    product: ProductContext,
    headers: list[str],
    _rows: list[list[object]],
    binding: dict[str, object],
) -> dict[str, object]:
    imported = operations.import_csv_to_worksheet(
        product.processed_data,
        book_name=str(binding["book_name"]),
    )
    if not getattr(imported, "ok", False):
        return objects_io._verified_otpu_failure(
            imported,
            "Processed XPS non-in-situ CSV import failed.",
        )
    book_name = str(getattr(imported, "payload", {}).get("book_name") or "")
    if book_name != str(binding["book_name"]):
        return {
            "ok": False,
            "message": (
                "Origin did not preserve the reviewed XPS non-in-situ workbook identity: "
                f"expected {binding['book_name']}, actual {book_name or '<empty>'}."
            ),
        }
    metadata_write = operations.set_worksheet_column_metadata(
        book_name,
        [
            {
                "column_index": column_index,
                "long_name": header,
                "unit": "eV" if column_index == 1 else "a.u.",
                "comment": "",
                "type": 4 if column_index == 1 else 1,
            }
            for column_index, header in enumerate(headers, start=1)
        ],
    )
    if not getattr(metadata_write, "ok", False):
        return objects_io._verified_otpu_failure(
            metadata_write,
            "XPS non-in-situ worksheet metadata write failed.",
        )
    return {
        "ok": True,
        "method": "xps_non_in_situ_shared_x_eighteen_role_native_workbook",
        "book_name": book_name,
        "sheet_count": 1,
        "destination_column_count": 19,
        "origin_processing": {
            "required": True,
            "applied": True,
            "processing_location": "Processed current-data CSV before native Origin graph creation",
            "processing_kind": "xps_common_raw_intensity_scale_with_reviewed_vertical_offsets",
            "reviewed_vertical_offsets": list(VERIFIED_XPS_NON_IN_SITU_VERTICAL_OFFSETS),
            "component_order": "source_workbook_order",
            "interpolation": "not_applied",
            "smoothing": "not_applied",
            "refitting": "not_applied",
        },
    }


def _populate_bet_workbook(
    operations: object,
    product: ProductContext,
    _headers: list[str],
    _rows: list[list[object]],
    binding: dict[str, object],
) -> dict[str, object]:
    imported = operations.import_csv_to_worksheet(
        product.processed_data,
        book_name=str(binding["book_name"]),
    )
    if not getattr(imported, "ok", False):
        return objects_io._verified_otpu_failure(imported, "Processed BET CSV import failed.")
    book_name = str(getattr(imported, "payload", {}).get("book_name") or "")
    metadata_write = operations.set_worksheet_column_metadata(
        book_name,
        list(binding["column_metadata"]),
    )
    if not getattr(metadata_write, "ok", False):
        return objects_io._verified_otpu_failure(metadata_write, "BET worksheet metadata write failed.")
    return {
        "ok": True,
        "method": "processed_csv_single_sheet_import",
        "book_name": book_name,
        "sheet_count": 1,
    }


def _populate_uvvis_workbook(
    operations: object,
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    binding: dict[str, object],
) -> dict[str, object]:
    expected_book = str(binding["book_name"])
    book_name, sheet_name, failure = _create_verified_workbook(
        operations,
        expected_book,
        creation_failure_message=f"{product.product_key} workbook creation failed.",
        expected_book=expected_book,
        mismatch_message_template=(
            f"Origin did not preserve the reviewed {product.product_key} workbook identity: "
            "expected {expected}, actual {actual}."
        ),
    )
    if failure is not None:
        return failure
    xy_ranges = [dict(value) for value in binding.get("xy_ranges", []) if isinstance(value, dict)]
    destination_count = max(
        (max(int(value["x_col"]), int(value["y_col"])) for value in xy_ranges),
        default=0,
    )
    if destination_count <= 0:
        return {"ok": False, "message": f"{product.product_key} destination columns are unavailable."}
    columns = [[math.nan] * len(rows) for _index in range(destination_count)]
    metadata: list[dict[str, object]] = []
    for _plot_index, value in enumerate(xy_ranges, start=1):
        x_col = int(value["x_col"])
        y_col = int(value["y_col"])
        source_x_index = int(value["source_x_index"])
        source_y_index = int(value["source_y_index"])
        columns[x_col - 1] = _extract_finite_column(rows, source_x_index)
        columns[y_col - 1] = _extract_finite_column(rows, source_y_index)
        metadata.extend(
            (
                {
                    "column_index": x_col,
                    "long_name": headers[source_x_index],
                    "unit": "nm" if product.product_key == "UV-vis DRS" else "eV",
                    "comment": "",
                    "type": 4,
                },
                {
                    "column_index": y_col,
                    "long_name": headers[source_y_index],
                    "unit": "a.u.",
                    "comment": "",
                    "type": 1,
                },
            )
        )
    written = operations.set_worksheet_data(book_name, sheet_name, columns)
    if not getattr(written, "ok", False):
        return objects_io._verified_otpu_failure(written, f"{product.product_key} worksheet data write failed.")
    metadata_write = operations.set_worksheet_column_metadata(book_name, metadata)
    if not getattr(metadata_write, "ok", False):
        return objects_io._verified_otpu_failure(metadata_write, f"{product.product_key} worksheet metadata write failed.")
    return {
        "ok": True,
        "method": "uvvis_explicit_processor_xy_pairs_to_reviewed_sparse_columns",
        "book_name": book_name,
        "sheet_count": 1,
        "destination_column_count": destination_count,
    }


def _populate_epr_workbook(
    operations: object,
    product: ProductContext,
    _headers: list[str],
    _rows: list[list[object]],
    _binding: dict[str, object],
) -> dict[str, object]:
    processed = _template_product_builder_mod._prepare_template_epr_origin_processed_workbook(operations, product)
    if not processed.get("ok"):
        return {
            "ok": False,
            "message": str(processed.get("message") or "EPR Origin processing failed."),
        }
    processed_headers = [str(value) for value in processed.get("headers", [])]
    if processed_headers != ["magnetic_field", *[str(value).strip() for value in product.legend_entries]]:
        return {
            "ok": False,
            "message": "EPR Origin processing did not produce the contracted current-label CSV.",
        }
    return {
        "ok": True,
        "method": "shared_epr_origin_baseline_aav7_offset_transform",
        "book_name": str(processed["book_name"]),
        "sheet_count": 1,
        "origin_processing": dict(processed["origin_processing"]),
    }


def _populate_pl_workbook(
    operations: object,
    _product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    binding: dict[str, object],
) -> dict[str, object]:
    book_name, sheet_name, failure = _create_verified_workbook(
        operations,
        str(binding["book_name"]),
        creation_failure_message="PL workbook creation failed.",
        missing_name_message="Origin did not return the PL workbook name.",
    )
    if failure is not None:
        return failure
    columns = [[math.nan] * len(rows) for _index in range(6)]
    columns[0] = _extract_finite_column(rows, 0)
    for source_index, destination_index in zip((1, 2, 3), (1, 3, 5)):
        columns[destination_index] = _extract_finite_column(rows, source_index)
    written = operations.set_worksheet_data(book_name, sheet_name, columns)
    if not getattr(written, "ok", False):
        return objects_io._verified_otpu_failure(written, "PL worksheet data write failed.")
    metadata_write = operations.set_worksheet_column_metadata(
        book_name,
        [
            {"column_index": 1, "long_name": headers[0], "unit": "nm", "comment": "", "type": 4},
            {"column_index": 2, "long_name": headers[1], "unit": "counts", "comment": "", "type": 1},
            {"column_index": 4, "long_name": headers[2], "unit": "counts", "comment": "", "type": 1},
            {"column_index": 6, "long_name": headers[3], "unit": "counts", "comment": "", "type": 1},
        ],
    )
    if not getattr(metadata_write, "ok", False):
        return objects_io._verified_otpu_failure(metadata_write, "PL worksheet metadata write failed.")
    return {
        "ok": True,
        "method": "pl_shared_x_explicit_a_b_d_f_copy",
        "book_name": book_name,
        "sheet_count": 1,
    }


def _populate_raman_workbook(
    operations: object,
    _product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    binding: dict[str, object],
) -> dict[str, object]:
    book_name, sheet_name, failure = _create_verified_workbook(
        operations,
        str(binding["book_name"]),
        creation_failure_message="Raman workbook creation failed.",
        expected_book="Book2",
        mismatch_message_template=(
            "Origin did not preserve the reviewed Raman workbook identity: "
            "expected Book2, actual {actual}."
        ),
    )
    if failure is not None:
        return failure
    # Like the reviewed reference, the top spectrum is stored with its vertical
    # display shift; the processed CSV keeps raw intensities.
    layout = spectroscopy_policies._raman_band_layout(rows)
    columns = [
        _extract_finite_column(spectroscopy_policies._raman_display_rows(rows, layout), source_index)
        for source_index in range(6)
    ]
    written = operations.set_worksheet_data(book_name, sheet_name, columns)
    if not getattr(written, "ok", False):
        return objects_io._verified_otpu_failure(written, "Raman worksheet data write failed.")
    metadata = [
        {
            "column_index": column_index,
            "long_name": headers[column_index - 1],
            "unit": "cm^-1" if column_index % 2 else "a.u.",
            "comment": "",
            "type": 4 if column_index % 2 else 1,
        }
        for column_index in range(1, 7)
    ]
    metadata_write = operations.set_worksheet_column_metadata(book_name, metadata)
    if not getattr(metadata_write, "ok", False):
        return objects_io._verified_otpu_failure(metadata_write, "Raman worksheet metadata write failed.")
    return {
        "ok": True,
        "method": "raman_independent_xy_pairs_with_reference_band_shift",
        "raman_band_layout": layout,
        "book_name": book_name,
        "sheet_count": 1,
        "destination_pairs": [
            {"x_col": x_col, "y_col": y_col}
            for x_col, y_col in VERIFIED_RAMAN_DESTINATION_PAIRS
        ],
    }


def _populate_ftir_workbook(
    operations: object,
    _product: ProductContext,
    _headers: list[str],
    rows: list[list[object]],
    binding: dict[str, object],
) -> dict[str, object]:
    book_name, sheet_name, failure = _create_verified_workbook(
        operations,
        str(binding["book_name"]),
        creation_failure_message="FTIR workbook creation failed.",
        missing_name_message="Origin did not return the FTIR workbook name.",
    )
    if failure is not None:
        return failure
    columns = [[math.nan] * len(rows) for _index in range(8)]
    for source_index, destination_index in zip(range(6), (0, 1, 4, 5, 6, 7)):
        columns[destination_index] = _extract_finite_column(rows, source_index)
    written = operations.set_worksheet_data(book_name, sheet_name, columns)
    if not getattr(written, "ok", False):
        return objects_io._verified_otpu_failure(written, "FTIR worksheet data write failed.")
    annotation_offsets = list(binding["last_origin_curve_translate_annotations"])
    comments = {
        column_index: f"curve translate:\r\n{column_letter} is moved vertically by {offset}"
        for column_index, column_letter, offset in zip(
            (2, 6, 8),
            ("B", "F", "H"),
            annotation_offsets,
        )
    }
    metadata = [
        {
            "column_index": column_index,
            "long_name": "",
            "unit": "",
            "comment": comments.get(column_index, ""),
            "type": 4 if column_index in {1, 5, 7} else 1,
        }
        for column_index in (1, 2, 5, 6, 7, 8)
    ]
    metadata_write = operations.set_worksheet_column_metadata(book_name, metadata)
    if not getattr(metadata_write, "ok", False):
        return objects_io._verified_otpu_failure(metadata_write, "FTIR worksheet metadata write failed.")
    return {
        "ok": True,
        "method": "ftir_independent_a_b_e_f_g_h_copy_with_reserved_c_d",
        "book_name": book_name,
        "sheet_count": 1,
        "reserved_columns": [3, 4],
        "raw_to_plotted_vertical_offsets": list(binding["raw_to_plotted_vertical_offsets"]),
        "last_origin_curve_translate_annotations": annotation_offsets,
    }


def _populate_mott_workbook(
    operations: object,
    _product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    binding: dict[str, object],
) -> dict[str, object]:
    expected_book = str(binding["book_name"])
    book_name, sheet_name, failure = _create_verified_workbook(
        operations,
        expected_book,
        creation_failure_message="Mott-Schottky workbook creation failed.",
        missing_name_message="Origin did not return the Mott-Schottky workbook name.",
        expected_book=expected_book,
        mismatch_message_template=(
            "Origin did not preserve the reviewed Mott-Schottky workbook "
            "identity: expected {expected}, actual {actual_raw}."
        ),
    )
    if failure is not None:
        return failure
    columns = [[math.nan] * len(rows) for _index in range(12)]
    shared_x = _extract_finite_column(rows, 0)
    for destination_x in sorted({pair[0] for pair in VERIFIED_MOTT_DESTINATION_PAIRS}):
        columns[destination_x - 1] = list(shared_x)
    for source_y, (_destination_x, destination_y) in enumerate(VERIFIED_MOTT_DESTINATION_PAIRS, start=1):
        columns[destination_y - 1] = _extract_finite_column(rows, source_y)
    written = operations.set_worksheet_data(book_name, sheet_name, columns)
    if not getattr(written, "ok", False):
        return objects_io._verified_otpu_failure(written, "Mott-Schottky worksheet data write failed.")
    metadata: list[dict[str, object]] = []
    x_headers_written: set[int] = set()
    for source_y, (x_col, y_col) in enumerate(VERIFIED_MOTT_DESTINATION_PAIRS, start=1):
        if x_col not in x_headers_written:
            metadata.append(
                {
                    "column_index": x_col,
                    "long_name": headers[0],
                    "unit": "V",
                    "comment": "",
                    "type": 4,
                }
            )
            x_headers_written.add(x_col)
        metadata.append(
            {
                "column_index": y_col,
                "long_name": headers[source_y],
                "unit": "10^8 cm^4 F^-2",
                "comment": "",
                "type": 1,
            }
        )
    metadata_write = operations.set_worksheet_column_metadata(book_name, metadata)
    if not getattr(metadata_write, "ok", False):
        return objects_io._verified_otpu_failure(metadata_write, "Mott-Schottky worksheet metadata write failed.")
    masked_rows = [
        row_index
        for row_index, value in enumerate(shared_x, start=1)
        if math.isfinite(value) and value < -1.0e-8
    ]
    mask_columns: list[int] = []
    # Every curve is shown, so negative potentials are hidden on every curve
    # (the reviewed reference only masked the four slots it set up).
    for _x_col, y_col in VERIFIED_MOTT_DESTINATION_PAIRS:
        mask_write = operations.set_worksheet_column_mask_rows(book_name, y_col, masked_rows)
        if not getattr(mask_write, "ok", False):
            return objects_io._verified_otpu_failure(mask_write, "Mott-Schottky worksheet mask-state write failed.")
        mask_columns.append(y_col)
    return {
        "ok": True,
        "method": "mott_shared_x_to_reviewed_d_to_l_columns_with_native_masks",
        "book_name": book_name,
        "sheet_count": 1,
        "destination_pairs": [
            {"x_col": x_col, "y_col": y_col}
            for x_col, y_col in VERIFIED_MOTT_DESTINATION_PAIRS
        ],
        "masked_rows": masked_rows,
        "masked_y_columns": mask_columns,
    }


def _populate_photocurrent_workbook(
    operations: object,
    product: ProductContext,
    _headers: list[str],
    rows: list[list[object]],
    binding: dict[str, object],
) -> dict[str, object]:
    book_name, sheet_name, failure = _create_verified_workbook(
        operations,
        str(binding["book_name"]),
        creation_failure_message="Photocurrent workbook creation failed.",
        missing_name_message="Origin did not return the photocurrent workbook name.",
    )
    if failure is not None:
        return failure
    # The reviewed Graph2 OTPU binds the three plots to Book1 I/J, M/N,
    # and Q/R.  Keep the intervening columns blank and copy each current
    # source pair verbatim; plot row ranges come from the per-pair binding,
    # so different positive row counts are preserved without padding data.
    columns = [[math.nan] * len(rows) for _index in range(18)]
    for (source_x, source_y), (destination_x, destination_y) in zip(
        ((0, 1), (2, 3), (4, 5)),
        VERIFIED_PHOTOCURRENT_DESTINATION_PAIRS,
    ):
        for source_index, destination_column in (
            (source_x, destination_x),
            (source_y, destination_y),
        ):
            columns[destination_column - 1] = _extract_finite_column(rows, source_index)
    written = operations.set_worksheet_data(book_name, sheet_name, columns)
    if not getattr(written, "ok", False):
        return objects_io._verified_otpu_failure(written, "Photocurrent worksheet data write failed.")
    metadata = []
    for label, (x_col, y_col) in zip(
        product.legend_entries,
        VERIFIED_PHOTOCURRENT_DESTINATION_PAIRS,
    ):
        metadata.extend(
            (
                {
                    "column_index": x_col,
                    "long_name": "",
                    "unit": "",
                    "comment": "",
                    "type": 4,
                },
                {
                    "column_index": y_col,
                    "long_name": "",
                    "unit": "",
                    "comment": str(label).strip(),
                    "type": 1,
                },
            )
        )
    metadata_write = operations.set_worksheet_column_metadata(book_name, metadata)
    if not getattr(metadata_write, "ok", False):
        return objects_io._verified_otpu_failure(metadata_write, "Photocurrent worksheet metadata write failed.")
    return {
        "ok": True,
        "method": "photocurrent_independent_i_j_m_n_q_r_copy",
        "book_name": book_name,
        "sheet_count": 1,
        "destination_pairs": [
            {"x_col": x_col, "y_col": y_col}
            for x_col, y_col in VERIFIED_PHOTOCURRENT_DESTINATION_PAIRS
        ],
    }


def _populate_eis_workbook(
    operations: object,
    _product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    binding: dict[str, object],
) -> dict[str, object]:
    sheets = binding.get("sheets")
    if not isinstance(sheets, list) or len(sheets) != 8:
        return {"ok": False, "message": "EIS workbook requires exactly eight sheets."}
    book_name, first_sheet, failure = _create_verified_workbook(
        operations,
        str(binding["book_name"]),
        creation_failure_message="EIS workbook creation failed.",
        missing_name_message="Origin did not return the EIS workbook name.",
    )
    if failure is not None:
        return failure
    for sheet_offset, raw_sheet in enumerate(sheets):
        sheet = dict(raw_sheet)
        sheet_index = int(sheet["sheet_index"])
        requested_sheet_name = f"Sheet{sheet_index}"
        if sheet_offset == 0:
            sheet_name = first_sheet or requested_sheet_name
        else:
            added = operations.add_worksheet(book_name, requested_sheet_name)
            if not getattr(added, "ok", False):
                return objects_io._verified_otpu_failure(added, f"EIS sheet {sheet_index} creation failed.")
            sheet_name = str(
                getattr(added, "payload", {}).get("sheet_name")
                or requested_sheet_name
            )
        x_index = int(sheet["source_x_index"])
        y_index = int(sheet["source_y_index"])
        source_row_from = int(sheet["source_row_from"])
        source_row_to = int(sheet["source_row_to"])
        selected = rows[source_row_from - 1 : source_row_to]
        x_values = [float(row[x_index]) for row in selected]
        y_values = [float(row[y_index]) for row in selected]
        blank = [math.nan] * len(x_values)
        columns = [list(blank) for _index in range(7)]
        columns[4] = x_values
        columns[6] = y_values
        written = operations.set_worksheet_data(book_name, sheet_name, columns)
        if not getattr(written, "ok", False):
            return objects_io._verified_otpu_failure(written, f"EIS sheet {sheet_index} data write failed.")
        metadata_write = operations.set_worksheet_column_metadata(
            book_name,
            [
                {"column_index": 5, "long_name": headers[x_index], "unit": "kOhm", "comment": "", "type": 4},
                {"column_index": 7, "long_name": headers[y_index], "unit": "kOhm", "comment": "", "type": 1},
            ],
            sheet_index=sheet_index,
        )
        if not getattr(metadata_write, "ok", False):
            return objects_io._verified_otpu_failure(metadata_write, f"EIS sheet {sheet_index} metadata failed.")
    return {
        "ok": True,
        "method": "eis_eight_sheet_explicit_e_g_copy",
        "book_name": book_name,
        "sheet_count": 8,
    }


def _populate_verified_otpu_workbook(
    operations: object,
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    binding: dict[str, object],
) -> dict[str, object]:
    populators = {
        "XPS_in_situ": _populate_xps_in_situ_workbook,
        "XPS_non_in_situ": _populate_xps_non_in_situ_workbook,
        "BET": _populate_bet_workbook,
        "UV-vis DRS": _populate_uvvis_workbook,
        "Tauc": _populate_uvvis_workbook,
        "EPR": _populate_epr_workbook,
        "PL": _populate_pl_workbook,
        "Raman": _populate_raman_workbook,
        "FTIR": _populate_ftir_workbook,
        "Mott-Schottky": _populate_mott_workbook,
        "photocurrent": _populate_photocurrent_workbook,
        "EIS": _populate_eis_workbook,
    }
    populate = populators.get(product.product_key)
    if populate is None:
        return {"ok": False, "message": f"No OTPU workbook adapter for {product.product_key}."}
    return populate(operations, product, headers, rows, binding)


def _apply_oth_then_snapshot(
    operations: object,
    graph_name: str,
    runtime_theme: Path | None,
    reference_style: dict[str, object],
    *,
    missing_theme_message: str,
    oth_failure_message: str,
    snapshot_failure_message: str,
) -> dict[str, object] | None:
    if runtime_theme is None or not runtime_theme.is_file():
        return {"ok": False, "message": missing_theme_message}
    theme = operations.apply_graph_theme(graph_name, runtime_theme)
    if not getattr(theme, "ok", False):
        return objects_io._verified_otpu_failure(theme, oth_failure_message)
    snapshot_applied = _origin_style_mimic_mod.apply_style_snapshot(
        operations,
        graph_name,
        reference_style,
        apply_default_font=False,
        apply_axis_titles=True,
    )
    if not snapshot_applied:
        return {"ok": False, "message": snapshot_failure_message}
    return None


# Reviewed XPS non-in-situ text objects and the stacked sample (0 = lower)
# each one describes; peak labels first, so sample names avoid them.
XPS_NON_IN_SITU_LABEL_SAMPLES = (
    ("Text2", 0), ("Text3", 0), ("Text4", 1), ("Text5", 1), ("Text", 0), ("Text1", 1),
)
XPS_NON_IN_SITU_PLOTS_PER_SAMPLE = 9


def _place_verified_xps_non_in_situ_labels(
    operations: object,
    graph_name: str,
    product: ProductContext,
) -> dict[str, object]:
    """Lift each sample name and peak label just clear of its own sample's traces.

    The reviewed objects sit at fixed axis coordinates that suit the reviewed
    data; with current data a label can land on its own trace or on the
    baseline of the sample above.  Each label keeps its X and moves to just
    above the highest point of its own sample's traces under it, and above any
    label already placed there.  A lower-sample label must also stay below the
    upper sample's traces; labels never leave the frame and the axes are not
    changed.  A label without clear space keeps its reviewed position and the
    case is reported.
    """

    from src.core import origin_style_assets as _origin_style_assets_mod

    graph = graph_name.replace('"', "")

    def read(expression: str) -> float | None:
        operations.run_labtalk(f'win -a "{graph}"; __rdop_v={expression};')
        return _finite_numeric_value(operations.get_labtalk_variable("__rdop_v").payload.get("value"))

    snapshot = _origin_style_assets_mod.read_graph_data_snapshot(
        operations,
        graph_name,
        source_label=product.origin_file.name,
    )
    plots = sorted(
        (plot for plot in snapshot.get("plots", []) if isinstance(plot, dict) and int(plot.get("layer_index") or 1) == 1),
        key=lambda plot: int(plot.get("plot_index") or 0),
    )
    y_to = read("layer.y.to")
    if y_to is None or len(plots) != 2 * XPS_NON_IN_SITU_PLOTS_PER_SAMPLE:
        return {"applied": False, "reason": "xps_traces_or_axis_unavailable", "plot_count": len(plots)}
    samples = (plots[:XPS_NON_IN_SITU_PLOTS_PER_SAMPLE], plots[XPS_NON_IN_SITU_PLOTS_PER_SAMPLE:])

    def values_under(sample_plots: list[dict[str, object]], low: float, high: float) -> list[float]:
        return [
            y_value
            for plot in sample_plots
            for x_raw, y_raw in zip(plot.get("x_values") or [], plot.get("y_values") or [])
            if (x_value := _finite_numeric_value(x_raw)) is not None
            and min(low, high) <= x_value <= max(low, high)
            and (y_value := _finite_numeric_value(y_raw)) is not None
        ]

    x_low, x_high = sorted((read("layer.x.from") or 0.0, read("layer.x.to") or 0.0))
    # Keep labels a little inside the frame.
    inset = 0.01 * (x_high - x_low)
    x_low, x_high = x_low + inset, x_high - inset

    def position(
        center_x: float,
        half_width: float,
        half_height: float,
        sample: int,
        gap: float,
        placed_boxes: list[tuple[float, float, float, float]],
    ) -> float | None:
        """Lowest clear centre Y for a label centred at ``center_x``, or None."""
        left, right = center_x - half_width, center_x + half_width
        if left < x_low or right > x_high:
            return None
        # A small side margin keeps thick traces next to the text clear of it.
        margin = 0.1 * half_width
        own = values_under(samples[sample], left - margin, right + margin)
        if not own:
            return None
        ceiling = y_to
        if sample == 0:
            upper = values_under(samples[1], left - margin, right + margin)
            if upper:
                ceiling = min(ceiling, min(upper))
        candidate = max(own) + half_height + gap
        # Step above any already placed label this position would overlap.
        moved = True
        while moved:
            moved = False
            for box_left, box_right, box_bottom, box_top in placed_boxes:
                if (
                    box_left < right and left < box_right
                    and box_bottom < candidate + half_height + gap
                    and candidate - half_height - gap < box_top
                ):
                    candidate = box_top + half_height + gap
                    moved = True
        return candidate if candidate + half_height + gap <= ceiling else None

    placed_boxes: list[tuple[float, float, float, float]] = []
    placed: list[dict[str, object]] = []
    for name, sample in XPS_NON_IN_SITU_LABEL_SAMPLES:
        x, y, x1, y1 = (read(f"{name}.{prop}") for prop in ("x", "y", "x1", "y1"))
        if None in (x, y, x1, y1):
            return {"applied": False, "reason": f"{name}_geometry_unavailable"}
        half_width, half_height = abs(x - x1), abs(y1 - y)
        if not values_under(samples[sample], x - half_width, x + half_width):
            placed.append({"label": name, "decision": "no_trace_under_label"})
            placed_boxes.append((x - half_width, x + half_width, y - half_height, y + half_height))
            continue
        # Keep the reviewed X where possible; otherwise slide sideways by up to
        # half the label's width (nearest first) to reach clear space.
        chosen: tuple[float, float] | None = None
        for gap_fraction in (0.5, 0.15):
            for shift in (0.0, 0.125, -0.125, 0.25, -0.25, 0.375, -0.375, 0.5, -0.5):
                center_x = x + shift * 2.0 * half_width
                center_y = position(center_x, half_width, half_height, sample, gap_fraction * half_height, placed_boxes)
                if center_y is not None:
                    chosen = (center_x, center_y)
                    break
            if chosen is not None:
                break
        if chosen is None:
            placed.append({"label": name, "decision": "kept_reviewed_position_no_clear_space"})
            placed_boxes.append((x - half_width, x + half_width, y - half_height, y + half_height))
            continue
        center_x, center_y = chosen
        operations.run_labtalk(f'win -a "{graph}"; {name}.x={center_x:.12g}; {name}.y={center_y:.12g};')
        placed_boxes.append((center_x - half_width, center_x + half_width, center_y - half_height, center_y + half_height))
        placed.append({
            "label": name,
            "decision": "above_own_traces",
            "x_shift": center_x - x,
            "y": center_y,
        })
    unresolved = [item["label"] for item in placed if item["decision"] == "kept_reviewed_position_no_clear_space"]
    return {
        "applied": True,
        "labels": placed,
        "unresolved_labels": unresolved,
        "manual_check_required": bool(unresolved),
    }


def _style_verified_xps_post_plot(
    operations: object,
    product: ProductContext,
    graph_name: str,
    _reference_style: dict[str, object],
    _style: ResolvedPlotStyle,
    *,
    runtime_theme: Path | None,
    reference_data: dict[str, object] | None,
) -> dict[str, object]:
    is_in_situ = product.product_key == "XPS_in_situ"
    label = "XPS in-situ" if is_in_situ else "XPS non-in-situ"
    if runtime_theme is not None:
        return {
            "ok": False,
            "message": f"Verified {label} OTPU runtime must not apply an OTH asset.",
        }
    same_data = (
        xps_policies._xps_in_situ_current_data_matches_reference(product, reference_data)
        if is_in_situ
        else objects_io._uvvis_current_data_matches_reference(product, reference_data)
    )
    if same_data.get("matches"):
        return {
            "ok": True,
            "method": "otpu_native_style_exact_same_data_with_native_xps_annotations",
            "same_data_reference_match": same_data,
            "format_theme_applied": False,
            "reference_annotations_preserved": True,
            "manual_check_required": True,
        }
    annotation_policy = (
        xps_policies._update_verified_xps_in_situ_annotations(operations, graph_name, product)
        if is_in_situ
        else xps_policies._update_verified_xps_non_in_situ_annotations(operations, graph_name, product)
    )
    if not annotation_policy.get("applied"):
        return {
            "ok": False,
            "message": f"Verified {label} current sample/peak annotation replacement failed.",
            "same_data_reference_match": same_data,
            "annotation_policy": annotation_policy,
        }
    if not is_in_situ:
        placement = _place_verified_xps_non_in_situ_labels(operations, graph_name, product)
        if not placement.get("applied"):
            return {
                "ok": False,
                "message": "Verified XPS non-in-situ labels could not be placed over their traces.",
                "same_data_reference_match": same_data,
                "annotation_policy": annotation_policy,
                "label_placement": placement,
            }
        annotation_policy = {**annotation_policy, "label_placement": placement}
    return {
        "ok": True,
        "method": "otpu_native_style_with_current_sample_and_peak_candidate_annotations",
        "same_data_reference_match": same_data,
        "annotation_policy": annotation_policy,
        "format_theme_applied": False,
        "reference_annotations_preserved": False,
        "manual_check_required": True,
    }


def _style_verified_uvvis_post_plot(
    operations: object,
    product: ProductContext,
    graph_name: str,
    reference_style: dict[str, object],
    _style: ResolvedPlotStyle,
    *,
    runtime_theme: Path | None,
    reference_data: dict[str, object] | None,
) -> dict[str, object]:
    same_data = objects_io._uvvis_current_data_matches_reference(product, reference_data)
    plot_style_policy = legends_styles._apply_reviewed_template_plot_styles(
        operations,
        graph_name,
        reference_data or {},
    )
    if not plot_style_policy.get("applied"):
        return {
            "ok": False,
            "message": f"Verified {product.product_key} per-plot style restore failed.",
            "plot_style_policy": plot_style_policy,
        }
    visibility_policy = spectroscopy_policies._apply_verified_uvvis_fixed_visibility(
        operations,
        graph_name,
        reference_style,
    )
    if not visibility_policy.get("applied"):
        return {
            "ok": False,
            "message": f"Verified {product.product_key} reference visibility restore failed.",
            "visibility_policy": visibility_policy,
        }
    if same_data.get("matches"):
        legend_restored = spectroscopy_policies._update_verified_uvvis_fixed_legend(
            operations,
            graph_name,
            product,
        ).get("applied", False)
        if not legend_restored:
            return {
                "ok": False,
                "message": f"Verified {product.product_key} reference legend restore failed.",
                "visibility_policy": visibility_policy,
            }
        return {
            "ok": True,
            "method": "otpu_native_style_exact_same_data_with_reviewed_visibility_and_legend",
            "same_data_reference_match": same_data,
            "plot_style_policy": plot_style_policy,
            "visibility_policy": visibility_policy,
            "legend_policy": {
                "applied": True,
                "method": "reviewed_reference_legend_text",
            },
            "reference_fit_guides_preserved": product.product_key == "Tauc",
        }
    legend_policy = spectroscopy_policies._update_verified_uvvis_fixed_legend(
        operations,
        graph_name,
        product,
    )
    if not legend_policy.get("applied"):
        return {
            "ok": False,
            "message": f"Verified {product.product_key} current-label legend replacement failed.",
            "legend_policy": legend_policy,
        }
    axis_title_policy = spectroscopy_policies._apply_uvvis_current_axis_titles(
        operations,
        graph_name,
        product.x_label,
        product.y_label,
    )
    if not axis_title_policy.get("applied"):
        return {
            "ok": False,
            "message": f"Verified {product.product_key} current scientific axis titles failed.",
            "axis_title_policy": axis_title_policy,
        }
    axis_range_policy = axis_ranges._apply_embedded_snapshot_data_axis_range(
        operations,
        graph_name,
        product,
    )
    if not axis_range_policy.get("applied"):
        return {
            "ok": False,
            "message": f"Verified {product.product_key} current-data axis range failed.",
            "axis_range_policy": axis_range_policy,
        }
    guide_policy = (
        spectroscopy_policies._remove_tauc_reference_candidate_guides(operations, graph_name)
        if product.product_key == "Tauc"
        else {"applied": False, "reason": "not_tauc"}
    )
    if product.product_key == "Tauc" and not guide_policy.get("applied"):
        return {
            "ok": False,
            "message": "Old Tauc fit guides or intercept labels could not be removed for changed data.",
            "guide_policy": guide_policy,
        }
    return {
        "ok": True,
        "method": "otpu_native_style_with_current_labels_axes_and_claim_cleanup",
        "same_data_reference_match": same_data,
        "plot_style_policy": plot_style_policy,
        "visibility_policy": visibility_policy,
        "legend_policy": legend_policy,
        "axis_title_policy": axis_title_policy,
        "axis_range_policy": axis_range_policy,
        "guide_policy": guide_policy,
        "reference_fit_guides_preserved": False,
        "manual_check_required": product.product_key == "Tauc",
    }


def _style_verified_raman_post_plot(
    operations: object,
    product: ProductContext,
    graph_name: str,
    reference_style: dict[str, object],
    _style: ResolvedPlotStyle,
    *,
    runtime_theme: Path | None,
    reference_data: dict[str, object] | None,
) -> dict[str, object]:
    if runtime_theme is not None:
        return {"ok": False, "message": "Verified Raman OTPU runtime must not apply an OTH asset."}
    snapshot_applied = _origin_style_mimic_mod.apply_style_snapshot(
        operations,
        graph_name,
        reference_style,
        apply_default_font=False,
        apply_axis_titles=True,
    )
    if not snapshot_applied:
        return {"ok": False, "message": "Verified Raman style snapshot application failed."}
    _headers, rows = objects_io._read_processed_csv(product.processed_data)
    band_layout = spectroscopy_policies._apply_raman_band_layout(
        operations,
        graph_name,
        spectroscopy_policies._raman_band_layout(rows),
    )
    if not band_layout.get("applied"):
        return {
            "ok": False,
            "message": "Verified Raman current-data band layout failed.",
            "band_layout": band_layout,
        }
    label_policy = spectroscopy_policies._update_verified_raman_label_objects(
        operations,
        graph_name,
        product.legend_entries,
    )
    if not label_policy.get("applied"):
        return {
            "ok": False,
            "message": "Verified Raman current-label object replacement failed.",
            "label_policy": label_policy,
        }
    return {
        "ok": True,
        "method": "otpu_then_snapshot_then_current_distributed_labels",
        "format_theme_applied": False,
        "style_snapshot_applied": True,
        "apply_default_font": False,
        "apply_axis_titles": True,
        "band_layout": band_layout,
        "label_policy": label_policy,
    }


def _style_verified_ftir_post_plot(
    operations: object,
    product: ProductContext,
    graph_name: str,
    _reference_style: dict[str, object],
    _style: ResolvedPlotStyle,
    *,
    runtime_theme: Path | None,
    reference_data: dict[str, object] | None,
) -> dict[str, object]:
    if runtime_theme is not None:
        return {"ok": False, "message": "Verified FTIR runtime must not apply an OTH asset."}
    legend_policy = spectroscopy_policies._update_verified_ftir_legend(
        operations,
        graph_name,
        product.legend_entries,
    )
    if not legend_policy.get("applied"):
        return {
            "ok": False,
            "message": "Verified FTIR exact reference legend replacement failed.",
            "legend_policy": legend_policy,
        }
    return {
        "ok": True,
        "method": "otpu_native_style_then_exact_reference_legend",
        "format_theme_applied": False,
        "style_snapshot_applied": False,
        "legend_policy": legend_policy,
    }


def _style_verified_mott_post_plot(
    operations: object,
    product: ProductContext,
    graph_name: str,
    reference_style: dict[str, object],
    style: ResolvedPlotStyle,
    *,
    runtime_theme: Path | None,
    reference_data: dict[str, object] | None,
) -> dict[str, object]:
    if runtime_theme is not None:
        return {"ok": False, "message": "Verified Mott-Schottky OTPU runtime must not apply an OTH asset."}
    if not isinstance(reference_data, dict) or str(reference_data.get("status") or "") != "ready":
        return {
            "ok": False,
            "message": "Verified Mott-Schottky plot styles require the reviewed data snapshot.",
        }
    snapshot_applied = _origin_style_mimic_mod.apply_style_snapshot(
        operations,
        graph_name,
        reference_style,
        apply_default_font=False,
        apply_axis_titles=True,
        preserve_custom_rgb=True,
    )
    if not snapshot_applied:
        return {"ok": False, "message": "Verified Mott-Schottky style snapshot application failed."}
    axis_range_policy = axis_ranges._apply_embedded_snapshot_data_axis_range(
        operations,
        graph_name,
        product,
        reference_style_snapshot=reference_style,
        reference_data_snapshot=reference_data,
    )
    if not axis_range_policy.get("applied"):
        return {
            "ok": False,
            "message": "Verified Mott-Schottky current-data axis range failed.",
            "axis_range_policy": axis_range_policy,
        }
    current_style = reference_style
    if axis_range_policy.get("range_changed"):
        # Guides and the legend are placed against the axes now on the graph.
        layout = dict(reference_style.get("layout_values") or {})
        for axis in ("x", "y"):
            layout[f"layer.{axis}.from"] = axis_range_policy[f"{axis}_min"]
            layout[f"layer.{axis}.to"] = axis_range_policy[f"{axis}_max"]
        current_style = {**reference_style, "layout_values": layout}
    reviewed_policy = legends_styles._apply_reviewed_template_plot_policy(
        operations,
        graph_name,
        product,
        current_style,
        style,
        data_snapshot=reference_data,
        restore_plot_styles=False,
    )
    if not reviewed_policy.get("applied"):
        return {
            "ok": False,
            "message": "Verified Mott-Schottky plot visibility, styles, legend, or guides failed.",
            "reviewed_plot_policy": reviewed_policy,
        }
    guide_policy = reviewed_policy.get("mott_schottky_candidate_guides")
    # Omitted guides (no common linear window passed the quality gate) are
    # recorded for manual check; any other guide failure stops the product.
    if not isinstance(guide_policy, dict) or not (
        guide_policy.get("applied") or guide_policy.get("guides_omitted")
    ):
        return {
            "ok": False,
            "message": "Verified Mott-Schottky candidate guide construction failed.",
            "reviewed_plot_policy": reviewed_policy,
        }
    legend_anchor_policy = objects_io._apply_saved_template_legend_anchor(
        operations,
        graph_name,
        reference_style,
        regenerate=False,
    )
    if not legend_anchor_policy.get("applied"):
        return {
            "ok": False,
            "message": "Verified Mott-Schottky template legend anchor could not be restored.",
            "reviewed_plot_policy": reviewed_policy,
            "legend_anchor_policy": legend_anchor_policy,
        }
    return {
        "ok": True,
        "method": "otpu_then_snapshot_then_reviewed_native_plot_policy_and_candidate_guides",
        "format_theme_applied": False,
        "style_snapshot_applied": True,
        "apply_default_font": False,
        "apply_axis_titles": True,
        "axis_range_policy": axis_range_policy,
        "reviewed_plot_policy": reviewed_policy,
        "legend_anchor_policy": legend_anchor_policy,
    }


def _style_verified_photocurrent_post_plot(
    operations: object,
    product: ProductContext,
    graph_name: str,
    reference_style: dict[str, object],
    _style: ResolvedPlotStyle,
    *,
    runtime_theme: Path | None,
    reference_data: dict[str, object] | None,
) -> dict[str, object]:
    failure = _apply_oth_then_snapshot(
        operations,
        graph_name,
        runtime_theme,
        reference_style,
        missing_theme_message="Verified photocurrent runtime requires its reviewed OTH asset.",
        oth_failure_message="Verified photocurrent OTH application failed.",
        snapshot_failure_message="Verified photocurrent style snapshot application failed.",
    )
    if failure is not None:
        return failure
    axis_range_policy = axis_ranges._apply_embedded_snapshot_data_axis_range(
        operations,
        graph_name,
        product,
        reference_style_snapshot=reference_style,
        reference_data_snapshot=reference_data,
    )
    if not axis_range_policy.get("applied"):
        return {
            "ok": False,
            "message": "Verified photocurrent current-data axis range application failed.",
            "axis_range_policy": axis_range_policy,
        }
    legend_anchor_policy = objects_io._apply_saved_template_legend_anchor(
        operations,
        graph_name,
        reference_style,
    )
    if not legend_anchor_policy.get("applied"):
        return {
            "ok": False,
            "message": "Verified photocurrent proportional legend anchoring failed.",
            "legend_anchor_policy": legend_anchor_policy,
        }
    legend_policy = spectroscopy_policies._update_verified_photocurrent_legend(
        operations,
        graph_name,
        product.legend_entries,
    )
    if not legend_policy.get("applied"):
        return {
            "ok": False,
            "message": "Verified photocurrent current-sample legend replacement failed.",
            "legend_policy": legend_policy,
        }
    return {
        "ok": True,
        "method": "otpu_then_oth_then_snapshot_then_current_legend",
        "format_theme_applied": True,
        "style_snapshot_applied": True,
        "apply_default_font": False,
        "apply_axis_titles": True,
        "axis_range_policy": axis_range_policy,
        "legend_anchor_policy": legend_anchor_policy,
        "legend_policy": legend_policy,
    }


def _fit_verified_epr_y_axis_to_plotted_traces(
    operations: object,
    graph_name: str,
    product: ProductContext,
    reference_style: dict[str, object],
    *,
    x_window: tuple[object, object],
) -> dict[str, object]:
    """Widen the reviewed EPR Y axis only when plotted traces leave it.

    Baseline, smoothing and the stack offset are computed in Origin, so the
    final plotted values are read back from the graph rather than the CSV.
    """

    from src.core import origin_style_assets as _origin_style_assets_mod

    layout = reference_style.get("layout_values") if isinstance(reference_style, dict) else None
    y_from = objects_io._snapshot_axis_value(layout, "layer.y.from")
    y_to = objects_io._snapshot_axis_value(layout, "layer.y.to")
    x_low = _finite_numeric_value(x_window[0])
    x_high = _finite_numeric_value(x_window[1])
    if y_from is None or y_to is None or y_to <= y_from or x_low is None or x_high is None:
        return {"applied": False, "reason": "epr_axis_bounds_unavailable"}
    snapshot = _origin_style_assets_mod.read_graph_data_snapshot(
        operations,
        graph_name,
        source_label=product.origin_file.name,
    )
    y_values = [
        y_value
        for plot in snapshot.get("plots", [])
        if isinstance(plot, dict) and int(plot.get("layer_index") or 1) == 1
        for x_raw, y_raw in zip(plot.get("x_values") or [], plot.get("y_values") or [])
        if (x_value := _finite_numeric_value(x_raw)) is not None
        and min(x_low, x_high) <= x_value <= max(x_low, x_high)
        and (y_value := _finite_numeric_value(y_raw)) is not None
    ]
    if not y_values:
        return {"applied": False, "reason": "epr_plotted_traces_unavailable"}
    low, high = min(y_values), max(y_values)
    record = {"applied": True, "plotted_y_min": low, "plotted_y_max": high}
    if y_from <= low and high <= y_to:
        return {**record, "decision": "template_preserved", "range_changed": False, "y_min": y_from, "y_max": y_to}
    pad = (high - low) * 0.05
    new_from, new_to = min(y_from, low - pad), max(y_to, high + pad)
    result = operations.set_axis_range(graph_name, y_min=new_from, y_max=new_to)
    if not getattr(result, "ok", False):
        return {"applied": False, "reason": getattr(result, "message", "set_axis_range_failed")}
    centered = operations.run_labtalk(
        f'win -a "{graph_name}"; yl.y=(layer.y.from+layer.y.to)/2; yl.attach=1;'
    )
    if not getattr(centered, "ok", False):
        return {"applied": False, "reason": "epr_y_title_recentering_failed"}
    return {**record, "decision": "widened_to_plotted_traces", "range_changed": True, "y_min": new_from, "y_max": new_to}


def _place_verified_epr_labels_over_traces(
    operations: object,
    graph_name: str,
    product: ProductContext,
) -> dict[str, object]:
    """Put each DL sample label just above its own plotted trace.

    The reviewed labels sit at fixed axis coordinates that only suit the
    reviewed stack offsets; with current data a label lands on its trace.
    Each label keeps its X and moves to clear the highest point of its trace
    under the label, unless that would reach the trace above (then it keeps
    its reviewed position and the case is reported).  The top label may raise
    the Y axis so it stays inside the frame.
    """

    from src.core import origin_style_assets as _origin_style_assets_mod

    graph = graph_name.replace('"', "")

    def read(expression: str) -> float | None:
        operations.run_labtalk(f'win -a "{graph}"; __rdop_v={expression};')
        return _finite_numeric_value(operations.get_labtalk_variable("__rdop_v").payload.get("value"))

    snapshot = _origin_style_assets_mod.read_graph_data_snapshot(
        operations,
        graph_name,
        source_label=product.origin_file.name,
    )
    plots = sorted(
        (plot for plot in snapshot.get("plots", []) if isinstance(plot, dict) and int(plot.get("layer_index") or 1) == 1),
        key=lambda plot: int(plot.get("plot_index") or 0),
    )
    y_to = read("layer.y.to")
    if y_to is None or len(plots) < 3:
        return {"applied": False, "reason": "epr_traces_or_axis_unavailable"}

    def values_under(plot: dict[str, object], low: float, high: float) -> list[float]:
        return [
            y_value
            for x_raw, y_raw in zip(plot.get("x_values") or [], plot.get("y_values") or [])
            if (x_value := _finite_numeric_value(x_raw)) is not None
            and low <= x_value <= high
            and (y_value := _finite_numeric_value(y_raw)) is not None
        ]

    placed: list[dict[str, object]] = []
    raised = False
    for index, name in enumerate(("DL1", "DL2", "DL3")):
        x, y, x1, y1 = (read(f"{name}.{prop}") for prop in ("x", "y", "x1", "y1"))
        if None in (x, y, x1, y1):
            return {"applied": False, "reason": f"{name}_geometry_unavailable"}
        half_width, half_height = abs(x - x1), abs(y1 - y)
        own = values_under(plots[index], x - half_width, x + half_width)
        if not own:
            placed.append({"label": name, "decision": "no_trace_under_label"})
            continue
        gap = 0.5 * half_height
        center = max(own) + half_height + gap
        if index > 0:
            upper = values_under(plots[index - 1], x - half_width, x + half_width)
            if upper and center + half_height + gap > min(upper):
                placed.append({"label": name, "decision": "kept_reviewed_position_no_clear_space"})
                continue
        if center + half_height + gap > y_to:
            y_to = center + half_height + gap
            operations.run_labtalk(f'win -a "{graph}"; layer.y.to={y_to:.12g};')
            raised = True
        operations.run_labtalk(f'win -a "{graph}"; {name}.y={center:.12g};')
        placed.append({"label": name, "decision": "above_own_trace", "y": center})
    if raised:
        operations.run_labtalk(f'win -a "{graph}"; yl.y=(layer.y.from+layer.y.to)/2; yl.attach=1;')
    return {"applied": True, "labels": placed, "y_axis_raised": raised, "y_max": y_to}


def _style_verified_epr_pl_post_plot(
    operations: object,
    product: ProductContext,
    graph_name: str,
    reference_style: dict[str, object],
    _style: ResolvedPlotStyle,
    *,
    runtime_theme: Path | None,
    reference_data: dict[str, object] | None,
) -> dict[str, object]:
    failure = _apply_oth_then_snapshot(
        operations,
        graph_name,
        runtime_theme,
        reference_style,
        missing_theme_message=f"Verified {product.product_key} OTH runtime copy is unavailable.",
        oth_failure_message=f"Verified {product.product_key} OTH application failed.",
        snapshot_failure_message=f"Verified {product.product_key} snapshot failed after OTH.",
    )
    if failure is not None:
        return failure
    if product.product_key == "PL":
        legend_policy = spectroscopy_policies._update_verified_pl_legend(
            operations,
            graph_name,
            product.legend_entries,
        )
        if not legend_policy.get("applied"):
            return {
                "ok": False,
                "message": "Verified PL current legend replacement failed.",
                "legend_policy": legend_policy,
            }
        return {
            "ok": True,
            "method": "otpu_then_oth_then_snapshot_then_current_legend",
            "format_theme_applied": True,
            "style_snapshot_applied": True,
            "apply_default_font": False,
            "apply_axis_titles": True,
            "legend_policy": legend_policy,
        }
    axis_range_policy = axis_ranges._apply_embedded_snapshot_data_axis_range(
        operations,
        graph_name,
        product,
    )
    if not axis_range_policy.get("applied"):
        return {
            "ok": False,
            "message": "Verified EPR current magnetic-field range could not be applied.",
            "axis_range_policy": axis_range_policy,
        }
    y_range_policy = _fit_verified_epr_y_axis_to_plotted_traces(
        operations,
        graph_name,
        product,
        reference_style,
        x_window=(axis_range_policy.get("x_min"), axis_range_policy.get("x_max")),
    )
    if not y_range_policy.get("applied"):
        return {
            "ok": False,
            "message": "Verified EPR plotted traces could not be fitted inside the Y axis.",
            "axis_range_policy": axis_range_policy,
            "y_range_policy": y_range_policy,
        }
    axis_range_policy = {
        **axis_range_policy,
        "y_range_policy": y_range_policy,
        # The magnetic-field range always follows the data; this flags the Y axis.
        "range_changed": bool(y_range_policy.get("range_changed")),
    }
    label_policy = spectroscopy_policies._update_verified_epr_label_objects(
        operations,
        graph_name,
        product.legend_entries,
    )
    if not label_policy.get("applied"):
        return {
            "ok": False,
            "message": "Verified EPR current DL1/DL2/DL3 labels failed.",
            "label_policy": label_policy,
        }
    placement = _place_verified_epr_labels_over_traces(operations, graph_name, product)
    if not placement.get("applied"):
        return {
            "ok": False,
            "message": "Verified EPR sample labels could not be placed over their traces.",
            "label_placement": placement,
        }
    label_policy = {**label_policy, "placement": placement}
    if placement.get("y_axis_raised"):
        axis_range_policy = {**axis_range_policy, "range_changed": True}
    return {
        "ok": True,
        "method": "otpu_then_oth_then_snapshot_then_current_data_axis_and_dl_labels",
        "format_theme_applied": True,
        "style_snapshot_applied": True,
        "apply_default_font": False,
        "apply_axis_titles": True,
        "axis_range_policy": axis_range_policy,
        "label_policy": label_policy,
    }


def _style_verified_eis_post_plot(
    operations: object,
    product: ProductContext,
    graph_name: str,
    reference_style: dict[str, object],
    style: ResolvedPlotStyle,
    *,
    runtime_theme: Path | None,
    reference_data: dict[str, object] | None,
) -> dict[str, object]:
    failure = _apply_oth_then_snapshot(
        operations,
        graph_name,
        runtime_theme,
        reference_style,
        missing_theme_message="Verified EIS OTH runtime copy is unavailable.",
        oth_failure_message="Verified EIS OTH application failed.",
        snapshot_failure_message="Verified EIS snapshot failed after OTH.",
    )
    if failure is not None:
        return failure
    axis_range_policy = axis_ranges._apply_embedded_snapshot_data_axis_range(
        operations,
        graph_name,
        product,
        reference_style_snapshot=reference_style if isinstance(reference_style, dict) else None,
    )
    if not axis_range_policy.get("applied"):
        return {
            "ok": False,
            "message": "Verified EIS current-data axis range could not be applied.",
            "axis_range_policy": axis_range_policy,
        }
    legend_anchor_policy = objects_io._apply_saved_template_legend_anchor(
        operations,
        graph_name,
        reference_style,
    )
    if not legend_anchor_policy.get("applied"):
        return {
            "ok": False,
            "message": "Verified EIS template legend anchor could not be restored.",
            "legend_anchor_policy": legend_anchor_policy,
        }
    anchor_refresh = objects_io._refresh_graph_for_export(operations, graph_name)
    legend_policy = legends_styles._finalize_reviewed_template_legend(
        operations,
        graph_name,
        product,
        reference_style,
        style,
    )
    if not legend_policy.get("applied"):
        return {
            "ok": False,
            "message": "Verified EIS current legend failed.",
            "legend_policy": legend_policy,
        }
    return {
        "ok": True,
        "method": "otpu_then_oth_then_snapshot_then_current_data_axis_and_legend",
        "format_theme_applied": True,
        "style_snapshot_applied": True,
        "apply_default_font": False,
        "apply_axis_titles": True,
        "axis_range_policy": axis_range_policy,
        "legend_anchor_policy": legend_anchor_policy,
        "legend_anchor_refresh": anchor_refresh,
        "legend_policy": legend_policy,
    }


def _apply_verified_otpu_post_plot_style(
    operations: object,
    product: ProductContext,
    graph_name: str,
    reference_style: dict[str, object],
    style: ResolvedPlotStyle,
    *,
    runtime_theme: Path | None,
    reference_data: dict[str, object] | None = None,
) -> dict[str, object]:
    if product.product_key == "BET":
        # The reviewed Y title is linked to the first Y column (%(?Y)), whose
        # long name now names the first sample for the legend; write the text
        # the link resolved to in the reviewed graph instead.
        y_title = origin_bold_text(VERIFIED_BET_Y_TITLE)
        if not objects_io._set_origin_graph_object_text(operations, graph_name, "YL", y_title):
            return {"ok": False, "message": "Verified BET Y-axis title could not be written."}
        return {"ok": True, "method": "otpu_native_style_with_reviewed_static_y_title", "y_title": y_title}
    handlers = {
        "XPS_in_situ": _style_verified_xps_post_plot,
        "XPS_non_in_situ": _style_verified_xps_post_plot,
        "UV-vis DRS": _style_verified_uvvis_post_plot,
        "Tauc": _style_verified_uvvis_post_plot,
        "Raman": _style_verified_raman_post_plot,
        "FTIR": _style_verified_ftir_post_plot,
        "Mott-Schottky": _style_verified_mott_post_plot,
        "photocurrent": _style_verified_photocurrent_post_plot,
        "EPR": _style_verified_epr_pl_post_plot,
        "PL": _style_verified_epr_pl_post_plot,
        "EIS": _style_verified_eis_post_plot,
    }
    handler = handlers.get(product.product_key)
    if handler is None:
        return {"ok": False, "message": f"No OTPU style adapter for {product.product_key}."}
    return handler(
        operations,
        product,
        graph_name,
        reference_style,
        style,
        runtime_theme=runtime_theme,
        reference_data=reference_data,
    )
