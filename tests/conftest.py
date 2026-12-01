from __future__ import annotations

import functools
import os
import sys
import tempfile
from importlib.abc import MetaPathFinder
from pathlib import Path

import pytest


def _origin_disabled_for_tests() -> bool:
    return (
        os.environ.get("RESEARCHDATAORIGINPIPELINE_DISABLE_ORIGIN") == "1"
        or os.environ.get("GROUPMEETINGAUTOPPT_DISABLE_ORIGIN") == "1"
    )


class _OriginProTestGuardFinder(MetaPathFinder):
    """Fail closed if a test attempts to import real originpro while disabled."""

    def find_spec(self, fullname: str, path=None, target=None):
        if (
            (fullname == "originpro" or fullname.startswith("originpro."))
            and _origin_disabled_for_tests()
        ):
            raise RuntimeError(
                "Test attempted to import real originpro while Origin is disabled for tests."
            )
        return None


def _install_origin_test_guardrails() -> None:
    if not any(isinstance(finder, _OriginProTestGuardFinder) for finder in sys.meta_path):
        sys.meta_path.insert(0, _OriginProTestGuardFinder())
    try:
        import win32com.client as win32_client
    except ImportError:
        return
    for attr in ("Dispatch", "DispatchEx"):
        original = getattr(win32_client, attr, None)
        if original is None or getattr(original, "_rdop_origin_guard", False):
            continue

        @functools.wraps(original)
        def _guarded_dispatch(dispatch_name, *args, _orig=original, _attr=attr, **kwargs):
            if _origin_disabled_for_tests() and "origin" in str(dispatch_name).casefold():
                raise RuntimeError(
                    f"Test attempted to launch real Origin COM via win32com.client.{_attr}({dispatch_name!r}) "
                    "while Origin is disabled for tests."
                )
            return _orig(dispatch_name, *args, **kwargs)

        _guarded_dispatch._rdop_origin_guard = True  # type: ignore[attr-defined]
        setattr(win32_client, attr, _guarded_dispatch)


def pytest_configure() -> None:
    os.environ.setdefault("RESEARCHDATAORIGINPIPELINE_DISABLE_ORIGIN", "1")
    os.environ.setdefault("GROUPMEETINGAUTOPPT_DISABLE_ORIGIN", "1")
    _install_origin_test_guardrails()


@pytest.fixture
def project_root() -> Path:
    return Path(__file__).resolve().parents[1]


@pytest.fixture
def tmp_path(tmp_path: Path) -> Path:
    # Production outputs are siblings of the project. Keep that sibling inside
    # this test's directory instead of sharing the pytest session's output root.
    project = tmp_path / "work"
    project.mkdir()
    return project


@pytest.fixture(autouse=True)
def isolate_external_output_roots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    temporary_root = tmp_path.parent / "temp"
    temporary_root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temporary_root))
    for name in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.setenv(name, str(temporary_root))


@pytest.fixture(autouse=True)
def fake_origin_pids_are_com_started(monkeypatch: pytest.MonkeyPatch):
    # Tests stand in fake Origin PIDs; treat each as a COM-started Origin
    # unless a test says otherwise.
    from src.origin import operations

    monkeypatch.setattr(operations, "origin_launch_kind", lambda _pid: "automation")
