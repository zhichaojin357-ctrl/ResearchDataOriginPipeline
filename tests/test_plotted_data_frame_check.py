from __future__ import annotations

from src.core.template_builder.helpers import _plotted_data_frame_check

STYLE = {
    "layout_values": {"layer.x.from": -1.2, "layer.x.to": 0.78, "layer.y.from": 0.0, "layer.y.to": 27.0},
    "plot_visibility": [1.0, 1.0],
}


def _snapshot(*plots: dict) -> dict:
    return {"status": "ready", "plots": list(plots)}


def _plot(index: int, xs: list[float], ys: list[float], **extra) -> dict:
    return {"layer_index": 1, "plot_index": index, "plot_row_from": 1, "x_values": xs, "y_values": ys, **extra}


def test_points_above_the_y_axis_are_reported() -> None:
    result = _plotted_data_frame_check(
        _snapshot(_plot(1, [0.0, 0.4, 0.75], [14.0, 18.0, 15.0]), _plot(2, [0.0, 0.35, 0.75], [24.0, 27.5, 22.0])),
        STYLE,
    )
    assert result["status"] == "clipped"
    assert result["clipped_plots"] == [{"plot_index": 2, "points_outside": 1}]
    assert "1 visible data point(s)" in result["message"]


def test_masked_rows_and_hidden_plots_are_not_judged() -> None:
    masked = _plot(1, [-0.25, 0.0, 0.4], [533.0, 22.0, 25.0], y_masked_rows=[1])
    hidden = _plot(2, [5.0], [900.0])
    style = {**STYLE, "plot_visibility": [1.0, 0.0]}
    result = _plotted_data_frame_check(_snapshot(masked, hidden), style)
    assert result["status"] == "inside"
    assert result["checked_points"] == 2


def test_points_outside_the_reviewed_x_window_are_not_clipping() -> None:
    # FTIR-like: the reviewed template shows 400..1000 of a 400..4000 scan.
    style = {"layout_values": {"layer.x.from": 400.0, "layer.x.to": 1000.0, "layer.y.from": 0.3, "layer.y.to": 2.2}}
    result = _plotted_data_frame_check(_snapshot(_plot(1, [500.0, 900.0, 3000.0], [1.0, 2.0, 5.0])), style)
    assert result["status"] == "inside"
    assert result["points_outside_x_window"] == 1


def test_descending_axes_and_other_layers() -> None:
    style = {"layout_values": {"layer.x.from": 170.0, "layer.x.to": 154.0, "layer.y.from": 0.0, "layer.y.to": 3.0}}
    layer_two = {**_plot(2, [100.0], [50.0]), "layer_index": 2}
    result = _plotted_data_frame_check(_snapshot(_plot(1, [168.78, 154.08], [0.1, 2.9]), layer_two), style)
    assert result["status"] == "inside"


def test_missing_readback_is_not_treated_as_inside() -> None:
    assert _plotted_data_frame_check(None, STYLE)["status"] == "not_available"
    assert _plotted_data_frame_check(_snapshot(_plot(1, [0.0], [1.0])), {"layout_values": {}})["status"] == "not_available"


def test_a_curve_with_no_point_inside_the_x_window_is_not_inside() -> None:
    style = {"layout_values": {"layer.x.from": 400.0, "layer.x.to": 1000.0, "layer.y.from": 0.3, "layer.y.to": 2.2}}
    result = _plotted_data_frame_check(
        _snapshot(_plot(1, [500.0, 900.0], [1.0, 2.0]), _plot(2, [3000.0, 3500.0], [1.0, 1.5])),
        {**style, "plot_visibility": [1.0, 1.0]},
    )
    assert result["status"] == "clipped"
    assert result["clipped_plots"] == [{"plot_index": 2, "points_outside": 0, "no_points_in_x_window": True}]
    assert "1 plot(s) have no data inside the reopened X axis" in result["message"]
