from __future__ import annotations

from pathlib import Path

import pytest

from src.adapters import nmr_adapter
from src.core.readiness import _auto_queue_status
from src.core.style_assets.models import _manifest_snapshot_counts


def test_malformed_peaklist_reports_parse_error(tmp_path: Path) -> None:
    peaklist = tmp_path / "peaklist.xml"
    peaklist.write_text("<peaklist><peak ppm=", encoding="utf-8")
    result = nmr_adapter.process_or_analyze(peaklist)
    assert result["peaklist_entries"] == 0
    assert result["peaklist_error"]


def test_corrupt_style_snapshot_is_not_registered_as_one_by_one(tmp_path: Path) -> None:
    assert _manifest_snapshot_counts(None) == (1, 1)
    assert _manifest_snapshot_counts(tmp_path / "missing.json") == (1, 1)
    corrupt = tmp_path / "snapshot.json"
    corrupt.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError, match="Unreadable style snapshot"):
        _manifest_snapshot_counts(corrupt)


def test_auto_queue_status_reports_non_object_json(tmp_path: Path) -> None:
    plan = tmp_path / "plan.json"
    queue = tmp_path / "queue.json"
    plan.write_text("[]", encoding="utf-8")
    queue.write_text("{}", encoding="utf-8")
    ok, message = _auto_queue_status(plan, queue)
    assert not ok
    assert "expected a JSON object" in message
