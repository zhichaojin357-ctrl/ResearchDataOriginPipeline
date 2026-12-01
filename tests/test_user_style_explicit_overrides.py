from __future__ import annotations

import re
from dataclasses import dataclass, field

import pytest

from src.core.template_builder.discovery import _merge_global_style_override
from src.core.template_format import user_style_overrides
from src.core.template_format.constants import FINAL_TEMPLATE_STYLE_OVERRIDE
from src.origin.user_style import (
    DEFAULT_USER_STYLE,
    SYSTEM_GLOBAL_KEY,
    apply_explicit_user_style_overrides,
    bold_markup,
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

    def __init__(
        self,
        values: dict[str, float],
        texts: dict[str, str] | None = None,
        long_names: dict[tuple[int, int], str] | None = None,
    ) -> None:
        self.values = dict(values)
        self.texts = dict(texts) if texts is not None else None
        self.long_names = dict(long_names or {})
        self.strings: dict[str, str] = {}
        self.last = None
        self.contracts: list = []

    def _long_name(self, script: str) -> _Result:
        match = re.search(r"\](\d+)!(\d+);", script)
        key = (int(match.group(1)), int(match.group(2)))
        if key not in self.long_names:
            return _Result(False)
        written = re.search(r'\[L\]\$="(.*)";$', script)
        if written:
            self.long_names[key] = written.group(1)
        else:
            self.strings["__rdop_us_ln$"] = self.long_names[key]
        return _Result(True)

    def run_labtalk(self, script: str) -> _Result:
        script = script.strip()
        if "range -wy" in script:
            return self._long_name(script)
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
        if name.endswith("$"):
            return _Result(True, {"value": self.strings.get(name)})
        return _Result(True, {"value": self.last})

    def apply_graph_plot_format_contracts(self, graph: str, contracts: list) -> _Result:
        self.contracts = contracts
        return _Result(True)

    def list_graph_text_object_names(self, graph: str, layer: int) -> _Result:
        if self.texts is None:
            return _Result(False)
        return _Result(True, {"names": list(self.texts), "texts": dict(self.texts)})

    def set_graph_text_object_text(self, graph: str, layer: int, name: str, text: str) -> _Result:
        self.texts[name] = text
        return _Result(True, {"name": name, "text": text})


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


def test_tick_width_is_reported_as_following_the_axis_line() -> None:
    style = resolve_user_plot_style("BET", user_config={"global": {"tick_width_pt": 1.5}})
    origin = _FakeOrigin({"page.nlayers": 1, "layer.x.showAxes": 1, "layer.y.showAxes": 1})

    record = apply_explicit_user_style_overrides(origin, "Graph1", style, curve_plots=[])

    assert "tick_width_pt" in record["skipped"]
    assert record["targets"] == []


RAMAN_XB = r"\b(Raman shift )\(40)\b(cm)\f:m(\+(\f:Arial(\b(-))))\+(\b(1))\b(\(41))"


def test_bold_markup_is_removed_or_added_per_line() -> None:
    assert bold_markup(RAMAN_XB, False) == r"Raman shift \(40)cm\f:m(\+(\f:Arial(-)))\+(1)\(41)"
    assert bold_markup(r"\b(Intensity (a.u.))", False) == "Intensity (a.u.)"
    legend = r"\b(\l(1) %(1))" + "\r\n" + r"\b(\l(2) %(2))"
    plain = r"\l(1) %(1)" + "\r\n" + r"\l(2) %(2)"
    assert bold_markup(legend, False) == plain
    assert bold_markup(plain, True) == legend
    # Text that is already (partly) bold is left as the template wrote it.
    assert bold_markup(RAMAN_XB, True) == RAMAN_XB


def test_bold_legend_like_text_and_opposite_ticks_follow_the_user() -> None:
    style = resolve_user_plot_style(
        "Raman",
        user_config={
            "global": {
                "font_family": "Times New Roman",
                "font_bold": False,
                "legend_font_size": 18,
                "tick_direction": "none",
            }
        },
    )
    origin = _FakeOrigin(
        {
            "page.nlayers": 1,
            "layer.x.showAxes": 3,
            "layer.y.showAxes": 1,
            "layer.x.ticks": 5,
            "layer.y.ticks": 5,
            "layer.x2.ticks": 5,
            "layer.y2.ticks": 5,
            "XB.fsize": 36,
            "Legend.fsize": 26,
            "Text.fsize": 26,
            "Text.background": 0,
            "Peak.fsize": 20,
        },
        texts={"XB": RAMAN_XB, "Legend": r"\l(1) %(1)", "Text": r"\b(\l(2) %(2))", "Peak": r"\b(G)"},
    )

    record = apply_explicit_user_style_overrides(origin, "Graph1", style, curve_plots=[])

    assert record["ok"]
    # A second legend object (any name carrying \l(n)) takes the legend size and weight.
    assert origin.values["Legend.fsize"] == origin.values["Text.fsize"] == 18
    assert origin.texts["Text"] == r"\l(2) %(2)" and r"\b(" not in origin.texts["XB"]
    # Peak and sample labels follow font_bold too.
    assert origin.texts["Peak"] == "G" and origin.values["Peak.font"] == 300
    # The top axis is shown, so its own ticks follow the direction; the hidden right axis is left alone.
    assert origin.values["layer.x2.ticks"] == 0 and origin.values["layer.y2.ticks"] == 5
    written = [target.get("property") or target.get("object") for target in record["targets"]]
    # Template names and the standard lowercase names are the same object: written once.
    assert written.count("XB.font") == 1 and "xb.font" not in written and "legend.font" not in written
    assert {"layer_index": 1, "object": "Text", "text": r"\l(2) %(2)"} in record["targets"]


def test_text_targets_are_checked_after_reopen() -> None:
    origin = _FakeOrigin({}, texts={"XB": "Raman shift"})
    ok = [{"layer_index": 1, "object": "xb", "text": "Raman shift"}]
    drift = [{"layer_index": 1, "object": "XB", "text": r"\b(Raman shift)"}]

    assert user_style_overrides._check_targets(origin, "Graph1", ok) == []
    assert "XB text reads" in user_style_overrides._check_targets(origin, "Graph1", drift)[0]


class _NormalisingOrigin(_FakeOrigin):
    """Origin collapses nested font switches when text is written."""

    def set_graph_text_object_text(self, graph: str, layer: int, name: str, text: str) -> _Result:
        stored = text.replace(r"\f:g(\f:Arial(", r"\f:Arial(").replace("))A", ")A")
        self.texts[name] = stored
        return _Result(True, {"name": name, "text": stored})


def test_bold_rewrite_accepts_origin_normalised_markup_but_records_what_was_stored() -> None:
    style = resolve_user_plot_style("photocurrent", user_config={"global": {"font_bold": False}})
    text = r"\b(Photocurrent \(40))\f:g(\b(\f:Arial(u)))\b(A\(41))"
    origin = _NormalisingOrigin({"page.nlayers": 1, "YL.fsize": 36}, texts={"YL": text})

    record = apply_explicit_user_style_overrides(origin, "Graph1", style, curve_plots=[])

    assert record["ok"]
    assert record["targets"] == [{"layer_index": 1, "object": "YL", "text": r"Photocurrent \(40)\f:Arial(u)A\(41)"}]


def test_legend_entries_lose_the_bold_carried_by_curve_long_names() -> None:
    style = resolve_user_plot_style("EIS", user_config={"global": {"font_bold": False}})
    origin = _FakeOrigin(
        {"page.nlayers": 1, "Legend.fsize": 18},
        texts={"Legend": r"\l(1) %(1)" + "\r\n" + r"\l(2) %(2,@LA)"},
        long_names={(1, 1): r"\b(BOBC)", (1, 2): "CWO", (1, 3): r"\b(fit)"},
    )

    record = apply_explicit_user_style_overrides(origin, "Graph1", style, curve_plots=[])

    assert record["ok"]
    # Only the curves the legend shows are touched; curve 3 is not in the legend.
    assert origin.long_names == {(1, 1): "BOBC", (1, 2): "CWO", (1, 3): r"\b(fit)"}
    assert [target for target in record["targets"] if "long_name" in target] == [
        {"layer_index": 1, "plot_index": 1, "long_name": "BOBC"}
    ]
    long_name_targets = [target for target in record["targets"] if "long_name" in target]
    assert user_style_overrides._check_targets(origin, "Graph1", long_name_targets) == []
    origin.long_names[(1, 1)] = r"\b(BOBC)"
    assert "long name reads" in user_style_overrides._check_targets(origin, "Graph1", long_name_targets)[0]


class _PageOrigin:
    """Renders one text bar whose lower edge follows the layer bottom (page 1000 units = 100 px)."""

    def __init__(self, text_bottom_px: int, *, left_px: int = 20, grow_px: int = 0) -> None:
        self.values = {"page.height": 1000.0, "page.width": 1000.0, "layer.unit": 1.0}
        self.layer = {"height": 70.0, "left": 10.0, "width": 80.0}
        self.text_bottom_px = text_bottom_px
        self.left_px = left_px
        self.grow_px = grow_px
        self.layer_commands: list[str] = []
        self._pending = None

    def run_labtalk(self, command):
        if command.startswith("__rdop_us = "):
            self._pending = self.values.get(command[len("__rdop_us = "):].rstrip(";"))
            return _Result(self._pending is not None)
        for field_name in ("height", "left", "width"):
            match = re.search(rf"layer\.{field_name}=layer\.{field_name}([+-][\d.]+);", command)
            if match:
                self.layer[field_name] += float(match.group(1))
        if "layer." in command:
            self.layer_commands.append(command)
        return _Result(True)

    def get_labtalk_variable(self, _name):
        return _Result(True, {"value": self._pending})

    def export_graph(self, _graph, path, _fmt, dpi=600):
        from PIL import Image, ImageDraw

        raised = round((70.0 - self.layer["height"]) * 10 * 100 / 1000)  # 1 % of page = 1 px
        bottom = self.text_bottom_px + self.grow_px - raised
        left = self.left_px + round((self.layer["left"] - 10.0))
        image = Image.new("L", (100, 100), 255)
        ImageDraw.Draw(image).rectangle((max(left, 0), 80, 60, min(bottom, 99)), fill=0)
        image.save(path)
        return _Result(True)


@dataclass
class _Result:
    ok: bool
    payload: dict = field(default_factory=dict)


def test_text_clear_of_the_page_edges_leaves_the_layer_alone(tmp_path) -> None:
    origin = _PageOrigin(text_bottom_px=98)  # 1 px (10 units) above the edge, like the default XPS title

    fit = user_style_overrides._keep_text_on_page(origin, "Graph1", tmp_path / "fit.png")

    assert fit == {"ok": True, "steps": 0, "status": "clear"}
    assert origin.layer_commands == []
    assert not (tmp_path / "fit.png").exists()


def test_text_cut_by_the_bottom_edge_raises_the_layer_until_it_clears_by_the_margin(tmp_path) -> None:
    origin = _PageOrigin(text_bottom_px=98, grow_px=6)  # larger user fonts: 5 px past the edge

    fit = user_style_overrides._keep_text_on_page(origin, "Graph1", tmp_path / "fit.png")

    assert fit["ok"] is True and fit["status"] == "layer_narrowed"
    # 5 px past the edge + 4 px (40 units) margin -> 9 % -> five 2 % steps.
    assert fit["layer_percent_removed"] == {"bottom": 10.0}
    assert fit["edge_gap_page_units"]["bottom"] >= 40
    assert origin.layer == {"height": 60.0, "left": 10.0, "width": 80.0}


def test_text_cut_by_the_left_edge_moves_the_layer_side_in(tmp_path) -> None:
    origin = _PageOrigin(text_bottom_px=90, left_px=-3)

    fit = user_style_overrides._keep_text_on_page(origin, "Graph1", tmp_path / "fit.png")

    assert fit["ok"] is True
    assert fit["layer_percent_removed"] == {"left": 8.0}
    assert origin.layer == {"height": 70.0, "left": 18.0, "width": 72.0}


def test_text_that_cannot_be_brought_back_blocks_with_a_reason(tmp_path) -> None:
    origin = _PageOrigin(text_bottom_px=98, grow_px=60)

    fit = user_style_overrides._keep_text_on_page(origin, "Graph1", tmp_path / "fit.png")

    assert fit["ok"] is False
    assert "smaller fonts" in fit["reason"]


def test_geometry_check_allows_only_the_named_layer_fields() -> None:
    before = {"page.height": 1000.0, "layer.height": 70.0, "layer.x.from": 1.0}
    after = {"page.height": 1000.0, "layer.height": 62.0, "layer.x.from": 2.0}

    reasons = user_style_overrides._check_geometry(before, after, allowed={"layer.height"})

    assert reasons == ["layer.x.from changed from 1.0 to 2.0"]


def test_adaptive_xrd_user_style_limit_excludes_the_reference_card_sticks() -> None:
    from src.core.template_format.export_oth_json import _sample_plot_count

    headers = ["two_theta_deg", "BOBC", "CWO", "CuWO4 PDF 01-072-0616 candidate_JCPDS_card_sticks"]
    limit = _sample_plot_count(headers, [(1, 2), (1, 3), (1, 4)])
    assert limit == 2
    snapshot = {"plots": [_plot(1, 1, 1.0, 1.0), _plot(1, 2, 2.0, 2.0), _plot(1, 3, 3.0, 3.0)]}
    curves = user_style_overrides.user_style_curve_plots("XRD", snapshot, sample_plot_limit=limit)
    assert [plot["plot_index"] for plot in curves] == [1, 2]


def test_per_axis_tick_sizes_survive_a_different_shared_size() -> None:
    from src.origin.user_style import ResolvedPlotStyle, resolve_user_plot_style

    style = resolve_user_plot_style(
        "Raman",
        user_config={"global": {"tick_label_font_size": 20}, "raman": {"x_tick_label_font_size": 28, "y_tick_label_font_size": 36}},
    )
    assert (style.x_tick_label_font_size, style.y_tick_label_font_size) == (28, 36)
    shared_only = resolve_user_plot_style("Raman", user_config={"global": {"tick_label_font_size": 20}})
    assert (shared_only.x_tick_label_font_size, shared_only.y_tick_label_font_size) == (20, 20)
    assert (ResolvedPlotStyle().x_tick_label_font_size, ResolvedPlotStyle().y_tick_label_font_size) == (28, 36)


def test_empty_user_style_values_do_not_override_or_count_as_explicit() -> None:
    from src.origin.user_style import resolve_user_plot_style

    style = resolve_user_plot_style(
        "Raman",
        user_config={"global": {"tick_direction": "in", "font_family": "   "}, "raman": {"tick_direction": None}},
    )
    assert style.tick_direction == "in"
    assert style.font_family == "Arial"
    assert "font_family" not in style.explicit_fields
