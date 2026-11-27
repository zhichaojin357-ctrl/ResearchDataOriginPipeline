from __future__ import annotations

from src.core.epr_overlay import _offset_step
from src.core.template_builder.origin_export import _template_epr_origin_processing_script


def test_similar_traces_keep_the_median_rule() -> None:
    traces = [[0.0, 100.0, -100.0], [0.0, 90.0, -90.0], [0.0, 110.0, -110.0]]
    # median range 200 * 0.85 = 170 -> 200 (readable 50 step)
    assert _offset_step(traces) == 200.0


def test_a_large_trace_does_not_cross_its_neighbour() -> None:
    upper = [0.0, 100.0, -100.0]
    middle = [0.0, 90.0, -90.0]
    lower = [0.0, 900.0, -900.0]
    step = _offset_step([upper, middle, lower])
    # middle sits above the large bottom trace at every point
    assert all(m + step > b for m, b in zip(middle, lower))


def test_generic_origin_script_checks_neighbouring_traces() -> None:
    script = _template_epr_origin_processing_script("Book1", ["A", "B", "C", "D"])
    assert script.count("__rdop_epr_gap=col(") == 3
    assert "if(need>step) step=need" in script
