"""Apply the user's explicit plot-style overrides on both formal export routes.

The reviewed template is reproduced and passes its full template gate first.
Only then are the fields the user wrote in ``user_plot_style.yaml`` written
over it.  The graph is saved and reopened again, and the result is accepted
only if every overridden property reads back at the user's value while the
data, the page/layer geometry, the axis ranges and every curve property the
user did not override are unchanged.  The one deliberate exception: when larger
user text would run off the bottom or left page edge, the layer is narrowed just
enough to bring it back (see ``_keep_text_on_page``).  Without explicit user
fields this module does nothing, so the default output is untouched.
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image

from src.core import origin_style_assets as _origin_style_assets_mod
from src.core.template_product_common import ProductContext
from src.origin.user_style import ResolvedPlotStyle, apply_explicit_user_style_overrides, read_plot_long_name


_XPS_KEYS = {"XPS_in_situ", "XPS_non_in_situ"}
_CUSTOM_RGB_KEYS = {"EIS", "Mott-Schottky", "EPR"}
_GEOMETRY_EXPRESSIONS = (
    "page.width",
    "page.height",
    "layer.left",
    "layer.top",
    "layer.width",
    "layer.height",
    "layer.x.from",
    "layer.x.to",
    "layer.y.from",
    "layer.y.to",
)
# Curve properties that Origin may change together with the plot colour.
_COLOR_LINKED_FIELDS = {"color", "line_color", "fill_color", "border_color"}
_LINE_WIDTH_FIELDS = {"line_width_origin_units", "line_width_pt"}
# Layer-box fields _keep_text_on_page may change; everything else stays fixed.
_TEXT_FIT_FIELDS = {"layer.left", "layer.width", "layer.height"}
_TEXT_FIT_STEP_PERCENT = 2.0
_TEXT_FIT_MAX_STEPS = 10
_TEXT_FIT_MARGIN_PAGE_UNITS = 40.0
_TEXT_FIT_RENDER_DPI = 100


def not_requested() -> dict[str, object]:
    return {"requested": False, "status": "not_requested"}


def user_style_curve_plots(
    product_key: str,
    data_snapshot: dict[str, object],
    *,
    sample_plot_limit: int | None = None,
) -> list[dict[str, object]]:
    """Curves that may take curve-level overrides (colour, width, marker size).

    XPS keeps its native line/fill/zero-width helper curves.  XRD keeps its
    reference-card sticks: on the fixed route they sit on layers 2+, on the
    adaptive route they follow the sample curves on layer 1.
    """

    if product_key in _XPS_KEYS:
        return []
    plots = [dict(plot) for plot in data_snapshot.get("plots", []) if isinstance(plot, dict)]
    if product_key == "XRD":
        plots = [
            plot
            for plot in plots
            if int(plot.get("layer_index") or 0) == 1
            and (sample_plot_limit is None or int(plot.get("plot_index") or 0) <= sample_plot_limit)
        ]
    return plots


def apply_and_verify_user_style_overrides(
    operations: object,
    product: ProductContext,
    style: ResolvedPlotStyle,
    *,
    graph_name: str,
    runtime_origin: Path,
    sample_plot_limit: int | None = None,
) -> tuple[dict[str, object], str | None]:
    """Override, save, reopen and verify.  Returns (record, failure message)."""

    if not style.explicit_fields:
        return not_requested(), None
    prefer_custom_rgb = product.product_key in _CUSTOM_RGB_KEYS
    before_data = _origin_style_assets_mod.read_graph_data_snapshot(
        operations,
        graph_name,
        source_label=product.origin_file.name,
        prefer_custom_rgb=prefer_custom_rgb,
    )
    before_geometry = _read_geometry(operations, graph_name)
    curve_plots = user_style_curve_plots(product.product_key, before_data, sample_plot_limit=sample_plot_limit)
    applied = apply_explicit_user_style_overrides(operations, graph_name, style, curve_plots=curve_plots)
    record: dict[str, object] = {"requested": True, **applied}
    if not applied["ok"]:
        record["status"] = "blocked"
        return record, "User style overrides could not be applied: " + "; ".join(applied["failures"])
    text_fit = _keep_text_on_page(operations, graph_name, runtime_origin.with_name("user_style_text_fit.png"))
    record["text_on_page"] = text_fit
    if not text_fit["ok"]:
        record["status"] = "blocked"
        return record, "User style text does not fit on the page: " + str(text_fit["reason"])
    expected_geometry = _read_geometry(operations, graph_name) if text_fit["steps"] else before_geometry

    saved = operations.save_project(runtime_origin)
    operations.new_project()
    loaded = operations.load_project(runtime_origin)
    if not getattr(saved, "ok", False) or not getattr(loaded, "ok", False):
        record["status"] = "blocked"
        return record, "Project with user style overrides could not be saved and reopened."
    pages = getattr(operations.list_worksheets(), "payload", {}).get("pages", [])
    graphs = [str(page.get("name")) for page in pages if isinstance(page, dict) and page.get("type") == "graph"]
    if graphs.count(graph_name) != 1:
        record["status"] = "blocked"
        return record, f"Graph {graph_name!r} was not uniquely present after the user-style reopen."

    after_data = _origin_style_assets_mod.read_graph_data_snapshot(
        operations,
        graph_name,
        source_label=product.origin_file.name,
        prefer_custom_rgb=prefer_custom_rgb,
    )
    reasons = [
        *_check_targets(operations, graph_name, applied["targets"]),
        *_check_curves(before_data, after_data, applied["plot_contracts"], applied["marker_targets"]),
        *_check_geometry(before_geometry, expected_geometry, allowed=_TEXT_FIT_FIELDS),
        *_check_geometry(expected_geometry, _read_geometry(operations, graph_name)),
    ]
    record["status"] = "verified" if not reasons else "blocked"
    record["verified_property_count"] = len(applied["targets"])
    record["verified_curve_count"] = len(applied["plot_contracts"]) + len(applied["marker_targets"])
    record["reasons"] = reasons
    if reasons:
        return record, "User style overrides did not verify after save/reopen: " + "; ".join(reasons[:5])
    return record, None


def _read(operations: object, expression: str) -> float | None:
    if not operations.run_labtalk(f"__rdop_us = {expression};").ok:
        return None
    try:
        return float(operations.get_labtalk_variable("__rdop_us").payload.get("value"))
    except (TypeError, ValueError):
        return None


def _read_geometry(operations: object, graph_name: str) -> dict[str, float | None]:
    operations.run_labtalk(f'win -a "{graph_name}"; layer -s 1;')
    return {expression: _read(operations, expression) for expression in _GEOMETRY_EXPRESSIONS}


def _check_targets(operations: object, graph_name: str, targets: list[dict[str, object]]) -> list[str]:
    reasons: list[str] = []
    active_layer = None
    texts_by_layer: dict[int, dict[str, str]] = {}
    for target in targets:
        layer = int(target["layer_index"])
        if "text" in target:
            if layer not in texts_by_layer:
                texts_by_layer[layer] = _layer_texts(operations, graph_name, layer)
            actual_text = texts_by_layer[layer].get(str(target["object"]).casefold())
            if actual_text is None or actual_text.replace("\r\n", "\n") != str(target["text"]).replace("\r\n", "\n"):
                reasons.append(f"layer {layer} {target['object']} text reads {actual_text!r}, expected {target['text']!r}")
            continue
        if "long_name" in target:
            actual_name = read_plot_long_name(operations, graph_name, layer, int(target["plot_index"]))
            if actual_name != str(target["long_name"]):
                reasons.append(
                    f"layer {layer} plot {target['plot_index']} long name reads {actual_name!r}, "
                    f"expected {target['long_name']!r}"
                )
            active_layer = None
            continue
        if layer != active_layer:
            operations.run_labtalk(f'win -a "{graph_name}"; layer -s {layer};')
            active_layer = layer
        actual = _read(operations, str(target["property"]))
        expected = float(target["value"])
        if actual is None or not math.isclose(actual, expected, rel_tol=1e-6, abs_tol=1e-6):
            reasons.append(f"layer {layer} {target['property']} reads {actual}, expected {expected:g}")
    return reasons


def _layer_texts(operations: object, graph_name: str, layer: int) -> dict[str, str]:
    result = operations.list_graph_text_object_names(graph_name, layer)
    texts = (getattr(result, "payload", {}) or {}).get("texts", {}) if getattr(result, "ok", False) else {}
    return {str(name).casefold(): str(text) for name, text in texts.items()}


def _check_geometry(
    before: dict[str, float | None],
    after: dict[str, float | None],
    *,
    allowed: set[str] = frozenset(),
) -> list[str]:
    return [
        f"{key} changed from {before[key]} to {after.get(key)}"
        for key in _GEOMETRY_EXPRESSIONS
        if key not in allowed
        and before.get(key) is not None
        and (after.get(key) is None or not math.isclose(float(before[key]), float(after[key]), rel_tol=1e-9, abs_tol=1e-9))
    ]


def _keep_text_on_page(operations: object, graph_name: str, render_path: Path) -> dict[str, object]:
    """Narrow the layer while larger user text runs off the bottom or left page edge.

    Origin's readback of an auto-placed axis title does not match where it is
    drawn, so the rendered page is measured instead.  Text that reaches the
    edge row/column is cut; the layer bottom is raised (or its left side moved
    in) in 2 % steps until the text is clear of the edge by 40 page units.  The
    axis titles and tick labels follow the layer, the page size does not change.
    """

    activate = f'win -a "{graph_name}"; layer -s 1;'
    operations.run_labtalk(activate)
    page = {"bottom": _read(operations, "page.height"), "left": _read(operations, "page.width")}
    if not page["bottom"] or not page["left"] or _read(operations, "layer.unit") != 1:
        return {"ok": True, "steps": 0, "status": "not_checked", "reason": "page size or layer units unavailable"}
    steps = {"bottom": 0, "left": 0}
    for _attempt in range(_TEXT_FIT_MAX_STEPS + 1):
        exported = operations.export_graph(graph_name, render_path, "png", dpi=_TEXT_FIT_RENDER_DPI)
        if not getattr(exported, "ok", False) or not render_path.is_file():
            return {"ok": False, "steps": sum(steps.values()), "reason": "page render for the text check failed"}
        gaps = _edge_gaps(render_path, page)
        render_path.unlink(missing_ok=True)
        if not any(steps.values()) and all(gap > 0 for gap in gaps.values()):
            return {"ok": True, "steps": 0, "status": "clear"}
        short = [edge for edge, gap in gaps.items() if (steps[edge] or gap == 0) and gap < _TEXT_FIT_MARGIN_PAGE_UNITS]
        if not short:
            return {
                "ok": True,
                "steps": sum(steps.values()),
                "status": "layer_narrowed",
                "layer_percent_removed": {edge: count * _TEXT_FIT_STEP_PERCENT for edge, count in steps.items() if count},
                "edge_gap_page_units": {edge: round(gap) for edge, gap in gaps.items()},
            }
        if sum(steps.values()) >= _TEXT_FIT_MAX_STEPS:
            break
        step = _TEXT_FIT_STEP_PERCENT
        commands = {
            "bottom": f"layer.height=layer.height-{step:g};",
            "left": f"layer.left=layer.left+{step:g}; layer.width=layer.width-{step:g};",
        }
        script = " ".join(commands[edge] for edge in short)
        if not getattr(operations.run_labtalk(f"{activate} {script}"), "ok", False):
            return {"ok": False, "steps": sum(steps.values()), "reason": "layer could not be narrowed"}
        for edge in short:
            steps[edge] += 1
    return {
        "ok": False,
        "steps": sum(steps.values()),
        "reason": f"text still reaches the page edge after {_TEXT_FIT_MAX_STEPS} layer steps; use smaller fonts",
    }


def _edge_gaps(render_path: Path, page: dict[str, float]) -> dict[str, float]:
    """Blank page units between the bottom/left page edge and the nearest ink."""

    with Image.open(render_path) as image:
        gray = image.convert("L")
    width, height = gray.size
    pixels = gray.load()
    bottom = next((k for k in range(height) if any(pixels[x, height - 1 - k] < 128 for x in range(width))), height)
    left = next((k for k in range(width) if any(pixels[k, y] < 128 for y in range(height))), width)
    return {"bottom": bottom * page["bottom"] / height, "left": left * page["left"] / width}


def _same_values(before: object, after: object) -> bool:
    if not isinstance(before, list) or not isinstance(after, list):
        return before == after
    return len(before) == len(after) and all(
        left == right or (isinstance(left, float) and isinstance(right, float) and math.isnan(left) and math.isnan(right))
        for left, right in zip(before, after)
    )


def _plot_key(plot: dict[str, object]) -> tuple[int, int]:
    return int(plot.get("layer_index") or 0), int(plot.get("plot_index") or 0)


def _check_curves(
    before: dict[str, object],
    after: dict[str, object],
    contracts: list[dict[str, object]],
    markers: list[dict[str, object]],
) -> list[str]:
    before_plots = {_plot_key(plot): plot for plot in before.get("plots", []) if isinstance(plot, dict)}
    after_plots = {_plot_key(plot): plot for plot in after.get("plots", []) if isinstance(plot, dict)}
    if set(before_plots) != set(after_plots):
        return [f"curve set changed from {sorted(before_plots)} to {sorted(after_plots)}"]
    expected: dict[tuple[int, int], dict[str, float]] = {}
    allowed: dict[tuple[int, int], set[str]] = {}
    for contract in contracts:
        key = _plot_key(contract)
        if "color" in contract:
            expected.setdefault(key, {})["color"] = float(contract["color"])
            allowed.setdefault(key, set()).update(_COLOR_LINKED_FIELDS)
        if "line_color" in contract:
            expected.setdefault(key, {})["line_color"] = float(contract["line_color"])
        if "line_width" in contract:
            expected.setdefault(key, {})["line_width_origin_units"] = float(contract["line_width"])
            allowed.setdefault(key, set()).update(_LINE_WIDTH_FIELDS)
    for marker in markers:
        key = _plot_key(marker)
        expected.setdefault(key, {})["symbol_size"] = float(marker["symbol_size"])
        allowed.setdefault(key, set()).add("symbol_size")
    reasons: list[str] = []
    for key, before_plot in sorted(before_plots.items()):
        after_plot = after_plots[key]
        for values in ("x_values", "y_values"):
            if not _same_values(before_plot.get(values), after_plot.get(values)):
                reasons.append(f"layer {key[0]} plot {key[1]} {values} changed")
        before_style = dict(before_plot.get("style") or {})
        after_style = dict(after_plot.get("style") or {})
        for field, value in expected.get(key, {}).items():
            actual = after_style.get(field)
            if not isinstance(actual, (int, float)) or not math.isclose(float(actual), value, rel_tol=1e-9, abs_tol=1e-6):
                reasons.append(f"layer {key[0]} plot {key[1]} {field} reads {actual}, expected {value:g}")
        for field in sorted(set(before_style) | set(after_style)):
            if field in allowed.get(key, set()):
                continue
            if before_style.get(field) != after_style.get(field):
                reasons.append(
                    f"layer {key[0]} plot {key[1]} {field} changed from "
                    f"{before_style.get(field)} to {after_style.get(field)} without a user override"
                )
    return reasons
