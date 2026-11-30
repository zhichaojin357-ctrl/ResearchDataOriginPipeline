from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from src.core.template_builder.discovery import _merge_global_style_override
from src.core.template_format import user_style_overrides
from src.core.template_format.constants import FINAL_TEMPLATE_STYLE_OVERRIDE
from src.origin.user_style import (
    DEFAULT_USER_STYLE,
    SYSTEM_GLOBAL_KEY,
    apply_explicit_user_style_overrides,
    resolve_user_plot_style,
)


def test_without_user_yaml_the_style_has_no_explicit_fields_and_is_its_own_baseline() -> None:
    config = _merge_global_style_override({}, FINAL_TEMPLATE_STYLE_OVERRIDE)

    style = resolve_user_plot_style("BET", user_config=config)

    assert style.explicit_fields == frozenset()
    assert style.template_baseline() is style
    assert set(style.to_dict()) == set(DEFAULT_USER_STYLE)
    assert style.font_family == "Arial" and style.axis_title_font_size == 36


def test_pipeline_override_stays_out_of_the_users_global_section() -> None:
    merged = _merge_global_style_override({"global": {"font_family": "Times New Roman"}}, {"font_family": "Arial"})

    assert merged["global"] == {"font_family": "Times New Roman"}
    assert merged[SYSTEM_GLOBAL_KEY] == {"font_family": "Arial"}


def test_user_values_beat_the_pipeline_override_and_are_tracked_as_explicit() -> None:
    config = _merge_global_style_override(
        {
            "global": {"font_family": "Times New Roman", "tick_label_font_size": 24, "export_dpi": 300},
            "bet": {"curve_palette": ["#FF0000", [0, 128, 255]], "tick_direction": "IN", "show_top_right_axes": "no"},
        },
        FINAL_TEMPLATE_STYLE_OVERRIDE,
    )

    style = resolve_user_plot_style("BET", user_config=config)

    assert style.font_family == "Times New Roman"
    assert style.explicit_fields == {
        "font_family",
        "x_tick_label_font_size",
        "y_tick_label_font_size",
        "curve_palette",
        "tick_direction",
        "show_top_right_axes",
    }
    assert style.curve_palette == ("#ff0000", "#0080ff")
    assert style.tick_direction == "in" and style.show_top_right_axes is False
    baseline = style.template_baseline()
    # The baseline reproduces the reviewed template; only the DPI follows the user.
    assert baseline.font_family == "Arial"
    assert baseline.axis_title_font_size == 36
    assert baseline.explicit_fields == frozenset()
    assert baseline.export_dpi == 300
    # Fields the user did not set keep the template-derived value.
    assert style.axis_title_font_size == baseline.axis_title_font_size == 36


def test_invalid_skin_values_are_rejected() -> None:
    with pytest.raises(ValueError, match="tick_direction"):
        resolve_user_plot_style("BET", user_config={"global": {"tick_direction": "sideways"}})
    with pytest.raises(ValueError, match="curve_palette"):
        resolve_user_plot_style("BET", user_config={"global": {"curve_palette": ["red"]}})


def test_only_explicit_fields_are_written_and_structure_is_kept() -> None:
    style = resolve_user_plot_style(
        "BET",
        user_config={
            "global": {
                "axis_title_font_size": 30,
                "tick_direction": "in",
                "show_top_right_axes": False,
                "curve_palette": ["#000000", "#ff0000"],
                "line_width_pt": 2.0,
                "marker_size": 7,
            }
        },
    )
    origin = _FakeOrigin(
        {
            "page.nlayers": 1,
            "layer.x.showAxes": 3,
            "layer.y.showAxes": 3,
            "layer.x.ticks": 10,  # major + minor out
            "layer.y.ticks": 2,  # major out only
            "xb.fsize": 36,
            "yl.fsize": 36,
            "legend.fsize": 22,
        }
    )
    blue, green = float(0x01D2A771), float(0x01516F2F)
    plots = [
        _plot(1, 1, blue, blue, symbol=20),
        _plot(1, 2, blue, blue, symbol=20),
        _plot(1, 3, green, 99.0, symbol=0),
    ]

    record = apply_explicit_user_style_overrides(origin, "Graph1", style, curve_plots=plots)

    assert record["ok"]
    assert origin.values["xb.fsize"] == origin.values["yl.fsize"] == 30
    assert origin.values["legend.fsize"] == 22  # not set by the user
    assert origin.values["layer.x.ticks"] == 5  # major + minor, now inward
    assert origin.values["layer.y.ticks"] == 1  # still major only
    assert origin.values["layer.x.showAxes"] == origin.values["layer.y.showAxes"] == 1
    written = {target["property"] for target in record["targets"]}
    assert not any(name.endswith(".font") or name.endswith(".label.pt") or name.endswith(".bold") for name in written)
    assert "title.fsize" not in written  # the graph has no title object
    contracts = {(contract["layer_index"], contract["plot_index"]): contract for contract in record["plot_contracts"]}
    black, red = float(0x01000000), float(0x010000FF)
    # Curves that shared a template colour still share one palette colour.
    assert contracts[(1, 1)]["color"] == contracts[(1, 2)]["color"] == black
    assert contracts[(1, 3)]["color"] == red
    # A line colour that differed from the plot colour is left alone.
    assert "line_color" not in contracts[(1, 3)] and contracts[(1, 1)]["line_color"] == black
    assert all(contract["line_width"] == 1000.0 for contract in contracts.values())
    assert [target["plot_index"] for target in record["marker_targets"]] == [1, 2]


def test_structural_curves_are_excluded_from_curve_overrides() -> None:
    snapshot = {"plots": [_plot(1, 1, 1.0, 1.0), _plot(1, 2, 2.0, 2.0), _plot(1, 3, 3.0, 3.0), _plot(2, 1, 4.0, 4.0)]}

    assert user_style_overrides.user_style_curve_plots("XPS_in_situ", snapshot) == []
    xrd_fixed = user_style_overrides.user_style_curve_plots("XRD", snapshot)
    xrd_adaptive = user_style_overrides.user_style_curve_plots("XRD", snapshot, sample_plot_limit=2)
    assert [(plot["layer_index"], plot["plot_index"]) for plot in xrd_fixed] == [(1, 1), (1, 2), (1, 3)]
    assert [(plot["layer_index"], plot["plot_index"]) for plot in xrd_adaptive] == [(1, 1), (1, 2)]
    assert len(user_style_overrides.user_style_curve_plots("Raman", snapshot)) == 4


def test_curve_check_accepts_overrides_and_rejects_unrequested_changes() -> None:
    before = {"plots": [_plot(1, 1, 1.0, 1.0), _plot(1, 2, 2.0, 2.0)]}
    contracts = [{"layer_index": 1, "plot_index": 1, "color": 9.0, "line_color": 9.0}]
    after_ok = {"plots": [_plot(1, 1, 9.0, 9.0), _plot(1, 2, 2.0, 2.0)]}
    after_drift = {"plots": [_plot(1, 1, 9.0, 9.0), _plot(1, 2, 2.0, 2.0, width=2.0)]}
    after_data = {"plots": [_plot(1, 1, 9.0, 9.0), {**_plot(1, 2, 2.0, 2.0), "y_values": [0.0, 9.0]}]}

    assert user_style_overrides._check_curves(before, after_ok, contracts, []) == []
    assert any("without a user override" in reason for reason in user_style_overrides._check_curves(before, after_drift, contracts, []))
    assert any("y_values changed" in reason for reason in user_style_overrides._check_curves(before, after_data, contracts, []))


def test_no_explicit_fields_means_no_origin_calls() -> None:
    style = resolve_user_plot_style("BET", user_config={SYSTEM_GLOBAL_KEY: FINAL_TEMPLATE_STYLE_OVERRIDE})

    record, failure = user_style_overrides.apply_and_verify_user_style_overrides(
        object(), object(), style, graph_name="Graph1", runtime_origin=None
    )

    assert record == {"requested": False, "status": "not_requested"} and failure is None


def _plot(layer: int, index: int, color: float, line_color: float, *, symbol: int = 0, width: float = 3.0) -> dict:
    return {
        "layer_index": layer,
        "plot_index": index,
        "y_dataset": f"Book1_{index}",
        "x_values": [0.0, 1.0],
        "y_values": [0.0, 1.0],
        "style": {"color": color, "line_color": line_color, "line_width_pt": width, "symbol_shape": symbol},
    }


@dataclass
class _Result:
    ok: bool
    payload: dict = field(default_factory=dict)
    message: str = ""


class _FakeOrigin:
    """Reads and writes LabTalk properties of a single-layer graph."""

    def __init__(self, values: dict[str, float]) -> None:
        self.values = dict(values)
        self.last = None
        self.contracts: list = []

    def run_labtalk(self, script: str) -> _Result:
        script = script.strip()
        if script.startswith("__rdop_us = "):
            expression = script[len("__rdop_us = "):].rstrip(";")
            if expression.startswith("font("):
                self.last = 300.0
                return _Result(True)
            if expression not in self.values:
                return _Result(False)
            self.last = float(self.values[expression])
            return _Result(True)
        if script.startswith("win -a") or script.startswith("set "):
            return _Result(True)
        prop, value = script.rstrip(";").split("=", 1)
        if prop.split(".")[0] in {"xb", "yl", "legend", "title"} and f"{prop.split('.')[0]}.fsize" not in self.values:
            return _Result(False)
        self.values[prop] = float(value)
        return _Result(True)

    def get_labtalk_variable(self, name: str) -> _Result:
        return _Result(True, {"value": self.last})

    def apply_graph_plot_format_contracts(self, graph: str, contracts: list) -> _Result:
        self.contracts = contracts
        return _Result(True)


def test_turning_the_frame_off_keeps_the_line_of_a_hidden_axis() -> None:
    style = resolve_user_plot_style("PL", user_config={"global": {"show_top_right_axes": False}})
    origin = _FakeOrigin(
        {
            "page.nlayers": 1,
            "layer.showFrame": 1,
            "layer.x.showAxes": 1,
            "layer.y.showAxes": 0,  # the frame drew the left line
            "layer.y.ticks": 10,
            "layer.y.showLabels": 1,
        }
    )

    record = apply_explicit_user_style_overrides(origin, "Graph1", style, curve_plots=[])

    assert origin.values["layer.showFrame"] == 0
    assert origin.values["layer.y.showAxes"] == 1
    assert origin.values["layer.y.ticks"] == 0 and origin.values["layer.y.showLabels"] == 0
    assert origin.values["layer.x.showAxes"] == 1
    assert record["ungrouped_layers"] == [] and record["ok"]
