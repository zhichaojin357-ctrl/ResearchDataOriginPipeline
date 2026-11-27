"""LabTalk, project lifecycle, and worksheet IO methods for OriginOperations."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable

from .common import (
    OperationResult,
    _parse_csv,
    quote_labtalk,
    quote_origin_markup,
    safe_origin_name,
    visible_origin_label,
)


class ProjectIoMixin:
    """Project lifecycle, LabTalk execution, and worksheet CRUD operations."""

    def run_labtalk(self, script: str) -> OperationResult:
        ok = bool(self.app.Execute(script))
        return OperationResult(ok, "LabTalk executed" if ok else "LabTalk returned failure", {"script": script})

    def get_labtalk_variable(self, name: str) -> OperationResult:
        if name.endswith("$"):
            value = self.app.LTStr(name)
        else:
            value = self.app.LTVar(name)
        return OperationResult(True, f"Read LabTalk variable {name}", {"name": name, "value": value})

    def new_project(self) -> OperationResult:
        self.app.NewProject()
        return OperationResult(True, "New Origin project created")

    def save_project(self, file_path: str | Path = "") -> OperationResult:
        target = str(file_path) if file_path else ""
        self.sanitize_project_metadata()
        self.app.Save(target)
        return OperationResult(True, "Project saved", {"file_path": target})

    def sanitize_project_metadata(self) -> OperationResult:
        script = (
            'doc -e W { page.comments$=""; page.comment$=""; wks.comments$=""; wks.comment$=""; }; '
            'doc -e P { page.comments$=""; page.comment$=""; };'
        )
        try:
            self.app.Execute(script)
        except Exception as exc:
            return OperationResult(False, f"Origin page metadata sanitization failed: {exc}", {"script": script})
        return OperationResult(True, "Origin page metadata sanitized", {"script": script})

    def reset_project_identity_for_export(self) -> OperationResult:
        """Detach the in-memory project identity before exporting path-bearing image metadata."""
        script = "doc -rn; doc -s;"
        try:
            executed = bool(self.app.Execute(script))
        except Exception:
            return OperationResult(False, "Origin project identity reset command failed before export.")
        if not executed:
            return OperationResult(False, "Origin project identity reset command failed before export.")
        try:
            project_path = self.app.LTStr("%X")
            project_name = self.app.LTStr("%G")
        except Exception:
            return OperationResult(False, "Origin project identity verification failed before export.")
        path_is_empty = str(project_path).strip() == ""
        name_is_untitled = str(project_name).strip().casefold() == "untitled"
        if not path_is_empty or not name_is_untitled:
            return OperationResult(
                False,
                "Origin project identity verification failed before export.",
                {
                    "project_path_empty": path_is_empty,
                    "project_name_untitled": name_is_untitled,
                },
            )
        return OperationResult(
            True,
            "Origin project identity reset and verified for export.",
            {
                "project_path_empty": True,
                "project_name_untitled": True,
            },
        )

    def load_project(self, file_path: str | Path) -> OperationResult:
        path = Path(file_path)
        if not path.exists():
            return OperationResult(False, f"Origin project file not found: {path}")
        self.app.Load(str(path))
        return OperationResult(True, "Project loaded", {"file_path": str(path)})

    def append_project(self, file_path: str | Path) -> OperationResult:
        """Append an explicitly selected project without running AfterOpenDoc."""
        path = Path(file_path).resolve()
        if not path.is_file() or path.suffix.casefold() not in {".opj", ".opju"}:
            return OperationResult(False, f"Origin project file not found or unsupported: {path}")
        return self.run_labtalk(f'doc -a "{quote_labtalk(str(path))}";')

    def create_worksheet(self, book_name: str, sheet_name: str = "Sheet1") -> OperationResult:
        visible_book = visible_origin_label(book_name, "Book")
        visible_sheet = visible_origin_label(sheet_name, "Data")
        book = self.app.CreatePage(2, safe_origin_name(visible_book, "Book"), "origin")
        self.run_labtalk(
            f'win -a "{quote_labtalk(book)}"; '
            f'page.longname$="{quote_labtalk(visible_book)}"; page.comments$=""; page.comment$=""; '
            f'wks.name$="{quote_labtalk(safe_origin_name(visible_sheet, "Data"))}"; '
            f'wks.longname$="{quote_labtalk(visible_sheet)}"; wks.comments$=""; wks.comment$="";'
        )
        return OperationResult(True, "Worksheet created", {"book_name": book, "sheet_name": sheet_name})

    def add_worksheet(self, book_name: str, sheet_name: str) -> OperationResult:
        """Append one named worksheet to an existing workbook and activate it."""

        book = str(book_name).strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", book):
            return OperationResult(False, "Worksheet book has an unsafe internal name")
        visible_sheet = visible_origin_label(sheet_name, "Data")
        internal_sheet = safe_origin_name(visible_sheet, "Data")
        created = self.run_labtalk(
            f'win -a "{quote_labtalk(book)}"; '
            f'newsheet name:="{quote_labtalk(internal_sheet)}" active:=1; '
            f'wks.name$="{quote_labtalk(internal_sheet)}"; '
            f'wks.longname$="{quote_labtalk(visible_sheet)}"; '
            'wks.comments$="";'
        )
        if not created.ok:
            return OperationResult(False, f"Could not add worksheet to workbook: {book}")
        return OperationResult(
            True,
            "Worksheet added",
            {"book_name": book, "sheet_name": internal_sheet},
        )

    def set_worksheet_data(
        self,
        book_name: str,
        sheet_name: str,
        columns: Iterable[Iterable[float]],
        column_names: Iterable[str] | None = None,
    ) -> OperationResult:
        target = f"[{book_name}]{sheet_name}"
        data_columns = [[float(value) for value in column] for column in columns]
        if not data_columns:
            return OperationResult(False, "No columns provided")
        for index, column in enumerate(data_columns):
            self.app.PutWorksheet(target, column, 0, index)
        names = list(column_names or [])
        if names:
            self.run_labtalk(f'win -a "{quote_labtalk(book_name)}";')
            for index, name in enumerate(names, start=1):
                self.run_labtalk(f'wks.col{index}.lname$ = "{quote_labtalk(name)}";')
        return OperationResult(
            True,
            "Worksheet data written",
            {"target": target, "columns": len(data_columns), "rows": len(data_columns[0])},
        )

    def set_worksheet_column_mask_rows(
        self,
        book_name: str,
        column_index: int,
        masked_rows: Iterable[int],
        *,
        sheet_index: int = 1,
    ) -> OperationResult:
        """Apply worksheet-cell masks in a task-owned fresh workbook.

        Origin stores masking as worksheet state rather than as a numeric data
        value.  Replaying only X/Y numbers would therefore expose points that
        were intentionally masked in the reviewed graph.  This operation uses
        Origin's native ``dataset<row>`` mask syntax after validating every
        book, sheet, column, and row identifier.
        """

        book = str(book_name).strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", book):
            return OperationResult(False, "Worksheet book has an unsafe internal name")
        try:
            column = int(column_index)
            sheet = int(sheet_index)
        except (TypeError, ValueError):
            return OperationResult(False, "Worksheet mask column/sheet index is not numeric")
        if column < 1 or sheet < 1:
            return OperationResult(
                False,
                "Worksheet mask column/sheet indices must be one-based and positive",
            )
        normalized_rows: list[int] = []
        for raw_row in masked_rows:
            try:
                row = int(raw_row)
            except (TypeError, ValueError):
                return OperationResult(False, "Worksheet mask row is not numeric")
            if row < 1:
                return OperationResult(False, "Worksheet mask rows must be positive")
            normalized_rows.append(row)
        normalized_rows = sorted(set(normalized_rows))
        if not normalized_rows:
            return OperationResult(
                True,
                "No worksheet masks requested",
                {
                    "book_name": book,
                    "sheet_index": sheet,
                    "column_index": column,
                    "masked_rows": [],
                },
            )
        activated = self.run_labtalk(
            f'win -a "{quote_labtalk(book)}"; layer -s {sheet};'
        )
        if not activated.ok:
            return OperationResult(
                False,
                f"Could not activate worksheet book/sheet for masking: {book}/{sheet}",
            )
        commands = " ".join(
            f"wcol({column})<{row}>=1;" for row in normalized_rows
        )
        written = self.run_labtalk(commands)
        if not written.ok:
            return OperationResult(
                False,
                f"Could not apply worksheet masks: {book}/{sheet}/col{column}",
            )
        return OperationResult(
            True,
            "Worksheet masks applied",
            {
                "book_name": book,
                "sheet_index": sheet,
                "column_index": column,
                "masked_rows": normalized_rows,
            },
        )

    def get_worksheet_data(self, book_name: str, sheet_name: str) -> OperationResult:
        target = f"[{book_name}]{sheet_name}"
        data = self.app.GetWorksheet(target)
        if data is None:
            return OperationResult(False, f"Worksheet not found: {target}")
        try:
            rows = list(data)
        except TypeError:
            return OperationResult(False, f"Worksheet data is not iterable: {target}")
        if not rows:
            return OperationResult(True, "Worksheet data read", {"columns": []})
        try:
            column_count = len(rows[0])
        except TypeError:
            return OperationResult(False, f"Worksheet row data is not iterable: {target}")
        columns = [[row[index] for row in rows] for index in range(column_count)]
        return OperationResult(True, "Worksheet data read", {"target": target, "columns": columns})

    def import_csv_to_worksheet(self, file_path: str | Path, book_name: str = "", delimiter: str = ",") -> OperationResult:
        path = Path(file_path)
        if not path.exists():
            return OperationResult(False, f"CSV file not found: {path}")
        header, columns = _parse_csv(path, delimiter)
        created = self.create_worksheet(book_name or path.stem)
        if not created.ok:
            return created
        actual_book = str(created.payload["book_name"])
        written = self.set_worksheet_data(actual_book, "Sheet1", columns, header or None)
        if not written.ok:
            return written
        return OperationResult(True, "CSV imported", {"book_name": actual_book, "columns": len(columns), "rows": len(columns[0])})

    def list_worksheets(self) -> OperationResult:
        self.run_labtalk(
            'string __rdop_pages$ = ""; '
            'doc -e W { __rdop_pages$ = __rdop_pages$ + page.name$ + "|workbook;"; }; '
            'doc -e P { __rdop_pages$ = __rdop_pages$ + page.name$ + "|graph;"; };'
        )
        raw = str(self.app.LTStr("__rdop_pages$"))
        pages = []
        for entry in raw.split(";"):
            if not entry:
                continue
            name, _, page_type = entry.partition("|")
            if name and page_type:
                pages.append({"name": name, "type": page_type})
        return OperationResult(True, "Pages listed", {"pages": pages})

    def get_worksheet_column_metadata(
        self,
        book_name: str,
        column_indices: Iterable[int],
        *,
        sheet_index: int = 1,
    ) -> OperationResult:
        """Read Origin column labels and designations through LabTalk variables."""

        book = str(book_name).strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", book):
            return OperationResult(False, "Worksheet book has an unsafe internal name")
        try:
            sheet = int(sheet_index)
        except (TypeError, ValueError):
            return OperationResult(False, "Worksheet index is not numeric")
        if sheet < 1:
            return OperationResult(False, "Worksheet index must be one-based and positive")
        activated = self.run_labtalk(
            f'win -a "{quote_labtalk(book)}"; layer -s {sheet};'
        )
        if not activated.ok:
            return OperationResult(
                False,
                f"Could not activate worksheet book/sheet: {book}/{sheet}",
            )
        metadata: list[dict[str, object]] = []
        for raw_index in column_indices:
            try:
                index = int(raw_index)
            except (TypeError, ValueError):
                return OperationResult(False, "Worksheet column index is not numeric")
            if index < 1:
                return OperationResult(False, "Worksheet column index must be one-based and positive")
            script = (
                f'string __rdop_col_lname$=wks.col{index}.lname$; '
                f'string __rdop_col_unit$=wks.col{index}.unit$; '
                f'string __rdop_col_comment$=wks.col{index}.comment$; '
                f'__rdop_col_type=wks.col{index}.type;'
            )
            read = self.run_labtalk(script)
            if not read.ok:
                return OperationResult(False, f"Could not read worksheet column metadata: {book} col {index}")
            try:
                column_type = int(round(float(self.app.LTVar("__rdop_col_type"))))
            except (TypeError, ValueError, OverflowError):
                return OperationResult(False, f"Worksheet column type readback failed: {book} col {index}")
            metadata.append(
                {
                    "column_index": index,
                    "long_name": str(self.app.LTStr("__rdop_col_lname$") or ""),
                    "unit": str(self.app.LTStr("__rdop_col_unit$") or ""),
                    "comment": str(self.app.LTStr("__rdop_col_comment$") or ""),
                    "type": column_type,
                }
            )
        if not metadata:
            return OperationResult(False, "No worksheet column indices were provided")
        return OperationResult(
            True,
            "Worksheet column metadata read",
            {"book_name": book, "sheet_index": sheet, "columns": metadata},
        )

    def set_worksheet_column_metadata(
        self,
        book_name: str,
        columns: Iterable[dict[str, object]],
        *,
        sheet_index: int = 1,
    ) -> OperationResult:
        """Write labels while preserving Origin rich-text backslashes."""

        book = str(book_name).strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", book):
            return OperationResult(False, "Worksheet book has an unsafe internal name")
        try:
            sheet = int(sheet_index)
        except (TypeError, ValueError):
            return OperationResult(False, "Worksheet index is not numeric")
        if sheet < 1:
            return OperationResult(False, "Worksheet index must be one-based and positive")
        activated = self.run_labtalk(
            f'win -a "{quote_labtalk(book)}"; layer -s {sheet};'
        )
        if not activated.ok:
            return OperationResult(
                False,
                f"Could not activate worksheet book/sheet: {book}/{sheet}",
            )
        updated: list[int] = []
        for raw in columns:
            if not isinstance(raw, dict):
                return OperationResult(False, "Every worksheet metadata record must be an object")
            try:
                index = int(raw.get("column_index"))
                column_type = int(raw.get("type"))
            except (TypeError, ValueError):
                return OperationResult(False, "Worksheet metadata has invalid column/type values")
            if index < 1 or column_type not in {1, 2, 3, 4, 5, 6, 7}:
                return OperationResult(False, "Worksheet metadata has unsupported column/type values")
            long_name = quote_origin_markup(raw.get("long_name", ""))
            unit = quote_origin_markup(raw.get("unit", ""))
            comment = quote_origin_markup(raw.get("comment", ""))
            written = self.run_labtalk(
                f'wks.col{index}.lname$="{long_name}"; '
                f'wks.col{index}.unit$="{unit}"; '
                f'wks.col{index}.comment$="{comment}"; '
                f'wks.col{index}.type={column_type};'
            )
            if not written.ok:
                return OperationResult(False, f"Could not write worksheet column metadata: {book} col {index}")
            updated.append(index)
        if not updated:
            return OperationResult(False, "No worksheet column metadata was provided")
        return OperationResult(
            True,
            "Worksheet column metadata written",
            {"book_name": book, "sheet_index": sheet, "column_indices": updated},
        )
