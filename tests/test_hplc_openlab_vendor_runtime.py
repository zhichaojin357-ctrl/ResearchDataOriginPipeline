from __future__ import annotations

import hashlib
import json
import os
import shutil
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

from src.core import hplc_openlab_vendor as vendor


PROJECT_ROOT = Path(__file__).resolve().parents[1]
BUNDLE_ROOT = PROJECT_ROOT / "vendor" / "agilent_openlab_processing" / "2.5"


def _write_synthetic_bundle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    bundle_root = tmp_path / "bundle"
    bundle_root.mkdir()
    archive_path = bundle_root / "runtime.zip"
    files = {"Bin/bridge.exe": b"bridge", "Methods/default.amx": b"method"}
    with zipfile.ZipFile(archive_path, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    archive_sha256 = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    manifest = {
        "schema_version": "1.0",
        "archive": {
            "path": archive_path.name,
            "size_bytes": archive_path.stat().st_size,
            "sha256": archive_sha256,
        },
        "payload": {
            "file_count": len(files),
            "files": [
                {"path": name, "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                for name, data in files.items()
            ],
        },
        "entrypoints": {"bridge": "Bin/bridge.exe", "default_processing_method": "Methods/default.amx"},
    }
    manifest_path = bundle_root / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    cache_root = tmp_path / "runtime-cache"
    monkeypatch.setattr(vendor, "_BUNDLED_RUNTIME_ROOT", bundle_root)
    monkeypatch.setattr(vendor, "_BUNDLED_RUNTIME_MANIFEST", manifest_path)
    monkeypatch.setattr(vendor, "_LOCAL_RUNTIME_CACHE", cache_root)
    return {
        "archive_path": archive_path,
        "files": files,
        "manifest": manifest,
        "cache_root": cache_root,
        "runtime_root": cache_root / f"agilent_openlab_processing_2_5_{archive_sha256[:12]}",
    }


@pytest.mark.parametrize("cache_state", ["missing", "existing_unstamped", "concurrent"])
def test_bundled_runtime_is_hash_verified_once_then_reused(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cache_state: str,
) -> None:
    bundle = _write_synthetic_bundle(tmp_path, monkeypatch)
    runtime_root = bundle["runtime_root"]
    manifest = bundle["manifest"]
    if cache_state == "existing_unstamped":
        runtime_root.mkdir(parents=True)
        vendor._extract_bundled_runtime(bundle["archive_path"], runtime_root, manifest)
    elif cache_state == "concurrent":
        def concurrent_replace(staging: Path, destination: Path) -> None:
            shutil.copytree(staging, destination)
            # What Windows raises when the destination directory already exists.
            raise PermissionError(5, "Access is denied", str(destination))

        monkeypatch.setattr(vendor.os, "replace", concurrent_replace)

    with patch.object(vendor, "_validate_extracted_runtime", wraps=vendor._validate_extracted_runtime) as validate:
        assets = vendor.resolve_bundled_openlab_vendor_assets()

    # Extraction hash-verifies every member itself; only a cache that was
    # never stamped needs the separate full validation.
    assert validate.call_count == (1 if cache_state == "existing_unstamped" else 0)
    assert assets.bridge_exe.read_bytes() == bundle["files"]["Bin/bridge.exe"]
    assert assets.processing_method.read_bytes() == bundle["files"]["Methods/default.amx"]
    assert json.loads((runtime_root / ".bundle_manifest.json").read_text(encoding="utf-8")) == manifest
    assert (runtime_root / vendor._RUNTIME_CACHE_STAMP).is_file()
    assert not list(bundle["cache_root"].glob(".agilent-openlab-extract-*"))

    # A stamped, unchanged cache is reused without hashing anything.
    with patch.object(vendor, "file_sha256", side_effect=AssertionError("hashed on a cache hit")):
        again = vendor.resolve_bundled_openlab_vendor_assets()
    assert again.runtime_root == assets.runtime_root

    # Any change to the cache falls back to the full SHA-256 validation.
    assets.bridge_exe.write_bytes(b"broken")
    with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
        vendor.resolve_bundled_openlab_vendor_assets()


def test_extracted_runtime_is_used_without_the_archive(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle = _write_synthetic_bundle(tmp_path, monkeypatch)
    first = vendor.resolve_bundled_openlab_vendor_assets()
    bundle["archive_path"].unlink()

    second = vendor.resolve_bundled_openlab_vendor_assets()

    assert second.runtime_root == first.runtime_root
    assert second.bridge_exe.read_bytes() == bundle["files"]["Bin/bridge.exe"]


@pytest.mark.parametrize("change", ["extra_file", "missing_file", "touched_file"])
def test_runtime_cache_stamp_detects_structural_changes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    bundle = _write_synthetic_bundle(tmp_path, monkeypatch)
    assets = vendor.resolve_bundled_openlab_vendor_assets()
    runtime_root = bundle["runtime_root"]
    expected: str | None
    if change == "extra_file":
        (runtime_root / "Bin" / "injected.dll").write_bytes(b"x")
        expected = "Unexpected file"
    elif change == "missing_file":
        assets.processing_method.unlink()
        expected = "incomplete"
    else:
        stat_result = assets.bridge_exe.stat()
        os.utime(assets.bridge_exe, ns=(stat_result.st_atime_ns, stat_result.st_mtime_ns + 1_000_000_000))
        expected = None

    assert not vendor._runtime_cache_stamp_matches(runtime_root, bundle["manifest"])
    if expected is None:
        # Same bytes, new mtime: full validation passes and refreshes the stamp.
        vendor.resolve_bundled_openlab_vendor_assets()
        assert vendor._runtime_cache_stamp_matches(runtime_root, bundle["manifest"])
    else:
        with pytest.raises(RuntimeError, match=expected):
            vendor.resolve_bundled_openlab_vendor_assets()


def test_bundled_openlab_archive_matches_per_file_manifest() -> None:
    manifest = json.loads((BUNDLE_ROOT / "manifest.json").read_text(encoding="utf-8"))
    archive = BUNDLE_ROOT / manifest["archive"]["path"]

    assert archive.stat().st_size == manifest["archive"]["size_bytes"]
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == manifest["archive"]["sha256"]
    records = {item["path"]: item for item in manifest["payload"]["files"]}
    assert len(records) == manifest["payload"]["file_count"] == 390
    assert manifest["entrypoints"]["bridge"] in records
    assert manifest["entrypoints"]["processing_server"] in records
    assert manifest["entrypoints"]["default_processing_method"] in records
    assert "Bin/OpenLabIntegratorProbe.exe" not in records
    assert "Bin/OpenLabServicesHarness.exe" not in records


def test_bundled_openlab_archive_members_match_manifest() -> None:
    manifest = json.loads((BUNDLE_ROOT / "manifest.json").read_text(encoding="utf-8"))
    records = {item["path"]: int(item["size_bytes"]) for item in manifest["payload"]["files"]}
    with zipfile.ZipFile(BUNDLE_ROOT / manifest["archive"]["path"]) as archive:
        members = {item.filename: item.file_size for item in archive.infolist() if not item.is_dir()}

    assert members == records


def test_bundled_openlab_runtime_extracts_to_hash_keyed_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(vendor, "_LOCAL_RUNTIME_CACHE", tmp_path / "runtime-cache")

    assets = vendor.resolve_bundled_openlab_vendor_assets()

    assert assets.runtime_root.parent == (tmp_path / "runtime-cache").resolve()
    assert assets.runtime_root.name.endswith(assets.archive_sha256[:12])
    assert assets.bridge_exe.is_file()
    assert assets.processing_method.is_file()
    assert (assets.runtime_bin / "Agilent.Chromatography.DataAnalysis.Processing.ProcessingServer.exe").is_file()
    assert assets.manifest["bundled_archive_validation"]["bridge_report_success"] is True
    assert vendor._runtime_cache_stamp_matches(assets.runtime_root, assets.manifest)


@pytest.mark.parametrize("unsafe_path", ["../outside.dll", r"..\outside.dll", "C:outside.dll"])
def test_bundled_runtime_manifest_rejects_path_traversal(unsafe_path: str) -> None:
    manifest = {
        "payload": {
            "file_count": 1,
            "files": [
                {
                    "path": unsafe_path,
                    "size_bytes": 1,
                    "sha256": "0" * 64,
                }
            ],
        }
    }

    with pytest.raises(RuntimeError, match="Unsafe path"):
        vendor._runtime_records(manifest)


def test_failed_cache_publish_is_raised_when_no_other_caller_created_the_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle = _write_synthetic_bundle(tmp_path, monkeypatch)

    def failing_replace(_staging: Path, destination: Path) -> None:
        raise PermissionError(5, "Access is denied", str(destination))

    monkeypatch.setattr(vendor.os, "replace", failing_replace)
    with pytest.raises(PermissionError):
        vendor.resolve_bundled_openlab_vendor_assets()
    assert not bundle["runtime_root"].exists()
    assert not list(bundle["cache_root"].glob(".agilent-openlab-extract-*"))


def test_bundled_runtime_file_with_forged_size_and_mtime_is_refused_before_it_runs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle = _write_synthetic_bundle(tmp_path, monkeypatch)
    assets = vendor.resolve_bundled_openlab_vendor_assets()
    hashed = {
        assets.bridge_exe: hashlib.sha256(bundle["files"]["Bin/bridge.exe"]).hexdigest(),
        assets.processing_method: hashlib.sha256(bundle["files"]["Methods/default.amx"]).hexdigest(),
    }
    vendor._verify_bundled_runtime_hashes(assets.runtime_bin, hashed)

    # Same length and the original mtime: the cache stamp still matches ...
    before = assets.bridge_exe.stat()
    assets.bridge_exe.write_bytes(b"BRIDGE")
    os.utime(assets.bridge_exe, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert vendor._runtime_cache_stamp_matches(bundle["runtime_root"], bundle["manifest"])

    # ... but the hash the run records is compared with the manifest first.
    forged = {**hashed, assets.bridge_exe: hashlib.sha256(b"BRIDGE").hexdigest()}
    with pytest.raises(RuntimeError, match="does not match its manifest: Bin/bridge.exe"):
        vendor._verify_bundled_runtime_hashes(assets.runtime_bin, forged)

    # A runtime outside the bundled cache is an explicit override and is only recorded.
    vendor._verify_bundled_runtime_hashes(tmp_path / "custom" / "Bin", forged)
