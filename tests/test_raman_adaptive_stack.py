import pytest

from src.core.template_format import spectroscopy_policies as sp


def _rows(*spectra):
    """Rows of (x, y) pairs per spectrum at shifts 200, 400, 600 cm^-1."""
    return [
        [value for pair in zip([x] * len(spectra), [s[i] for s in spectra]) for value in pair]
        for i, x in enumerate((200.0, 400.0, 600.0))
    ]


def test_first_spectrum_on_top_each_in_its_own_band():
    rows = _rows([0.0, 10.0, 5.0], [0.0, 2.0, 1.0], [0.0, 10.0, 5.0])
    pairs = [(1, 2), (3, 4), (5, 6)]

    layout = sp._raman_adaptive_stack_layout(rows, pairs)

    # gap = 0.1 x median height (10, 2, 10) = 1; bottom spectrum stays raw.
    assert layout["series_vertical_shift"] == pytest.approx([14.0, 11.0, 0.0])
    span = 24.0 / (sp.RAMAN_TOP_BAND[1] - sp.RAMAN_BOTTOM_BAND[0])
    assert layout["y_range"] == pytest.approx([-sp.RAMAN_BOTTOM_BAND[0] * span, (1 - sp.RAMAN_BOTTOM_BAND[0]) * span])

    shown = sp._raman_adaptive_display_rows(rows, pairs, layout)
    assert [row[1] for row in shown] == pytest.approx([14.0, 24.0, 19.0])
    assert [row[5] for row in shown] == [0.0, 10.0, 5.0]


def test_spectra_are_only_shifted_up_and_points_outside_the_window_are_ignored():
    rows = _rows([500.0, 600.0, 550.0], [0.0, 10.0, 5.0])
    rows.append([50.0, 99999.0, 50.0, 99999.0])  # outside the reviewed 100-1400 window
    pairs = [(1, 2), (3, 4)]

    layout = sp._raman_adaptive_stack_layout(rows, pairs)

    assert layout["series_vertical_shift"] == [0.0, 0.0]
    assert layout["y_range"][1] < 1000


def test_missing_spectrum_inside_window_is_reported():
    rows = [[50.0, 1.0, 200.0, 2.0]]
    assert sp._raman_adaptive_stack_layout(rows, [(1, 2), (3, 4)])["applied"] is False
