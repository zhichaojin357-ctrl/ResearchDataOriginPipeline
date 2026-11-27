from __future__ import annotations

import json
import os
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.core.file_utils import (
    apply_safe_owned_directory_removal,
    ensure_safe_output_file_target,
    lexical_absolute_path,
    plan_safe_owned_directory_removal,
)
from src.core.hplc.openlab_workbook import _INVALID_FILENAME_CHARS, _read_xlsx_top_row_freeze


@dataclass(frozen=True)
class _HplcOutputPlan:
    file_targets: tuple[Path, ...]
    directory_targets: tuple[Path, ...]


def _safe_preview_component(value: str) -> str:
    cleaned = _INVALID_FILENAME_CHARS.sub("_", str(value))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:90] or "sheet"


def _planned_preview_directories(
    previews_dir: Path,
    workbook_plan: dict[str, Any],
) -> tuple[Path, ...]:
    planned = [previews_dir / "00_总索引"]
    for item in workbook_plan.get("batch_workbooks", []):
        batch_id = str(item.get("batch_id") or "").strip()
        batch_folder = str(item.get("batch_folder") or "")
        if not batch_id:
            raise ValueError("Planned OpenLab batch preview is missing batch_id")
        planned.append(previews_dir / f"{batch_id}_{_safe_preview_component(batch_folder)}")
    return tuple(lexical_absolute_path(path) for path in planned)


def _preflight_hplc_outputs(
    output_root: Path,
    *,
    file_targets: tuple[Path, ...],
    owned_directory_targets: tuple[Path, ...],
    force: bool,
) -> _HplcOutputPlan:
    lexical_root = lexical_absolute_path(output_root)
    files = tuple(
        dict.fromkeys(
            ensure_safe_output_file_target(path, output_root=lexical_root)
            for path in file_targets
        )
    )
    directories = tuple(
        dict.fromkeys(
            ensure_safe_output_file_target(path, output_root=lexical_root)
            for path in owned_directory_targets
        )
    )
    existing_files = [
        path for path in files if os.path.lexists(os.fspath(path))
    ]
    directory_removal_plans = {
        path: plan_safe_owned_directory_removal(path, output_root=lexical_root)
        for path in directories
        if os.path.lexists(os.fspath(path))
    }
    existing_directories = list(directory_removal_plans)
    conflicts = [*existing_files, *existing_directories]
    if conflicts and not force:
        rendered = ", ".join(str(path) for path in conflicts[:8])
        raise FileExistsError(
            "One or more planned OpenLab outputs already exist; rerun with --force to overwrite: "
            f"{rendered}"
        )

    file_directories = [path for path in existing_files if path.is_dir() and not path.is_symlink()]
    if file_directories:
        rendered = ", ".join(str(path) for path in file_directories[:8])
        raise IsADirectoryError(f"Planned OpenLab file output collides with a directory: {rendered}")
    for path in existing_files:
        _assert_safe_regular_file(path, output_root=lexical_root)
    for plan in directory_removal_plans.values():
        for path in plan[1]:
            _assert_safe_regular_file(path, output_root=lexical_root)
    return _HplcOutputPlan(
        file_targets=files,
        directory_targets=directories,
    )


def _staged_hplc_path(
    final_path: Path,
    output_root: Path,
    stage_payload_root: Path,
) -> Path:
    safe_final = ensure_safe_output_file_target(final_path, output_root=output_root)
    relative = safe_final.relative_to(lexical_absolute_path(output_root))
    return ensure_safe_output_file_target(
        stage_payload_root / relative,
        output_root=stage_payload_root,
    )


def _published_hplc_path(
    staged_path: Path,
    stage_payload_root: Path,
    output_root: Path,
) -> Path:
    safe_staged = ensure_safe_output_file_target(
        staged_path,
        output_root=stage_payload_root,
    )
    relative = safe_staged.relative_to(lexical_absolute_path(stage_payload_root))
    return ensure_safe_output_file_target(
        output_root / relative,
        output_root=output_root,
    )


def _assert_safe_regular_file(
    path: Path,
    *,
    output_root: Path,
    require_nonempty: bool = False,
) -> Path:
    safe_path = ensure_safe_output_file_target(path, output_root=output_root)
    if not os.path.lexists(os.fspath(safe_path)):
        raise FileNotFoundError(f"Required OpenLab package file is missing: {safe_path}")
    if not safe_path.is_file():
        raise ValueError(f"OpenLab package target is not a regular file: {safe_path}")
    file_stat = safe_path.stat(follow_symlinks=False)
    if file_stat.st_nlink > 1:
        raise ValueError(
            "Refusing OpenLab package file with multiple hard links: "
            f"{safe_path} (link_count={file_stat.st_nlink})"
        )
    if require_nonempty and file_stat.st_size <= 0:
        raise RuntimeError(f"OpenLab package file is empty: {safe_path}")
    return safe_path


def _validate_xlsx_package(path: Path, *, output_root: Path) -> None:
    safe_path = _assert_safe_regular_file(
        path,
        output_root=output_root,
        require_nonempty=True,
    )
    if not zipfile.is_zipfile(safe_path):
        raise RuntimeError(f"Workbook builder produced an invalid XLSX ZIP package: {safe_path}")
    with zipfile.ZipFile(safe_path) as archive:
        members = set(archive.namelist())
    required_members = {"[Content_Types].xml", "xl/workbook.xml"}
    missing = sorted(required_members - members)
    if missing:
        raise RuntimeError(
            f"Workbook builder produced an incomplete XLSX package: {safe_path}; "
            f"missing {', '.join(missing)}"
        )


def _validate_png_preview(path: Path, *, output_root: Path) -> None:
    safe_path = _assert_safe_regular_file(
        path,
        output_root=output_root,
        require_nonempty=True,
    )
    with safe_path.open("rb") as handle:
        signature = handle.read(8)
    if signature != b"\x89PNG\r\n\x1a\n":
        raise RuntimeError(f"Workbook preview is not a valid PNG file: {safe_path}")


def _validate_builder_verification_file(
    verification_path: Path,
    *,
    expected_workbook_paths: tuple[Path, ...],
    expected_preview_files: tuple[Path, ...],
) -> dict[str, Any]:
    try:
        payload = json.loads(verification_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(
            f"Workbook verification JSON is unreadable: {verification_path}"
        ) from exc
    if not isinstance(payload, dict):
        raise RuntimeError("Workbook verification payload must be a JSON object")
    workbooks = payload.get("workbooks")
    if not isinstance(workbooks, list):
        raise RuntimeError("Workbook verification is missing its workbooks list")
    if payload.get("workbook_count") != len(expected_workbook_paths):
        raise RuntimeError(
            "Workbook verification count does not match the planned workbook package"
        )
    if len(workbooks) != len(expected_workbook_paths):
        raise RuntimeError(
            "Workbook verification entries do not match the planned workbook package"
        )

    actual_workbook_paths: list[Path] = []
    actual_preview_files: list[Path] = []
    calculated_sheet_count = 0
    for item in workbooks:
        if not isinstance(item, dict):
            raise RuntimeError("Workbook verification contains a non-object workbook entry")
        workbook_value = str(item.get("path") or "").strip()
        if not workbook_value:
            raise RuntimeError("Workbook verification entry is missing its workbook path")
        actual_workbook_paths.append(lexical_absolute_path(Path(workbook_value)))
        sheet_count = item.get("sheet_count")
        if not isinstance(sheet_count, int) or sheet_count <= 0:
            raise RuntimeError(
                "Workbook verification contains an invalid sheet count"
            )
        calculated_sheet_count += sheet_count
        preview_values = item.get("preview_files")
        if not isinstance(preview_values, list) or not preview_values:
            raise RuntimeError(
                "Workbook verification entry is missing preview evidence"
            )
        for value in preview_values:
            rendered = str(value or "").strip()
            if not rendered:
                raise RuntimeError(
                    "Workbook verification contains an empty preview path"
                )
            actual_preview_files.append(lexical_absolute_path(Path(rendered)))

    expected_workbooks = [
        lexical_absolute_path(path) for path in expected_workbook_paths
    ]
    if actual_workbook_paths != expected_workbooks:
        raise RuntimeError(
            "Workbook verification paths do not match the planned workbook paths"
        )
    expected_previews = {
        lexical_absolute_path(path) for path in expected_preview_files
    }
    if set(actual_preview_files) != expected_previews:
        raise RuntimeError(
            "Workbook verification preview paths do not match the rendered PNG package"
        )
    if len(actual_preview_files) != len(expected_previews):
        raise RuntimeError("Workbook verification contains duplicate preview paths")
    if payload.get("preview_count") != len(expected_previews):
        raise RuntimeError(
            "Workbook verification preview count does not match rendered PNG files"
        )
    if payload.get("sheet_count") != calculated_sheet_count:
        raise RuntimeError(
            "Workbook verification sheet count does not match its workbook entries"
        )
    return payload


def _validate_staged_hplc_package(
    *,
    stage_payload_root: Path,
    dataset: dict[str, Any],
    workbook_paths: tuple[Path, ...],
    dataset_path: Path,
    verification_path: Path,
    builder_log_path: Path,
    metadata_path: Path,
    report_path: Path,
    preview_directories: tuple[Path, ...],
    previews_root: Path,
    vendor_manifest_path: Path | None = None,
    vendor_log_path: Path | None = None,
) -> tuple[Path, ...]:
    for workbook in workbook_paths:
        _validate_xlsx_package(workbook, output_root=stage_payload_root)
        if dataset.get("analysis"):
            freeze_evidence = _read_xlsx_top_row_freeze(workbook)
            expected_sheet_count = len(
                dataset.get("workbook_plan", {}).get("analysis_sheet_names", [])
            )
            if (
                not freeze_evidence["all_frozen"]
                or freeze_evidence["worksheet_count"] != expected_sheet_count
            ):
                raise RuntimeError(
                    "Analysis workbook top-row freeze or worksheet-count readback failed: "
                    f"{freeze_evidence}"
                )
    for path in (
        dataset_path,
        verification_path,
        builder_log_path,
        metadata_path,
        report_path,
    ):
        _assert_safe_regular_file(
            path,
            output_root=stage_payload_root,
            require_nonempty=True,
        )

    try:
        staged_dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Staged OpenLab dataset is unreadable: {dataset_path}") from exc
    if staged_dataset != dataset:
        raise RuntimeError("Staged OpenLab dataset changed before package commit")

    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Staged OpenLab metadata is unreadable: {metadata_path}") from exc
    expected_processing_status = (
        "processed_to_compact_analysis_excel_no_plot"
        if dataset.get("analysis")
        else "processed_to_split_excel_no_plot"
    )
    if metadata.get("processing_status") != expected_processing_status:
        raise RuntimeError("Staged OpenLab metadata has an invalid processing status")
    if "exit_code=0" not in builder_log_path.read_text(encoding="utf-8"):
        raise RuntimeError("Workbook builder log does not record a successful exit")
    if not report_path.read_text(encoding="utf-8").strip():
        raise RuntimeError("Staged OpenLab processing report is empty")
    if (vendor_manifest_path is None) != (vendor_log_path is None):
        raise RuntimeError("Vendor manifest and log must be staged together")
    if vendor_manifest_path is not None and vendor_log_path is not None:
        _assert_safe_regular_file(
            vendor_manifest_path,
            output_root=stage_payload_root,
            require_nonempty=True,
        )
        _assert_safe_regular_file(
            vendor_log_path,
            output_root=stage_payload_root,
            require_nonempty=True,
        )
        try:
            vendor_manifest = json.loads(vendor_manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError("Staged OpenLab vendor manifest is unreadable") from exc
        if not vendor_manifest.get("vendor_code_executed"):
            raise RuntimeError("Staged OpenLab vendor manifest does not prove vendor execution")
        if vendor_manifest.get("completed_injection_count") != dataset["summary"][
            "selected_injection_count"
        ]:
            raise RuntimeError("Staged OpenLab vendor manifest injection count is incomplete")

    safe_previews_root = ensure_safe_output_file_target(
        previews_root,
        output_root=stage_payload_root,
    )
    if not safe_previews_root.is_dir():
        raise RuntimeError(
            f"Workbook builder did not create the preview root: {safe_previews_root}"
        )
    planned_preview_directories = {
        ensure_safe_output_file_target(path, output_root=stage_payload_root)
        for path in preview_directories
    }
    actual_root_children = {
        ensure_safe_output_file_target(path, output_root=stage_payload_root)
        for path in safe_previews_root.iterdir()
    }
    if actual_root_children != planned_preview_directories:
        raise RuntimeError(
            "Workbook builder preview directories do not match the planned package"
        )

    preview_files: list[Path] = []
    for directory in sorted(
        planned_preview_directories,
        key=lambda item: str(item).casefold(),
    ):
        plan = plan_safe_owned_directory_removal(
            directory,
            output_root=stage_payload_root,
        )
        if not plan[0].is_dir():
            raise RuntimeError(
                f"Workbook builder did not create a planned preview directory: {directory}"
            )
        if plan[2]:
            raise RuntimeError(
                f"Workbook preview directory contains unexpected nested directories: {directory}"
            )
        if not plan[1]:
            raise RuntimeError(
                f"Workbook preview directory contains no rendered PNG files: {directory}"
            )
        for preview in plan[1]:
            if preview.suffix.casefold() != ".png":
                raise RuntimeError(
                    f"Workbook preview directory contains a non-PNG file: {preview}"
                )
            _validate_png_preview(preview, output_root=stage_payload_root)
            preview_files.append(preview)

    ordered_preview_files = tuple(
        sorted(preview_files, key=lambda item: str(item).casefold())
    )
    _validate_builder_verification_file(
        verification_path,
        expected_workbook_paths=workbook_paths,
        expected_preview_files=ordered_preview_files,
    )
    return ordered_preview_files


def _rewrite_staged_builder_paths(
    *,
    verification_path: Path,
    builder_log_path: Path,
    stage_payload_root: Path,
    output_root: Path,
) -> None:
    payload = json.loads(verification_path.read_text(encoding="utf-8"))

    def rewrite(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                rewrite(key) if isinstance(key, str) else key: rewrite(item)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [rewrite(item) for item in value]
        if isinstance(value, str):
            return _replace_staged_path_text(
                value,
                stage_payload_root=stage_payload_root,
                output_root=output_root,
            )
        return value

    verification_path.write_text(
        json.dumps(rewrite(payload), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    builder_log_path.write_text(
        _replace_staged_path_text(
            builder_log_path.read_text(encoding="utf-8"),
            stage_payload_root=stage_payload_root,
            output_root=output_root,
        ),
        encoding="utf-8",
    )


def _replace_staged_path_text(
    value: str,
    *,
    stage_payload_root: Path,
    output_root: Path,
) -> str:
    rendered = value
    replacements = (
        (str(lexical_absolute_path(stage_payload_root)), str(lexical_absolute_path(output_root))),
        (
            lexical_absolute_path(stage_payload_root).as_posix(),
            lexical_absolute_path(output_root).as_posix(),
        ),
    )
    for old, new in replacements:
        rendered = rendered.replace(old, new)
    return rendered


def _remove_committed_hplc_target(
    kind: str,
    path: Path,
    *,
    output_root: Path,
) -> None:
    if kind == "file":
        safe_path = _assert_safe_regular_file(path, output_root=output_root)
        safe_path.unlink()
        return
    if kind != "directory":
        raise ValueError(f"Unknown OpenLab package target kind: {kind}")
    plan = plan_safe_owned_directory_removal(path, output_root=output_root)
    for child in plan[1]:
        _assert_safe_regular_file(child, output_root=output_root)
    apply_safe_owned_directory_removal(plan, output_root=output_root)


def _remove_safe_owned_tree(path: Path, *, output_root: Path) -> None:
    if not os.path.lexists(os.fspath(path)):
        return
    plan = plan_safe_owned_directory_removal(path, output_root=output_root)
    for child in plan[1]:
        _assert_safe_regular_file(child, output_root=output_root)
    apply_safe_owned_directory_removal(plan, output_root=output_root)


def _validate_artifact_workdir(builder_workdir: Path) -> None:
    package_root = builder_workdir / "node_modules" / "@oai" / "artifact-tool"
    if not package_root.exists():
        raise RuntimeError(
            "Builder workdir must contain node_modules linked to the workspace dependency runtime; "
            f"missing {package_root}"
        )
