from __future__ import annotations

import os
import warnings
from pathlib import Path

import pytest

from src.core.staged_publish import (
    commit_staged_files,
    remove_safe_owned_tree,
    remove_safe_owned_tree_best_effort,
)


class _RollbackError(RuntimeError):
    pass


def _layout(tmp_path: Path, names: tuple[str, ...]):
    output_root = tmp_path / "out"
    stage_root = output_root / ".stage"
    mappings = []
    for name in names:
        staged = stage_root / "payload" / name
        staged.parent.mkdir(parents=True, exist_ok=True)
        staged.write_bytes(f"new {name}\n".encode())
        mappings.append((staged, output_root / name))
    return output_root, stage_root, tuple(mappings)


def _commit(mappings, output_root, stage_root, *, replace=os.replace, **kwargs):
    commit_staged_files(
        mappings,
        label="Test package",
        rollback_error=_RollbackError,
        replace=replace,
        output_root=output_root,
        stage_root=stage_root,
        **kwargs,
    )


def test_commit_installs_new_files(tmp_path: Path) -> None:
    output_root, stage_root, mappings = _layout(tmp_path, ("a.txt", "sub/b.txt"))

    _commit(mappings, output_root, stage_root, force=False)

    assert (output_root / "a.txt").read_bytes() == b"new a.txt\n"
    assert (output_root / "sub" / "b.txt").read_bytes() == b"new sub/b.txt\n"


def test_force_replaces_existing_and_keeps_backup_in_stage(tmp_path: Path) -> None:
    output_root, stage_root, mappings = _layout(tmp_path, ("a.txt",))
    output_root.mkdir(exist_ok=True)
    (output_root / "a.txt").write_bytes(b"old\n")

    _commit(mappings, output_root, stage_root, force=True)

    assert (output_root / "a.txt").read_bytes() == b"new a.txt\n"
    assert (stage_root / "rollback" / "a.txt").read_bytes() == b"old\n"


def test_existing_target_without_force_raises_file_exists(tmp_path: Path) -> None:
    output_root, stage_root, mappings = _layout(tmp_path, ("a.txt",))
    (output_root / "a.txt").write_bytes(b"old\n")

    with pytest.raises(
        FileExistsError,
        match="Test package targets appeared before commit; rerun with force=True",
    ):
        _commit(mappings, output_root, stage_root, force=False)

    assert (output_root / "a.txt").read_bytes() == b"old\n"
    assert mappings[0][0].exists()


def test_replace_existing_targets_allowed_without_force(tmp_path: Path) -> None:
    output_root, stage_root, mappings = _layout(tmp_path, ("a.txt",))
    (output_root / "a.txt").write_bytes(b"old\n")

    _commit(
        mappings,
        output_root,
        stage_root,
        force=False,
        replace_existing_targets=(output_root / "a.txt",),
    )

    assert (output_root / "a.txt").read_bytes() == b"new a.txt\n"


def test_target_turned_into_directory_raises(tmp_path: Path) -> None:
    output_root, stage_root, mappings = _layout(tmp_path, ("a.txt",))
    (output_root / "a.txt").mkdir()

    with pytest.raises(
        IsADirectoryError,
        match="Test package file target became a directory before commit",
    ):
        _commit(mappings, output_root, stage_root, force=True)


def test_emptied_staged_file_is_rejected(tmp_path: Path) -> None:
    output_root, stage_root, mappings = _layout(tmp_path, ("a.txt",))
    mappings[0][0].write_bytes(b"")

    with pytest.raises(RuntimeError, match="Staged Test package file changed before commit"):
        _commit(mappings, output_root, stage_root, force=False)


def test_distinct_targets_only_checked_when_requested(tmp_path: Path) -> None:
    output_root, stage_root, mappings = _layout(tmp_path, ("a.txt",))
    final = mappings[0][1]

    with pytest.raises(ValueError, match="Test package commit targets must be distinct"):
        _commit(
            mappings,
            output_root,
            stage_root,
            force=True,
            deletion_targets=(final,),
            require_distinct=True,
        )


def test_midway_install_failure_removes_installed_and_restores_backups(
    tmp_path: Path,
) -> None:
    output_root, stage_root, mappings = _layout(tmp_path, ("a.txt", "b.txt", "c.txt"))
    (output_root / "a.txt").write_bytes(b"old a\n")
    (output_root / "b.txt").write_bytes(b"old b\n")
    staged_paths = {staged for staged, _final in mappings}
    installs = 0

    def fail_third_install(source: Path, target: Path) -> None:
        nonlocal installs
        if source in staged_paths:
            installs += 1
            if installs == 3:
                raise OSError("injected install failure")
        os.replace(source, target)

    with pytest.raises(RuntimeError, match="previous outputs were restored") as info:
        _commit(mappings, output_root, stage_root, replace=fail_third_install, force=True)

    assert not isinstance(info.value, _RollbackError)
    assert (output_root / "a.txt").read_bytes() == b"old a\n"
    assert (output_root / "b.txt").read_bytes() == b"old b\n"
    assert not (output_root / "c.txt").exists()


def test_restore_failure_raises_module_rollback_error(tmp_path: Path) -> None:
    output_root, stage_root, mappings = _layout(tmp_path, ("a.txt", "b.txt"))
    (output_root / "a.txt").write_bytes(b"old a\n")
    staged_paths = {staged for staged, _final in mappings}
    installs = 0

    def fail_install_and_restore(source: Path, target: Path) -> None:
        nonlocal installs
        if source in staged_paths:
            installs += 1
            if installs == 2:
                raise OSError("injected install failure")
        elif source.is_relative_to(stage_root / "rollback"):
            raise OSError("injected restore failure")
        os.replace(source, target)

    with pytest.raises(_RollbackError, match="rollback was incomplete") as info:
        _commit(
            mappings,
            output_root,
            stage_root,
            replace=fail_install_and_restore,
            force=True,
        )

    assert str(stage_root) in str(info.value)
    assert (stage_root / "rollback" / "a.txt").read_bytes() == b"old a\n"


def test_deletion_target_is_removed_and_restored_on_failure(tmp_path: Path) -> None:
    output_root, stage_root, mappings = _layout(tmp_path, ("a.txt",))
    doomed = output_root / "job.ogs"
    doomed.write_bytes(b"old job\n")

    _commit(mappings, output_root, stage_root, force=True, deletion_targets=(doomed,))
    assert not doomed.exists()
    assert (stage_root / "rollback" / "job.ogs").read_bytes() == b"old job\n"

    output_root2, stage_root2, mappings2 = _layout(tmp_path / "second", ("a.txt",))
    doomed2 = output_root2 / "job.ogs"
    doomed2.write_bytes(b"old job\n")
    staged2 = mappings2[0][0]

    def fail_install(source: Path, target: Path) -> None:
        if source == staged2:
            raise OSError("injected install failure")
        os.replace(source, target)

    with pytest.raises(RuntimeError, match="previous outputs were restored"):
        _commit(
            mappings2,
            output_root2,
            stage_root2,
            replace=fail_install,
            force=True,
            deletion_targets=(doomed2,),
        )
    assert doomed2.read_bytes() == b"old job\n"
    assert not (output_root2 / "a.txt").exists()


def test_remove_safe_owned_tree_removes_stage_and_tolerates_missing(tmp_path: Path) -> None:
    output_root = tmp_path / "out"
    stage = output_root / ".stage"
    (stage / "payload").mkdir(parents=True)
    (stage / "payload" / "x.txt").write_text("x", encoding="utf-8")

    remove_safe_owned_tree(stage, output_root=output_root)
    remove_safe_owned_tree(stage, output_root=output_root)

    assert not stage.exists()


def test_best_effort_removal_warns_instead_of_raising(tmp_path: Path) -> None:
    output_root = tmp_path / "out"
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    output_root.mkdir()

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        remove_safe_owned_tree_best_effort(
            outside,
            output_root=output_root,
            label="Test",
        )

    assert any(
        issubclass(item.category, RuntimeWarning)
        and "Test outputs were committed" in str(item.message)
        for item in caught
    )
    assert outside.exists()
