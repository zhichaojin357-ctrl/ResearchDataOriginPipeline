from __future__ import annotations

import pytest

from src.core.template_format import spectroscopy_policies as policies


def _rows(top: tuple[float, float], middle: tuple[float, float], bottom: tuple[float, float]) -> list[list[object]]:
    """Three spectra on 100-1400 cm^-1 whose intensities span the given ranges."""

    rows = []
    for index, x in enumerate(range(100, 1401, 50)):
        pick = index % 2
        rows.append([x, top[pick], x, middle[pick], x, bottom[pick]])
    # A point outside the reviewed window must not influence the layout.
    rows.append([50, 10**9, 50, 10**9, 50, -(10**9)])
    return rows


def test_reference_spectra_reproduce_the_reviewed_layout() -> None:
    # Raw extents of the reviewed reference spectra (BOBC top, CuWO4 middle,
    # BiCu-30 bottom) inside 100-1400 cm^-1.
    layout = policies._raman_band_layout(_rows((631.0, 4805.0), (63.0, 457.0), (2150.0, 19463.0)))

    assert layout["applied"] is True
    layer1_from, layer1_to = layout["layer1_y_range"]
    assert layer1_from == pytest.approx(-10000.0, abs=5.0)
    assert layer1_to == pytest.approx(60000.0, abs=10.0)
    assert layout["series_vertical_shift"][0] == pytest.approx(43806.2, abs=5.0)
    assert layout["series_vertical_shift"][1:] == [0.0, 0.0]
    layer2_from, layer2_to = layout["layer2_y_range"]
    assert (63.0 - layer2_from) / (layer2_to - layer2_from) == pytest.approx(policies.RAMAN_MIDDLE_BAND[0])
    assert (457.0 - layer2_from) / (layer2_to - layer2_from) == pytest.approx(policies.RAMAN_MIDDLE_BAND[1])


def test_new_samples_keep_raw_intensity_and_never_overlap() -> None:
    # A strong top spectrum and a weak bottom one (new samples).
    layout = policies._raman_band_layout(_rows((0.0, 90000.0), (5.0, 40.0), (100.0, 900.0)))
    low, high = layout["layer1_y_range"]
    shift = layout["series_vertical_shift"][0]
    span = high - low

    top_band = ((0.0 + shift - low) / span, (90000.0 + shift - low) / span)
    bottom_band = ((100.0 - low) / span, (900.0 - low) / span)
    assert top_band[0] == pytest.approx(policies.RAMAN_TOP_BAND[0])
    assert top_band[1] <= policies.RAMAN_TOP_BAND[1] + 1e-9
    assert bottom_band[1] < top_band[0]

    display = policies._raman_display_rows([[100, 5.0, 100, 1.0, 100, 2.0]], layout)
    assert display == [[100, 5.0 + shift, 100, 1.0, 100, 2.0]]


def test_missing_series_leaves_data_untouched() -> None:
    layout = policies._raman_band_layout([[100, 1.0, 100, None, 100, 2.0]])
    assert layout["applied"] is False
    rows = [[100, 1.0, 100, 2.0, 100, 3.0]]
    assert policies._raman_display_rows(rows, layout) is rows
