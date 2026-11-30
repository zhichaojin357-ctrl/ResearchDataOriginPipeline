"""Graph export, template save, and direct-label/layer inspection methods."""
from __future__ import annotations

import re
from numbers import Integral
from pathlib import Path
from typing import Iterable

from src.origin.legend_layout import (
    _find_graph_object,
    _finite_graph_label_pair,
    _graph_object_infos,
)

from .common import (
    MAX_EXPORT_DPI,
    MIN_EXPORT_DPI,
    RASTER_EXPORT_FORMATS,
    OperationResult,
    _wait_for_file,
    normalize_export_path,
    quote_labtalk,
    to_origin_path,
)


class GraphObjectsMixin:
    """Graph/template export and native text-object/layer inspection operations."""

    def export_graph(
        self,
        graph_name: str,
        file_path: str | Path,
        export_format: str = "tif",
        dpi: int = 600,
        timeout_seconds: float = 8.0,
        pixel_width: int | None = None,
    ) -> OperationResult:
        try:
            output_path, resolved_format = normalize_export_path(file_path, export_format)
        except ValueError as exc:
            return OperationResult(False, str(exc))
        if (
            isinstance(dpi, bool)
            or not isinstance(dpi, Integral)
            or not MIN_EXPORT_DPI <= int(dpi) <= MAX_EXPORT_DPI
        ):
            return OperationResult(
                False,
                f"Export DPI must be an integer between {MIN_EXPORT_DPI} and {MAX_EXPORT_DPI}, got {dpi!r}",
            )
        resolved_dpi = int(dpi)
        if pixel_width is not None and (
            isinstance(pixel_width, bool)
            or not isinstance(pixel_width, Integral)
            or int(pixel_width) <= 0
        ):
            return OperationResult(
                False,
                f"Export pixel width must be a positive integer, got {pixel_width!r}",
            )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        folder = quote_labtalk(to_origin_path(output_path.parent))
        filename = quote_labtalk(output_path.stem)
        graph = quote_labtalk(graph_name)
        activated = self.run_labtalk(f'win -a "{graph}";')
        if not activated.ok:
            return OperationResult(
                False,
                f"Origin graph page does not exist or could not be activated: {graph_name}",
                {"graph_name": graph_name},
            )
        if output_path.exists():
            output_path.unlink()
        raster_dpi_setting = (
            (
                " sysopts:=0"
                " tr.Margin:=2"
                + (
                    f" tr1.Unit:=2 tr1.Width:={int(pixel_width)}"
                    if pixel_width is not None
                    else ""
                )
                + f" tr2.{resolved_format.upper()}.dotsperinch:={resolved_dpi}"
            )
            if resolved_format in RASTER_EXPORT_FORMATS
            else ""
        )
        ok = self.run_labtalk(
            f'expGraph type:={resolved_format} path:="{folder}" filename:="{filename}" '
            f"overwrite:=replace{raster_dpi_setting};"
        )
        if not ok.ok:
            return OperationResult(False, f"Origin expGraph failed for {graph_name}")
        if not _wait_for_file(output_path, timeout_seconds):
            return OperationResult(False, f"No exported file produced at {output_path}", {"file_path": str(output_path)})
        return OperationResult(True, "Graph exported", {"graph_name": graph_name, "file_path": str(output_path)})

    def save_graph_template(
        self,
        graph_name: str,
        file_path: str | Path,
        timeout_seconds: float = 8.0,
    ) -> OperationResult:
        output_path = Path(file_path)
        if output_path.suffix.casefold() != ".otpu":
            output_path = output_path.with_suffix(".otpu")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        if output_path.exists():
            output_path.unlink()
        graph = quote_labtalk(graph_name)
        template_name = quote_labtalk(output_path.stem)
        output_folder = quote_labtalk(to_origin_path(output_path.parent.resolve()))
        self.run_labtalk(f'win -a "{graph}";')
        ok = self.run_labtalk(
            f'template_saveas pg:={graph} category:="ResearchDataOrigin" '
            f'template:="{template_name}" filepath:="{output_folder}" '
            'emf:=0 bmp:=0 loadsys:=0;'
        )
        if not ok.ok:
            return OperationResult(False, f"Origin template_saveas failed for {graph_name}", {"file_path": str(output_path)})
        if not _wait_for_file(output_path, timeout_seconds):
            return OperationResult(False, f"No graph template produced at {output_path}", {"file_path": str(output_path)})
        return OperationResult(True, "Graph template saved", {"graph_name": graph_name, "file_path": str(output_path)})

    def export_all_graphs(self, output_dir: str | Path, export_format: str = "tif", dpi: int = 600) -> OperationResult:
        pages = self.list_worksheets()
        graph_pages = [item["name"] for item in pages.payload.get("pages", []) if item.get("type") == "graph"]
        exported = []
        failures = []
        for graph_name in graph_pages:
            result = self.export_graph(str(graph_name), Path(output_dir) / f"{graph_name}.{export_format}", export_format, dpi)
            if result.ok:
                exported.append(result.payload["file_path"])
            else:
                failures.append({"graph_name": graph_name, "message": result.message})
        return OperationResult(
            not failures,
            "All graphs exported" if not failures else "Some graph exports failed",
            {"exported": exported, "failures": failures},
        )

    def replace_graph_direct_labels(
        self,
        graph_name: str,
        labels: Iterable[dict[str, object]],
        *,
        remove_names: Iterable[str] = (),
        hide_legend: bool = True,
    ) -> OperationResult:
        """Create current-data native Origin text labels and read them back.

        Each label must provide ``name`` and ``text`` plus either page
        coordinates (``left``/``top``) or layer data coordinates (``x``/``y``).
        Only explicitly named objects are removed or replaced.
        """

        graph = quote_labtalk(graph_name)
        normalized: list[dict[str, object]] = []
        names: set[str] = set()
        for raw in labels:
            if not isinstance(raw, dict):
                return OperationResult(False, "Every direct-label specification must be an object")
            name = str(raw.get("name") or "").strip()
            text = str(raw.get("text") or "").strip()
            if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,39}", name) is None:
                return OperationResult(False, f"Invalid Origin graph-object name: {name!r}")
            if name.casefold() in names:
                return OperationResult(False, f"Duplicate Origin graph-object name: {name}")
            if not text:
                return OperationResult(False, f"Origin direct label {name} has empty text")
            page_position = _finite_graph_label_pair(raw, "left", "top")
            data_position = _finite_graph_label_pair(raw, "x", "y")
            if (page_position is None) == (data_position is None):
                return OperationResult(
                    False,
                    f"Origin direct label {name} requires exactly one position kind",
                )
            names.add(name.casefold())
            normalized.append(
                {
                    **raw,
                    "name": name,
                    "text": text,
                    "page_position": page_position,
                    "data_position": data_position,
                }
            )

        removals: list[str] = []
        for raw_name in remove_names:
            name = str(raw_name or "").strip()
            if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,39}", name) is None:
                return OperationResult(False, f"Invalid removable graph-object name: {name!r}")
            if name not in removals:
                removals.append(name)

        layer = self._graph_layer(graph_name, 1)
        if layer is None:
            return OperationResult(False, f"Graph layer not found: [{graph_name}]Layer1")
        activated = self.run_labtalk(f'win -a "{graph}";')
        if not activated.ok:
            return OperationResult(False, f"Graph could not be activated: {graph_name}")
        if hide_legend:
            hidden = self.run_labtalk("legend.show=0;")
            if not hidden.ok:
                return OperationResult(False, "Origin graph legend could not be hidden")
        for name in removals:
            removed = self.run_labtalk(f"label -r {name};")
            if not removed.ok:
                return OperationResult(False, f"Origin graph object could not be removed: {name}")

        for spec in normalized:
            name = str(spec["name"])
            created = self.run_labtalk(f'label -n {name} -s " ";')
            if not created.ok:
                return OperationResult(False, f"Origin direct label could not be created: {name}")
            layer = self._graph_layer(graph_name, 1)
            graph_object = _find_graph_object(layer, name) if layer is not None else None
            if graph_object is None:
                return OperationResult(False, f"Origin direct label was not readable: {name}")
            try:
                graph_object.Text = str(spec["text"])
            except Exception as exc:
                return OperationResult(False, f"Origin direct-label text write failed for {name}: {exc}")
            font_name = str(spec.get("font_name") or "Arial")
            font_size = int(spec.get("font_size") or 26)
            color = int(spec.get("color") or 1)
            styled = self.run_labtalk(
                f"{name}.font=font({quote_labtalk(font_name)}); "
                f"{name}.fsize={font_size}; "
                f"{name}.color={'color(black)' if color == 1 else color};"
            )
            if not styled.ok:
                return OperationResult(False, f"Origin direct-label style failed for {name}")
            page_position = spec.get("page_position")
            data_position = spec.get("data_position")
            if isinstance(page_position, tuple):
                attached = self.run_labtalk(f"{name}.attach=1;")
                if not attached.ok:
                    return OperationResult(False, f"Origin direct label could not attach to page: {name}")
                try:
                    graph_object.Left = float(page_position[0])
                    graph_object.Top = float(page_position[1])
                except Exception as exc:
                    return OperationResult(False, f"Origin direct-label page positioning failed for {name}: {exc}")
            elif isinstance(data_position, tuple):
                positioned = self.run_labtalk(
                    f"{name}.attach=2; "
                    f"{name}.x={float(data_position[0]):.17g}; "
                    f"{name}.y={float(data_position[1]):.17g};"
                )
                if not positioned.ok:
                    return OperationResult(False, f"Origin direct-label data positioning failed for {name}")

        readback = self.read_graph_text_objects(graph_name, [str(item["name"]) for item in normalized])
        if not readback.ok:
            return readback
        expected_text = {str(item["name"]): str(item["text"]) for item in normalized}
        actual = {
            str(item.get("name") or ""): str(item.get("text") or "")
            for item in readback.payload.get("objects", [])
            if isinstance(item, dict)
        }
        if actual != expected_text:
            return OperationResult(
                False,
                "Origin direct-label text readback did not match",
                {"expected": expected_text, "actual": actual},
            )
        return OperationResult(
            True,
            "Origin native direct labels replaced and read back",
            {
                "graph_name": graph_name,
                "removed_names": removals,
                "objects": readback.payload.get("objects", []),
                "legend_hidden": hide_legend,
            },
        )

    def read_graph_text_objects(
        self,
        graph_name: str,
        names: Iterable[str],
    ) -> OperationResult:
        requested = [str(value or "").strip() for value in names]
        if any(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,39}", name) is None for name in requested):
            return OperationResult(False, "Invalid Origin graph-object name requested")
        if len({name.casefold() for name in requested}) != len(requested):
            return OperationResult(False, "Duplicate Origin graph-object name requested")
        layer = self._graph_layer(graph_name, 1)
        if layer is None:
            return OperationResult(False, f"Graph layer not found: [{graph_name}]Layer1")
        infos = _graph_object_infos(layer)
        records: list[dict[str, object]] = []
        for name in requested:
            matches = [
                value
                for value in infos
                if str(value.get("name") or "").casefold() == name.casefold()
            ]
            if len(matches) != 1:
                return OperationResult(
                    False,
                    f"Origin graph object {name} is missing or not unique",
                    {"name": name, "match_count": len(matches)},
                )
            value = dict(matches[0])
            value.pop("object", None)
            records.append(value)
        return OperationResult(
            True,
            "Origin graph text objects read back",
            {"graph_name": graph_name, "objects": records},
        )

    def _plot_names(self, graph_name: str) -> list[str]:
        names: list[str] = []
        for layer_index in range(1, self._graph_layer_count(graph_name) + 1):
            layer = self._graph_layer(graph_name, layer_index)
            if not layer:
                if names:
                    break
                continue
            data_plots = layer.DataPlots
            names.extend(str(data_plots.Item(index).Name) for index in range(data_plots.Count))
        return names

    def list_graph_text_object_names(self, graph_name: str, layer_index: int = 1) -> OperationResult:
        """Names of the layer's graph objects that carry text (lines and shapes have none)."""
        layer = self._graph_layer(graph_name, layer_index)
        if layer is None:
            return OperationResult(False, f"Graph layer not found: [{graph_name}]Layer{layer_index}")
        texts = {
            str(info["name"]): str(info.get("text") or "")
            for info in _graph_object_infos(layer)
            if str(info.get("text") or "").strip()
        }
        return OperationResult(True, "Origin graph text object names read", {"names": list(texts), "texts": texts})

    def set_graph_text_object_text(self, graph_name: str, layer_index: int, name: str, text: str) -> OperationResult:
        """Replace one text object's rich text and return what Origin stored.

        Origin normalises some markup on write (nested font switches such as
        ``\\f:g(\\f:Arial(x))`` become ``\\f:Arial(x)``), so the caller checks
        the returned text rather than expecting it verbatim.
        """
        layer = self._graph_layer(graph_name, layer_index)
        graph_object = _find_graph_object(layer, name) if layer is not None else None
        if graph_object is None:
            return OperationResult(False, f"Graph text object not found: [{graph_name}]Layer{layer_index}!{name}")
        try:
            graph_object.Text = str(text)
            actual = str(getattr(graph_object, "Text", "") or "")
        except Exception as exc:
            return OperationResult(False, f"Graph text object {name} could not be rewritten: {exc}")
        return OperationResult(True, "Graph text object rewritten", {"name": name, "text": actual})

    def get_graph_layer_count(self, graph_name: str) -> OperationResult:
        activated = self.run_labtalk(
            f'win -a "{quote_labtalk(graph_name)}"; __rdop_page_nlayers=page.nlayers;'
        )
        if not activated.ok:
            return OperationResult(False, f"Could not activate graph: {graph_name}")
        try:
            value = float(self.app.LTVar("__rdop_page_nlayers"))
            count = int(value)
        except (TypeError, ValueError, OverflowError):
            return OperationResult(False, "Graph layer count was not numeric")
        if count <= 0 or count != value:
            return OperationResult(False, "Graph layer count must be a positive integer")
        return OperationResult(True, "Graph layer count read", {"layer_count": count})

    def _graph_layer_count(self, graph_name: str) -> int:
        try:
            self.run_labtalk(f'win -a "{quote_labtalk(graph_name)}"; __rdop_page_nlayers=page.nlayers;')
            count = int(float(self.app.LTVar("__rdop_page_nlayers")))
        except Exception:
            count = 1
        if count <= 0:
            return 1
        return min(count, 24)
