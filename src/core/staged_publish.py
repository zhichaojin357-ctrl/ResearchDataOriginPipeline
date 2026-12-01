"""Shared transactional install of staged files into an output root.

Used by the JEOL EPR and EPR overlay exporters.  Staged files are moved into
their final locations with ``replace``; pre-existing targets are first moved
into ``<stage_root>/rollback`` so that any failure can remove what was
installed and restore the previous outputs.
"""

from __future__ import annotations

import os
import sys
import warnings
from collections.abc import Callable
from pathlib import Path

from src.core.file_utils import (
    apply_safe_owned_directory_removal,
    ensure_safe_output_file_target,
    lexical_absolute_path,
    plan_safe_owned_directory_removal,
)

ReplaceFn = Callable[[Path, Path], None]


def commit_staged_files(
    mappings: tuple[tuple[Path, Path], ...],
    *,
    label: str,
    rollback_error: type[Exception],
    replace: ReplaceFn,
    output_root: Path,
    stage_root: Path,
    force: bool,
    deletion_targets: tuple[Path, ...] = (),
    replace_existing_targets: tuple[Path, ...] = (),
    require_distinct: bool = False,
) -> None:
    """Install ``(staged, final)`` file pairs with rollback on failure.

    ``label`` prefixes every message (for example ``"JEOL package"``).
    ``deletion_targets`` are existing files moved to the rollback area without
    a replacement.  ``replace_existing_targets`` may pre-exist even without
    ``force``.  ``replace`` performs each move so callers keep their own
    patchable seam.  On an incomplete rollback ``rollback_error`` is raised and
    the stage is kept; otherwise a ``RuntimeError`` reports the restore.
    """

    replace_keys = {
        lexical_absolute_path(path) for path in replace_existing_targets
    }
    final_targets = tuple(
        ensure_safe_output_file_target(path, output_root=output_root)
        for _staged, path in mappings
    )
    safe_deletions = tuple(
        ensure_safe_output_file_target(path, output_root=output_root)
        for path in deletion_targets
    )
    all_targets = (*final_targets, *safe_deletions)
    if require_distinct and len(set(all_targets)) != len(all_targets):
        raise ValueError(f"{label} commit targets must be distinct")
    existing = [
        path for path in all_targets if os.path.lexists(os.fspath(path))
    ]
    directories = [path for path in existing if path.is_dir()]
    if directories:
        raise IsADirectoryError(
            f"{label} file target became a directory before commit: "
            + ", ".join(str(path) for path in directories)
        )
    disallowed_existing = [
        path
        for path in existing
        if not force and lexical_absolute_path(path) not in replace_keys
    ]
    if disallowed_existing:
        raise FileExistsError(
            f"{label} targets appeared before commit; rerun with force=True: "
            + ", ".join(str(path) for path in disallowed_existing)
        )
    for staged, _final in mappings:
        safe_staged = ensure_safe_output_file_target(
            staged,
            output_root=stage_root,
        )
        if not safe_staged.is_file() or safe_staged.stat().st_size <= 0:
            raise RuntimeError(
                f"Staged {label} file changed before commit: {safe_staged}"
            )

    backup_root = ensure_safe_output_file_target(
        stage_root / "rollback",
        output_root=stage_root,
    )
    backups: list[tuple[Path, Path]] = []
    installed: list[Path] = []
    try:
        for final_path in all_targets:
            if not os.path.lexists(os.fspath(final_path)):
                continue
            backup = ensure_safe_output_file_target(
                backup_root / final_path.relative_to(output_root),
                output_root=stage_root,
            )
            backup.parent.mkdir(parents=True, exist_ok=True)
            replace(final_path, backup)
            backups.append((backup, final_path))
        for (staged, _original_final), final_path in zip(
            mappings,
            final_targets,
            strict=True,
        ):
            if os.path.lexists(os.fspath(final_path)):
                raise RuntimeError(
                    f"{label} target changed during commit: {final_path}"
                )
            final_path.parent.mkdir(parents=True, exist_ok=True)
            replace(staged, final_path)
            installed.append(final_path)
    except Exception as exc:
        rollback_errors: list[str] = []
        for final_path in reversed(installed):
            try:
                safe_path = ensure_safe_output_file_target(
                    final_path,
                    output_root=output_root,
                )
                if not safe_path.is_file():
                    raise RuntimeError("installed target is not a regular file")
                safe_path.unlink()
            except Exception as rollback_exc:
                rollback_errors.append(f"remove {final_path}: {rollback_exc}")
        for backup, final_path in reversed(backups):
            try:
                if os.path.lexists(os.fspath(final_path)):
                    raise RuntimeError(
                        "unexpected target appeared before rollback restoration"
                    )
                final_path.parent.mkdir(parents=True, exist_ok=True)
                replace(backup, final_path)
            except Exception as rollback_exc:
                rollback_errors.append(f"restore {final_path}: {rollback_exc}")
        if rollback_errors:
            raise rollback_error(
                f"{label} commit failed and rollback was incomplete; "
                f"recovery files remain under {stage_root}: "
                + "; ".join(rollback_errors)
            ) from exc
        raise RuntimeError(
            f"{label} commit failed; previous outputs were restored: {exc}"
        ) from exc


def remove_safe_owned_tree(path: Path, *, output_root: Path) -> None:
    """Remove a task-owned staging directory after the safety plan passes."""

    if not os.path.lexists(os.fspath(path)):
        return
    plan = plan_safe_owned_directory_removal(path, output_root=output_root)
    apply_safe_owned_directory_removal(plan, output_root=output_root)


def remove_safe_owned_tree_best_effort(
    path: Path,
    *,
    output_root: Path,
    label: str,
    committed: bool | None = None,
) -> None:
    """Like :func:`remove_safe_owned_tree` but only warns on failure."""

    is_committed = (sys.exc_info()[0] is None) if committed is None else bool(committed)
    try:
        remove_safe_owned_tree(path, output_root=output_root)
    except Exception as exc:
        prefix = (
            f"{label} outputs were committed"
            if is_committed
            else f"{label} staging cleanup failed"
        )
        warnings.warn(
            f"{prefix}, but the task-owned staging "
            f"directory could not be removed safely: {path}: {exc}",
            RuntimeWarning,
            stacklevel=3,
        )
