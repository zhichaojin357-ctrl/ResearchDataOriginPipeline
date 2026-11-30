from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import yaml

from src.origin.style_mimic import OpjuStyleSnapshot


DEFAULT_USER_STYLE: dict[str, object] = {
    "font_family": "Arial",
    "line_width_pt": 3.0,
    "axis_line_width_pt": 2.0,
    "tick_width_pt": 1.5,
    "axis_title_font_size": 36,
    "tick_label_font_size": 28,
    "x_tick_label_font_size": 28,
    "y_tick_label_font_size": 36,
    "legend_font_size": 22,
    "title_font_size": 28,
    "marker_size": 6,
    "font_bold": True,
    "legend_no_frame": True,
    "export_dpi": 600,
}

# Pipeline-level defaults (for example the final-template override) are kept
# under this key so they never count as fields the user set explicitly.
SYSTEM_GLOBAL_KEY = "_system_global"

# Skin fields with no template-derived default: they only ever come from the
# user's YAML and are only applied when set there.
EXTRA_SKIN_FIELDS = ("curve_palette", "show_top_right_axes", "tick_direction")

# Origin layer.<axis>.ticks bits: major in/out = 1/2, minor in/out = 4/8.
TICK_DIRECTION_BITS = {"in": (1, 4), "out": (2, 8), "both": (3, 12), "none": (0, 0)}


@dataclass(frozen=True)
class ResolvedPlotStyle:
    font_family: str = "Arial"
    line_width_pt: float = 3.0
    axis_line_width_pt: float = 2.0
    tick_width_pt: float = 1.5
    axis_title_font_size: int = 36
    tick_label_font_size: int = 28
    x_tick_label_font_size: int = 28
    y_tick_label_font_size: int = 36
    legend_font_size: int = 22
    title_font_size: int = 28
    marker_size: int = 6
    font_bold: bool = True
    legend_no_frame: bool = True
    export_dpi: int = 600
    curve_palette: tuple[str, ...] = ()
    show_top_right_axes: bool = True
    tick_direction: str = ""
    # Fields the user's YAML set; only these are written over a template.
    explicit_fields: frozenset[str] = frozenset()
    # The same style without the user's values, used to reproduce the
    # reviewed template exactly before the user's overrides are applied.
    baseline: "ResolvedPlotStyle | None" = field(default=None, compare=False, repr=False)

    def template_baseline(self) -> "ResolvedPlotStyle":
        return self.baseline if self.baseline is not None else self

    def __post_init__(self) -> None:
        # Keep direct construction with the legacy shared field compatible.
        if self.tick_label_font_size != 28 and self.x_tick_label_font_size == 28 and self.y_tick_label_font_size == 36:
            object.__setattr__(self, "x_tick_label_font_size", self.tick_label_font_size)
            object.__setattr__(self, "y_tick_label_font_size", self.tick_label_font_size)

    def to_dict(self) -> dict[str, object]:
        return {
            "font_family": self.font_family,
            "line_width_pt": self.line_width_pt,
            "axis_line_width_pt": self.axis_line_width_pt,
            "tick_width_pt": self.tick_width_pt,
            "axis_title_font_size": self.axis_title_font_size,
            "tick_label_font_size": self.tick_label_font_size,
            "x_tick_label_font_size": self.x_tick_label_font_size,
            "y_tick_label_font_size": self.y_tick_label_font_size,
            "legend_font_size": self.legend_font_size,
            "title_font_size": self.title_font_size,
            "marker_size": self.marker_size,
            "font_bold": self.font_bold,
            "legend_no_frame": self.legend_no_frame,
            "export_dpi": self.export_dpi,
            **(
                {
                    "curve_palette": list(self.curve_palette),
                    "show_top_right_axes": self.show_top_right_axes,
                    "tick_direction": self.tick_direction,
                    "explicit_fields": sorted(self.explicit_fields),
                }
                if self.explicit_fields
                else {}
            ),
        }


def load_user_plot_style(project_root: Path, explicit_path: Path | None = None) -> dict[str, Any]:
    path = explicit_path or project_root / "config" / "user_plot_style.yaml"
    if explicit_path is None and not path.exists():
        return {}
    if not path.exists():
        raise FileNotFoundError(f"user plot style file not found: {path}")
    loaded = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(loaded, dict):
        raise ValueError(f"user plot style must be a mapping: {path}")
    return dict(loaded)


def resolve_user_plot_style(
    product_key: str,
    *,
    exemplar: OpjuStyleSnapshot | dict[str, Any] | None = None,
    user_config: dict[str, Any] | None = None,
) -> ResolvedPlotStyle:
    values: dict[str, object] = dict(DEFAULT_USER_STYLE)
    if _style_key(product_key) == "eis":
        values.update({"marker_size": 8})
    _merge_style_values(values, _style_from_exemplar(exemplar))
    config = user_config or {}
    system_values = config.get(SYSTEM_GLOBAL_KEY) if isinstance(config.get(SYSTEM_GLOBAL_KEY), dict) else {}
    _merge_style_values(values, system_values)
    baseline_values = dict(values)
    global_values = config.get("global") if isinstance(config.get("global"), dict) else {}
    style_key = _style_key(product_key)
    legacy_uv_values = (
        config.get("uv_vis_drs_tauc")
        if style_key in {"uv_vis_drs", "tauc"}
        and isinstance(config.get("uv_vis_drs_tauc"), dict)
        else {}
    )
    type_values = config.get(style_key) if isinstance(config.get(style_key), dict) else {}
    user_layers = (global_values, legacy_uv_values, type_values)
    for layer in user_layers:
        _merge_style_values(values, layer)
    style = _coerce_style(values)
    explicit = _explicit_style_fields(user_layers)
    if not explicit:
        return style
    extras = _coerce_extra_skin_fields(user_layers)
    # Export DPI is not a template skin property; the baseline keeps the user's.
    baseline = replace(_coerce_style(baseline_values), export_dpi=style.export_dpi)
    return replace(style, **extras, explicit_fields=explicit, baseline=baseline)


def apply_resolved_style_overrides(operations: object, graph_name: str, style: ResolvedPlotStyle) -> None:
    graph_activation = f'win -a "{graph_name}"; '
    operations.run_labtalk(
        graph_activation +
        f"layer.x.thickness={style.axis_line_width_pt}; layer.y.thickness={style.axis_line_width_pt}; "
        f"layer.x.label.pt={style.x_tick_label_font_size}; layer.y.label.pt={style.y_tick_label_font_size}; "
        f"xb.font$=\"{style.font_family}\"; yl.font$=\"{style.font_family}\"; legend.font$=\"{style.font_family}\"; "
        f"xb.fsize={style.axis_title_font_size}; yl.fsize={style.axis_title_font_size}; "
        f"legend.fsize={style.legend_font_size}; title.fsize={style.title_font_size};"
    )
    if style.font_bold:
        operations.run_labtalk(graph_activation + "xb.bold=1; yl.bold=1; layer.x.label.bold=1; layer.y.label.bold=1; legend.bold=1;")
    if style.legend_no_frame:
        operations.run_labtalk(
            graph_activation
            + "legend.background=0; legend.border=0; legend.frame=0; legend.fill=0; "
            + "legend.fillColor=0; legend.borderColor=0; legend.lineWidth=0;"
        )
    operations.run_labtalk(graph_activation + f"doc -e DY {{set %C -wp {float(style.line_width_pt):g}; set %C -z {style.marker_size};}}")


_TEXT_OBJECTS = ("xb", "yl", "legend", "title")


def apply_explicit_user_style_overrides(
    operations: object,
    graph_name: str,
    style: ResolvedPlotStyle,
    *,
    curve_plots: list[dict[str, object]],
) -> dict[str, object]:
    """Write only the user's explicit fields over a finished template graph.

    ``curve_plots`` are the data-snapshot entries (layer_index, plot_index,
    y_dataset, style) whose curves may take curve-level overrides; callers
    leave out structural curves such as XRD reference-card sticks and XPS
    component fills.  Text and axis overrides touch every layer, but only
    objects that exist and axes that are shown.  Returns the readback targets
    that were written so they can be checked after save/reopen.
    """

    explicit = style.explicit_fields
    graph = graph_name.replace('"', "")
    targets: list[dict[str, object]] = []
    skipped: dict[str, str] = {}

    def read(expression: str) -> float | None:
        if not operations.run_labtalk(f"__rdop_us = {expression};").ok:
            return None
        try:
            return float(operations.get_labtalk_variable("__rdop_us").payload.get("value"))
        except (TypeError, ValueError):
            return None

    def write(layer: int, prop: str, value: float) -> bool:
        if not operations.run_labtalk(f"{prop}={value:g};").ok:
            return False
        targets.append({"layer_index": layer, "property": prop, "value": float(value)})
        return True

    font_index = read(f"font({style.font_family})") if "font_family" in explicit else None
    if "font_family" in explicit and not font_index:
        skipped["font_family"] = f"Origin does not know the font {style.font_family!r}"
    if "legend_no_frame" in explicit and not style.legend_no_frame:
        skipped["legend_no_frame"] = "false keeps the template legend frame"
    layer_count = int(read("page.nlayers") or 0) if operations.run_labtalk(f'win -a "{graph}";').ok else 0
    for layer in range(1, layer_count + 1):
        if not operations.run_labtalk(f'win -a "{graph}"; layer -s {layer};').ok:
            continue
        # Most templates draw their box with the layer frame, not with top/right axes.
        frame_off = (
            "show_top_right_axes" in explicit
            and not style.show_top_right_axes
            and bool(read("layer.showFrame"))
        )
        if frame_off:
            write(layer, "layer.showFrame", 0)
        for axis, size_field in (("x", "x_tick_label_font_size"), ("y", "y_tick_label_font_size")):
            prefix = f"layer.{axis}"
            shown = read(f"{prefix}.showAxes")
            if not shown and frame_off:
                # The frame drew this hidden axis' line: keep the line, still without ticks or numbers.
                write(layer, f"{prefix}.ticks", 0)
                write(layer, f"{prefix}.showLabels", 0)
                write(layer, f"{prefix}.showAxes", 1)
                shown = 1.0
            if not shown:
                continue
            if "axis_line_width_pt" in explicit:
                write(layer, f"{prefix}.thickness", style.axis_line_width_pt)
            if size_field in explicit:
                write(layer, f"{prefix}.label.pt", getattr(style, size_field))
            if font_index:
                write(layer, f"{prefix}.label.font", font_index)
            if "font_bold" in explicit:
                write(layer, f"{prefix}.label.bold", 1 if style.font_bold else 0)
            if "tick_direction" in explicit:
                ticks = int(read(f"{prefix}.ticks") or 0)
                major, minor = TICK_DIRECTION_BITS[style.tick_direction]
                # Keep which tick kinds the template shows; change only their direction.
                write(layer, f"{prefix}.ticks", (major if ticks & 3 else 0) | (minor if ticks & 12 else 0))
            if "show_top_right_axes" in explicit and int(shown) & 1:
                write(layer, f"{prefix}.showAxes", 1 | (2 if style.show_top_right_axes else 0))
        if font_index:
            # Other text (peak labels, direct sample labels, card notes) takes the font only.
            for name in _other_text_object_names(operations, graph, layer):
                if read(f"{name}.fsize") is not None:
                    if write(layer, f"{name}.font", font_index) and read(f"{name}.font") != font_index:
                        # Not a font-bearing text object after all; leave it as the template has it.
                        targets.pop()
                        skipped[f"{name}.font"] = "object does not take a font"
        for name in _TEXT_OBJECTS:
            if read(f"{name}.fsize") is None:
                continue
            if font_index:
                write(layer, f"{name}.font", font_index)
            size_field = "axis_title_font_size" if name in {"xb", "yl"} else f"{name}_font_size"
            if size_field in explicit:
                write(layer, f"{name}.fsize", getattr(style, size_field))
            if "font_bold" in explicit and name != "title":
                write(layer, f"{name}.bold", 1 if style.font_bold else 0)
            if name == "legend" and "legend_no_frame" in explicit and style.legend_no_frame:
                write(layer, "legend.background", 0)

    contracts, marker_targets = _curve_override_contracts(style, curve_plots)
    if any(field in explicit for field in ("line_width_pt", "curve_palette", "marker_size")) and not curve_plots:
        skipped["curves"] = "this product keeps its template curves (structural line/fill styles)"
    # Grouped curves are drawn with the group's colour list, so a curve's own
    # colour only shows once the group is released (this leaves the look unchanged).
    ungrouped_layers = sorted(
        {int(contract["layer_index"]) for contract in contracts}
        | {int(target["layer_index"]) for target in marker_targets}
    )
    for layer in ungrouped_layers:
        operations.run_labtalk(f'win -a "{graph}"; layer -s {layer}; layer -gu;')
    contract_result = (
        operations.apply_graph_plot_format_contracts(graph, contracts) if contracts else None
    )
    failures: list[str] = []
    if contract_result is not None and not getattr(contract_result, "ok", False):
        failures.append(str(getattr(contract_result, "message", "curve override readback failed")))
    for target in marker_targets:
        command = (
            f'win -a "{graph}"; layer -s {target["layer_index"]}; '
            f'set {target["y_dataset"]} -z {target["symbol_size"]:g};'
        )
        if not operations.run_labtalk(command).ok:
            failures.append(f"marker size could not be set on {target['y_dataset']}")
    return {
        "ok": not failures,
        "explicit_fields": sorted(explicit),
        "targets": targets,
        "plot_contracts": contracts,
        "marker_targets": marker_targets,
        "ungrouped_layers": ungrouped_layers,
        "skipped": skipped,
        "failures": failures,
    }


def _other_text_object_names(operations: object, graph: str, layer: int) -> list[str]:
    lister = getattr(operations, "list_graph_text_object_names", None)
    if not callable(lister):
        return []
    result = lister(graph, layer)
    names = (getattr(result, "payload", {}) or {}).get("names", []) if getattr(result, "ok", False) else []
    return [
        str(name)
        for name in names
        if str(name) not in _TEXT_OBJECTS and str(name).replace("_", "").isalnum()
    ]


def _curve_override_contracts(
    style: ResolvedPlotStyle,
    curve_plots: list[dict[str, object]],
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    explicit = style.explicit_fields
    ordered = sorted(
        curve_plots,
        key=lambda plot: (int(plot.get("layer_index") or 0), int(plot.get("plot_index") or 0)),
    )
    palette_map: dict[float, float] = {}
    if "curve_palette" in explicit and style.curve_palette:
        # Map each distinct template colour, in order of first use, to the
        # next palette entry, so curves that share a colour keep sharing one.
        for plot in ordered:
            color = _plot_style_number(plot, "color")
            if color is not None and color not in palette_map:
                palette_map[color] = _origin_rgb(style.curve_palette[len(palette_map) % len(style.curve_palette)])
    contracts: list[dict[str, object]] = []
    markers: list[dict[str, object]] = []
    for plot in ordered:
        contract: dict[str, object] = {
            "layer_index": int(plot.get("layer_index") or 0),
            "plot_index": int(plot.get("plot_index") or 0),
        }
        color = _plot_style_number(plot, "color")
        if color is not None and color in palette_map:
            contract["color"] = palette_map[color]
            if _plot_style_number(plot, "line_color") == color:
                contract["line_color"] = palette_map[color]
        if "line_width_pt" in explicit:
            contract["line_width"] = float(style.line_width_pt) * 500.0
        if len(contract) > 2:
            contracts.append(contract)
        if "marker_size" in explicit and (_plot_style_number(plot, "symbol_shape") or 0) > 0 and plot.get("y_dataset"):
            markers.append(
                {
                    "layer_index": contract["layer_index"],
                    "plot_index": contract["plot_index"],
                    "y_dataset": str(plot["y_dataset"]),
                    "symbol_size": float(style.marker_size),
                }
            )
    return contracts, markers


def _plot_style_number(plot: dict[str, object], key: str) -> float | None:
    style = plot.get("style")
    value = style.get(key) if isinstance(style, dict) else None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _origin_rgb(hex_color: str) -> float:
    red, green, blue = (int(hex_color[index:index + 2], 16) for index in (1, 3, 5))
    return float(0x01000000 | (blue << 16) | (green << 8) | red)


def _style_from_exemplar(exemplar: OpjuStyleSnapshot | dict[str, Any] | None) -> dict[str, object]:
    if exemplar is None:
        return {}
    numeric = exemplar.audit_numeric_values if isinstance(exemplar, OpjuStyleSnapshot) else exemplar.get("audit_numeric_values", {})
    layout = exemplar.layout_values if isinstance(exemplar, OpjuStyleSnapshot) else exemplar.get("layout_values", {})
    widths = exemplar.plot_line_widths if isinstance(exemplar, OpjuStyleSnapshot) else exemplar.get("plot_line_widths", [])
    values: dict[str, object] = {}
    line_width = _median_number(widths)
    if line_width is not None:
        values["line_width_pt"] = line_width / 500.0 if line_width > 100 else line_width
    axis_width = _first_number(layout, "layer.x.thickness", "layer.y.thickness")
    if axis_width is not None:
        values["axis_line_width_pt"] = axis_width
    axis_title = _first_number(numeric, "xb.fsize", "yl.fsize")
    if axis_title is not None:
        values["axis_title_font_size"] = int(round(axis_title))
    x_tick_label = _first_number(layout, "layer.x.label.pt")
    y_tick_label = _first_number(layout, "layer.y.label.pt")
    if x_tick_label is not None and y_tick_label is None:
        values["tick_label_font_size"] = int(round(x_tick_label))
    elif y_tick_label is not None and x_tick_label is None:
        values["tick_label_font_size"] = int(round(y_tick_label))
    else:
        if x_tick_label is not None:
            values["tick_label_font_size"] = int(round(x_tick_label))
            values["x_tick_label_font_size"] = int(round(x_tick_label))
        if y_tick_label is not None:
            values["y_tick_label_font_size"] = int(round(y_tick_label))
    legend = _first_number(numeric, "legend.fsize")
    if legend is not None:
        values["legend_font_size"] = int(round(legend))
    return values


def _merge_style_values(target: dict[str, object], updates: dict[str, object]) -> None:
    if "tick_label_font_size" in updates:
        shared = updates["tick_label_font_size"]
        target["x_tick_label_font_size"] = shared
        target["y_tick_label_font_size"] = shared
    target.update(updates)


def _explicit_style_fields(user_layers: tuple[dict[str, object], ...]) -> frozenset[str]:
    explicit: set[str] = set()
    for layer in user_layers:
        for key in layer:
            if key == "tick_label_font_size":
                explicit.update(("x_tick_label_font_size", "y_tick_label_font_size"))
            elif key in DEFAULT_USER_STYLE or key in EXTRA_SKIN_FIELDS:
                explicit.add(str(key))
    # Export DPI already applies on every route; it is not a graph override.
    explicit.discard("export_dpi")
    explicit.discard("tick_label_font_size")
    return frozenset(explicit)


def _coerce_extra_skin_fields(user_layers: tuple[dict[str, object], ...]) -> dict[str, object]:
    merged: dict[str, object] = {}
    for layer in user_layers:
        merged.update({key: layer[key] for key in EXTRA_SKIN_FIELDS if key in layer})
    extras: dict[str, object] = {}
    if "curve_palette" in merged:
        extras["curve_palette"] = tuple(_normalize_hex_color(value) for value in (merged["curve_palette"] or ()))
    if "show_top_right_axes" in merged:
        extras["show_top_right_axes"] = _to_bool(merged["show_top_right_axes"])
    if "tick_direction" in merged:
        direction = str(merged["tick_direction"]).strip().casefold()
        if direction not in TICK_DIRECTION_BITS:
            raise ValueError(f"tick_direction must be one of {sorted(TICK_DIRECTION_BITS)}: {merged['tick_direction']!r}")
        extras["tick_direction"] = direction
    return extras


def _normalize_hex_color(value: object) -> str:
    if isinstance(value, (list, tuple)) and len(value) == 3:
        red, green, blue = (int(round(float(channel))) for channel in value)
    else:
        text = str(value).strip().lstrip("#")
        if len(text) != 6:
            raise ValueError(f"curve_palette colors must be '#RRGGBB' or [R, G, B]: {value!r}")
        red, green, blue = (int(text[index:index + 2], 16) for index in (0, 2, 4))
    if not all(0 <= channel <= 255 for channel in (red, green, blue)):
        raise ValueError(f"curve_palette color channels must be 0-255: {value!r}")
    return f"#{red:02x}{green:02x}{blue:02x}"


def _coerce_style(values: dict[str, object]) -> ResolvedPlotStyle:
    style = ResolvedPlotStyle()
    for field_name, default in DEFAULT_USER_STYLE.items():
        raw = values.get(field_name, default)
        if isinstance(default, bool):
            style = replace(style, **{field_name: _to_bool(raw)})
        elif isinstance(default, str):
            style = replace(style, **{field_name: str(raw)})
        elif isinstance(default, int):
            style = replace(style, **{field_name: int(round(float(raw)))})
        else:
            style = replace(style, **{field_name: float(raw)})
    return style


def _style_key(product_key: str) -> str:
    lowered = product_key.casefold()
    if lowered.startswith("xps"):
        return "xps"
    if "uv" in lowered:
        return "uv_vis_drs"
    return (
        lowered.replace("/", "_")
        .replace("-", "_")
        .replace(" ", "_")
        .replace("__", "_")
        .strip("_")
    )


def _first_number(mapping: object, *keys: str) -> float | None:
    if not isinstance(mapping, dict):
        return None
    for key in keys:
        try:
            return float(mapping[key])
        except (KeyError, TypeError, ValueError):
            continue
    return None


def _median_number(values: object) -> float | None:
    if not isinstance(values, list) or not values:
        return None
    numbers = sorted(float(value) for value in values if isinstance(value, (int, float)))
    if not numbers:
        return None
    return numbers[len(numbers) // 2]


def _to_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().casefold() in {"1", "true", "yes", "y", "on"}
