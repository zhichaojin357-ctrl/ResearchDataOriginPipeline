from __future__ import annotations

import csv
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.core.template_builder.origin_export import _xps_peak_annotations_from_processed_data
from src.core.template_builder.plans import _write_template_origin_processing_plan
from src.core.template_builder.reports import _write_template_no_label_audit
from src.core.template_format import otpu_binding, xps_policies
from src.core.template_product_common import (
    ProductContext,
    TargetPairing,
    _build_processed_plot_table,
    _xps_records_to_offset_table,
)
from src.core.xps_heterojunction import XpsFitRecord
from src.origin.operations import OperationResult


def _make_record(
    *,
    sample: str,
    source_file: Path,
    binding_energies: list[float],
    peak_high_ev: float,
    peak_low_ev: float,
    reverse_component_order: bool = False,
) -> XpsFitRecord:
    comp_high_label = "Bi4f_high"
    comp_low_label = "Bi4f_low"
    component_labels = (
        [comp_low_label, comp_high_label]
        if reverse_component_order
        else [comp_high_label, comp_low_label]
    )
    rows: list[dict[str, float | str | None]] = []
    for be in binding_energies:
        high_val = 100.0 * (2.71828 ** (-((be - peak_high_ev) / 0.4) ** 2))
        low_val = 120.0 * (2.71828 ** (-((be - peak_low_ev) / 0.4) ** 2))
        bg_val = 10.0
        rows.append(
            {
                "binding_energy_eV": be,
                "raw_intensity": bg_val + high_val + low_val,
                "Backgnd.": bg_val,
                "envelope": bg_val + high_val + low_val,
                comp_high_label: bg_val + high_val,
                comp_low_label: bg_val + low_val,
            }
        )
    return XpsFitRecord(
        sample=sample,
        element="Bi",
        region="Bi4f",
        source_file=source_file,
        sheet_name="Bi4f Scan",
        raw_label="Bi4f",
        background_label="Backgnd.",
        envelope_label="Envelope",
        residual_label="Residuals",
        component_labels=component_labels,
        data=rows,
    )


def test_xps_non_in_situ_shifted_binding_energy_grid_alignment_and_component_order(
    tmp_path: Path,
) -> None:
    grid_bobc = [round(168.0 - 0.1 * i, 2) for i in range(101)]  # 168.0 .. 158.0
    grid_bc = [round(168.3 - 0.1 * i, 2) for i in range(101)]  # 168.3 .. 158.3 (+0.3 eV shift)
    bobc = _make_record(
        sample="BOBC",
        source_file=tmp_path / "BOBC.xlsx",
        binding_energies=grid_bobc,
        peak_high_ev=164.7,
        peak_low_ev=159.4,
        reverse_component_order=True,
    )
    bc = _make_record(
        sample="BC",
        source_file=tmp_path / "BC.xlsx",
        binding_energies=grid_bc,
        peak_high_ev=165.0,
        peak_low_ev=159.7,
        reverse_component_order=True,
    )
    pairing = TargetPairing(
        product_key="XPS_non_in_situ",
        data_type="XPS",
        xps_subtype="XPS_non_in_situ",
        data_root_label="test",
        data_paths=[bobc.source_file, bc.source_file],
        opju_root_label="test",
        reference_opju=tmp_path / "ref.opju",
        raw={"legend_entries": ["BiOBr0.5Cl0.5", "BiCu-10"]},
    )

    headers, rows, labels = _build_processed_plot_table(
        pairing,
        xps_component_fill_mode="template_line_fill",
        xps_records=[bobc, bc],
    )

    assert labels["title"] == "XPS non-in-situ Bi 4f exemplar"
    assert labels["legend_entries"] == ["BiOBr0.5Cl0.5", "BiCu-10"]
    # Overlapping range between [168.0..158.0] and [168.3..158.3] is [168.0..158.3] (98 rows),
    # with zero missing cells so every OTPU plot shares one finite row bound.
    assert len(rows) == 98
    assert rows[0][0] == 168.0
    assert rows[-1][0] == 158.3
    bounds = {
        otpu_binding._paired_numeric_row_bounds(rows, 0, col)
        for col in range(1, len(headers))
    }
    assert bounds == {(1, 98)}

    csv_path = tmp_path / "xps.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        writer.writerows(rows)

    anns = _xps_peak_annotations_from_processed_data(csv_path, product_title=labels["title"])
    by_header = {item["header"]: item for item in anns}
    # Higher binding energy must be component_1 (Bi 4f5/2), lower BE must be component_2 (Bi 4f7/2).
    assert by_header["BOBC_component_1_line"]["x"] == pytest.approx(164.7)
    assert by_header["BOBC_component_2_line"]["x"] == pytest.approx(159.4)
    assert by_header["BC_component_1_line"]["x"] == pytest.approx(165.0)
    assert by_header["BC_component_2_line"]["x"] == pytest.approx(159.7)

    product = ProductContext(
        product_key="XPS_non_in_situ",
        slug="xps",
        pairing=pairing,
        type_root=tmp_path,
        processed_data=csv_path,
        input_copies=[],
        reference_opju_copy=tmp_path / "ref.opju",
        reference_preview_png=tmp_path / "ref.png",
        origin_file=tmp_path / "out.opju",
        figure_tif=tmp_path / "out.tif",
        preview_png=tmp_path / "out.png",
        x_label=labels["x_label"],
        y_label=labels["y_label"],
        graph_title=labels["title"],
        legend_entries=list(labels["legend_entries"]),
    )
    binding = otpu_binding._prepare_verified_xps_non_in_situ_otpu_binding(
        product,
        headers,
        rows,
        contract_path=Path(__file__).parents[1]
        / "templates"
        / "origin_styles"
        / "binding_contracts"
        / "XPS_non_in_situ.json",
    )
    assert binding["ok"] is True


def test_xps_pairing_legend_entries_align_with_csv_order_and_override_fallback_table(
    tmp_path: Path,
) -> None:
    grid = [166.0, 165.0, 164.0, 160.0, 159.0]
    bobc = _make_record(
        sample="BOBC",
        source_file=tmp_path / "BOBC.xlsx",
        binding_energies=grid,
        peak_high_ev=165.0,
        peak_low_ev=160.0,
    )
    bc = _make_record(
        sample="BC",
        source_file=tmp_path / "BC.xlsx",
        binding_energies=grid,
        peak_high_ev=165.0,
        peak_low_ev=159.0,
    )
    # Pairing lists data_paths in [BC, BOBC] order, while selected_records stays [BOBC, BC].
    reversed_pairing = TargetPairing(
        product_key="XPS_non_in_situ",
        data_type="XPS",
        xps_subtype="XPS_non_in_situ",
        data_root_label="test",
        data_paths=[bc.source_file, bobc.source_file],
        opju_root_label="test",
        reference_opju=tmp_path / "ref.opju",
        raw={"legend_entries": ["BiCu-10", "BiOBr0.5Cl0.5"]},
    )

    headers, rows, labels = _build_processed_plot_table(
        reversed_pairing,
        xps_component_fill_mode="template_line_fill",
        xps_records=[bobc, bc],
    )
    # Must match CSV column order ([BOBC_..., BC_...]), not raw data_paths order.
    assert labels["legend_entries"] == ["BiOBr0.5Cl0.5", "BiCu-10"]

    csv_path = tmp_path / "xps.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        writer.writerows(rows)

    text_objs = {f"Text{s}": SimpleNamespace(Name=f"Text{s}", Text="") for s in ("", "1", "2", "3", "4", "5")}
    objects = SimpleNamespace(Count=len(text_objs), Item=lambda idx: list(text_objs.values())[idx])
    layer = SimpleNamespace(GraphObjects=objects)
    ops = SimpleNamespace(app=SimpleNamespace(FindGraphLayer=lambda _name: layer))

    product_with_pairing_labels = ProductContext(
        product_key="XPS_non_in_situ",
        slug="xps",
        pairing=reversed_pairing,
        type_root=tmp_path,
        processed_data=csv_path,
        input_copies=[],
        reference_opju_copy=tmp_path / "ref.opju",
        reference_preview_png=tmp_path / "ref.png",
        origin_file=tmp_path / "out.opju",
        figure_tif=tmp_path / "out.tif",
        preview_png=tmp_path / "out.png",
        x_label="Binding Energy (eV)",
        y_label="Intensity (a.u.)",
        graph_title="XPS non-in-situ Bi 4f exemplar",
        legend_entries=list(labels["legend_entries"]),
    )
    applied = xps_policies._update_verified_xps_non_in_situ_annotations(
        ops, "Graph1", product_with_pairing_labels,
    )
    assert applied["applied"] is True
    assert text_objs["Text"].Text == r"\b(BiOBr\-(0.5)Cl\-(0.5))"
    assert text_objs["Text1"].Text == r"\b(BiCu-10)"

    # When pairing does not provide sample-level legend_entries (column headers list has length 18),
    # fall back to the legacy lookup table.
    fallback_product = ProductContext(
        product_key="XPS_non_in_situ",
        slug="xps",
        pairing=reversed_pairing,
        type_root=tmp_path,
        processed_data=csv_path,
        input_copies=[],
        reference_opju_copy=tmp_path / "ref.opju",
        reference_preview_png=tmp_path / "ref.png",
        origin_file=tmp_path / "out.opju",
        figure_tif=tmp_path / "out.tif",
        preview_png=tmp_path / "out.png",
        x_label="Binding Energy (eV)",
        y_label="Intensity (a.u.)",
        graph_title="XPS non-in-situ Bi 4f exemplar",
        legend_entries=[header.replace("_", " ") for header in headers[1:]],
    )
    fallback_applied = xps_policies._update_verified_xps_non_in_situ_annotations(
        ops, "Graph1", fallback_product,
    )
    assert fallback_applied["applied"] is True
    assert text_objs["Text"].Text == r"\b(BiOBr\-(0.5)Cl\-(0.5))"
    assert text_objs["Text1"].Text == r"\b(BC)"


def test_xps_origin_processing_plan_sanitizes_written_source_paths(tmp_path: Path) -> None:
    codex_dir = tmp_path / "Codex Project" / "raw"
    codex_dir.mkdir(parents=True)
    rec = _make_record(
        sample="BOBC",
        source_file=codex_dir / "BOBC.xlsx",
        binding_energies=[166.0, 165.0],
        peak_high_ev=165.0,
        peak_low_ev=165.0,
    )
    pairing = TargetPairing(
        product_key="XPS_non_in_situ",
        data_type="XPS",
        xps_subtype="XPS_non_in_situ",
        data_root_label="test",
        data_paths=[rec.source_file],
        opju_root_label="test",
        reference_opju=tmp_path / "ref.opju",
    )
    run_root = tmp_path / "run"
    type_root = run_root / "XPS_non_in_situ"
    plan = _write_template_origin_processing_plan(
        pairing,
        type_root,
        "xps_slug",
        ["binding_energy_eV", "BOBC_measured"],
        [[166.0, 1.0], [165.0, 2.0]],
        xps_component_fill_mode="template_line_fill",
        compact_output=False,
        xps_records=[rec],
    )
    assert plan["source_files"] == [str(rec.source_file)]
    written = json.loads((type_root / "metadata" / "origin_processing_plan.json").read_text(encoding="utf-8"))
    assert written["source_files"] == ["external/BOBC.xlsx"]
    audit = _write_template_no_label_audit(run_root)
    assert audit["pass"] is True


class _LabTalkRecorder:
    def __init__(self) -> None:
        self.commands: list[str] = []

    def run_labtalk(self, command: str) -> OperationResult:
        self.commands.append(command)
        return OperationResult(True, "ok")


def test_x_tick_labels_are_shown_with_the_title_centred_below_them() -> None:
    ops = _LabTalkRecorder()

    shown = xps_policies._show_xps_non_in_situ_x_tick_labels(ops, "Graph1")

    assert shown == {"applied": True, "x_title_attach": 1}
    assert ops.commands == [
        'win -a "Graph1"; layer -s 1; '
        "layer.x.showLabels=1; xb.x=(layer.x.from+layer.x.to)/2; xb.attach=1;"
    ]


def test_fixed_route_numbers_the_x_axis_even_when_the_reviewed_data_is_reused(monkeypatch, tmp_path: Path) -> None:
    from src.core.template_format import objects_io, otpu_workbook

    monkeypatch.setattr(
        objects_io, "_uvvis_current_data_matches_reference", lambda _product, _reference: {"matches": True},
    )
    ops = _LabTalkRecorder()
    product = SimpleNamespace(product_key="XPS_non_in_situ")

    styled = otpu_workbook._style_verified_xps_post_plot(
        ops, product, "Graph1", {}, None, runtime_theme=None, reference_data={},
    )

    assert styled["ok"] is True
    assert styled["reference_annotations_preserved"] is True
    assert styled["x_tick_labels"]["applied"] is True
    assert any("layer.x.showLabels=1" in command for command in ops.commands)


def test_fixed_route_stops_when_the_x_tick_labels_cannot_be_shown() -> None:
    from src.core.template_format import otpu_workbook

    class _Failing(_LabTalkRecorder):
        def run_labtalk(self, command: str) -> OperationResult:
            super().run_labtalk(command)
            return OperationResult(False, "failed")

    styled = otpu_workbook._style_verified_xps_post_plot(
        _Failing(), SimpleNamespace(product_key="XPS_non_in_situ"), "Graph1", {}, None,
        runtime_theme=None, reference_data={},
    )

    assert styled["ok"] is False
    assert "tick labels" in styled["message"]


def test_oth_route_numbers_the_x_axis_after_the_current_range_and_labels(monkeypatch) -> None:
    from src.core.template_format import axis_ranges, oth_json_product_policies as policies

    order: list[str] = []
    monkeypatch.setattr(
        axis_ranges, "_apply_xps_non_in_situ_data_axis_range",
        lambda *_args, **_kwargs: order.append("range") or {"applied": True},
    )
    monkeypatch.setattr(
        xps_policies, "_apply_adaptive_xps_non_in_situ_text_policy",
        lambda *_args: order.append("labels") or {"applied": True},
    )
    ops = _LabTalkRecorder()
    ctx = policies.PolicyContext(ops, SimpleNamespace(product_key="XPS_non_in_situ"), None, None, "Graph1", [], [], {}, {})

    _axis, legend, failure = policies._xps_non_in_situ_legend(ctx, {})

    assert failure is None
    assert order == ["range", "labels"]
    assert legend["x_tick_labels"]["applied"] is True
    assert "layer.x.showLabels=1" in ops.commands[-1]


def test_conformance_lets_only_the_x_title_position_follow_the_numbered_axis() -> None:
    from src.core.template_format import conformance

    reference = {"layout_values": {"xb.x": 162.0, "xb.y": -0.1, "layer.x.label.pt": 28.0, "layer.x.from": 169.0}}
    product = {"layout_values": {"xb.x": 161.5, "xb.y": -0.3, "layer.x.label.pt": 20.0, "layer.x.from": 170.0}}

    expected = conformance._verified_otpu_conformance_reference("XPS_non_in_situ", reference, product)

    assert expected["layout_values"] == {
        "xb.x": 161.5, "xb.y": -0.3, "layer.x.label.pt": 28.0, "layer.x.from": 169.0,
    }
