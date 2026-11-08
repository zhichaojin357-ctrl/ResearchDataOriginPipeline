"""Add measured-domain EIS fits and clearly labeled model arcs to a project copy."""
from __future__ import annotations

from dataclasses import asdict
import math
from pathlib import Path
import shutil

from PIL import Image

from src.origin.operations import connect_origin, update_native_legend, avoid_native_legend_overlap


def _checked(result):
    if not result.ok:
        raise RuntimeError(str(asdict(result)))
    return result.payload


def _normal(value):
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, (list, tuple)):
        return [_normal(v) for v in value]
    if isinstance(value, dict):
        return {k: _normal(v) for k, v in value.items()}
    return value


def render_eis_fit_review(source_opju: Path, source_graph: str, output_dir: Path, fits: list[dict]) -> dict:
    working = output_dir / "source_working_copy.opju"
    shutil.copy2(source_opju, working)
    source_content = source_opju.read_bytes()
    op = connect_origin(entrypoint="Origin.Application", isolated=True, visible=False)
    try:
        _checked(op.load_project(working))
        pages = _checked(op.list_worksheets())["pages"]
        original_books = [p["name"] for p in pages if p["type"] == "workbook"]
        reserved = {"MeasuredFit", "ArcModel", "FitDomain", "FullModel", "FitResiduals"}
        if any(p["name"] in reserved for p in pages):
            raise ValueError("Input already contains fit-review pages; use the original backed-up project")
        original_values = {b: _normal(_checked(op.get_worksheet_data(b, "1"))["columns"]) for b in original_books}
        old_mapping = _checked(op.get_graph_plot_dataset_mappings(source_graph))
        if old_mapping["plot_count"] != len(fits) or old_mapping["mapping_failure_count"]:
            raise ValueError("Selected EIS record count does not match the original graph bindings")
        _checked(op.run_labtalk(f"win -a {source_graph};"))
        geometry_keys = ["page.width", "page.height", "layer.left", "layer.top", "layer.width", "layer.height"]
        geometry = {k: float(op.app.Evaluate(k)) for k in geometry_keys}
        axis_keys = ["layer.x.from", "layer.x.to", "layer.y.from", "layer.y.to", "layer.x.inc", "layer.y.inc"]
        measured_axes = {k: float(op.app.Evaluate(k)) for k in axis_keys}
        colors = []
        for i, (mapping, fit) in enumerate(zip(old_mapping["plot_mappings"], fits), 1):
            if mapping["row_count"] != len(fit["measured_rows_ohm"]):
                raise ValueError("Measured plot row count differs from the fit input")
            # Compare every actual plot value, not just the number of rows.
            for axis, component in [("x", 0), ("y", 1)]:
                name = mapping[f"{axis}_dataset"]
                book, letters = name.rsplit("_", 1)
                column = 0
                for char in letters:
                    column = column * 26 + ord(char) - ord("A") + 1
                actual = original_values[book][column - 1]
                expected = [row[component] / 1000 for row in fit["measured_rows_ohm"]]
                if not all(math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-10) for a, b in zip(actual, expected)):
                    raise ValueError(f"Original curve {i} is not the expected signed kOhm measurement")
            _checked(op.run_labtalk(f"__fit_color=nan; get {mapping['y_dataset']} -c __fit_color;"))
            colors.append(int(op.app.Evaluate("__fit_color")))
        _checked(op.run_labtalk(f"win -r {source_graph} MeasuredFit; win -a MeasuredFit; win -d ArcModel;"))
        for graph in ("MeasuredFit", "ArcModel"):
            mapping = _checked(op.get_graph_plot_dataset_mappings(graph))
            if mapping["plot_y_dataset_names"] != old_mapping["plot_y_dataset_names"]:
                raise RuntimeError("Graph duplication changed measured bindings")
        for book, key in [("FitDomain", "in_range_curve"), ("FullModel", "full_model_curve")]:
            _checked(op.create_worksheet(book))
            columns = []
            for fit in fits:
                columns.extend([[row[c] / 1000 for row in fit[key]] for c in (1, 2)])
            _checked(op.set_worksheet_data(book, "Sheet1", columns))
        _checked(op.create_worksheet("FitResiduals"))
        residual_columns = []
        for fit in fits:
            measured = fit["measured_rows_ohm"]
            pred = fit["measured_frequency_prediction"]
            residual_columns.extend([[r[2] for r in measured], [r[0] for r in measured], [r[1] for r in measured],
                                     [r[1] for r in pred], [r[2] for r in pred],
                                     [p[1] - r[0] for p, r in zip(pred, measured)],
                                     [p[2] - r[1] for p, r in zip(pred, measured)]])
        _checked(op.set_worksheet_data("FitResiduals", "Sheet1", residual_columns))
        for graph in ("MeasuredFit", "ArcModel"):
            _checked(op.run_labtalk(f"win -a {graph}; page.longname$=\"{graph}\";"))
            mapping = _checked(op.get_graph_plot_dataset_mappings(graph))
            for p in mapping["plot_mappings"]:
                _checked(op.run_labtalk(f"set {p['y_dataset']} -l 0;"))
            for i, fit in enumerate(fits):
                _checked(op.add_plot_to_graph(graph, "FitDomain", "1", 2*i+1, 2*i+2,
                                             row_from=1, row_to=len(fit["in_range_curve"])))
            if graph == "ArcModel":
                for i, fit in enumerate(fits):
                    _checked(op.add_plot_to_graph(graph, "FullModel", "1", 2*i+1, 2*i+2,
                                                 row_from=1, row_to=len(fit["full_model_curve"])))
                xmax = max(50.0, math.ceil(max(f["parameters"]["Rs"] + f["parameters"]["Rct"]
                                                for f in fits) / 1000 * 1.08 / 50) * 50)
                aspect = geometry["page.height"] * geometry["layer.height"] / (geometry["page.width"] * geometry["layer.width"])
                ymax = round(xmax * aspect / 10) * 10
                _checked(op.set_axis_range(graph, -1, xmax, -1, ymax))
                _checked(op.run_labtalk("layer.x.inc=50; layer.y.inc=50;"))
            else:
                # plotxy may rescale an existing graph while appending a curve.
                _checked(op.run_labtalk(f"win -a {graph}; " + " ".join(f"{k}={v:.17g};" for k, v in measured_axes.items())))
            mapping = _checked(op.get_graph_plot_dataset_mappings(graph))
            for p in mapping["plot_mappings"][len(fits):]:
                index = p["plot_index"] - 1
                extrapolated = index >= 2 * len(fits)
                color = colors[index % len(fits)]
                _checked(op.run_labtalk(f"set {p['y_dataset']} -c {color}; set {p['y_dataset']} -k 0; "
                                       f"set {p['y_dataset']} -wp 3; set {p['y_dataset']} -l 1; "
                                       f"set {p['y_dataset']} -d {1 if extrapolated else 0};"))
            labels = [f["label"].replace("BiVO₄", r"BiVO\-(4)") for f in fits]
            _checked(update_native_legend(op, graph, labels, plot_indices=range(1, len(fits)+1)))
            note = "Symbols: measured\r\nSolid: fitted frequency range"
            if graph == "ArcModel":
                note += "\r\nDashed: model extrapolation"
            note = r"\b(" + note.replace("\r\n", ")\r\n\\b(") + ")"
            _checked(op.replace_graph_direct_labels(graph, [{"name": "FitNote", "text": note,
                       "left": 3250, "top": 1750, "font_size": 16}], hide_legend=False))
            _checked(avoid_native_legend_overlap(op, graph))
        project = output_dir / "EIS_fit_review.opju"
        _checked(op.run_labtalk("win -a ArcModel;"))
        _checked(op.save_project(project))
        _checked(op.new_project())
        _checked(op.load_project(project))
        after = {b: _normal(_checked(op.get_worksheet_data(b, "1"))["columns"]) for b in original_books}
        if after != original_values:
            raise RuntimeError("Original numeric worksheets changed")
        evidence = {"project": str(project), "saved_reopened": True,
                    "original_numeric_workbooks_unchanged": True, "source_project_unchanged_during_render": True, "graphs": {}}
        for graph in ("MeasuredFit", "ArcModel"):
            mapping = _checked(op.get_graph_plot_dataset_mappings(graph))
            expected_count = len(fits) * (3 if graph == "ArcModel" else 2)
            if mapping["plot_count"] != expected_count or mapping["mapping_failure_count"]:
                raise RuntimeError("Fit graph plot bindings incomplete")
            for a, b in zip(mapping["plot_mappings"][:len(fits)], old_mapping["plot_mappings"]):
                for key in ("x_dataset", "y_dataset", "row_from", "row_to"):
                    if a[key] != b[key]:
                        raise RuntimeError("Original measured binding changed")
            _checked(op.run_labtalk(f"win -a {graph};"))
            if any(abs(float(op.app.Evaluate(k)) - v) > .001 for k, v in geometry.items()):
                raise RuntimeError("Fixed Graph4 geometry changed")
            if graph == "MeasuredFit" and any(abs(float(op.app.Evaluate(k)) - v) > .001 for k, v in measured_axes.items()):
                raise RuntimeError("Original measured axis ranges or tick intervals changed")
            # Check model worksheet coordinates against the numerical fit output.
            for book, key in [("FitDomain", "in_range_curve"), ("FullModel", "full_model_curve")]:
                columns = _checked(op.get_worksheet_data(book, "1"))["columns"]
                for i, fit in enumerate(fits):
                    for component in (0, 1):
                        expected = [r[component+1]/1000 for r in fit[key]]
                        if columns[2*i+component] != expected:
                            raise RuntimeError("Saved fitted curve coordinates changed")
            overlap = asdict(avoid_native_legend_overlap(op, graph))
            if not overlap["ok"] or overlap["payload"]["legends_moved"]:
                raise RuntimeError("Saved graph legend needs layout correction")
            text = _checked(op.read_graph_text_objects(graph, ["XB", "YL", "Legend", "FitNote"]))
            exports = {}
            for fmt in ("png", "tif"):
                path = output_dir / f"{graph}.{fmt}"
                _checked(op.run_labtalk(f"win -a {graph}; expGraph type:={fmt} path:=\"{path.parent}\" "
                         f"filename:=\"{path.stem}\" overwrite:=replace sysopts:=0 tr.Margin:=2 "
                         f"tr1.Unit:=2 tr1.Width:=3859.5 tr2.{fmt.upper()}.dotsperinch:=600;"))
                with Image.open(path) as im:
                    dpi = [float(v) for v in im.info["dpi"]]
                    if im.size != (3859, 2954) or any(abs(v-600) > .1 for v in dpi):
                        raise RuntimeError("Unexpected native raster dimensions or DPI")
                    exports[fmt] = {"path": str(path), "pixels": list(im.size), "dpi": dpi}
            for fmt in ("svg", "pdf"):
                _checked(op.export_graph(graph, output_dir/f"{graph}.{fmt}", fmt))
                exports[fmt] = {"path": str(output_dir/f"{graph}.{fmt}")}
            evidence["graphs"][graph] = {"mapping": mapping, "text": text, "geometry": geometry,
                                         "legend_overlap": overlap, "exports": exports}
        if source_opju.read_bytes() != source_content:
            raise RuntimeError("Source project was modified")
        return evidence
    finally:
        closed = op.close()
        if not closed.ok:
            raise RuntimeError(closed.message)
