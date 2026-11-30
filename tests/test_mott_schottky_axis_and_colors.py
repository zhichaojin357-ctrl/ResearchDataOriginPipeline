from __future__ import annotations

import csv
from pathlib import Path
from types import SimpleNamespace

from src.core.template_format import axis_ranges, conformance
from src.core.template_format.legends_styles import _with_distinct_extra_series_colors

REFERENCE_STYLE = {
    "layout_values": {"layer.x.from": -1.2, "layer.x.to": 0.78, "layer.y.from": 0.0, "layer.y.to": 2.7e9},
}


class FakeOperations:
    def __init__(self) -> None:
        self.ranges: list[dict[str, float | None]] = []
        self.labtalk: list[str] = []

    def set_axis_range(self, graph_name, x_min=None, x_max=None, y_min=None, y_max=None):
        self.ranges.append({"x_min": x_min, "x_max": x_max, "y_min": y_min, "y_max": y_max})
        return SimpleNamespace(ok=True)

    def run_labtalk(self, command: str):
        self.labtalk.append(command)
        return SimpleNamespace(ok=True)


def _product(tmp_path: Path, series: dict[str, list[tuple[float, float]]]) -> SimpleNamespace:
    path = tmp_path / "mott.csv"
    potentials = [x for x, _y in next(iter(series.values()))]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["potential_v", *[f"{name}_one_over_c_squared" for name in series]])
        for index, potential in enumerate(potentials):
            writer.writerow([potential, *[values[index][1] for values in series.values()]])
    return SimpleNamespace(product_key="Mott-Schottky", processed_data=path, data_paths=[], legend_entries=[])


def test_visible_data_inside_the_reviewed_axes_keep_them(tmp_path: Path) -> None:
    product = _product(tmp_path, {"1500": [(-0.25, 9.9e9), (0.0, 1.4e9), (0.75, 1.5e9)]})
    operations = FakeOperations()
    policy = axis_ranges._apply_embedded_snapshot_data_axis_range(
        operations, "Graph1", product, reference_style_snapshot=REFERENCE_STYLE,
    )
    # The -0.25 V row is masked by the reviewed display policy and does not count.
    assert policy["decision"] == "template_preserved"
    assert policy["range_changed"] is False
    assert operations.ranges == []


def test_visible_data_above_the_reviewed_axis_widen_only_y(tmp_path: Path) -> None:
    product = _product(
        tmp_path,
        {"1000": [(0.0, 4.9e10), (0.75, 4.8e10)], "1500": [(0.0, 1.4e9), (0.75, 1.5e9)]},
    )
    operations = FakeOperations()
    policy = axis_ranges._apply_embedded_snapshot_data_axis_range(
        operations, "Graph1", product, reference_style_snapshot=REFERENCE_STYLE,
    )
    assert policy["decision"] == "adaptive_y"
    assert policy["y_max"] > 4.9e10
    assert policy["x_min"] == -1.2 and policy["x_max"] == 0.78
    assert operations.ranges[0]["x_min"] is None and operations.ranges[0]["y_min"] == 0.0
    assert operations.labtalk[0].endswith("xb.attach=0;")
    assert "layer.y.inc=10000000000;" in operations.labtalk[1]
    assert "yl.attach=1;" in operations.labtalk[1]
    reference = conformance._verified_otpu_conformance_reference(
        "Mott-Schottky",
        REFERENCE_STYLE,
        {"layout_values": {"layer.y.to": policy["y_max"]}},
        data_range_changed=True,
    )
    assert reference["layout_values"]["layer.y.to"] == policy["y_max"]


def test_nice_axis_increment_steps() -> None:
    assert axis_ranges._nice_axis_increment(5.3e10) == 1e10
    assert axis_ranges._nice_axis_increment(30.0) == 5.0
    assert axis_ranges._nice_axis_increment(0.9) == 0.2


def test_series_past_the_reference_get_new_colours() -> None:
    reference = {"plots": [{"style": {"color": float(0x01000000 + index), "symbol_shape": 20.0}} for index in range(5)]}
    extended = _with_distinct_extra_series_colors(reference, 7)
    colours = [plot["style"]["color"] for plot in extended["plots"]]
    assert colours[:5] == [plot["style"]["color"] for plot in reference["plots"]]
    assert len(set(colours)) == 7
    assert all(plot["style"]["symbol_shape"] == 20.0 for plot in extended["plots"])
    assert _with_distinct_extra_series_colors(reference, 5) is reference


def test_mott_legend_position_follows_the_native_layout() -> None:
    reference = {"layout_values": {"legend.x": -0.60, "legend.y": 17.8e8, "layer.y.to": 2.7e9}}
    product = {"layout_values": {"legend.x": -0.90, "legend.y": 22.5e8, "layer.y.to": 2.7e9}}
    adjusted = conformance._verified_otpu_conformance_reference("Mott-Schottky", reference, product)
    assert adjusted["layout_values"] == {"legend.x": -0.90, "legend.y": 22.5e8, "layer.y.to": 2.7e9}


def test_x_title_keeps_its_reviewed_attachment_and_stays_on_the_page(tmp_path: Path) -> None:
    product = _product(tmp_path, {"1500": [(0.0, 1.4e9), (1.5, 1.5e9)]})
    operations = FakeOperations()
    policy = axis_ranges._apply_embedded_snapshot_data_axis_range(
        operations, "Graph1", product, reference_style_snapshot=REFERENCE_STYLE,
    )
    assert policy["decision"] == "adaptive_x"
    # The X title is pinned to the layer frame before the range changes and is not
    # moved to page attachment (Origin draws it below the page edge there).
    assert operations.labtalk[0].endswith("xb.attach=0;")
    assert "xb.x=" not in operations.labtalk[1] and "xb.attach" not in operations.labtalk[1]
    assert "layer.x.inc=" in operations.labtalk[1]
    assert "xb.top=page.height-xb.height-40" in operations.labtalk[2]
    assert policy["x_title_on_page"] == {"applied": True, "page_margin": 40}


def test_x_title_is_kept_on_the_page_when_the_reviewed_axes_are_kept(tmp_path: Path) -> None:
    product = _product(tmp_path, {"1500": [(0.0, 1.4e9), (0.75, 1.5e9)]})
    operations = FakeOperations()
    policy = axis_ranges._apply_embedded_snapshot_data_axis_range(
        operations, "Graph1", product, reference_style_snapshot=REFERENCE_STYLE,
    )
    assert policy["decision"] == "template_preserved" and operations.ranges == []
    assert operations.labtalk == [
        'win -a "Graph1"; layer -s 1; if(xb.top+xb.height>page.height-40) xb.top=page.height-xb.height-40;'
    ]
