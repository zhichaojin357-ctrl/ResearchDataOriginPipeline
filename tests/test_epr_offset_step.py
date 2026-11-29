from __future__ import annotations

from src.core.epr_overlay import _offset_step
from src.core.template_builder.origin_export import _template_epr_origin_processing_script


def test_each_trace_keeps_its_own_band() -> None:
    traces = [[0.0, 100.0, -100.0], [0.0, 90.0, -90.0], [0.0, 110.0, -110.0]]
    step = _offset_step(traces)
    # As in the reviewed reference: each trace's highest point sits below the
    # lowest point of the trace above, plus a gap of 10% of the median range
    # (max 110 - min -90 + 20 = 220 -> readable 250).
    assert step == 250.0
    for upper, lower in zip(traces, traces[1:]):
        assert min(upper) + step > max(lower)


def test_small_steps_round_up_to_a_readable_multiple_of_ten() -> None:
    traces = [[0.0, 10.0, -10.0], [0.0, 10.0, -10.0], [0.0, 10.0, -10.0]]
    # band need 10 - (-10) + 2 = 22 exceeds the median rule 20 * 0.85 = 17;
    # steps up to 100 round up to a multiple of ten
    assert _offset_step(traces) == 30.0


def test_a_large_trace_does_not_reach_its_neighbour() -> None:
    upper = [0.0, 100.0, -100.0]
    middle = [0.0, 90.0, -90.0]
    lower = [0.0, 900.0, -900.0]
    step = _offset_step([upper, middle, lower])
    # the large bottom trace stays entirely below the middle trace's band
    assert min(middle) + step > max(lower)


def test_generic_origin_script_separates_neighbouring_bands() -> None:
    script = _template_epr_origin_processing_script("Book1", ["A", "B", "C", "D"])
    assert script.count("need=max(col(") == 3
    assert "__rdop_epr_gap" not in script
    assert "if(need>step) step=need" in script
