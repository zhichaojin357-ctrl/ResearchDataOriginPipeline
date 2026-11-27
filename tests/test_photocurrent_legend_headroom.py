from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.core.template_format.axis_ranges import (
    _apply_embedded_snapshot_data_axis_range,
    _photocurrent_y_bounds,
)
from src.core.template_product_common import ProductContext, TargetPairing


class _FakePhotocurrentAxisOps:
    def __init__(self) -> None:
        self.commands: list[str] = []
        self.axis_calls: list[dict[str, float | None]] = []

    def set_axis_range(
        self,
        _graph_name: str,
        *,
        x_min: float | None = None,
        x_max: float | None = None,
        y_min: float | None = None,
        y_max: float | None = None,
    ) -> SimpleNamespace:
        self.axis_calls.append(
            {"x_min": x_min, "x_max": x_max, "y_min": y_min, "y_max": y_max}
        )
        return SimpleNamespace(ok=True, message="ok")

    def run_labtalk(self, command: str) -> SimpleNamespace:
        self.commands.append(command)
        return SimpleNamespace(ok=True, message="ok")


def _realistic_photocurrent_snapshots() -> tuple[dict[str, object], dict[str, object]]:
    style_snapshot: dict[str, object] = {
        "status": "extracted",
        "layout_values": {
            "layer.x.from": 20.0,
            "layer.x.to": 250.0,
            "layer.y.from": -1e-8,
            "layer.y.to": 2e-7,
        },
        "audit_numeric_values": {"legend.show": 1.0},
    }
    data_snapshot: dict[str, object] = {
        "status": "ready",
        "plots": [
            {"x_values": [0.1, 100.0, 260.0], "y_values": [-7.3e-10, 5.8e-8, 2.0e-8]},
            {"x_values": [0.1, 100.0, 260.0], "y_values": [-1.1e-9, 5.3e-8, 1.5e-8]},
            {"x_values": [-19.5, 100.0, 240.2], "y_values": [-7.6e-8, 1.3658e-7, 4.0e-8]},
        ],
    }
    return style_snapshot, data_snapshot


def _photocurrent_product(tmp_path: Path, series_count: int, *, match_ref: bool = False) -> ProductContext:
    processed = tmp_path / "photocurrent.csv"
    headers: list[str] = []
    cols: list[list[float]] = []
    if match_ref:
        ref = _realistic_photocurrent_snapshots()[1]["plots"]
        for i, pl in enumerate(ref, start=1):
            headers.extend([f"S{i}_time_s", f"S{i}_current_a"])
            cols.append(list(pl["x_values"]))  # type: ignore[index]
            cols.append(list(pl["y_values"]))  # type: ignore[index]
    else:
        for i in range(1, series_count + 1):
            headers.extend([f"S{i}_time_s", f"S{i}_current_a"])
            cols.append([0.1, 120.0, 260.0])
            cols.append([-5.452e-8, 1.36e-7 if i == 3 else 8.074e-8, 1.0e-8])
    rows = [[cols[c][r] for c in range(len(headers))] for r in range(len(cols[0]))]
    processed.write_text(
        ",".join(headers) + "\n" + "\n".join(",".join(str(v) for v in row) for row in rows) + "\n",
        encoding="utf-8",
    )
    dummy = tmp_path / "dummy"
    pairing = TargetPairing(
        product_key="photocurrent",
        data_type="photocurrent",
        xps_subtype="",
        data_root_label="project_data",
        data_paths=[],
        opju_root_label="origin_manual_save",
        reference_opju=dummy,
    )
    return ProductContext(
        product_key="photocurrent",
        slug="pc_test",
        pairing=pairing,
        type_root=tmp_path,
        processed_data=processed,
        input_copies=[],
        reference_opju_copy=dummy,
        reference_preview_png=tmp_path / "ref.png",
        origin_file=tmp_path / "out.opju",
        figure_tif=tmp_path / "out.tif",
        preview_png=tmp_path / "out.png",
        x_label="Time (s)",
        y_label="Photocurrent (µA)",
        graph_title="Photocurrent",
        legend_entries=[f"Sample-{i}" for i in range(1, series_count + 1)],
    )


def test_photocurrent_same_data_preserves_exact_template_bounds(tmp_path: Path) -> None:
    style_snap, data_snap = _realistic_photocurrent_snapshots()
    product = _photocurrent_product(tmp_path, 3, match_ref=True)
    ops = _FakePhotocurrentAxisOps()

    result = _apply_embedded_snapshot_data_axis_range(
        ops,
        "Graph2",
        product,
        reference_style_snapshot=style_snap,
        reference_data_snapshot=data_snap,
    )

    assert result["applied"] is True
    assert result["decision"] == "template_preserved"
    assert result["range_changed"] is False
    assert result["y_min"] == pytest.approx(-1e-8)
    assert result["y_max"] == pytest.approx(2e-7)
    assert ops.axis_calls == []
    assert ops.commands == []


def test_photocurrent_changed_data_reserves_exemplar_top_headroom_and_sets_page_attach(
    tmp_path: Path,
) -> None:
    style_snap, data_snap = _realistic_photocurrent_snapshots()
    product = _photocurrent_product(tmp_path, 3)
    ops = _FakePhotocurrentAxisOps()

    result = _apply_embedded_snapshot_data_axis_range(
        ops,
        "Graph2",
        product,
        reference_style_snapshot=style_snap,
        reference_data_snapshot=data_snap,
    )

    assert result["applied"] is True
    assert result["decision"] == "adaptive_xy"
    y_min = float(result["y_min"])
    y_max = float(result["y_max"])
    src_y_max = float(result["source_y_max"])
    top_headroom = (y_max - src_y_max) / (y_max - y_min)
    assert top_headroom == pytest.approx(0.32, abs=1e-6)
    assert ops.commands
    assert "xb.x=(layer.x.from+layer.x.to)/2; xb.attach=1;" in ops.commands[-1]
    assert "yl.y=(layer.y.from+layer.y.to)/2; yl.attach=1;" in ops.commands[-1]


def test_photocurrent_headroom_scales_with_extra_curves_and_caps_at_55_percent() -> None:
    ref_series = [
        ([0.1, 260.0], [-7.6e-8, 1.3658e-7]),
        ([0.1, 260.0], [-1e-9, 5e-8]),
        ([0.1, 260.0], [-1e-9, 5e-8]),
    ]
    y_from_4, y_to_4 = _photocurrent_y_bounds(
        -5e-8,
        1.5e-7,
        template_y_from=-1e-8,
        template_y_to=2e-7,
        reference_series=ref_series,
        current_series_count=4,
    )
    assert (y_to_4 - 1.5e-7) / (y_to_4 - y_from_4) == pytest.approx(0.40, abs=1e-6)

    y_from_8, y_to_8 = _photocurrent_y_bounds(
        -5e-8,
        1.5e-7,
        template_y_from=-1e-8,
        template_y_to=2e-7,
        reference_series=ref_series,
        current_series_count=8,
    )
    assert (y_to_8 - 1.5e-7) / (y_to_8 - y_from_8) == pytest.approx(0.55, abs=1e-6)
