from __future__ import annotations

import json
import os
import re
import tempfile
import warnings
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import numpy as np

from src.core.agilent_dx import (
    DX_DECODER_NAME,
    DX_DECODER_VERSION,
    decode_agilent_dx,
    read_agilent_dx_metadata,
)
from src.core.file_utils import (
    ensure_safe_output_file_target,
    file_sha256,
    lexical_absolute_path,
    plan_safe_owned_directory_removal,
)
from src.core.hplc_analysis import attach_hplc_analysis
from src.core.hplc_openlab_vendor import (
    OpenLabVendorReprocessResult,
    apply_vendor_reprocess_provenance,
    reprocess_openlab_with_vendor_method,
    resolve_bundled_openlab_vendor_assets,
)
from src.core.project import (
    ensure_output_path_separate_from_inputs,
    ensure_output_path_within_root,
    ensure_write_path_allowed,
)
from src.core.hplc.openlab_publish import (
    _assert_safe_regular_file,
    _planned_preview_directories,
    _preflight_hplc_outputs,
    _published_hplc_path,
    _remove_committed_hplc_target,
    _remove_safe_owned_tree,
    _rewrite_staged_builder_paths,
    _staged_hplc_path,
    _validate_artifact_workdir,
    _validate_builder_verification_file,
    _validate_staged_hplc_package,
)
from src.core.hplc.openlab_workbook import (
    _build_workbook_plan,
    _metadata_payload,
    _patch_xlsx_top_row_freeze,
    _planned_workbook_paths,
    _read_xlsx_top_row_freeze,
    _run_workbook_builder,
    _summary_markdown,
    _validate_workbook_builder_inputs,
)
from src.core.hplc.openlab_xml import (
    _as_int,
    _excel_column,
    IDENTITY_BOUNDARY,
    _parse_optional_rx_result,
    _parse_result_set_context,
    _parse_rx_result,
    _relative_text,
    _resolve_acquisition_datetime,
)


OPENLAB_DATA_TYPE = "HPLC/LC OpenLab raw data"
PROCESSOR_NAME = "hplc_openlab_raw_exporter"


_WAVELENGTH = re.compile(r"Wavelength\s*=\s*(?P<value>[0-9]+(?:\.[0-9]+)?)\s*nm", re.IGNORECASE)


@dataclass(frozen=True)
class HplcOpenLabExportOptions:
    input_root: Path
    since: date | None
    output_root: Path
    node_exe: Path
    builder_workdir: Path
    output_name: str | None = None
    force: bool = False
    vendor_reprocess: bool = False
    vendor_runtime_bin: Path | None = None
    vendor_bridge_exe: Path | None = None
    vendor_processing_method: Path | None = None
    vendor_timeout_seconds: int = 600


class _HplcRollbackError(RuntimeError):
    """Raised when a failed package commit could not be rolled back completely."""


def _resolved_vendor_options(options: HplcOpenLabExportOptions) -> tuple[Path, Path, Path] | None:
    supplied = (
        options.vendor_runtime_bin,
        options.vendor_bridge_exe,
        options.vendor_processing_method,
    )
    if not options.vendor_reprocess:
        if any(value is not None for value in supplied):
            raise ValueError(
                "Agilent vendor runtime, bridge, and method options require --vendor-reprocess"
            )
        return None
    if options.vendor_timeout_seconds <= 0:
        raise ValueError("--vendor-timeout-seconds must be greater than zero")
    if not any(value is not None for value in supplied):
        bundled = resolve_bundled_openlab_vendor_assets()
        return bundled.runtime_bin, bundled.bridge_exe, bundled.processing_method
    if any(value is None for value in supplied):
        raise ValueError(
            "Vendor runtime overrides must provide --vendor-runtime-bin, "
            "--vendor-bridge-exe, and --vendor-processing-method together"
        )
    runtime_bin, bridge_exe, processing_method = supplied
    assert runtime_bin is not None and bridge_exe is not None and processing_method is not None
    return runtime_bin.resolve(), bridge_exe.resolve(), processing_method.resolve()


@dataclass
class _ExportPlan:
    """Resolved inputs, output locations and planning dataset for one export."""

    input_root: Path
    output_root: Path
    builder_workdir: Path
    builder_source: Path
    vendor_options: tuple[Path, Path, Path] | None
    workbook_path: Path
    since: date
    dx_names: tuple[str, ...] | None
    slug: str
    previews_dir: Path
    planning_dataset: dict[str, Any]
    workbook_paths: Any
    dataset_path: Path
    verification_path: Path
    builder_log_path: Path
    metadata_path: Path
    report_path: Path
    vendor_manifest_path: Path | None
    vendor_log_path: Path | None
    file_targets: tuple[Path, ...]
    preview_targets: Any


VENDOR_STAGE_PREFIX = ".hv-"

@dataclass
class _StageDirs:
    """Staging directories created so far; cleaned up by the caller's ``finally``."""

    stage_root: Path | None = None
    builder_run_dir: Path | None = None
    vendor_root: Path | None = None


@dataclass(frozen=True)
class _StagedPaths:
    workbook_paths: list[Path]
    dataset_path: Path
    verification_path: Path
    builder_log_path: Path
    metadata_path: Path
    report_path: Path
    vendor_manifest_path: Path | None
    vendor_log_path: Path | None
    preview_targets: tuple[Path, ...]
    previews_dir: Path


def _validate_export_inputs(
    project_root: Path,
    options: HplcOpenLabExportOptions,
) -> tuple[Path, Path, Path, Path, tuple[Path, Path, Path] | None]:
    input_root, _dx_names = resolve_openlab_input(options.input_root)

    output_root = lexical_absolute_path(options.output_root)
    ensure_write_path_allowed(project_root, output_root, output_root=output_root)
    ensure_output_path_separate_from_inputs(project_root, output_root, [input_root])

    builder_workdir = ensure_output_path_within_root(
        project_root,
        options.builder_workdir,
        output_root,
    )
    ensure_safe_output_file_target(builder_workdir, output_root=output_root)
    _validate_artifact_workdir(builder_workdir)
    builder_source = _validate_workbook_builder_inputs(project_root, options.node_exe)
    vendor_options = _resolved_vendor_options(options)
    return input_root, output_root, builder_workdir, builder_source, vendor_options


def _plan_export(
    project_root: Path,
    options: HplcOpenLabExportOptions,
    input_root: Path,
    output_root: Path,
    builder_workdir: Path,
    builder_source: Path,
    vendor_options: tuple[Path, Path, Path] | None,
) -> _ExportPlan:
    input_root, dx_names = resolve_openlab_input(options.input_root)
    since = options.since or earliest_openlab_acquisition_date(input_root, dx_names)
    output_name = options.output_name or f"agilent_hplc_openlab_{since:%Y%m%d}_plus.xlsx"
    if Path(output_name).name != output_name or Path(output_name).suffix.casefold() != ".xlsx":
        raise ValueError("--output-name must be one .xlsx filename without directory components")
    workbook_path = output_root / output_name
    slug = f"hplc_openlab_{since:%Y%m%d}_plus"
    processed_dir = output_root / "processed_data"
    metadata_dir = output_root / "metadata" / slug
    reports_dir = output_root / "reports"
    previews_dir = output_root / "workbook_previews"
    logs_dir = output_root / "logs"

    planning_dataset = extract_hplc_openlab_dataset(input_root, since, dx_names=dx_names)
    if "analysis" not in planning_dataset:
        planning_dataset = attach_hplc_analysis(planning_dataset, project_root, copy_dataset=False)
    planning_dataset["workbook_plan"] = _build_workbook_plan(planning_dataset, workbook_path)
    workbook_paths = _planned_workbook_paths(
        output_root,
        workbook_path,
        planning_dataset["workbook_plan"],
    )
    dataset_path = processed_dir / f"{slug}_dataset.json"
    verification_path = reports_dir / f"{slug}_workbook_verification.json"
    builder_log_path = logs_dir / f"{slug}_workbook_builder.log"
    metadata_path = metadata_dir / "metadata.json"
    report_path = reports_dir / f"{slug}_processing_summary.md"
    vendor_manifest_path = (
        reports_dir / f"{slug}_vendor_reprocessing.json"
        if vendor_options is not None
        else None
    )
    vendor_log_path = (
        logs_dir / f"{slug}_openlab_processing_server.log"
        if vendor_options is not None
        else None
    )
    file_targets = (
        *workbook_paths,
        dataset_path,
        verification_path,
        builder_log_path,
        metadata_path,
        report_path,
        *((vendor_manifest_path, vendor_log_path) if vendor_options is not None else ()),
    )
    preview_targets = _planned_preview_directories(
        previews_dir,
        planning_dataset["workbook_plan"],
    )
    _preflight_hplc_outputs(
        output_root,
        file_targets=file_targets,
        owned_directory_targets=preview_targets,
        force=options.force,
    )
    return _ExportPlan(
        input_root=input_root,
        output_root=output_root,
        builder_workdir=builder_workdir,
        builder_source=builder_source,
        vendor_options=vendor_options,
        workbook_path=workbook_path,
        since=since,
        dx_names=dx_names,
        slug=slug,
        previews_dir=previews_dir,
        planning_dataset=planning_dataset,
        workbook_paths=workbook_paths,
        dataset_path=dataset_path,
        verification_path=verification_path,
        builder_log_path=builder_log_path,
        metadata_path=metadata_path,
        report_path=report_path,
        vendor_manifest_path=vendor_manifest_path,
        vendor_log_path=vendor_log_path,
        file_targets=file_targets,
        preview_targets=preview_targets,
    )


def _create_stage_dirs(plan: _ExportPlan, dirs: _StageDirs) -> tuple[Path, Path]:
    output_root = plan.output_root
    dirs.stage_root = lexical_absolute_path(
        Path(
            tempfile.mkdtemp(
                prefix=f".{plan.slug}.staging-",
                dir=output_root,
            )
        )
    )
    ensure_safe_output_file_target(dirs.stage_root, output_root=output_root)
    stage_payload_root = dirs.stage_root / "payload"
    stage_payload_root.mkdir()

    dirs.builder_run_dir = lexical_absolute_path(
        Path(
            tempfile.mkdtemp(
                prefix=f".{plan.slug}.builder-",
                dir=plan.builder_workdir,
            )
        )
    )
    ensure_safe_output_file_target(dirs.builder_run_dir, output_root=output_root)
    staged_builder_copy = dirs.builder_run_dir / plan.builder_source.name
    if plan.vendor_options is not None:
        # The Agilent bridge (.NET Framework) cannot open paths longer than 260
        # characters, and staged result sets keep their original, often long,
        # folder names; so vendor input is staged under a short folder.
        dirs.vendor_root = lexical_absolute_path(
            Path(tempfile.mkdtemp(prefix=VENDOR_STAGE_PREFIX, dir=output_root))
        )
        ensure_safe_output_file_target(dirs.vendor_root, output_root=output_root)
    return stage_payload_root, staged_builder_copy


def _stage_target_paths(plan: _ExportPlan, stage_payload_root: Path) -> _StagedPaths:
    output_root = plan.output_root
    vendor_manifest_path = plan.vendor_manifest_path
    vendor_log_path = plan.vendor_log_path
    return _StagedPaths(
        workbook_paths=[
            _staged_hplc_path(path, output_root, stage_payload_root)
            for path in plan.workbook_paths
        ],
        dataset_path=_staged_hplc_path(plan.dataset_path, output_root, stage_payload_root),
        verification_path=_staged_hplc_path(
            plan.verification_path,
            output_root,
            stage_payload_root,
        ),
        builder_log_path=_staged_hplc_path(
            plan.builder_log_path,
            output_root,
            stage_payload_root,
        ),
        metadata_path=_staged_hplc_path(plan.metadata_path, output_root, stage_payload_root),
        report_path=_staged_hplc_path(plan.report_path, output_root, stage_payload_root),
        vendor_manifest_path=(
            _staged_hplc_path(vendor_manifest_path, output_root, stage_payload_root)
            if vendor_manifest_path is not None
            else None
        ),
        vendor_log_path=(
            _staged_hplc_path(vendor_log_path, output_root, stage_payload_root)
            if vendor_log_path is not None
            else None
        ),
        preview_targets=tuple(
            _staged_hplc_path(path, output_root, stage_payload_root)
            for path in plan.preview_targets
        ),
        previews_dir=_staged_hplc_path(plan.previews_dir, output_root, stage_payload_root),
    )


def _resolve_dataset_with_optional_vendor(
    project_root: Path,
    options: HplcOpenLabExportOptions,
    plan: _ExportPlan,
    vendor_root: Path | None,
    staged: _StagedPaths,
) -> dict[str, Any]:
    input_root = plan.input_root
    output_root = plan.output_root
    workbook_path = plan.workbook_path
    workbook_paths = plan.workbook_paths
    planning_dataset = plan.planning_dataset
    staged_vendor_manifest_path = staged.vendor_manifest_path
    staged_vendor_log_path = staged.vendor_log_path
    vendor_options = plan.vendor_options

    vendor_result: OpenLabVendorReprocessResult | None = None
    if vendor_options is not None:
        runtime_bin, bridge_exe, processing_method = vendor_options
        assert vendor_root is not None
        vendor_result = reprocess_openlab_with_vendor_method(
            source_root=input_root,
            staged_input_root=vendor_root / "v",
            dataset=planning_dataset,
            runtime_bin=runtime_bin,
            bridge_exe=bridge_exe,
            processing_method=processing_method,
            timeout_seconds=options.vendor_timeout_seconds,
        )
        dataset = extract_hplc_openlab_dataset(
            vendor_result.effective_input_root,
            plan.since,
            dx_names=plan.dx_names,
        )
        dataset = apply_vendor_reprocess_provenance(
            dataset,
            vendor_result,
            source_root_name=input_root.name,
        )
        dataset = attach_hplc_analysis(dataset, project_root, copy_dataset=False)
        dataset["workbook_plan"] = _build_workbook_plan(dataset, workbook_path)
        vendor_workbook_paths = _planned_workbook_paths(
            output_root,
            workbook_path,
            dataset["workbook_plan"],
        )
        if vendor_workbook_paths != workbook_paths:
            raise RuntimeError("Vendor reprocessing changed the planned HPLC workbook layout")
        assert staged_vendor_manifest_path is not None
        assert staged_vendor_log_path is not None
        staged_vendor_manifest_path.parent.mkdir(parents=True, exist_ok=True)
        staged_vendor_manifest_path.write_text(
            json.dumps(vendor_result.manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        staged_vendor_log_path.parent.mkdir(parents=True, exist_ok=True)
        staged_vendor_log_path.write_text(vendor_result.log_text, encoding="utf-8")
    else:
        dataset = planning_dataset
    return dataset


def _write_dataset_and_build_workbook(
    project_root: Path,
    options: HplcOpenLabExportOptions,
    plan: _ExportPlan,
    staged: _StagedPaths,
    staged_builder_copy: Path,
    dataset: dict[str, Any],
) -> None:
    staged.dataset_path.parent.mkdir(parents=True, exist_ok=True)
    staged.dataset_path.write_text(
        json.dumps(dataset, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    _run_workbook_builder(
        project_root=project_root,
        node_exe=options.node_exe,
        builder_workdir=plan.builder_workdir,
        builder_copy_path=staged_builder_copy,
        dataset_path=staged.dataset_path,
        workbook_path=staged.workbook_paths[0],
        previews_dir=staged.previews_dir,
        verification_path=staged.verification_path,
        log_path=staged.builder_log_path,
    )


def _write_staged_metadata_and_report(
    plan: _ExportPlan,
    staged: _StagedPaths,
    dataset: dict[str, Any],
) -> None:
    metadata_payload = _metadata_payload(
        dataset,
        plan.workbook_paths,
        plan.output_root,
        plan.dataset_path,
        plan.verification_path,
    )
    staged.metadata_path.parent.mkdir(parents=True, exist_ok=True)
    staged.metadata_path.write_text(
        json.dumps(metadata_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    staged.report_path.parent.mkdir(parents=True, exist_ok=True)
    staged.report_path.write_text(
        _summary_markdown(dataset, plan.workbook_paths, plan.output_root),
        encoding="utf-8",
    )


def _validate_and_commit_package(
    options: HplcOpenLabExportOptions,
    plan: _ExportPlan,
    staged: _StagedPaths,
    stage_root: Path,
    stage_payload_root: Path,
    dataset: dict[str, Any],
) -> None:
    output_root = plan.output_root
    staged_vendor_manifest_path = staged.vendor_manifest_path
    staged_vendor_log_path = staged.vendor_log_path

    staged_preview_files = _validate_staged_hplc_package(
        stage_payload_root=stage_payload_root,
        dataset=dataset,
        workbook_paths=tuple(staged.workbook_paths),
        dataset_path=staged.dataset_path,
        verification_path=staged.verification_path,
        builder_log_path=staged.builder_log_path,
        metadata_path=staged.metadata_path,
        report_path=staged.report_path,
        vendor_manifest_path=staged_vendor_manifest_path,
        vendor_log_path=staged_vendor_log_path,
        preview_directories=staged.preview_targets,
        previews_root=staged.previews_dir,
    )
    _rewrite_staged_builder_paths(
        verification_path=staged.verification_path,
        builder_log_path=staged.builder_log_path,
        stage_payload_root=stage_payload_root,
        output_root=output_root,
    )
    _validate_builder_verification_file(
        staged.verification_path,
        expected_workbook_paths=tuple(plan.workbook_paths),
        expected_preview_files=tuple(
            _published_hplc_path(
                path,
                stage_payload_root,
                output_root,
            )
            for path in staged_preview_files
        ),
    )

    staged_file_targets = (
        *staged.workbook_paths,
        staged.dataset_path,
        staged.verification_path,
        staged.builder_log_path,
        staged.metadata_path,
        staged.report_path,
        *(
            (staged_vendor_manifest_path, staged_vendor_log_path)
            if staged_vendor_manifest_path is not None and staged_vendor_log_path is not None
            else ()
        ),
    )
    _commit_staged_hplc_package(
        output_root=output_root,
        stage_root=stage_root,
        staged_file_targets=tuple(staged_file_targets),
        final_file_targets=tuple(plan.file_targets),
        staged_directory_targets=staged.preview_targets,
        final_directory_targets=plan.preview_targets,
        force=options.force,
    )


def run_hplc_openlab_export(project_root: Path, options: HplcOpenLabExportOptions) -> dict[str, Any]:
    """Decode Agilent OpenLab result sets and build a data-only Excel workbook."""
    (
        input_root,
        output_root,
        builder_workdir,
        builder_source,
        vendor_options,
    ) = _validate_export_inputs(project_root, options)
    plan = _plan_export(
        project_root,
        options,
        input_root,
        output_root,
        builder_workdir,
        builder_source,
        vendor_options,
    )

    output_root.mkdir(parents=True, exist_ok=True)
    ensure_safe_output_file_target(output_root, output_root=output_root)

    dirs = _StageDirs()
    preserve_stage_for_recovery = False
    committed = False
    try:
        stage_payload_root, staged_builder_copy = _create_stage_dirs(plan, dirs)
        stage_root = dirs.stage_root
        assert stage_root is not None
        staged = _stage_target_paths(plan, stage_payload_root)
        dataset = _resolve_dataset_with_optional_vendor(
            project_root,
            options,
            plan,
            dirs.vendor_root,
            staged,
        )
        _write_dataset_and_build_workbook(
            project_root,
            options,
            plan,
            staged,
            staged_builder_copy,
            dataset,
        )
        _write_staged_metadata_and_report(plan, staged, dataset)
        _validate_and_commit_package(
            options,
            plan,
            staged,
            stage_root,
            stage_payload_root,
            dataset,
        )
        committed = True
    except _HplcRollbackError:
        preserve_stage_for_recovery = True
        raise
    finally:
        cleanup_targets = (
            dirs.builder_run_dir,
            dirs.vendor_root,
            None if preserve_stage_for_recovery else dirs.stage_root,
        )
        for cleanup_path in cleanup_targets:
            if cleanup_path is not None:
                _remove_safe_hplc_tree_best_effort(
                    cleanup_path,
                    output_root=output_root,
                    committed=committed,
                )

    return {
        "workbook": plan.workbook_path,
        "workbooks": plan.workbook_paths,
        "dataset": plan.dataset_path,
        "metadata": plan.metadata_path,
        "report": plan.report_path,
        "verification": plan.verification_path,
        "preview_dir": plan.previews_dir,
        "vendor_manifest": plan.vendor_manifest_path,
        "vendor_log": plan.vendor_log_path,
        "summary": dataset["summary"],
    }


def _remove_safe_hplc_tree_best_effort(
    path: Path,
    *,
    output_root: Path,
    committed: bool,
) -> None:
    try:
        _remove_safe_owned_tree(path, output_root=output_root)
    except Exception as exc:
        prefix = (
            "OpenLab HPLC outputs were committed"
            if committed
            else "OpenLab HPLC staging cleanup failed"
        )
        warnings.warn(
            f"{prefix}, but the task-owned directory could not be removed safely: {path}: {exc}",
            RuntimeWarning,
            stacklevel=3,
        )


def _check_hplc_commit_inputs(
    *,
    output_root: Path,
    stage_root: Path,
    staged_file_targets: tuple[Path, ...],
    final_file_targets: tuple[Path, ...],
    staged_directory_targets: tuple[Path, ...],
    final_directory_targets: tuple[Path, ...],
    force: bool,
) -> Any:
    final_plan = _preflight_hplc_outputs(
        output_root,
        file_targets=final_file_targets,
        owned_directory_targets=final_directory_targets,
        force=force,
    )
    for path in staged_file_targets:
        _assert_safe_regular_file(
            path,
            output_root=stage_root,
            require_nonempty=True,
        )
    for directory in staged_directory_targets:
        staged_plan = plan_safe_owned_directory_removal(
            directory,
            output_root=stage_root,
        )
        if not staged_plan[0].is_dir():
            raise RuntimeError(
                f"Staged OpenLab package directory is missing: {directory}"
            )
        for path in staged_plan[1]:
            _assert_safe_regular_file(path, output_root=stage_root)
    return final_plan


def _rollback_failed_hplc_commit(
    exc: Exception,
    *,
    installed_targets: list[tuple[str, Path]],
    moved_backups: list[tuple[str, Path, Path]],
    output_root: Path,
    stage_root: Path,
) -> None:
    rollback_errors: list[str] = []
    for kind, final_path in reversed(installed_targets):
        try:
            _remove_committed_hplc_target(
                kind,
                final_path,
                output_root=output_root,
            )
        except Exception as rollback_exc:
            rollback_errors.append(f"remove {final_path}: {rollback_exc}")
    for _kind, backup_path, final_path in reversed(moved_backups):
        try:
            if os.path.lexists(os.fspath(final_path)):
                raise RuntimeError(
                    "unexpected target appeared before rollback restoration"
                )
            final_path.parent.mkdir(parents=True, exist_ok=True)
            _atomic_replace(backup_path, final_path)
        except Exception as rollback_exc:
            rollback_errors.append(f"restore {final_path}: {rollback_exc}")
    if rollback_errors:
        raise _HplcRollbackError(
            "OpenLab package commit failed and rollback was incomplete; "
            f"recovery files were preserved under {stage_root}. Details: "
            + "; ".join(rollback_errors)
        ) from exc
    raise RuntimeError(
        f"OpenLab package commit failed; the previous package was restored: {exc}"
    ) from exc


def _commit_staged_hplc_package(
    *,
    output_root: Path,
    stage_root: Path,
    staged_file_targets: tuple[Path, ...],
    final_file_targets: tuple[Path, ...],
    staged_directory_targets: tuple[Path, ...],
    final_directory_targets: tuple[Path, ...],
    force: bool,
) -> None:
    if len(staged_file_targets) != len(final_file_targets):
        raise ValueError("Staged and final OpenLab file target counts do not match")
    if len(staged_directory_targets) != len(final_directory_targets):
        raise ValueError("Staged and final OpenLab directory target counts do not match")

    final_plan = _check_hplc_commit_inputs(
        output_root=output_root,
        stage_root=stage_root,
        staged_file_targets=staged_file_targets,
        final_file_targets=final_file_targets,
        staged_directory_targets=staged_directory_targets,
        final_directory_targets=final_directory_targets,
        force=force,
    )

    backup_root = ensure_safe_output_file_target(
        stage_root / "rollback",
        output_root=stage_root,
    )
    moved_backups: list[tuple[str, Path, Path]] = []
    installed_targets: list[tuple[str, Path]] = []
    try:
        for final_path in final_plan.file_targets:
            if not os.path.lexists(os.fspath(final_path)):
                continue
            backup_path = ensure_safe_output_file_target(
                backup_root / "files" / final_path.relative_to(output_root),
                output_root=stage_root,
            )
            backup_path.parent.mkdir(parents=True, exist_ok=True)
            _atomic_replace(final_path, backup_path)
            moved_backups.append(("file", backup_path, final_path))
        for final_path in final_plan.directory_targets:
            if not os.path.lexists(os.fspath(final_path)):
                continue
            backup_path = ensure_safe_output_file_target(
                backup_root / "directories" / final_path.relative_to(output_root),
                output_root=stage_root,
            )
            backup_path.parent.mkdir(parents=True, exist_ok=True)
            _atomic_replace(final_path, backup_path)
            moved_backups.append(("directory", backup_path, final_path))

        for staged_path, final_path in zip(
            staged_file_targets,
            final_plan.file_targets,
            strict=True,
        ):
            if os.path.lexists(os.fspath(final_path)):
                raise RuntimeError(
                    f"OpenLab final file target changed during package commit: {final_path}"
                )
            final_path.parent.mkdir(parents=True, exist_ok=True)
            _atomic_replace(staged_path, final_path)
            installed_targets.append(("file", final_path))
        for staged_path, final_path in zip(
            staged_directory_targets,
            final_plan.directory_targets,
            strict=True,
        ):
            if os.path.lexists(os.fspath(final_path)):
                raise RuntimeError(
                    f"OpenLab final directory target changed during package commit: {final_path}"
                )
            final_path.parent.mkdir(parents=True, exist_ok=True)
            _atomic_replace(staged_path, final_path)
            installed_targets.append(("directory", final_path))
    except Exception as exc:
        _rollback_failed_hplc_commit(
            exc,
            installed_targets=installed_targets,
            moved_backups=moved_backups,
            output_root=output_root,
            stage_root=stage_root,
        )


def _atomic_replace(source: Path, target: Path) -> None:
    os.replace(source, target)


@dataclass(frozen=True)
class _ResultSetGrouping:
    members: dict[str, list[dict[str, Any]]]
    keys: list[str]
    ids: dict[str, str]
    raw_sheet_names: dict[str, str]


def resolve_openlab_input(input_path: Path) -> tuple[Path, tuple[str, ...] | None]:
    """Accept any folder, one .rslt result set, or one .dx file; folder names carry no meaning.

    A single .dx file is read inside its parent result set, which holds the
    sequence/injection metadata, and only that injection is selected.
    """
    resolved = input_path.resolve()
    if resolved.is_file():
        if resolved.suffix.casefold() != ".dx":
            raise ValueError(f"OpenLab file input must be a .dx raw file: {resolved}")
        return resolved.parent, (resolved.name,)
    if not resolved.is_dir():
        raise NotADirectoryError(f"OpenLab input does not exist: {resolved}")
    return resolved, None


def earliest_openlab_acquisition_date(
    input_root: Path,
    dx_names: tuple[str, ...] | None = None,
) -> date:
    """Default cutoff when --since is omitted: the earliest instrument acquisition date."""
    context_cache: dict[Path, dict[str, Any]] = {}
    dates = [
        _probe_dx_acquisition(dx_path, context_cache)[1].date()
        for dx_path in _discover_openlab_dx_files(input_root, dx_names)
    ]
    return min(dates)


def extract_hplc_openlab_dataset(
    input_root: Path,
    since: date,
    *,
    dx_names: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Return workbook-ready raw signals, vendor peak results, and provenance."""
    dx_paths = _discover_openlab_dx_files(input_root, dx_names)
    selected, skipped_before_cutoff = _collect_openlab_injections(input_root, dx_paths, since)
    grouping = _group_injections_by_result_set(selected)
    peaks = _assign_injection_ids_and_collect_peaks(selected, grouping)
    result_sets, raw_index, raw_sheets = _build_result_sets_and_raw_sheets(grouping)

    for injection in selected:
        injection.pop("_acquisition_sort", None)
        injection.pop("_result_set_key", None)

    summary = _build_openlab_summary(
        since=since,
        source_dx_count=len(dx_paths),
        skipped_before_cutoff=skipped_before_cutoff,
        selected=selected,
        result_sets=result_sets,
        peaks=peaks,
        raw_index=raw_index,
    )
    return _assemble_openlab_dataset(
        input_root=input_root,
        since=since,
        summary=summary,
        result_sets=result_sets,
        selected=selected,
        peaks=peaks,
        raw_index=raw_index,
        raw_sheets=raw_sheets,
    )


def _discover_openlab_dx_files(
    input_root: Path,
    dx_names: tuple[str, ...] | None = None,
) -> list[Path]:
    dx_paths = sorted(input_root.rglob("*.dx"), key=lambda path: str(path).casefold())
    if dx_names is not None:
        wanted = {name.casefold() for name in dx_names}
        dx_paths = [path for path in dx_paths if path.name.casefold() in wanted]
    if not dx_paths:
        raise FileNotFoundError(f"No Agilent OpenLab .dx files found under: {input_root}")
    return dx_paths


def _probe_dx_acquisition(
    dx_path: Path,
    context_cache: dict[Path, dict[str, Any]],
) -> tuple[dict[str, Any], datetime, str]:
    result_set_dir = dx_path.parent.resolve()
    if result_set_dir not in context_cache:
        context_cache[result_set_dir] = _parse_result_set_context(result_set_dir)
    context = context_cache[result_set_dir]
    # Selected files are fully CRC-checked by decode_agilent_dx below.
    # The cutoff probe only needs the two required XML members, which
    # are validated as they are read.
    metadata_probe = read_agilent_dx_metadata(dx_path, verify_members=False)
    raw_metadata = dict(metadata_probe.get("metadata") or {})
    raw_file_info = context["injections_by_raw_file"].get(dx_path.name, {})
    acquisition, acquisition_source = _resolve_acquisition_datetime(
        raw_metadata=raw_metadata,
        raw_file_info=raw_file_info,
    )
    return context, acquisition, acquisition_source


def _collect_openlab_injections(
    input_root: Path,
    dx_paths: list[Path],
    since: date,
) -> tuple[list[dict[str, Any]], int]:
    selected: list[dict[str, Any]] = []
    skipped_before_cutoff = 0
    discovery_errors: list[dict[str, str]] = []
    context_cache: dict[Path, dict[str, Any]] = {}

    for dx_path in dx_paths:
        try:
            context, acquisition, acquisition_source = _probe_dx_acquisition(dx_path, context_cache)
        except Exception as exc:
            discovery_errors.append(
                {
                    "relative_path": _relative_text(dx_path, input_root),
                    "stage": "metadata_probe",
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            continue
        if acquisition.date() < since:
            skipped_before_cutoff += 1
            continue

        try:
            decoded = decode_agilent_dx(dx_path)
            injection = _build_injection_record(
                input_root=input_root,
                dx_path=dx_path,
                acquisition=acquisition,
                acquisition_source=acquisition_source,
                decoded=decoded,
                context=context,
            )
            selected.append(injection)
        except Exception as exc:
            discovery_errors.append(
                {
                    "relative_path": _relative_text(dx_path, input_root),
                    "stage": "raw_decode",
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )

    if discovery_errors:
        rendered = "; ".join(
            f"{item['relative_path']} [{item['stage']}]: {item['error']}" for item in discovery_errors[:8]
        )
        raise RuntimeError(
            f"OpenLab export is incomplete because {len(discovery_errors)} candidate file(s) failed: {rendered}"
        )
    if not selected:
        raise ValueError(f"No OpenLab acquisitions on or after {since.isoformat()} were found")
    return selected, skipped_before_cutoff


def _group_injections_by_result_set(selected: list[dict[str, Any]]) -> _ResultSetGrouping:
    selected.sort(key=lambda item: (item["_acquisition_sort"], item["source_relative"].casefold()))
    result_set_members: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in selected:
        result_set_members[item["_result_set_key"]].append(item)
    # Members were inserted in (acquisition, source path) order, so this stable

    # sort breaks ties between result sets by source path. Sorting a set
    # instead made ties follow string-hash randomization, so R01/R02 and the
    # raw sheet names could swap between runs on the same data.
    result_set_keys = sorted(
        result_set_members,
        key=lambda key: result_set_members[key][0]["_acquisition_sort"],
    )
    result_set_ids = {key: f"R{index:02d}" for index, key in enumerate(result_set_keys, start=1)}
    raw_sheet_names = {key: f"Raw_{result_set_ids[key]}" for key in result_set_keys}
    return _ResultSetGrouping(
        members=result_set_members,
        keys=result_set_keys,
        ids=result_set_ids,
        raw_sheet_names=raw_sheet_names,
    )


def _assign_injection_ids_and_collect_peaks(
    selected: list[dict[str, Any]],
    grouping: _ResultSetGrouping,
) -> list[dict[str, Any]]:
    peaks: list[dict[str, Any]] = []
    for index, injection in enumerate(selected, start=1):
        injection_id = f"I{index:03d}"
        result_set_key = injection["_result_set_key"]
        injection["injection_id"] = injection_id
        injection["result_set_id"] = grouping.ids[result_set_key]
        injection["raw_sheet"] = grouping.raw_sheet_names[result_set_key]
        for peak in injection.pop("_peaks"):
            peak.update(
                {
                    "injection_id": injection_id,
                    "result_set_id": injection["result_set_id"],
                    "result_set_folder": injection["result_set_folder"],
                    "acquisition_local": injection["acquisition_local"],
                    "batch_folder": injection["batch_folder"],
                    "sample_name": injection["sample_name"],
                    "vial_position": injection["vial_position"],
                    "raw_file": injection["raw_file"],
                    "acquisition_method": injection["acquisition_method"],
                    "processing_method": injection["processing_method"],
                }
            )
            peaks.append(peak)
    peaks.sort(key=lambda item: (item["injection_id"], item["signal_name"], item["peak_ordinal"]))
    return peaks


def _append_injection_signal_columns(
    injection: dict[str, Any],
    raw_sheet: str,
    columns: list[dict[str, Any]],
    raw_index: list[dict[str, Any]],
) -> None:
    time_columns: list[str] = []
    signal_columns: list[str] = []
    for signal_number, signal in enumerate(injection.pop("_signals"), start=1):
        raw_key = injection["injection_id"]
        if len(injection["signal_names"]) > 1:
            raw_key = f"{raw_key}_S{signal_number:02d}"
        time_column_index = len(columns) * 2 + 1
        signal_column_index = time_column_index + 1
        time_column = _excel_column(time_column_index)
        signal_column = _excel_column(signal_column_index)
        time_columns.append(time_column)
        signal_columns.append(signal_column)
        columns.append(
            {
                "signal_key": raw_key,
                "injection_id": injection["injection_id"],
                "signal_name": signal["name"],
                "time_header": f"{raw_key}_Time_min",
                "signal_header": f"{raw_key}_{signal['name']}_{signal['unit'] or 'signal'}",
                "time": signal["time"],
                "signal": signal["signal"],
            }
        )
        raw_index.append(
            {
                "raw_sheet": raw_sheet,
                "time_column": time_column,
                "signal_column": signal_column,
                "signal_key": raw_key,
                "injection_id": injection["injection_id"],
                "result_set_id": injection["result_set_id"],
                "acquisition_local": injection["acquisition_local"],
                "sample_name": injection["sample_name"],
                "vial_position": injection["vial_position"],
                "raw_file": injection["raw_file"],
                "signal_name": signal["name"],
                "detector": signal["detector"],
                "wavelength_nm": signal["wavelength_nm"],
                "unit": signal["unit"],
                "point_count": signal["point_count"],
                "time_start_min": signal["time_start_min"],
                "time_end_min": signal["time_end_min"],
                "source_sha256": injection["source_sha256"],
            }
        )
    injection["time_columns"] = ",".join(time_columns)
    injection["signal_columns"] = ",".join(signal_columns)


def _build_result_sets_and_raw_sheets(
    grouping: _ResultSetGrouping,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    raw_index: list[dict[str, Any]] = []
    raw_sheets: list[dict[str, Any]] = []
    result_sets: list[dict[str, Any]] = []
    for result_set_key in grouping.keys:
        members = grouping.members[result_set_key]
        raw_sheet = grouping.raw_sheet_names[result_set_key]
        columns: list[dict[str, Any]] = []
        for injection in members:
            _append_injection_signal_columns(injection, raw_sheet, columns, raw_index)

        first = members[0]
        last = members[-1]
        result_sets.append(
            {
                "result_set_id": grouping.ids[result_set_key],
                "batch_folder": first["batch_folder"],
                "result_set_folder": first["result_set_folder"],
                "raw_sheet": raw_sheet,
                "first_acquisition_local": first["acquisition_local"],
                "last_acquisition_local": last["acquisition_local"],
                "injection_count": len(members),
                "peak_count": sum(item["vendor_peak_count"] for item in members),
                "acquisition_methods": sorted(
                    {
                        item["acquisition_method"]
                        for item in members
                        if item["acquisition_method"]
                    }
                ),
                "processing_methods": sorted(
                    {
                        item["processing_method"]
                        for item in members
                        if item["processing_method"]
                    }
                ),
                "instrument_modules": first["instrument_modules"],
            }
        )
        raw_sheets.append(
            {
                "name": raw_sheet,
                "result_set_id": grouping.ids[result_set_key],
                "batch_folder": first["batch_folder"],
                "result_set_folder": first["result_set_folder"],
                "columns": columns,
            }
        )
    return result_sets, raw_index, raw_sheets


def _build_openlab_summary(
    *,
    since: date,
    source_dx_count: int,
    skipped_before_cutoff: int,
    selected: list[dict[str, Any]],
    result_sets: list[dict[str, Any]],
    peaks: list[dict[str, Any]],
    raw_index: list[dict[str, Any]],
) -> dict[str, Any]:
    selected_dates = sorted({item["acquisition_local"][:10] for item in selected})
    return {
        "cutoff_date": since.isoformat(),
        "source_dx_count": source_dx_count,
        "skipped_before_cutoff": skipped_before_cutoff,
        "selected_injection_count": len(selected),
        "result_set_count": len(result_sets),
        "batch_count": len({item["batch_folder"] for item in selected}),
        "peak_count": len(peaks),
        "signal_count": len(raw_index),
        "signal_point_count": sum(item["point_count"] for item in raw_index),
        "selected_acquisition_dates": selected_dates,
        "decode_failure_count": 0,
        "all_times_strictly_increasing": all(item["time_monotonic"] for item in selected),
        "all_signals_finite": all(item["signal_finite"] for item in selected),
    }


def _assemble_openlab_dataset(
    *,
    input_root: Path,
    since: date,
    summary: dict[str, Any],
    result_sets: list[dict[str, Any]],
    selected: list[dict[str, Any]],
    peaks: list[dict[str, Any]],
    raw_index: list[dict[str, Any]],
    raw_sheets: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "data_type": OPENLAB_DATA_TYPE,
        "processor_name": PROCESSOR_NAME,
        "generated_at": datetime.now().astimezone().isoformat(),
        "source_root_name": input_root.name,
        "cutoff_date": since.isoformat(),
        "library_provenance": {
            "raw_decoder": DX_DECODER_NAME,
            "raw_decoder_version": DX_DECODER_VERSION,
            "raw_decoder_implementation": "in-repository ACMD20/Signal179 decoder",
            "raw_decoder_external_runtime_required": False,
            "validation_oracle": "rainbow-api 1.3.1 (regression validation only)",
            "acquisition_time": (
                "result-set .acaml InjectionAcqDateTime converted to the local offset "
                "recorded by .dx injection.acmd RunDateTime"
            ),
            "result_parser": "project XML/OPC integration layer",
            "workbook_writer": "@oai/artifact-tool",
        },
        "scientific_boundary": {
            "peak_source": "Agilent OpenLab vendor integration results from .rx",
            "identity_assignment": IDENTITY_BOUNDARY,
            "forbidden_outputs": [
                "automatic product identification",
                "automatic retention-time identity assignment",
                "conversion without calibration and role mapping",
                "selectivity without calibration and role mapping",
                "yield without calibration and role mapping",
            ],
            "telemetry_exported": False,
            "plots_created": False,
        },
        "summary": summary,
        "result_sets": result_sets,
        "injections": selected,
        "peaks": peaks,
        "raw_index": raw_index,
        "raw_sheets": raw_sheets,
    }


def _decoded_signals(decoded: Any, dx_path: Path) -> list[dict[str, Any]]:
    signals: list[dict[str, Any]] = []
    for datafile in decoded.datafiles:
        x = np.asarray(datafile.xlabels, dtype=float).reshape(-1)
        y = np.asarray(datafile.data, dtype=float)
        if y.ndim == 2 and y.shape[1] == 1:
            y = y[:, 0]
        else:
            y = y.reshape(-1)
        if len(x) != len(y) or len(x) < 2:
            raise ValueError(f"decoded signal has incompatible time/signal dimensions: {dx_path.name}/{datafile.name}")
        if not np.isfinite(x).all() or not np.isfinite(y).all():
            raise ValueError(f"decoded signal contains non-finite values: {dx_path.name}/{datafile.name}")
        if not np.all(np.diff(x) > 0):
            raise ValueError(f"decoded signal time axis is not strictly increasing: {dx_path.name}/{datafile.name}")
        metadata = dict(datafile.metadata or {})
        description = str(metadata.get("description") or "")
        wavelength_match = _WAVELENGTH.search(description)
        interval_seconds = float(np.median(np.diff(x)) * 60.0)
        signals.append(
            {
                "name": str(datafile.name),
                "detector": str(datafile.detector or metadata.get("device") or ""),
                "description": description,
                "wavelength_nm": float(wavelength_match.group("value")) if wavelength_match else None,
                "unit": str(metadata.get("unit") or ""),
                "point_count": int(len(x)),
                "time_start_min": float(x[0]),
                "time_end_min": float(x[-1]),
                "sampling_interval_s": interval_seconds,
                "signal_min": float(np.min(y)),
                "signal_max": float(np.max(y)),
                "time": x.tolist(),
                "signal": y.tolist(),
            }
        )
    if not signals:
        raise ValueError(f"no detector signal decoded from {dx_path}")
    return signals


def _build_injection_record(
    *,
    input_root: Path,
    dx_path: Path,
    acquisition: datetime,
    acquisition_source: str,
    decoded: Any,
    context: dict[str, Any],
) -> dict[str, Any]:
    relative = dx_path.relative_to(input_root)
    if input_root.suffix.casefold() == ".rslt" and len(relative.parts) == 1:
        batch_folder = input_root.parent.name
    else:
        batch_folder = relative.parts[0] if relative.parts else input_root.name
    result_set_folder = dx_path.parent.name
    result_set_key = _relative_text(dx_path.parent, input_root)
    raw_file_info = context["injections_by_raw_file"].get(dx_path.name, {})
    setup_info = context["sample_setups"].get(raw_file_info.get("SampleSetupId", ""), {})
    signals = _decoded_signals(decoded, dx_path)

    rx_result = _parse_optional_rx_result(dx_path.with_suffix(".rx"), context)
    peak_areas = [peak["area"] for peak in rx_result["peaks"] if peak["area"] is not None]
    peak_area_percents = [
        peak["area_percent"] for peak in rx_result["peaks"] if peak["area_percent"] is not None
    ]
    raw_metadata = dict(decoded.metadata or {})
    sample_name = str(raw_metadata.get("sample") or raw_file_info.get("SampleName") or "")
    vial_position = str(raw_metadata.get("vialpos") or raw_file_info.get("VialNumber") or "")
    acquisition_method = str(raw_metadata.get("method") or raw_file_info.get("AcqMethodName") or "")
    order = _as_int(raw_file_info.get("SampleOrderNumber"))

    return {
        "_acquisition_sort": acquisition,
        "_result_set_key": result_set_key,
        "_signals": signals,
        "_peaks": rx_result["peaks"],
        "batch_folder": batch_folder,
        "result_set_folder": result_set_folder,
        "sequence_order": order,
        "acquisition_local": acquisition.replace(tzinfo=None).isoformat(timespec="seconds"),
        "acquisition_date": acquisition.date().isoformat(),
        "acquisition_time_source": acquisition_source,
        "sample_name": sample_name,
        "vial_position": vial_position,
        "raw_file": dx_path.name,
        "injection_guid": str(raw_file_info.get("InjectionId") or ""),
        "source_relative": _relative_text(dx_path, input_root),
        "source_size_bytes": dx_path.stat().st_size,
        "source_sha256": file_sha256(dx_path),
        "acquisition_method": acquisition_method,
        "processing_method": context["processing_method"],
        "sequence_name": context.get("sequence_name", ""),
        "sequence_file": context.get("sequence_file", ""),
        "result_name": context.get("result_name", ""),
        "injection_volume_ul": setup_info.get("injection_volume_ul"),
        "instrument_modules": context["instrument_modules"],
        "signal_names": [signal["name"] for signal in signals],
        "signal_descriptions": [signal["description"] for signal in signals],
        "detectors": [signal["detector"] for signal in signals],
        "wavelengths_nm": [signal["wavelength_nm"] for signal in signals],
        "units": [signal["unit"] for signal in signals],
        "signal_point_count": sum(signal["point_count"] for signal in signals),
        "time_start_min": min(signal["time_start_min"] for signal in signals),
        "time_end_min": max(signal["time_end_min"] for signal in signals),
        "sampling_interval_s": min(signal["sampling_interval_s"] for signal in signals),
        "signal_min": min(signal["signal_min"] for signal in signals),
        "signal_max": max(signal["signal_max"] for signal in signals),
        "vendor_peak_count": len(rx_result["peaks"]),
        "vendor_peak_area_total": float(sum(peak_areas)) if peak_areas else 0.0,
        "vendor_area_percent_sum": float(sum(peak_area_percents)) if peak_area_percents else 0.0,
        "openlab_processing_state": rx_result["state"],
        "openlab_processing_warning": rx_result["warning"],
        "decode_status": "OK",
        "time_monotonic": True,
        "signal_finite": True,
    }
