from types import SimpleNamespace

from src.core.template_format import conformance as conformance_mod
from src.core.template_format import legends_styles
from src.core.template_format import oth_json_product_policies as policies
from src.core.template_format import spectroscopy_policies
from src.core.template_format import axis_ranges


def _ctx(product_key="Mott-Schottky", style_snapshot=None):
    return policies.PolicyContext(
        operations=object(),
        product=SimpleNamespace(product_key=product_key, x_label="X", y_label="Y", legend_entries=["a"]),
        style=object(),
        plan=SimpleNamespace(to_dict=lambda: {"plan": True}),
        graph_name="Graph1",
        rows=[],
        plot_pairs=[(0, 1), (0, 2)],
        saved_style_snapshot=style_snapshot if style_snapshot is not None else {"layout_values": {"legend.x": 1.0}},
        saved_data_snapshot={"plots": []},
    )


def test_mott_axis_range_change_moves_guide_layout_to_final_axes(monkeypatch):
    monkeypatch.setattr(
        axis_ranges,
        "_apply_embedded_snapshot_data_axis_range",
        lambda *_a, **_k: {"applied": True, "range_changed": True, "x_min": -0.2, "x_max": 1.6, "y_min": 0.0, "y_max": 9.0},
    )
    ctx = _ctx()
    policy, guide_snapshot, failure = policies.apply_mott_data_axis_range(ctx)
    assert failure is None and policy["range_changed"]
    assert guide_snapshot["layout_values"] == {
        "legend.x": 1.0, "layer.x.from": -0.2, "layer.x.to": 1.6, "layer.y.from": 0.0, "layer.y.to": 9.0,
    }
    # The saved reference itself is not modified.
    assert ctx.saved_style_snapshot["layout_values"] == {"legend.x": 1.0}


def test_mott_axis_range_unchanged_keeps_reviewed_snapshot(monkeypatch):
    monkeypatch.setattr(
        axis_ranges, "_apply_embedded_snapshot_data_axis_range", lambda *_a, **_k: {"applied": True, "range_changed": False},
    )
    ctx = _ctx()
    _policy, guide_snapshot, failure = policies.apply_mott_data_axis_range(ctx)
    assert failure is None and guide_snapshot is ctx.saved_style_snapshot


def test_mott_guides_without_linear_window_are_omitted_not_failed(monkeypatch):
    monkeypatch.setattr(
        legends_styles,
        "_apply_mott_schottky_candidate_guides",
        lambda *_a, **_k: {"applied": False, "reason": "no_defensible_linear_window"},
    )
    policy, failure = policies.apply_mott_candidate_guides(_ctx(), {})
    assert failure is None
    assert policy["status"] == "omitted"


def test_mott_guide_construction_error_fails_the_export(monkeypatch):
    monkeypatch.setattr(
        legends_styles, "_apply_mott_schottky_candidate_guides", lambda *_a, **_k: {"applied": False, "reason": "labtalk"},
    )
    _policy, failure = policies.apply_mott_candidate_guides(_ctx(), {})
    assert failure["ok"] is False and "guide construction failed" in failure["message"]


def test_legend_policy_failure_carries_policy_and_plan(monkeypatch):
    monkeypatch.setattr(
        axis_ranges, "_apply_embedded_snapshot_data_axis_range", lambda *_a, **_k: {"applied": True},
    )
    monkeypatch.setattr(spectroscopy_policies, "_update_verified_pl_legend", lambda *_a, **_k: {"applied": False})
    _axis, legend, failure = policies.ADAPTIVE_LEGEND_POLICIES["PL"](_ctx("PL"), {"applied": False})
    assert failure == {
        "ok": False,
        "message": "Adaptive PL current-sample legend replacement failed.",
        "template_format_plan": {"plan": True},
        "legend_policy": legend,
    }


def test_ftir_text_policy_never_gates_the_export(monkeypatch):
    monkeypatch.setattr(
        spectroscopy_policies, "_apply_adaptive_ftir_oth_json_text_policy", lambda *_a, **_k: {"applied": False},
    )
    axis_in = {"applied": True}
    axis_out, legend, failure = policies.ADAPTIVE_LEGEND_POLICIES["FTIR"](_ctx("FTIR"), axis_in)
    assert failure is None and axis_out is axis_in and legend == {"applied": False}


def test_conformance_reference_for_mott_follows_the_axis_range(monkeypatch):
    calls = []
    monkeypatch.setattr(
        conformance_mod, "_copy_conformance_fields", lambda ref, style, numeric_fields: calls.append(numeric_fields) or ref,
    )
    kwargs = dict(
        selected_oth_json=True, adaptive_eis=False, reference_style_snapshot={"r": 1},
        saved_data_snapshot=None, plot_count=3, product_style={},
    )
    policies.adaptive_conformance_reference("Mott-Schottky", data_range_changed=False, **kwargs)
    policies.adaptive_conformance_reference("Mott-Schottky", data_range_changed=True, **kwargs)
    assert calls == [("legend.x", "legend.y"), conformance_mod._DATA_DEPENDENT_LAYOUT_FIELDS]


def test_conformance_reference_for_fixed_products_is_the_reference_itself():
    reference = {"r": 1}
    result = policies.adaptive_conformance_reference(
        "FTIR", selected_oth_json=True, adaptive_eis=False, reference_style_snapshot=reference,
        saved_data_snapshot=None, plot_count=1, product_style={}, data_range_changed=True,
    )
    assert result is reference


def test_mott_window_tolerates_repeated_potentials() -> None:
    from src.core.template_numeric import _mott_best_linear_window

    points = [(0.0, 1.0), (0.1, 1.1), (0.2, 2.0), (0.2, 2.0), (0.3, 3.0), (0.4, 4.0), (0.5, 5.0)]
    window = _mott_best_linear_window(points)
    assert window is not None and window["fit_potentials"][-1] == 0.5
    assert _mott_best_linear_window([(0.2, 1.0), (0.2, 2.0), (0.2, 3.0), (0.2, 4.0)]) is None


def test_mott_window_search_stays_fast_on_dense_curves() -> None:
    import time

    from src.core.template_numeric import _mott_best_linear_window

    points = [(k / 96, 1e9 * max(0.0, k / 96 - 0.3) + 1e7 * (k % 3)) for k in range(96)]
    started = time.perf_counter()
    assert _mott_best_linear_window(points) is not None
    assert time.perf_counter() - started < 0.5  # 0.8 s before the running-sum search
