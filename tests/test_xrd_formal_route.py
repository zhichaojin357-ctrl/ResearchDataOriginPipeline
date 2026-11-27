from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from src.core.template_builder.models import TemplateCandidate
from src.core.template_builder.tables_xrd import (
    _build_template_xrd_multisource_table,
    _template_xrd_reference_card_files,
)
from src.core.template_format import export_base
from src.core.template_format.xrd_policies import (
    _adaptive_xrd_standard_card_conformance_reference,
    _apply_xrd_standard_card_legend_and_label,
)
from src.core.template_product_common import ProductContext, TargetPairing
from src.origin import conformance as _origin_conformance_mod
from src.origin import operations as _origin_operations_mod
from src.origin.style_mimic import OpjuStyleSnapshot
from src.origin.user_style import ResolvedPlotStyle


class _FakeGraphObject:
    def __init__(self, name: str, text: str = "") -> None:
        self.Name = name
        self.Text = text
        self.Left = 0
        self.Top = 0
        self.Width = 0
        self.Height = 0
        self.props: dict[str, object] = {}

    def SetNumProp(self, key: str, value: object) -> None:
        self.props[key] = value


class _FakeGraphObjects:
    def __init__(self, items: list[_FakeGraphObject]) -> None:
        self._items = items
        self.Count = len(items)

    def Item(self, index: int) -> _FakeGraphObject:
        return self._items[index]


def _xrd_product(tmp_path: Path, *, with_card: bool = True) -> ProductContext:
    csv_path = tmp_path / "xrd.csv"
    headers = ["two_theta_deg", "CuWO4", "BiOBr0.5Cl0.5"]
    rows = [[10.0, 1.15, 2.30], [20.0, 2.15, 3.30]]
    if with_card:
        headers.append("CWO_PDF_04-009-6293_JCPDS_card_sticks")
        for row, v in zip(rows, (0.0, 0.75)):
            row.append(v)
    csv_path.write_text(
        ",".join(headers) + "\n" + "\n".join(",".join(str(x) for x in r) for r in rows) + "\n",
        encoding="utf-8",
    )
    dummy = tmp_path / "dummy"
    pairing = TargetPairing(
        product_key="XRD",
        data_type="XRD",
        xps_subtype="",
        data_root_label="project_data",
        data_paths=[],
        opju_root_label="origin_manual_save",
        reference_opju=dummy,
    )
    return ProductContext(
        product_key="XRD",
        slug="xrd_test",
        pairing=pairing,
        type_root=tmp_path,
        processed_data=csv_path,
        input_copies=[],
        reference_opju_copy=dummy,
        reference_preview_png=tmp_path / "ref.png",
        origin_file=tmp_path / "out.opju",
        figure_tif=tmp_path / "out.tif",
        preview_png=tmp_path / "out.png",
        x_label="2theta (degree)",
        y_label="Intensity (a.u.)",
        graph_title="XRD",
        legend_entries=["CuWO4", "BiOBr0.5Cl0.5"],
    )


def test_xrd_standard_card_legend_uses_snapshot_fsize_and_multiline_com_text(
    tmp_path: Path,
    monkeypatch,
) -> None:
    product = _xrd_product(tmp_path)
    legend_obj = _FakeGraphObject("Legend")
    card_obj = _FakeGraphObject("rdop_xrd_card_label")
    layer = SimpleNamespace(GraphObjects=_FakeGraphObjects([legend_obj, card_obj]))
    commands: list[str] = []

    ops = SimpleNamespace(
        app=SimpleNamespace(
            FindGraphLayer=lambda _name: layer,
            Evaluate=lambda _expr: 67,
        ),
        run_labtalk=lambda cmd: (commands.append(cmd), SimpleNamespace(ok=True, message="ok"))[1],
        _plot_names=lambda _graph: ["B_B", "B_C", "B_D"],
    )
    monkeypatch.setattr(
        _origin_operations_mod,
        "update_native_legend",
        lambda *_args, **_kwargs: SimpleNamespace(
            ok=True,
            message="ok",
            payload={"text": "\\l(1) %(1,@LA)\r\n\\l(2) %(2,@LA)"},
        ),
    )

    snapshot = {
        "layout_values": {
            "legend.fsize": 26.0,
            "legend.bold": 0.0,
        }
    }
    policy = _apply_xrd_standard_card_legend_and_label(
        ops,
        "Graph4",
        product,
        ["CuWO4", "BiOBr0.5Cl0.5"],
        ResolvedPlotStyle(font_family="Arial", legend_font_size=22),
        apply_reference_plot_style=False,
        snapshot=snapshot,
    )

    assert policy["applied"] is True
    assert legend_obj.Text == "\\b(\\l(1) %(1,@LA))\r\n\\b(\\l(2) %(2,@LA))"
    assert legend_obj.props["fsize"] == 26
    assert card_obj.props["fsize"] == 26
    assert any("legend.fsize=26; legend.bold=0;" in cmd for cmd in commands)
    assert not any("legend.text$=" in cmd for cmd in commands)
    assert any("rdop_xrd_card_label.fsize=26;" in cmd for cmd in commands)


def test_adaptive_xrd_conformance_updates_legend_y_audit_but_keeps_fsize_strict() -> None:
    import json

    snapshot_path = (
        Path(__file__).resolve().parents[1]
        / "templates"
        / "origin_styles"
        / "snapshots"
        / "XRD.json"
    )
    exemplar = json.loads(snapshot_path.read_text(encoding="utf-8"))
    exemplar_layout = dict(exemplar["layout_values"])
    specs_colors = [23709421, 18128807, 33518174, 16814848, 22106449]

    def _product_snapshot(fsize: float) -> OpjuStyleSnapshot:
        layout = {
            **exemplar_layout,
            "layer.y.from": 0.0,
            "layer.y.to": 8.0,
            "xb.y": -1.0,
            "yl.y": 4.0,
            "legend.x": 58.0,
            "legend.y": 6.55,
            "legend.fsize": fsize,
        }
        audit = {
            **exemplar["audit_numeric_values"],
            "legend.x": 58.0,
            "legend.y": 6.55,
            "legend.fsize": fsize,
            "page.nlayers": 1.0,
        }
        return OpjuStyleSnapshot(
            source_opju="prod.opju",
            status="extracted",
            graph_page="Graph4",
            graph_pages=["Graph4"],
            layout_values=layout,
            audit_numeric_values=audit,
            audit_string_values={
                **dict(exemplar["audit_string_values"]),
                "xb.text$": r"\b(2θ (degree))",
                "yl.text$": r"\b(Intensity (a.u.))",
            },
            layer_count=1,
            plot_count=5,
            plot_line_widths=[1500.0] * 4 + [250.0],
            plot_colors=specs_colors,
            plot_line_colors=specs_colors,
            marker_shapes=[0] * 5,
            marker_sizes=[9] * 5,
            plot_visibility=[1.0] * 5,
        )

    good = _product_snapshot(26.0)
    ref_good = _adaptive_xrd_standard_card_conformance_reference(exemplar, 5, good.to_dict())
    report_good = _origin_conformance_mod.compare_style_snapshots(
        ref_good, good, required_line_width_pt=None,
    ).to_dict()
    assert report_good["status"] == "pass"
    assert report_good["issues"] == []

    bad = _product_snapshot(22.0)
    ref_bad = _adaptive_xrd_standard_card_conformance_reference(exemplar, 5, bad.to_dict())
    report_bad = _origin_conformance_mod.compare_style_snapshots(
        ref_bad, bad, required_line_width_pt=None,
    ).to_dict()
    assert report_bad["status"] == "review"
    assert [issue["field"] for issue in report_bad["issues"]] == ["legend.fsize"]


def test_xrd_table_builder_honors_legend_entries_and_guards_none_reference_opju(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "xrd"
    data_dir.mkdir()
    s1 = data_dir / "cwo.txt"
    s2 = data_dir / "bobc.txt"
    card = data_dir / "CWO PDF#04-009-6293.txt"
    s1.write_text("10 10\n20 110\n", encoding="utf-8")
    s2.write_text("10 50\n20 150\n", encoding="utf-8")
    card.write_text("15 0 100\n", encoding="utf-8")

    pairing = TargetPairing(
        product_key="XRD",
        data_type="XRD",
        xps_subtype="",
        data_root_label="project_data",
        data_paths=[s1, s2],
        opju_root_label="origin_manual_save",
        reference_opju=None,  # type: ignore[arg-type]
        raw={"legend_entries": ["CuWO4", "BiOBr0.5Cl0.5"]},
    )
    template = TemplateCandidate(
        product_key="XRD",
        path=tmp_path / "XRD.oth",
        source="project_origin_style_asset",
        graph_page="Graph4",
        plot_count=5,
    )

    assert _template_xrd_reference_card_files(pairing, template) == [card]
    built = _build_template_xrd_multisource_table(pairing, template)
    assert built is not None
    assert built["labels"]["legend_entries"] == ["CuWO4", "BiOBr0.5Cl0.5"]
    assert built["headers"][1:3] == ["CuWO4", "BiOBr0.5Cl0.5"]
    assert built["alignment"]["reference_stick_included"] is True


def test_xrd_oth_json_asset_only_does_not_force_reference_opju_preview(
    tmp_path: Path,
    monkeypatch,
) -> None:
    product = _xrd_product(tmp_path)
    oth_path = tmp_path / "XRD.oth"
    oth_path.write_bytes(b"oth")
    style_asset = SimpleNamespace(
        product_key="XRD",
        graph_page="Graph4",
        format_theme_path=oth_path,
        runtime_asset_kind="oth_json",
        runtime_asset_path=oth_path,
        style_snapshot_path=tmp_path / "XRD.json",
        data_snapshot_path=tmp_path / "XRD_data.json",
        template_opju_path=tmp_path / "XRD.opju",
        binding_contract_path=None,
    )
    style_decision = {
        "ok": True,
        "selected_mode": "oth-json",
        "reason_code": "fixed_cardinality_semantics_select_adaptive_xrd",
        "current_series_count": 3,
        "contract_series_count": 5,
    }
    captured: dict[str, object] = {}

    monkeypatch.setattr(
        export_base.dispatch,
        "_resolve_origin_style_execution_route",
        lambda *_args, **_kwargs: (style_decision, style_asset),
    )
    monkeypatch.setattr(
        export_base.dispatch,
        "_attach_style_execution_decision",
        lambda res, _dec: res,
    )
    monkeypatch.setattr(
        export_base._origin_operations_mod,
        "connect_origin",
        lambda **_kwargs: SimpleNamespace(close=lambda: SimpleNamespace(ok=True, message="closed")),
    )
    monkeypatch.setattr(
        export_base.export_oth_json,
        "_export_saved_format_theme_product_with_origin",
        lambda *_args, **kwargs: (captured.update(kwargs), {"ok": True})[1],
    )
    monkeypatch.setattr(
        export_base,
        "build_template_format_plan",
        lambda *_args, **_kwargs: SimpleNamespace(
            mode="saved_format_theme",
            can_execute=True,
            style_package_path=oth_path,
            warnings=[],
        ),
    )

    result = export_base._export_template_base_product_with_origin_impl(
        product,
        ResolvedPlotStyle(),
        project_root=tmp_path,
        asset_only=True,
    )

    assert result["ok"] is True
    assert captured["project_reference_opju"] is None
    assert captured["project_reference_graph"] == ""
    assert captured["require_project_reference"] is False
