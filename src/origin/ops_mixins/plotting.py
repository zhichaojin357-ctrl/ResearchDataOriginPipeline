"""Graph creation, template binding, and plot-range mapping methods for OriginOperations."""
from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any, Iterable

from src.origin.legend_layout import (
    _normalize_plot_format_contracts,
    _origin_numeric_or_missing,
)

from .common import (
    PLOT_TYPES,
    OperationResult,
    _plotxy_data_reference,
    quote_labtalk,
    quote_origin_text,
    safe_origin_name,
    to_origin_path,
)


class PlottingMixin:
    """Graph template creation and worksheet-to-graph plot binding operations."""

    def _graph_layer(self, graph_name: str, layer_index: int = 1) -> Any:
        graph = str(graph_name)
        index = int(layer_index)
        candidates = [f"[{graph}]{index}", f"[{graph}]Layer{index}"]
        if index == 1:
            candidates.extend([f"[{graph}]", graph])
        for reference in candidates:
            try:
                layer = self.app.FindGraphLayer(reference)
            except Exception:
                layer = None
            if layer:
                return layer
        return None

    def get_graph_plot_dataset_names(self, graph_name: str, layer_index: int = 1) -> OperationResult:
        layer = self._graph_layer(graph_name, layer_index)
        if not layer:
            return OperationResult(False, f"Graph layer not found: [{graph_name}]{int(layer_index)}")
        data_plots = layer.DataPlots
        names = [str(data_plots.Item(index).Name) for index in range(data_plots.Count)]
        return OperationResult(
            True,
            "Graph plot dataset names read",
            {"graph_name": graph_name, "layer_index": int(layer_index), "plot_dataset_names": names},
        )

    def get_graph_plot_dataset_mappings(self, graph_name: str, layer_index: int = 1) -> OperationResult:
        """Read every plot's actual X/Y datasets from the active Origin layer.

        ``DataPlot.Name`` exposes only the plotted Y dataset.  That is not
        enough for templates containing independent X/Y pairs or datasets on
        later worksheet sheets.  ``range -wx/-wy`` resolves the actual plot
        datasets and ``nameof(range)$`` preserves an ``@sheet`` creation-index
        suffix where applicable.  This path is used because direct
        ``nameof(plotdata(...))$`` assignment is not evaluated reliably by the
        installed Origin COM/LabTalk bridge.
        """

        layer = self._graph_layer(graph_name, layer_index)
        if not layer:
            return OperationResult(False, f"Graph layer not found: [{graph_name}]{int(layer_index)}")
        graph_reference = str(graph_name).strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", graph_reference):
            return OperationResult(False, "Graph page has an unsafe internal name for plot-range readback")
        data_plots = layer.DataPlots
        activated = self.run_labtalk(
            f'win -a "{quote_labtalk(graph_name)}"; layer -s {int(layer_index)};'
        )
        if not activated.ok:
            return OperationResult(
                False,
                f"Could not activate graph layer: [{graph_name}]{int(layer_index)}",
            )

        mappings: list[dict[str, object]] = []
        x_names: list[str] = []
        y_names: list[str] = []
        failure_count = 0
        for zero_based_index in range(int(data_plots.Count)):
            plot_index = zero_based_index + 1
            expected_y = str(data_plots.Item(zero_based_index).Name)
            script = (
                'string __rdop_plot_x$=""; string __rdop_plot_y$=""; '
                f'range -wx __rdop_plot_x_range=[{graph_reference}]{int(layer_index)}!{plot_index}; '
                f'range -wy __rdop_plot_y_range=[{graph_reference}]{int(layer_index)}!{plot_index}; '
                f'range __rdop_plot_range=[{graph_reference}]{int(layer_index)}!{plot_index}; '
                '__rdop_plot_x$=nameof(__rdop_plot_x_range)$; '
                '__rdop_plot_y$=nameof(__rdop_plot_y_range)$; '
                '__rdop_plot_begin=nan; __rdop_plot_end=nan; '
                'get __rdop_plot_range -b __rdop_plot_begin; '
                'get __rdop_plot_range -e __rdop_plot_end;'
            )
            executed = self.run_labtalk(script)
            if executed.ok:
                x_dataset = str(self.app.LTStr("__rdop_plot_x$") or "").strip()
                y_dataset = str(self.app.LTStr("__rdop_plot_y$") or "").strip()
                try:
                    row_from = int(round(float(self.app.LTVar("__rdop_plot_begin"))))
                    row_to = int(round(float(self.app.LTVar("__rdop_plot_end"))))
                except (TypeError, ValueError, OverflowError):
                    row_from = 0
                    row_to = -1
            else:
                x_dataset = ""
                y_dataset = ""
                row_from = 0
                row_to = -1
            dataplot_name_matches = bool(y_dataset and y_dataset == expected_y)
            ready = bool(
                x_dataset
                and y_dataset
                and dataplot_name_matches
                and row_from >= 1
                and row_to >= row_from
            )
            if not ready:
                failure_count += 1
            mappings.append(
                {
                    "plot_index": plot_index,
                    "x_dataset": x_dataset,
                    "y_dataset": y_dataset,
                    "dataplot_name": expected_y,
                    "dataplot_name_matches": dataplot_name_matches,
                    "row_from": row_from,
                    "row_to": row_to,
                    "row_count": row_to - row_from + 1 if ready else 0,
                    "status": "ready" if ready else "mapping_read_failed",
                }
            )
            x_names.append(x_dataset)
            y_names.append(y_dataset)

        return OperationResult(
            True,
            "Graph plot X/Y dataset mappings read",
            {
                "graph_name": graph_name,
                "layer_index": int(layer_index),
                "plot_count": int(data_plots.Count),
                "mapping_failure_count": failure_count,
                "plot_x_dataset_names": x_names,
                "plot_y_dataset_names": y_names,
                "plot_dataset_names": y_names,
                "plot_mappings": mappings,
                "mapping_source": "Origin range -wx/-wy plus nameof(range)$",
            },
        )

    def replace_template_workbook_columns(self, workbook_columns: dict[str, dict[int, Iterable[float]]]) -> OperationResult:
        return self.replace_template_worksheet_columns(
            {
                str(book_name): {"Sheet1": columns}
                for book_name, columns in workbook_columns.items()
            }
        )

    def replace_template_worksheet_columns(
        self,
        worksheet_columns: dict[str, dict[str | int, dict[int, Iterable[float]]]],
    ) -> OperationResult:
        """Replace explicitly addressed worksheet columns without guessing a sheet.

        Sheet references may be worksheet names or Origin creation indices.  A
        creation index is necessary for dataset names such as ``Book1_G@2``.
        """

        updated: list[dict[str, object]] = []
        for book_name, sheets in worksheet_columns.items():
            if not book_name or not sheets:
                continue
            for sheet_reference, columns in sheets.items():
                if not columns:
                    continue
                sheet = str(sheet_reference).strip()
                if not sheet:
                    continue
                target = f"[{book_name}]{sheet}"
                for column_index, values in sorted(columns.items()):
                    column_values = [_origin_numeric_or_missing(value) for value in values]
                    write_mode = self._put_template_workbook_column(target, column_values, int(column_index))
                    updated.append(
                        {
                            "book_name": str(book_name),
                            "sheet_reference": sheet,
                            "column_index": int(column_index),
                            "rows": len(column_values),
                            "write_mode": write_mode,
                        }
                    )
        if not updated:
            return OperationResult(False, "No template worksheet columns were provided")
        return OperationResult(True, "Template worksheet columns replaced", {"updated_columns": updated})

    def _put_template_workbook_column(
        self,
        target: str,
        column_values: list[float],
        column_index: int,
        *,
        row_start: int = 0,
    ) -> str:
        try:
            self.app.PutWorksheet(target, column_values, int(row_start), column_index)
            return "single"
        except Exception:
            if len(column_values) <= 1:
                raise
            chunk_size = 512
            for chunk_offset in range(0, len(column_values), chunk_size):
                self.app.PutWorksheet(
                    target,
                    column_values[chunk_offset : chunk_offset + chunk_size],
                    int(row_start) + chunk_offset,
                    column_index,
                )
            return f"chunked_{chunk_size}"

    def create_graph(
        self,
        graph_name: str,
        data_book: str,
        data_sheet: str,
        x_col: int,
        y_col: int,
        plot_type: str = "line",
        y_error_col: int = 0,
        title: str = "",
        row_from: int = 0,
        row_to: int = 0,
    ) -> OperationResult:
        ptype = PLOT_TYPES.get(plot_type)
        if ptype is None:
            return OperationResult(False, f"Unsupported plot type: {plot_type}")
        graph = self.app.CreatePage(3, safe_origin_name(graph_name, "Graph"), "origin")
        data_ref = _plotxy_data_reference(
            data_book,
            data_sheet,
            x_col,
            y_col,
            y_error_col=y_error_col,
            row_from=row_from,
            row_to=row_to,
        )
        self.run_labtalk(f"plotxy iy:={data_ref} plot:={ptype} ogl:=[{graph}]Layer1;")
        if title:
            self.run_labtalk(f'label -n title -s "{quote_origin_text(title)}"; title.x = 50; title.y = 95;')
        return OperationResult(True, "Graph created", {"graph_name": graph, "plot_type": plot_type})

    def create_graph_from_template(self, graph_name: str, template_path: str | Path) -> OperationResult:
        path = Path(template_path)
        if not path.is_file():
            return OperationResult(False, f"Graph template file not found: {path}")
        template_arg = str(path)
        if path.is_absolute():
            self.run_labtalk(f'cd "{quote_labtalk(to_origin_path(path.parent))}";')
            template_arg = path.name
        graph = self.app.CreatePage(3, safe_origin_name(graph_name, "Graph"), template_arg)
        return OperationResult(True, "Graph created from template", {"graph_name": graph, "template_path": str(path)})

    def _xy_template_normalize_ranges(
        self,
        xy_ranges: Iterable[dict[str, object]],
        safe_book: str,
    ) -> OperationResult | tuple[list[str], list[dict[str, object]], list[int | None]]:
        rendered_ranges: list[str] = []
        normalized_ranges: list[dict[str, object]] = []
        explicit_layer_indices: list[int | None] = []
        for raw in xy_ranges:
            if not isinstance(raw, dict):
                return OperationResult(False, "Every template XY range must be an object")
            try:
                x_col = int(raw.get("x_col"))
                y_col = int(raw.get("y_col"))
                row_from = int(raw.get("row_from"))
                row_to = int(raw.get("row_to"))
            except (TypeError, ValueError):
                return OperationResult(False, "Template XY range has nonnumeric column or row indices")
            if min(x_col, y_col, row_from) < 1 or row_to < row_from:
                return OperationResult(False, "Template XY range has invalid column or row bounds")
            range_book_value = raw.get("book_name")
            range_book: str | None = None
            if range_book_value is not None:
                range_book = str(range_book_value).strip()
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", range_book):
                    return OperationResult(False, "Template XY range has an unsafe workbook internal name")
            sheet_value = raw.get("sheet_index")
            normalized: dict[str, object] = {
                "x_col": x_col,
                "y_col": y_col,
                "row_from": row_from,
                "row_to": row_to,
            }
            if range_book is not None:
                normalized["book_name"] = range_book
            layer_value = raw.get("layer_index")
            layer_index: int | None = None
            if layer_value is not None:
                if isinstance(layer_value, bool):
                    return OperationResult(False, "Template XY range graph layer index must be a positive integer")
                try:
                    layer_index = int(layer_value)
                except (TypeError, ValueError):
                    return OperationResult(False, "Template XY range has a nonnumeric graph layer index")
                if isinstance(layer_value, float) and not layer_value.is_integer():
                    return OperationResult(False, "Template XY range graph layer index must be a positive integer")
                if layer_index < 1:
                    return OperationResult(False, "Template XY range graph layer index must be positive")
                normalized["layer_index"] = layer_index
            if sheet_value is None and range_book is None:
                rendered_ranges.append(f"({x_col},{y_col}[{row_from}:{row_to}])")
            else:
                if sheet_value is None:
                    sheet_index = 1
                else:
                    try:
                        sheet_index = int(sheet_value)
                    except (TypeError, ValueError):
                        return OperationResult(False, "Template XY range has a nonnumeric worksheet index")
                if sheet_index < 1:
                    return OperationResult(False, "Template XY range worksheet index must be positive")
                rendered_ranges.append(
                    f"[{range_book or safe_book}]{sheet_index}!"
                    f"({x_col}[{row_from}:{row_to}],{y_col}[{row_from}:{row_to}])"
                )
                normalized["sheet_index"] = sheet_index
            normalized_ranges.append(normalized)
            explicit_layer_indices.append(layer_index)
        if not rendered_ranges:
            return OperationResult(False, "No template XY ranges were provided")
        return rendered_ranges, normalized_ranges, explicit_layer_indices

    def _xy_template_normalize_group_and_stack(
        self,
        group_layer_indices: Iterable[int] | None,
        individual_stack_offsets: Iterable[dict[str, object]] | None,
    ) -> OperationResult | tuple[set[int], list[dict[str, float | int]]]:
        requested_group_layers: set[int] = set()
        if group_layer_indices is not None:
            for raw_layer_index in group_layer_indices:
                if isinstance(raw_layer_index, bool):
                    return OperationResult(
                        False,
                        "Template plot-group layer index must be a positive integer",
                    )
                try:
                    layer_index = int(raw_layer_index)
                except (TypeError, ValueError):
                    return OperationResult(
                        False,
                        "Template plot-group layer index is nonnumeric",
                    )
                if (
                    isinstance(raw_layer_index, float)
                    and not raw_layer_index.is_integer()
                ) or layer_index < 1:
                    return OperationResult(
                        False,
                        "Template plot-group layer index must be a positive integer",
                    )
                requested_group_layers.add(layer_index)

        normalized_stack_offsets: list[dict[str, float | int]] = []
        for raw_offset in individual_stack_offsets or ():
            if not isinstance(raw_offset, dict):
                return OperationResult(
                    False,
                    "Every individual stack-offset contract must be an object",
                )
            try:
                layer_index = int(raw_offset.get("layer_index"))
                plot_index = int(raw_offset.get("plot_index"))
                x_offset = float(raw_offset.get("x_offset", 0.0))
                y_offset = float(raw_offset.get("y_offset", 0.0))
                x_multiplier = float(raw_offset.get("x_multiplier", 1.0))
                y_multiplier = float(raw_offset.get("y_multiplier", 1.0))
            except (TypeError, ValueError, OverflowError):
                return OperationResult(
                    False,
                    "Individual stack-offset contract contains a nonnumeric value",
                )
            if layer_index < 1 or plot_index < 1:
                return OperationResult(
                    False,
                    "Individual stack-offset layer and plot indices must be positive",
                )
            if not all(
                math.isfinite(value)
                for value in (x_offset, y_offset, x_multiplier, y_multiplier)
            ):
                return OperationResult(
                    False,
                    "Individual stack-offset values must be finite",
                )
            normalized_stack_offsets.append(
                {
                    "layer_index": layer_index,
                    "plot_index": plot_index,
                    "x_offset": x_offset,
                    "y_offset": y_offset,
                    "x_multiplier": x_multiplier,
                    "y_multiplier": y_multiplier,
                }
            )
        return requested_group_layers, normalized_stack_offsets

    def _xy_template_plot_explicit_layers(
        self,
        safe_graph: str,
        path: Path,
        ptype: int,
        rendered_ranges: list[str],
        normalized_ranges: list[dict[str, object]],
        explicit_layer_indices: list[int | None],
        *,
        rescale: bool,
        legend: bool,
    ) -> OperationResult | dict[int, dict[str, float]]:
        for normalized, layer_index in zip(normalized_ranges, explicit_layer_indices):
            normalized.setdefault("layer_index", layer_index or 1)
        # Origin's template resolver prefers installed templates when it
        # receives only a basename.  Scientific product names such as
        # XRD can collide with Origin's own system templates, silently
        # producing a valid-looking but completely different graph.
        # CreatePage accepts an absolute path (including Unicode paths),
        # so keep the detached asset identity explicit.
        template_arg = str(path.resolve())
        if path.is_absolute():
            # Keep this best-effort for compatibility with
            # ``create_graph_from_template``: Origin can still resolve a
            # template filename after ``cd`` reports a nonzero status.
            self.run_labtalk(f'cd "{quote_labtalk(to_origin_path(path.parent))}";')
        try:
            created_graph = self.app.CreatePage(3, safe_graph, template_arg)
        except Exception as exc:
            return OperationResult(
                False,
                f"Origin could not create a blank graph from template: {path.name}: {exc}",
                {"graph_name": safe_graph, "template_path": str(path)},
            )
        if not created_graph:
            return OperationResult(
                False,
                f"Origin could not create a blank graph from template: {path.name}",
                {"graph_name": safe_graph, "template_path": str(path)},
            )
        template_axis_scales: dict[int, dict[str, float]] = {}
        for layer_index in sorted(
            {int(item["layer_index"]) for item in normalized_ranges}
        ):
            variables = {
                # Keep LabTalk numeric identifiers short.  Older Origin
                # engines truncate long identifiers, which can make the
                # five values alias one another silently.
                "x_from": f"rt{layer_index}xf",
                "x_to": f"rt{layer_index}xt",
                "y_from": f"rt{layer_index}yf",
                "y_to": f"rt{layer_index}yt",
                "link": f"rt{layer_index}lk",
            }
            captured = self.run_labtalk(
                f'win -a "{quote_labtalk(safe_graph)}"; layer -s {layer_index}; '
                f'{variables["x_from"]}=layer.x.from; '
                f'{variables["x_to"]}=layer.x.to; '
                f'{variables["y_from"]}=layer.y.from; '
                f'{variables["y_to"]}=layer.y.to; '
                f'{variables["link"]}=layer.link;'
            )
            if not captured.ok:
                return OperationResult(
                    False,
                    "Origin template axis scales could not be captured before plotting",
                    {"graph_name": safe_graph, "layer_index": layer_index},
                )
            scale: dict[str, float] = {}
            for key, variable in variables.items():
                try:
                    value = float(
                        self.get_labtalk_variable(variable).payload.get("value")
                    )
                except (TypeError, ValueError, OverflowError):
                    return OperationResult(
                        False,
                        "Origin template axis scale readback was nonnumeric",
                        {
                            "graph_name": safe_graph,
                            "layer_index": layer_index,
                            "property": key,
                        },
                    )
                if not math.isfinite(value):
                    return OperationResult(
                        False,
                        "Origin template axis scale readback was not finite",
                        {
                            "graph_name": safe_graph,
                            "layer_index": layer_index,
                            "property": key,
                        },
                    )
                scale[key] = value
            template_axis_scales[layer_index] = scale
        for rendered_range, normalized in zip(rendered_ranges, normalized_ranges):
            layer_index = int(normalized["layer_index"])
            command = (
                f"plotxy iy:={rendered_range} plot:={ptype} size:=-1 "
                f"rescale:={1 if rescale else 0} legend:={1 if legend else 0} "
                # Target by one-based layer index.  Reviewed overlay
                # templates commonly rename layers (for example RightY),
                # so synthesizing ``Layer2`` can report success while
                # adding no plot at all.
                f"ogl:=[{safe_graph}]{layer_index};"
            )
            plotted = self.run_labtalk(command)
            if not plotted.ok:
                return OperationResult(
                    False,
                    f"Origin plotxy failed for graph layer {layer_index} from template: {path.name}",
                    {
                        "graph_name": safe_graph,
                        "template_path": str(path),
                        "layer_index": layer_index,
                    },
                )
        return template_axis_scales

    def _xy_template_verify_plot_counts(
        self,
        safe_graph: str,
        path: Path,
        normalized_ranges: list[dict[str, object]],
        uses_explicit_layers: bool,
    ) -> OperationResult | tuple[dict[int, int], int]:
        if uses_explicit_layers:
            expected_by_layer: dict[int, int] = {}
            for normalized in normalized_ranges:
                layer_index = int(normalized["layer_index"])
                expected_by_layer[layer_index] = expected_by_layer.get(layer_index, 0) + 1
            actual_plot_count = 0
            for layer_index, expected_count in expected_by_layer.items():
                layer = self._graph_layer(safe_graph, layer_index)
                if layer is None:
                    return OperationResult(
                        False,
                        f"Origin template graph layer {layer_index} was not created",
                        {
                            "graph_name": safe_graph,
                            "template_path": str(path),
                            "layer_index": layer_index,
                        },
                    )
                actual_count = int(layer.DataPlots.Count)
                if actual_count != expected_count:
                    return OperationResult(
                        False,
                        "Origin template graph layer plot count does not match the explicit XY ranges",
                        {
                            "graph_name": safe_graph,
                            "template_path": str(path),
                            "layer_index": layer_index,
                            "expected_plot_count": expected_count,
                            "actual_plot_count": actual_count,
                        },
                    )
                actual_plot_count += actual_count
            return expected_by_layer, actual_plot_count

        layer = self._graph_layer(safe_graph, 1)
        if layer is None:
            return OperationResult(
                False,
                "Origin plotxy returned success but the requested template graph was not created",
                {"graph_name": safe_graph, "template_path": str(path)},
            )
        actual_plot_count = int(layer.DataPlots.Count)
        if actual_plot_count != len(normalized_ranges):
            return OperationResult(
                False,
                "Origin template graph plot count does not match the explicit XY ranges",
                {
                    "graph_name": safe_graph,
                    "template_path": str(path),
                    "expected_plot_count": len(normalized_ranges),
                    "actual_plot_count": actual_plot_count,
                },
            )
        return {1: len(normalized_ranges)}, actual_plot_count

    def _xy_template_apply_groups(
        self,
        safe_graph: str,
        path: Path,
        uses_explicit_layers: bool,
        requested_group_layers: set[int],
        available_layer_counts: dict[int, int],
        group_plots: bool,
    ) -> OperationResult | None:
        if group_plots and not requested_group_layers:
            if uses_explicit_layers:
                requested_group_layers.update(
                    layer_index
                    for layer_index, expected_count in available_layer_counts.items()
                    if expected_count > 1
                )
            else:
                requested_group_layers.add(1)

        for layer_index in sorted(requested_group_layers):
            expected_count = available_layer_counts.get(layer_index, 0)
            if expected_count < 2:
                return OperationResult(
                    False,
                    "Origin template plot grouping requires at least two plots in the requested layer",
                    {
                        "graph_name": safe_graph,
                        "template_path": str(path),
                        "layer_index": layer_index,
                        "plot_count": expected_count,
                    },
                )
            grouped = self.run_labtalk(
                f'win -a "{quote_labtalk(safe_graph)}"; '
                f"layer -s {layer_index}; layer -g;"
            )
            if not grouped.ok:
                return OperationResult(
                    False,
                    "Origin template graph plots could not be grouped",
                    {
                        "graph_name": safe_graph,
                        "template_path": str(path),
                        "layer_index": layer_index,
                    },
                )
        return None

    def _xy_template_apply_stack_offsets(
        self,
        safe_graph: str,
        normalized_stack_offsets: list[dict[str, float | int]],
    ) -> OperationResult | list[dict[str, object]]:
        stack_offsets_by_layer: dict[int, list[dict[str, float | int]]] = {}
        for contract in normalized_stack_offsets:
            stack_offsets_by_layer.setdefault(int(contract["layer_index"]), []).append(
                contract
            )
        stack_readback: list[dict[str, object]] = []
        for layer_index, contracts in sorted(stack_offsets_by_layer.items()):
            layer = self._graph_layer(safe_graph, layer_index)
            if layer is None:
                return OperationResult(
                    False,
                    "Origin individual stack-offset target layer was not created",
                    {"graph_name": safe_graph, "layer_index": layer_index},
                )
            x_enabled = any(
                float(contract["x_offset"]) != 0.0
                or float(contract["x_multiplier"]) != 1.0
                for contract in contracts
            )
            y_enabled = any(
                float(contract["y_offset"]) != 0.0
                or float(contract["y_multiplier"]) != 1.0
                for contract in contracts
            )
            configured = self.run_labtalk(
                f'win -a "{quote_labtalk(safe_graph)}"; '
                f"layer -s {layer_index}; "
                f"layer -b s 4 {1 if x_enabled else 0} {1 if y_enabled else 0};"
            )
            if not configured.ok:
                return OperationResult(
                    False,
                    "Origin individual stack-offset mode could not be enabled",
                    {"graph_name": safe_graph, "layer_index": layer_index},
                )
            for contract in sorted(contracts, key=lambda item: int(item["plot_index"])):
                plot_index = int(contract["plot_index"])
                if plot_index > int(layer.DataPlots.Count):
                    return OperationResult(
                        False,
                        "Origin individual stack-offset plot index is out of range",
                        {
                            "graph_name": safe_graph,
                            "layer_index": layer_index,
                            "plot_index": plot_index,
                        },
                    )
                plot_name = str(layer.DataPlots.Item(plot_index - 1).Name)
                expected = {
                    "sx": float(contract["x_offset"]),
                    "sy": float(contract["y_offset"]),
                    "sxs": float(contract["x_multiplier"]),
                    "sys": float(contract["y_multiplier"]),
                }
                enabled_options = (
                    ({"sx", "sxs"} if x_enabled else set())
                    | ({"sy", "sys"} if y_enabled else set())
                )
                commands = " ".join(
                    f"set {plot_name} -{option} {value:.17g};"
                    for option, value in expected.items()
                    if option in enabled_options
                )
                applied = self.run_labtalk(commands) if commands else OperationResult(
                    True,
                    "No enabled stack-offset dimension required a write",
                )
                if not applied.ok:
                    return OperationResult(
                        False,
                        "Origin individual stack-offset values could not be applied",
                        {
                            "graph_name": safe_graph,
                            "layer_index": layer_index,
                            "plot_index": plot_index,
                            "plot_name": plot_name,
                        },
                    )
                actual: dict[str, float] = {}
                for option, expected_value in expected.items():
                    variable = f"__rdop_stack_{layer_index}_{plot_index}_{option}"
                    queried = self.run_labtalk(
                        f"get {plot_name} -{option} {variable};"
                    )
                    if not queried.ok:
                        return OperationResult(
                            False,
                            "Origin individual stack-offset readback failed",
                            {
                                "graph_name": safe_graph,
                                "layer_index": layer_index,
                                "plot_index": plot_index,
                                "option": option,
                            },
                        )
                    try:
                        actual_value = float(
                            self.get_labtalk_variable(variable).payload.get("value")
                        )
                    except (TypeError, ValueError, OverflowError):
                        return OperationResult(
                            False,
                            "Origin individual stack-offset readback was nonnumeric",
                            {
                                "graph_name": safe_graph,
                                "layer_index": layer_index,
                                "plot_index": plot_index,
                                "option": option,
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
                            "Origin individual stack-offset readback did not match the contract",
                            {
                                "graph_name": safe_graph,
                                "layer_index": layer_index,
                                "plot_index": plot_index,
                                "option": option,
                                "expected": expected_value,
                                "actual": actual_value,
                            },
                        )
                    actual[option] = actual_value
                stack_readback.append(
                    {
                        "layer_index": layer_index,
                        "plot_index": plot_index,
                        "plot_name": plot_name,
                        **actual,
                    }
                )
        return stack_readback

    def _xy_template_restore_axis_scales(
        self,
        safe_graph: str,
        template_axis_scales: dict[int, dict[str, float]],
    ) -> OperationResult | dict[int, dict[str, float]]:
        axis_scale_readback: dict[int, dict[str, float]] = {}
        for layer_index, scale in sorted(template_axis_scales.items()):
            # Linked overlay layers derive their scales from their parent.
            # Restoring an inherited scale directly can break the link; only
            # restore independent layers whose native range was changed by
            # plot insertion or Individual Stack mode.
            if int(round(scale["link"])) != 0:
                continue
            restored = self.run_labtalk(
                f'win -a "{quote_labtalk(safe_graph)}"; layer -s {layer_index}; '
                f'layer.x.from={scale["x_from"]:.17g}; '
                f'layer.x.to={scale["x_to"]:.17g}; '
                f'layer.y.from={scale["y_from"]:.17g}; '
                f'layer.y.to={scale["y_to"]:.17g};'
            )
            if not restored.ok:
                return OperationResult(
                    False,
                    "Origin template axis scales could not be restored after plotting",
                    {"graph_name": safe_graph, "layer_index": layer_index},
                )
            variables = {
                "x_from": f"rr{layer_index}xf",
                "x_to": f"rr{layer_index}xt",
                "y_from": f"rr{layer_index}yf",
                "y_to": f"rr{layer_index}yt",
            }
            queried = self.run_labtalk(
                " ".join(
                    [
                        f'{variables["x_from"]}=layer.x.from;',
                        f'{variables["x_to"]}=layer.x.to;',
                        f'{variables["y_from"]}=layer.y.from;',
                        f'{variables["y_to"]}=layer.y.to;',
                    ]
                )
            )
            if not queried.ok:
                return OperationResult(
                    False,
                    "Origin restored axis scale readback failed",
                    {"graph_name": safe_graph, "layer_index": layer_index},
                )
            actual_scale: dict[str, float] = {}
            for key, variable in variables.items():
                actual_value = float(
                    self.get_labtalk_variable(variable).payload.get("value")
                )
                if not math.isclose(
                    actual_value,
                    scale[key],
                    rel_tol=1e-12,
                    abs_tol=1e-9,
                ):
                    return OperationResult(
                        False,
                        "Origin restored axis scale did not match the template: "
                        f"layer {layer_index}, {key}, expected {scale[key]:.17g}, "
                        f"actual {actual_value:.17g}",
                        {
                            "graph_name": safe_graph,
                            "layer_index": layer_index,
                            "property": key,
                            "expected": scale[key],
                            "actual": actual_value,
                        },
                    )
                actual_scale[key] = actual_value
            axis_scale_readback[layer_index] = actual_scale
        return axis_scale_readback

    def create_graph_from_xy_pairs_template(
        self,
        graph_name: str,
        template_path: str | Path,
        data_book: str,
        xy_ranges: Iterable[dict[str, object]],
        *,
        plot_type: str = "line+symbol",
        rescale: bool = False,
        legend: bool = False,
        group_plots: bool = False,
        group_layer_indices: Iterable[int] | None = None,
        individual_stack_offsets: Iterable[dict[str, object]] | None = None,
        plot_format_contracts: Iterable[dict[str, object]] | None = None,
    ) -> OperationResult:
        """Create a fresh graph from one OTP/OTPU and explicit worksheet X/Y ranges.

        Passing the absolute template path directly to ``plotxy`` loads the
        complete graph-template format tree.  This preserves formatting that a
        partial property replay cannot represent, including rich-text axis
        titles, font sizes, legend geometry, plot holders, axes, and layout.
        """

        path = Path(template_path)
        if not path.is_file() or path.suffix.casefold() not in {".otp", ".otpu"}:
            return OperationResult(False, f"Graph template file not found or unsupported: {path}")
        ptype = PLOT_TYPES.get(plot_type)
        if ptype is None:
            return OperationResult(False, f"Unsupported plot type: {plot_type}")
        safe_graph = safe_origin_name(graph_name, "Graph")
        safe_book = str(data_book).strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", safe_book):
            return OperationResult(False, "Worksheet book has an unsafe internal name for template plotting")

        range_bundle = self._xy_template_normalize_ranges(xy_ranges, safe_book)
        if isinstance(range_bundle, OperationResult):
            return range_bundle
        rendered_ranges, normalized_ranges, explicit_layer_indices = range_bundle

        option_bundle = self._xy_template_normalize_group_and_stack(
            group_layer_indices,
            individual_stack_offsets,
        )
        if isinstance(option_bundle, OperationResult):
            return option_bundle
        requested_group_layers, normalized_stack_offsets = option_bundle

        normalized_formats = _normalize_plot_format_contracts(plot_format_contracts)
        if not normalized_formats.ok:
            return normalized_formats
        normalized_plot_formats = normalized_formats.payload["plot_format_contracts"]

        activated = self.run_labtalk(f'win -a "{quote_labtalk(safe_book)}"; layer -s 1;')
        if not activated.ok:
            return OperationResult(False, f"Could not activate template data workbook: {safe_book}")

        uses_explicit_layers = any(index is not None for index in explicit_layer_indices)
        if uses_explicit_layers:
            explicit_plot = self._xy_template_plot_explicit_layers(
                safe_graph,
                path,
                ptype,
                rendered_ranges,
                normalized_ranges,
                explicit_layer_indices,
                rescale=rescale,
                legend=legend,
            )
            if isinstance(explicit_plot, OperationResult):
                return explicit_plot
            template_axis_scales = explicit_plot
        else:
            template_axis_scales = {}
            template = quote_labtalk(to_origin_path(path.resolve()))
            command = (
                f"plotxy iy:=({','.join(rendered_ranges)}) plot:={ptype} size:=-1 "
                f"rescale:={1 if rescale else 0} legend:={1 if legend else 0} "
                f'ogl:=[<new template:="{template}" name:="{quote_labtalk(safe_graph)}">];'
            )
            plotted = self.run_labtalk(command)
            if not plotted.ok:
                return OperationResult(
                    False,
                    f"Origin plotxy failed to create graph from template: {path.name}",
                    {"graph_name": safe_graph, "template_path": str(path)},
                )

        verified_counts = self._xy_template_verify_plot_counts(
            safe_graph,
            path,
            normalized_ranges,
            uses_explicit_layers,
        )
        if isinstance(verified_counts, OperationResult):
            return verified_counts
        available_layer_counts, actual_plot_count = verified_counts

        grouped_error = self._xy_template_apply_groups(
            safe_graph,
            path,
            uses_explicit_layers,
            requested_group_layers,
            available_layer_counts,
            group_plots,
        )
        if grouped_error is not None:
            return grouped_error

        format_result = self._apply_normalized_plot_format_contracts(
            safe_graph,
            normalized_plot_formats,
        )
        if not format_result.ok:
            return format_result
        plot_format_readback = list(
            format_result.payload.get("plot_format_readback", [])
        )

        stack_result = self._xy_template_apply_stack_offsets(
            safe_graph,
            normalized_stack_offsets,
        )
        if isinstance(stack_result, OperationResult):
            return stack_result

        axis_scale_result = self._xy_template_restore_axis_scales(
            safe_graph,
            template_axis_scales,
        )
        if isinstance(axis_scale_result, OperationResult):
            return axis_scale_result

        return OperationResult(
            True,
            "Graph created from absolute template with explicit X/Y ranges",
            {
                "graph_name": safe_graph,
                "template_path": str(path),
                "plot_type": plot_type,
                "group_plots": bool(group_plots),
                "group_layer_indices": sorted(requested_group_layers),
                "individual_stack_offsets": normalized_stack_offsets,
                "individual_stack_readback": stack_result,
                "plot_format_contracts": normalized_plot_formats,
                "plot_format_readback": plot_format_readback,
                "template_axis_scales": template_axis_scales,
                "axis_scale_readback": axis_scale_result,
                "xy_ranges": normalized_ranges,
                "plot_count": actual_plot_count,
            },
        )

    def add_plot_to_graph(
        self,
        graph_name: str,
        data_book: str,
        data_sheet: str,
        x_col: int,
        y_col: int,
        plot_type: str = "line",
        y_error_col: int = 0,
        row_from: int = 0,
        row_to: int = 0,
    ) -> OperationResult:
        ptype = PLOT_TYPES.get(plot_type)
        if ptype is None:
            return OperationResult(False, f"Unsupported plot type: {plot_type}")
        data_ref = _plotxy_data_reference(
            data_book,
            data_sheet,
            x_col,
            y_col,
            y_error_col=y_error_col,
            row_from=row_from,
            row_to=row_to,
        )
        self.run_labtalk(f"plotxy iy:={data_ref} plot:={ptype} ogl:=[{graph_name}]Layer1;")
        return OperationResult(True, "Plot added", {"graph_name": graph_name, "plot_type": plot_type})
