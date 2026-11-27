from __future__ import annotations

from pathlib import Path
import math

from src.core import template_product_builder as _template_product_builder_mod
from src.core.template_numeric import _finite_numeric_value
from src.core.template_product_common import ProductContext
from src.core.template_product_common import XPS_IN_SITU_REVIEWED_VERTICAL_OFFSETS
from src.origin import style_mimic as _origin_style_mimic_mod
from src.origin.user_style import ResolvedPlotStyle
from src.core.template_format import axis_ranges
from src.core.template_format import legends_styles
from src.core.template_format import objects_io
from src.core.template_format import spectroscopy_policies
from src.core.template_format import xps_policies
from src.core.template_format.constants import (
    VERIFIED_MOTT_DESTINATION_PAIRS,
    VERIFIED_PHOTOCURRENT_DESTINATION_PAIRS,
    VERIFIED_RAMAN_DESTINATION_PAIRS,
    VERIFIED_XPS_IN_SITU_BOOKS,
    VERIFIED_XPS_NON_IN_SITU_VERTICAL_OFFSETS,
)

def _populate_verified_otpu_workbook(
    operations: object,
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    binding: dict[str, object],
) -> dict[str, object]:
    if product.product_key == "XPS_in_situ":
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
            created = operations.create_worksheet(requested_book, sheet_name)
            if not getattr(created, "ok", False):
                return objects_io._verified_otpu_failure(
                    created,
                    f"XPS in-situ workbook {requested_book} creation failed.",
                )
            actual_book = str(getattr(created, "payload", {}).get("book_name") or "")
            actual_sheet = str(
                getattr(created, "payload", {}).get("sheet_name") or sheet_name
            )
            if actual_book != requested_book:
                return {
                    "ok": False,
                    "message": (
                        f"Origin did not preserve reviewed XPS workbook identity {requested_book}; "
                        f"actual name was {actual_book or '<empty>'}."
                    ),
                }
            columns: list[list[float]] = []
            for raw_source_index in source_indices:
                source_index = int(raw_source_index)
                columns.append(
                    [
                        float(value)
                        if source_index < len(row)
                        and (value := _finite_numeric_value(row[source_index])) is not None
                        else math.nan
                        for row in transformed_rows
                    ]
                )
            written = operations.set_worksheet_data(
                actual_book,
                actual_sheet,
                columns,
            )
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
            metadata_write = operations.set_worksheet_column_metadata(
                actual_book,
                metadata,
            )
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

    if product.product_key == "XPS_non_in_situ":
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
                "reviewed_vertical_offsets": list(
                    VERIFIED_XPS_NON_IN_SITU_VERTICAL_OFFSETS
                ),
                "component_order": "source_workbook_order",
                "interpolation": "not_applied",
                "smoothing": "not_applied",
                "refitting": "not_applied",
            },
        }

    if product.product_key == "BET":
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

    if product.product_key in {"UV-vis DRS", "Tauc"}:
        created = operations.create_worksheet(str(binding["book_name"]), "Sheet1")
        if not getattr(created, "ok", False):
            return objects_io._verified_otpu_failure(created, f"{product.product_key} workbook creation failed.")
        book_name = str(getattr(created, "payload", {}).get("book_name") or "")
        sheet_name = str(getattr(created, "payload", {}).get("sheet_name") or "Sheet1")
        if book_name != str(binding["book_name"]):
            return {
                "ok": False,
                "message": (
                    f"Origin did not preserve the reviewed {product.product_key} workbook identity: "
                    f"expected {binding['book_name']}, actual {book_name or '<empty>'}."
                ),
            }
        xy_ranges = [dict(value) for value in binding.get("xy_ranges", []) if isinstance(value, dict)]
        destination_count = max(
            (max(int(value["x_col"]), int(value["y_col"])) for value in xy_ranges),
            default=0,
        )
        if destination_count <= 0:
            return {"ok": False, "message": f"{product.product_key} destination columns are unavailable."}
        columns = [[math.nan] * len(rows) for _index in range(destination_count)]
        metadata: list[dict[str, object]] = []
        for plot_index, value in enumerate(xy_ranges, start=1):
            x_col = int(value["x_col"])
            y_col = int(value["y_col"])
            source_x_index = int(value["source_x_index"])
            source_y_index = int(value["source_y_index"])
            columns[x_col - 1] = [
                float(current)
                if source_x_index < len(row)
                and (current := _finite_numeric_value(row[source_x_index])) is not None
                else math.nan
                for row in rows
            ]
            columns[y_col - 1] = [
                float(current)
                if source_y_index < len(row)
                and (current := _finite_numeric_value(row[source_y_index])) is not None
                else math.nan
                for row in rows
            ]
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

    if product.product_key == "EPR":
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

    if product.product_key == "PL":
        created = operations.create_worksheet(str(binding["book_name"]), "Sheet1")
        if not getattr(created, "ok", False):
            return objects_io._verified_otpu_failure(created, "PL workbook creation failed.")
        book_name = str(getattr(created, "payload", {}).get("book_name") or "")
        sheet_name = str(getattr(created, "payload", {}).get("sheet_name") or "Sheet1")
        if not book_name:
            return {"ok": False, "message": "Origin did not return the PL workbook name."}
        columns = [[math.nan] * len(rows) for _index in range(6)]
        columns[0] = [
            float(value) if (value := _finite_numeric_value(row[0])) is not None else math.nan
            for row in rows
        ]
        for source_index, destination_index in zip((1, 2, 3), (1, 3, 5)):
            columns[destination_index] = [
                float(value)
                if source_index < len(row)
                and (value := _finite_numeric_value(row[source_index])) is not None
                else math.nan
                for row in rows
            ]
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

    if product.product_key == "Raman":
        created = operations.create_worksheet(str(binding["book_name"]), "Sheet1")
        if not getattr(created, "ok", False):
            return objects_io._verified_otpu_failure(created, "Raman workbook creation failed.")
        book_name = str(getattr(created, "payload", {}).get("book_name") or "")
        sheet_name = str(getattr(created, "payload", {}).get("sheet_name") or "Sheet1")
        if book_name != "Book2":
            return {
                "ok": False,
                "message": (
                    "Origin did not preserve the reviewed Raman workbook identity: "
                    f"expected Book2, actual {book_name or '<empty>'}."
                ),
            }
        columns = [
            [
                float(value)
                if source_index < len(row)
                and (value := _finite_numeric_value(row[source_index])) is not None
                else math.nan
                for row in rows
            ]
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
            "method": "raman_independent_a_b_c_d_e_f_copy_without_numeric_transform",
            "book_name": book_name,
            "sheet_count": 1,
            "destination_pairs": [
                {"x_col": x_col, "y_col": y_col}
                for x_col, y_col in VERIFIED_RAMAN_DESTINATION_PAIRS
            ],
        }

    if product.product_key == "FTIR":
        created = operations.create_worksheet(str(binding["book_name"]), "Sheet1")
        if not getattr(created, "ok", False):
            return objects_io._verified_otpu_failure(created, "FTIR workbook creation failed.")
        book_name = str(getattr(created, "payload", {}).get("book_name") or "")
        sheet_name = str(getattr(created, "payload", {}).get("sheet_name") or "Sheet1")
        if not book_name:
            return {"ok": False, "message": "Origin did not return the FTIR workbook name."}
        columns = [[math.nan] * len(rows) for _index in range(8)]
        for source_index, destination_index in zip(
            range(6),
            (0, 1, 4, 5, 6, 7),
        ):
            columns[destination_index] = [
                float(value)
                if source_index < len(row)
                and (value := _finite_numeric_value(row[source_index])) is not None
                else math.nan
                for row in rows
            ]
        written = operations.set_worksheet_data(book_name, sheet_name, columns)
        if not getattr(written, "ok", False):
            return objects_io._verified_otpu_failure(written, "FTIR worksheet data write failed.")
        annotation_offsets = list(binding["last_origin_curve_translate_annotations"])
        comments = {
            column_index: (
                f"curve translate:\r\n{column_letter} is moved vertically by {offset}"
            )
            for column_index, column_letter, offset in zip(
                (2, 6, 8),
                ("B", "F", "H"),
                annotation_offsets,
            )
        }
        metadata = []
        for column_index in (1, 2, 5, 6, 7, 8):
            column_type = 4 if column_index in {1, 5, 7} else 1
            metadata.append(
                {
                    "column_index": column_index,
                    "long_name": "",
                    "unit": "",
                    "comment": comments.get(column_index, ""),
                    "type": column_type,
                }
            )
        metadata_write = operations.set_worksheet_column_metadata(book_name, metadata)
        if not getattr(metadata_write, "ok", False):
            return objects_io._verified_otpu_failure(metadata_write, "FTIR worksheet metadata write failed.")
        return {
            "ok": True,
            "method": "ftir_independent_a_b_e_f_g_h_copy_with_reserved_c_d",
            "book_name": book_name,
            "sheet_count": 1,
            "reserved_columns": [3, 4],
            "raw_to_plotted_vertical_offsets": list(
                binding["raw_to_plotted_vertical_offsets"]
            ),
            "last_origin_curve_translate_annotations": annotation_offsets,
        }

    if product.product_key == "Mott-Schottky":
        created = operations.create_worksheet(str(binding["book_name"]), "Sheet1")
        if not getattr(created, "ok", False):
            return objects_io._verified_otpu_failure(
                created,
                "Mott-Schottky workbook creation failed.",
            )
        book_name = str(getattr(created, "payload", {}).get("book_name") or "")
        sheet_name = str(
            getattr(created, "payload", {}).get("sheet_name") or "Sheet1"
        )
        if not book_name:
            return {
                "ok": False,
                "message": "Origin did not return the Mott-Schottky workbook name.",
            }
        if book_name != str(binding["book_name"]):
            return {
                "ok": False,
                "message": (
                    "Origin did not preserve the reviewed Mott-Schottky workbook "
                    f"identity: expected {binding['book_name']}, actual {book_name}."
                ),
            }
        columns = [[math.nan] * len(rows) for _index in range(12)]
        shared_x = [
            float(value)
            if (value := _finite_numeric_value(row[0])) is not None
            else math.nan
            for row in rows
        ]
        for destination_x in sorted(
            {pair[0] for pair in VERIFIED_MOTT_DESTINATION_PAIRS}
        ):
            columns[destination_x - 1] = list(shared_x)
        for source_y, (_destination_x, destination_y) in enumerate(
            VERIFIED_MOTT_DESTINATION_PAIRS,
            start=1,
        ):
            columns[destination_y - 1] = [
                float(value)
                if source_y < len(row)
                and (value := _finite_numeric_value(row[source_y])) is not None
                else math.nan
                for row in rows
            ]
        written = operations.set_worksheet_data(
            book_name,
            sheet_name,
            columns,
        )
        if not getattr(written, "ok", False):
            return objects_io._verified_otpu_failure(
                written,
                "Mott-Schottky worksheet data write failed.",
            )
        metadata: list[dict[str, object]] = []
        x_headers_written: set[int] = set()
        for source_y, (x_col, y_col) in enumerate(
            VERIFIED_MOTT_DESTINATION_PAIRS,
            start=1,
        ):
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
            return objects_io._verified_otpu_failure(
                metadata_write,
                "Mott-Schottky worksheet metadata write failed.",
            )
        masked_rows = [
            row_index
            for row_index, value in enumerate(shared_x, start=1)
            if math.isfinite(value) and value < -1.0e-8
        ]
        mask_columns: list[int] = []
        for _x_col, y_col in VERIFIED_MOTT_DESTINATION_PAIRS[:4]:
            mask_write = operations.set_worksheet_column_mask_rows(
                book_name,
                y_col,
                masked_rows,
            )
            if not getattr(mask_write, "ok", False):
                return objects_io._verified_otpu_failure(
                    mask_write,
                    "Mott-Schottky worksheet mask-state write failed.",
                )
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

    if product.product_key == "photocurrent":
        created = operations.create_worksheet(str(binding["book_name"]), "Sheet1")
        if not getattr(created, "ok", False):
            return objects_io._verified_otpu_failure(created, "Photocurrent workbook creation failed.")
        book_name = str(getattr(created, "payload", {}).get("book_name") or "")
        sheet_name = str(getattr(created, "payload", {}).get("sheet_name") or "Sheet1")
        if not book_name:
            return {
                "ok": False,
                "message": "Origin did not return the photocurrent workbook name.",
            }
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
                columns[destination_column - 1] = [
                    float(value)
                    if source_index < len(row)
                    and (value := _finite_numeric_value(row[source_index])) is not None
                    else math.nan
                    for row in rows
                ]
        written = operations.set_worksheet_data(
            book_name,
            sheet_name,
            columns,
        )
        if not getattr(written, "ok", False):
            return objects_io._verified_otpu_failure(
                written,
                "Photocurrent worksheet data write failed.",
            )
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
        metadata_write = operations.set_worksheet_column_metadata(
            book_name,
            metadata,
        )
        if not getattr(metadata_write, "ok", False):
            return objects_io._verified_otpu_failure(
                metadata_write,
                "Photocurrent worksheet metadata write failed.",
            )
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

    if product.product_key != "EIS":
        return {"ok": False, "message": f"No OTPU workbook adapter for {product.product_key}."}
    sheets = binding.get("sheets")
    if not isinstance(sheets, list) or len(sheets) != 8:
        return {"ok": False, "message": "EIS workbook requires exactly eight sheets."}
    created = operations.create_worksheet(str(binding["book_name"]), "Sheet1")
    if not getattr(created, "ok", False):
        return objects_io._verified_otpu_failure(created, "EIS workbook creation failed.")
    book_name = str(getattr(created, "payload", {}).get("book_name") or "")
    if not book_name:
        return {"ok": False, "message": "Origin did not return the EIS workbook name."}

    for sheet_offset, raw_sheet in enumerate(sheets):
        sheet = dict(raw_sheet)
        sheet_index = int(sheet["sheet_index"])
        requested_sheet_name = f"Sheet{sheet_index}"
        if sheet_offset == 0:
            sheet_name = str(
                getattr(created, "payload", {}).get("sheet_name")
                or requested_sheet_name
            )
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
        written = operations.set_worksheet_data(
            book_name,
            sheet_name,
            columns,
        )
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
    if product.product_key == "XPS_in_situ":
        if runtime_theme is not None:
            return {
                "ok": False,
                "message": "Verified XPS in-situ OTPU runtime must not apply an OTH asset.",
            }
        same_data = xps_policies._xps_in_situ_current_data_matches_reference(product, reference_data)
        if same_data.get("matches"):
            return {
                "ok": True,
                "method": "otpu_native_style_exact_same_data_with_native_xps_annotations",
                "same_data_reference_match": same_data,
                "format_theme_applied": False,
                "reference_annotations_preserved": True,
                "manual_check_required": True,
            }
        annotation_policy = xps_policies._update_verified_xps_in_situ_annotations(
            operations,
            graph_name,
            product,
        )
        if not annotation_policy.get("applied"):
            return {
                "ok": False,
                "message": "Verified XPS in-situ current sample/peak annotation replacement failed.",
                "same_data_reference_match": same_data,
                "annotation_policy": annotation_policy,
            }
        return {
            "ok": True,
            "method": "otpu_native_style_with_current_sample_and_peak_candidate_annotations",
            "same_data_reference_match": same_data,
            "annotation_policy": annotation_policy,
            "format_theme_applied": False,
            "reference_annotations_preserved": False,
            "manual_check_required": True,
        }
    if product.product_key == "XPS_non_in_situ":
        if runtime_theme is not None:
            return {
                "ok": False,
                "message": "Verified XPS non-in-situ OTPU runtime must not apply an OTH asset.",
            }
        same_data = objects_io._uvvis_current_data_matches_reference(product, reference_data)
        if same_data.get("matches"):
            return {
                "ok": True,
                "method": "otpu_native_style_exact_same_data_with_native_xps_annotations",
                "same_data_reference_match": same_data,
                "format_theme_applied": False,
                "reference_annotations_preserved": True,
                "manual_check_required": True,
            }
        annotation_policy = xps_policies._update_verified_xps_non_in_situ_annotations(
            operations,
            graph_name,
            product,
        )
        if not annotation_policy.get("applied"):
            return {
                "ok": False,
                "message": "Verified XPS non-in-situ current sample/peak annotation replacement failed.",
                "same_data_reference_match": same_data,
                "annotation_policy": annotation_policy,
            }
        return {
            "ok": True,
            "method": "otpu_native_style_with_current_sample_and_peak_candidate_annotations",
            "same_data_reference_match": same_data,
            "annotation_policy": annotation_policy,
            "format_theme_applied": False,
            "reference_annotations_preserved": False,
            "manual_check_required": True,
        }
    if product.product_key == "BET":
        return {"ok": True, "method": "otpu_native_style_only"}
    if product.product_key in {"UV-vis DRS", "Tauc"}:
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
                operations, graph_name, product,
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
    if product.product_key == "Raman":
        if runtime_theme is not None:
            return {
                "ok": False,
                "message": "Verified Raman OTPU runtime must not apply an OTH asset.",
            }
        snapshot_applied = _origin_style_mimic_mod.apply_style_snapshot(
            operations,
            graph_name,
            reference_style,
            apply_default_font=False,
            apply_axis_titles=True,
        )
        if not snapshot_applied:
            return {
                "ok": False,
                "message": "Verified Raman style snapshot application failed.",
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
            "label_policy": label_policy,
        }
    if product.product_key == "FTIR":
        if runtime_theme is not None:
            return {
                "ok": False,
                "message": "Verified FTIR runtime must not apply an OTH asset.",
            }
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
    if product.product_key == "Mott-Schottky":
        if runtime_theme is not None:
            return {
                "ok": False,
                "message": "Verified Mott-Schottky OTPU runtime must not apply an OTH asset.",
            }
        if (
            not isinstance(reference_data, dict)
            or str(reference_data.get("status") or "") != "ready"
        ):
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
            return {
                "ok": False,
                "message": "Verified Mott-Schottky style snapshot application failed.",
            }
        reviewed_policy = legends_styles._apply_reviewed_template_plot_policy(
            operations,
            graph_name,
            product,
            reference_style,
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
        if not isinstance(guide_policy, dict) or not guide_policy.get("applied"):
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
            "reviewed_plot_policy": reviewed_policy,
            "legend_anchor_policy": legend_anchor_policy,
        }
    if product.product_key == "photocurrent":
        if runtime_theme is None or not runtime_theme.is_file():
            return {
                "ok": False,
                "message": "Verified photocurrent runtime requires its reviewed OTH asset.",
            }
        theme = operations.apply_graph_theme(graph_name, runtime_theme)
        if not getattr(theme, "ok", False):
            return objects_io._verified_otpu_failure(
                theme,
                "Verified photocurrent OTH application failed.",
            )
        snapshot_applied = _origin_style_mimic_mod.apply_style_snapshot(
            operations,
            graph_name,
            reference_style,
            apply_default_font=False,
            apply_axis_titles=True,
        )
        if not snapshot_applied:
            return {
                "ok": False,
                "message": "Verified photocurrent style snapshot application failed.",
            }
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
    if product.product_key in {"EPR", "PL"}:
        if runtime_theme is None or not runtime_theme.is_file():
            return {
                "ok": False,
                "message": f"Verified {product.product_key} OTH runtime copy is unavailable.",
            }
        theme = operations.apply_graph_theme(graph_name, runtime_theme)
        if not getattr(theme, "ok", False):
            return objects_io._verified_otpu_failure(
                theme,
                f"Verified {product.product_key} OTH application failed.",
            )
        snapshot_applied = _origin_style_mimic_mod.apply_style_snapshot(
            operations,
            graph_name,
            reference_style,
            apply_default_font=False,
            apply_axis_titles=True,
        )
        if not snapshot_applied:
            return {
                "ok": False,
                "message": f"Verified {product.product_key} snapshot failed after OTH.",
            }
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
    if product.product_key != "EIS":
        return {"ok": False, "message": f"No OTPU style adapter for {product.product_key}."}
    if runtime_theme is None or not runtime_theme.is_file():
        return {"ok": False, "message": "Verified EIS OTH runtime copy is unavailable."}

    theme = operations.apply_graph_theme(graph_name, runtime_theme)
    if not getattr(theme, "ok", False):
        return objects_io._verified_otpu_failure(theme, "Verified EIS OTH application failed.")
    snapshot_applied = _origin_style_mimic_mod.apply_style_snapshot(
        operations,
        graph_name,
        reference_style,
        apply_default_font=False,
        apply_axis_titles=True,
    )
    if not snapshot_applied:
        return {"ok": False, "message": "Verified EIS snapshot failed after OTH."}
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
            "message": "Verified EIS current legend for slots 3-5 failed.",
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
