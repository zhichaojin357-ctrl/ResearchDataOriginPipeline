"""Theme, axis, font, plot-format, and legend styling methods for OriginOperations."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Iterable

from src.origin.legend_layout import (
    _normalize_plot_format_contracts,
    _origin_plot_contract_value,
    update_native_legend,
)
from src.origin.plot_policy import GRAPH4_FIXED_STYLE, Graph4FixedStyle

from . import common as _common_mod
from .common import (
    COLOR_MAP,
    ORIGIN_XML_STYLE_CLIPBOARD_FORMAT,
    PLOT_FORMAT_OPTION_MAP,
    SYMBOL_SHAPES,
    THEME_APPLY_PAGE,
    OperationResult,
    _wait_for_file,
    quote_labtalk,
    quote_origin_text,
    safe_origin_name,
    to_origin_path,
)


class StylingMixin:
    """Graph themes, native plot-format contracts, axes, fonts, and legends."""

    def apply_graph_plot_format_contracts(
        self,
        graph_name: str,
        plot_format_contracts: Iterable[dict[str, object]] | None,
    ) -> OperationResult:
        """Apply and immediately read back native Origin plot properties.

        This operation is intentionally reusable after a graph theme or style
        snapshot is applied.  Some Origin template properties, notably custom
        Fill Area Under Curve colours, can be reset by later plot-colour writes
        even when the rest of the OTPU style remains intact.
        """

        result = _normalize_plot_format_contracts(plot_format_contracts)
        if not result.ok:
            return result
        return self._apply_normalized_plot_format_contracts(
            safe_origin_name(graph_name, "Graph"),
            result.payload["plot_format_contracts"],
        )

    def _apply_normalized_plot_format_contracts(
        self,
        safe_graph: str,
        normalized: list[dict[str, object]],
    ) -> OperationResult:
        readback: list[dict[str, object]] = []
        active_layer_index: int | None = None
        for contract in normalized:
            layer_index = int(contract["layer_index"])
            plot_index = int(contract["plot_index"])
            layer = self._graph_layer(safe_graph, layer_index)
            if layer is None or plot_index > int(layer.DataPlots.Count):
                return OperationResult(
                    False,
                    "Origin native plot-format target does not exist",
                    {
                        "graph_name": safe_graph,
                        "layer_index": layer_index,
                        "plot_index": plot_index,
                    },
                )
            plot_name = str(layer.DataPlots.Item(plot_index - 1).Name)
            expected = {
                key: float(value)
                for key, value in contract.items()
                if key in PLOT_FORMAT_OPTION_MAP
            }
            if active_layer_index != layer_index:
                activated = self.run_labtalk(
                    f'win -a "{quote_labtalk(safe_graph)}"; layer -s {layer_index};'
                )
                if not activated.ok:
                    return OperationResult(
                        False,
                        "Origin native plot-format target layer could not be activated",
                        {
                            "graph_name": safe_graph,
                            "layer_index": layer_index,
                            "plot_index": plot_index,
                        },
                    )
                active_layer_index = layer_index

            commands = " ".join(
                f"set {plot_name} -{PLOT_FORMAT_OPTION_MAP[key]} "
                f"{_origin_plot_contract_value(key, value)};"
                for key, value in expected.items()
            )
            applied = self.run_labtalk(commands)
            if not applied.ok:
                return OperationResult(
                    False,
                    "Origin native plot-format properties could not be applied",
                    {
                        "graph_name": safe_graph,
                        "layer_index": layer_index,
                        "plot_index": plot_index,
                        "plot_name": plot_name,
                    },
                )

            actual: dict[str, float] = {}
            for key, expected_value in expected.items():
                option = PLOT_FORMAT_OPTION_MAP[key]
                variable = f"__rdop_plotfmt_{layer_index}_{plot_index}_{option}"
                queried = self.run_labtalk(
                    f"get {plot_name} -{option} {variable};"
                )
                if not queried.ok:
                    return OperationResult(
                        False,
                        "Origin native plot-format readback failed",
                        {
                            "graph_name": safe_graph,
                            "layer_index": layer_index,
                            "plot_index": plot_index,
                            "property": key,
                        },
                    )
                try:
                    actual_value = float(
                        self.get_labtalk_variable(variable).payload.get("value")
                    )
                except (TypeError, ValueError, OverflowError):
                    return OperationResult(
                        False,
                        "Origin native plot-format readback was nonnumeric",
                        {
                            "graph_name": safe_graph,
                            "layer_index": layer_index,
                            "plot_index": plot_index,
                            "property": key,
                        },
                    )
                if not math.isclose(
                    actual_value,
                    expected_value,
                    rel_tol=1e-12,
                    abs_tol=1e-9,
                ):
                    return OperationResult(
                        False,
                        "Origin native plot-format readback did not match the contract: "
                        f"layer {layer_index}, plot {plot_index}, {key}, "
                        f"expected {expected_value:.17g}, actual {actual_value:.17g}",
                        {
                            "graph_name": safe_graph,
                            "layer_index": layer_index,
                            "plot_index": plot_index,
                            "property": key,
                            "expected": expected_value,
                            "actual": actual_value,
                        },
                    )
                actual[key] = actual_value
            readback.append(
                {
                    "layer_index": layer_index,
                    "plot_index": plot_index,
                    "plot_name": plot_name,
                    **actual,
                }
            )
        return OperationResult(
            True,
            "Origin native plot-format contracts applied and read back",
            {
                "graph_name": safe_graph,
                "plot_format_contracts": normalized,
                "plot_format_readback": readback,
            },
        )

    def save_graph_theme(
        self,
        graph_name: str,
        file_path: str | Path,
        timeout_seconds: float = 8.0,
    ) -> OperationResult:
        output_path = Path(file_path)
        if output_path.suffix.casefold() != ".oth":
            output_path = output_path.with_suffix(".oth")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        if output_path.exists():
            output_path.unlink()
        graph = quote_labtalk(graph_name)
        self.run_labtalk(f'win -a "{graph}";')
        loaded = self.run_labtalk("run.section(,PrepareCopyFormats);")
        if not loaded.ok:
            return OperationResult(False, "Origin built-in Copy Format loader failed", {"graph_name": graph_name})
        self.run_labtalk("__rdop_theme_copy_ok=0;")
        ok = self.run_labtalk("run -oc {__rdop_theme_copy_ok=CopyFormat()};")
        copied = bool(getattr(self.app, "LTVar", lambda _name: 0)("__rdop_theme_copy_ok"))
        if not ok.ok:
            return OperationResult(False, f"Origin Copy Format command failed for {graph_name}", {"file_path": str(output_path)})
        if not copied:
            return OperationResult(False, f"Origin Copy Format did not produce a graph style for {graph_name}")
        theme_bytes = _common_mod._read_origin_xml_style_clipboard(timeout_seconds)
        if not theme_bytes:
            return OperationResult(
                False,
                f"Origin clipboard did not contain {ORIGIN_XML_STYLE_CLIPBOARD_FORMAT!r}",
                {"graph_name": graph_name, "file_path": str(output_path)},
            )
        output_path.write_bytes(theme_bytes)
        if not _wait_for_file(output_path, timeout_seconds):
            return OperationResult(False, f"No graph theme produced at {output_path}", {"file_path": str(output_path)})
        return OperationResult(True, "Graph theme saved", {"graph_name": graph_name, "file_path": str(output_path)})

    def apply_graph_theme(self, graph_name: str, theme_path: str | Path) -> OperationResult:
        path = Path(theme_path)
        if not path.is_file():
            return OperationResult(False, f"Graph theme file not found: {path}")
        graph = quote_labtalk(graph_name)
        source = quote_labtalk(to_origin_path(path))
        self.run_labtalk(f'win -a "{graph}";')
        loaded = self.run_labtalk("run.section(,PrepareCopyFormats);")
        if not loaded.ok:
            return OperationResult(False, "Origin built-in graph theme loader failed", {"graph_name": graph_name})
        self.run_labtalk("__rdop_theme_apply_ok=0;")
        ok = self.run_labtalk(
            f'run -oc {{__rdop_theme_apply_ok=theme_apply_graph_options("{source}", {THEME_APPLY_PAGE}, 0)}};'
        )
        applied = bool(getattr(self.app, "LTVar", lambda _name: 0)("__rdop_theme_apply_ok"))
        if not ok.ok or not applied:
            return OperationResult(
                False,
                f"Origin graph theme apply failed for {graph_name}",
                {"graph_name": graph_name, "theme_path": str(path)},
            )
        return OperationResult(True, "Graph theme applied", {"graph_name": graph_name, "theme_path": str(path)})

    def set_axis_labels(self, graph_name: str, x_label: str = "", y_label: str = "", title: str = "") -> OperationResult:
        self.run_labtalk(f'win -a "{quote_labtalk(graph_name)}";')
        if x_label:
            self.run_labtalk(f'xb.text$ = "{quote_origin_text(x_label)}";')
        if y_label:
            self.run_labtalk(f'yl.text$ = "{quote_origin_text(y_label)}";')
        if title:
            self.run_labtalk(f'label -n title -s "{quote_origin_text(title)}"; title.x = 50; title.y = 95;')
        return OperationResult(True, "Axis labels updated", {"graph_name": graph_name})

    def set_axis_range(
        self,
        graph_name: str,
        x_min: float | None = None,
        x_max: float | None = None,
        y_min: float | None = None,
        y_max: float | None = None,
    ) -> OperationResult:
        self.run_labtalk(f'win -a "{quote_labtalk(graph_name)}";')
        commands = []
        if x_min is not None:
            commands.append(f"layer.x.from = {x_min};")
        if x_max is not None:
            commands.append(f"layer.x.to = {x_max};")
        if y_min is not None:
            commands.append(f"layer.y.from = {y_min};")
        if y_max is not None:
            commands.append(f"layer.y.to = {y_max};")
        if commands:
            self.run_labtalk(" ".join(commands))
        return OperationResult(True, "Axis range updated", {"graph_name": graph_name})

    def set_plot_style(
        self,
        graph_name: str,
        plot_index: int = 1,
        line_width: float = 1.5,
        symbol_size: int = 8,
        symbol_shape: int = 0,
        color: str = "",
    ) -> OperationResult:
        plot_names = self._plot_names(graph_name)
        index = plot_index - 1
        if index < 0 or index >= len(plot_names):
            return OperationResult(False, f"Plot index {plot_index} not found", {"available_plots": plot_names})
        plot_name = plot_names[index]
        self.run_labtalk(f'win -a "{quote_labtalk(graph_name)}";')
        if color:
            color_code = COLOR_MAP.get(color.lower())
            if color_code is None:
                return OperationResult(False, f"Unsupported color: {color}")
            self.run_labtalk(f"set {plot_name} -c {color_code};")
        self.run_labtalk(f"set {plot_name} -wp {float(line_width):g};")
        self.run_labtalk(f"set {plot_name} -k {symbol_shape or SYMBOL_SHAPES.get(plot_index, 2)};")
        self.run_labtalk(f"set {plot_name} -z {symbol_size};")
        self.run_labtalk(f"set {plot_name} -l 1;")
        return OperationResult(True, "Plot style updated", {"plot_name": plot_name})

    def set_graph_font(
        self,
        graph_name: str,
        font_name: str = "Arial",
        axis_title_size: int = 36,
        target: str = "all",
        x_tick_label_size: int = 28,
        y_tick_label_size: int = 36,
        legend_font_size: int = 26,
        annotation_font_size: int = 26,
    ) -> OperationResult:
        self.run_labtalk(f'win -a "{quote_labtalk(graph_name)}";')
        if target in {"all", "axes"}:
            self.run_labtalk(f'xb.font$ = "{quote_labtalk(font_name)}"; xb.fsize = {axis_title_size}; xb.bold = 1;')
            self.run_labtalk(f'yl.font$ = "{quote_labtalk(font_name)}"; yl.fsize = {axis_title_size}; yl.bold = 1;')
        if target in {"all", "tick"}:
            self.run_labtalk(f"layer.x.label.pt = {x_tick_label_size}; layer.y.label.pt = {y_tick_label_size};")
            self.run_labtalk("layer.x.label.bold = 1; layer.y.label.bold = 1;")
        if target in {"all", "legend"}:
            self.run_labtalk(
                f'legend.font$ = "{quote_labtalk(font_name)}"; '
                f"legend.font = font({quote_labtalk(font_name)}); "
                f"legend.fsize = {legend_font_size}; "
                "legend.bold = 1; legend.color = color(black);"
            )
            self._disable_legend_box()
        if target in {"all", "annotation"}:
            self.run_labtalk(f'doc -e O {{if(object.type==4) {{object.font$="{quote_labtalk(font_name)}"; object.fsize={annotation_font_size}; object.bold=1;}}}}')
        if target == "title":
            self.run_labtalk(f'title.font$ = "{quote_labtalk(font_name)}"; title.fsize = {axis_title_size}; title.bold = 1;')
        return OperationResult(True, "Graph font updated", {"graph_name": graph_name, "target": target})

    def set_y_tick_values_visible(self, graph_name: str, visible: bool) -> OperationResult:
        self.run_labtalk(f'win -a "{quote_labtalk(graph_name)}";')
        value = 1 if visible else 0
        self.run_labtalk(f"layer.y.label.show = {value}; layer.y.showLabels = {value};")
        return OperationResult(True, "Y tick value visibility updated", {"graph_name": graph_name, "visible": visible})

    def set_axis_and_tick_visibility(
        self,
        graph_name: str,
        y_axis: bool = True,
        y_ticks: bool = True,
        y_tick_values: bool = True,
        x_tick_values: bool = True,
    ) -> OperationResult:
        self.run_labtalk(f'win -a "{quote_labtalk(graph_name)}";')
        self.run_labtalk(f"layer.y.show = {1 if y_axis else 0};")
        self.run_labtalk(f"layer.y.ticks = {1 if y_ticks else 0};")
        y_label_value = 1 if y_tick_values else 0
        x_label_value = 1 if x_tick_values else 0
        self.run_labtalk(f"layer.y.label.show = {y_label_value}; layer.y.showLabels = {y_label_value};")
        self.run_labtalk(f"layer.x.label.show = {x_label_value}; layer.x.showLabels = {x_label_value};")
        return OperationResult(
            True,
            "Axis and tick visibility updated",
            {
                "graph_name": graph_name,
                "y_axis": y_axis,
                "y_ticks": y_ticks,
                "y_tick_values": y_tick_values,
                "x_tick_values": x_tick_values,
            },
        )

    def apply_graph4_fixed_style(self, graph_name: str, style_policy: Graph4FixedStyle = GRAPH4_FIXED_STYLE) -> OperationResult:
        self.run_labtalk(f'win -a "{quote_labtalk(graph_name)}";')
        self.run_labtalk(
            "page.kar=0; "
            f"page.width={style_policy.page_width}; page.height={style_policy.page_height}; "
            "page.customwidth=1; page.customheight=1;"
        )
        self.run_labtalk(
            f"layer.left={style_policy.layer_left}; layer.top={style_policy.layer_top}; "
            f"layer.width={style_policy.layer_width}; layer.height={style_policy.layer_height};"
        )
        self.run_labtalk(
            f"layer.x.thickness = {style_policy.axis_line_width}; "
            f"layer.y.thickness = {style_policy.axis_line_width};"
        )
        self.set_graph_font(
            graph_name,
            style_policy.font_family,
            axis_title_size=style_policy.axis_title_size,
            x_tick_label_size=style_policy.x_tick_label_size,
            y_tick_label_size=style_policy.y_tick_label_size,
            legend_font_size=style_policy.legend_font_size,
            annotation_font_size=style_policy.annotation_font_size,
        )
        self._disable_legend_box()
        self.run_labtalk(f"doc -e DY {{set %C -lw {style_policy.line_width};}}")
        return OperationResult(True, "Graph4 fixed style applied", {"graph_name": graph_name})

    def set_legend(
        self,
        graph_name: str,
        visible: bool = True,
        position: str = "top-right",
        entries: Iterable[str] | None = None,
    ) -> OperationResult:
        self.run_labtalk(f'win -a "{quote_labtalk(graph_name)}";')
        if not visible:
            self.run_labtalk("legend.show = 0;")
            return OperationResult(True, "Legend hidden", {"graph_name": graph_name})
        labels = list(entries) if entries is not None else None
        updated = update_native_legend(self, graph_name, labels)
        if not updated.ok:
            return updated
        self._disable_legend_box()
        fractions = {
            "top-left": (0.05, 0.85),
            "top-right": (0.65, 0.85),
            "bottom-left": (0.05, 0.15),
            "bottom-right": (0.65, 0.15),
        }
        if position in fractions:
            x_fraction, y_fraction = fractions[position]
            self.run_labtalk(
                f"legend.x = layer.x.from + {x_fraction} * (layer.x.to - layer.x.from); "
                f"legend.y = layer.y.from + {y_fraction} * (layer.y.to - layer.y.from);"
            )
        return OperationResult(True, "Legend updated", {"graph_name": graph_name, "position": position})

    def set_tick_style(
        self,
        graph_name: str,
        tick_direction: str = "in",
        major_length: int = 8,
        minor_count: int = 4,
        show_minor: bool = True,
    ) -> OperationResult:
        direction = {"in": 1, "out": 2, "both": 3}.get(tick_direction, 1)
        minor = minor_count if show_minor else 0
        self.run_labtalk(f'win -a "{quote_labtalk(graph_name)}";')
        self.run_labtalk(
            f"layer.x.ticks = {direction}; layer.y.ticks = {direction}; "
            f"layer.x.minor = {minor}; layer.y.minor = {minor}; "
            f"layer.x.majorLen = {major_length}; layer.y.majorLen = {major_length};"
        )
        return OperationResult(True, "Tick style updated", {"graph_name": graph_name})

    def apply_publication_style(
        self,
        graph_name: str,
        x_label: str = "",
        y_label: str = "",
        x_min: float | None = None,
        x_max: float | None = None,
        y_min: float | None = None,
        y_max: float | None = None,
        legend_entries: Iterable[str] | None = None,
        legend_position: str = "top-right",
        font_name: str = "Arial",
        axis_title_size: int = 36,
        line_width: float = 3.0,
        x_tick_label_size: int = 28,
        y_tick_label_size: int = 36,
        legend_font_size: int = 26,
        annotation_font_size: int = 26,
        axis_line_width: int = 3,
    ) -> OperationResult:
        self.set_axis_labels(graph_name, x_label, y_label)
        self.set_axis_range(graph_name, x_min, x_max, y_min, y_max)
        self.set_graph_font(
            graph_name,
            font_name,
            axis_title_size,
            "all",
            x_tick_label_size,
            y_tick_label_size,
            legend_font_size,
            annotation_font_size,
        )
        self.run_labtalk(f'win -a "{quote_labtalk(graph_name)}";')
        self.run_labtalk(f"layer.x.thickness = {axis_line_width}; layer.y.thickness = {axis_line_width};")
        self.set_tick_style(graph_name)
        self.set_legend(graph_name, True, legend_position, legend_entries)
        self._disable_legend_box()
        for index, color in enumerate(("blue", "red", "green", "orange", "purple", "cyan"), start=1):
            result = self.set_plot_style(graph_name, index, line_width=line_width, color=color)
            if not result.ok and index == 1:
                break
        return OperationResult(True, "Publication-style operation bundle applied", {"graph_name": graph_name})

    def _disable_legend_box(self) -> None:
        self.run_labtalk(
            "legend.background = 0; legend.border = 0; legend.frame = 0; legend.fill = 0; "
            "legend.fillColor = 0; legend.borderColor = 0; legend.lineWidth = 0;"
        )
