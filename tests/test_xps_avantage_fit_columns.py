from __future__ import annotations

from src.core.xps_heterojunction import _reconcile_avantage_fit_columns


def _rows(background_factor: float) -> list[dict]:
    # Two Avantage edge rows (components written as 0) and a fitted region where
    # each component is peak + background.
    rows = [{"raw_intensity": 44461.2, "A": 0.0, "B": 0.0, "background": 0.0}]
    for index, (peak_a, peak_b) in enumerate([(0.0, 0.0), (5000.0, 10.0), (20.0, 8000.0), (0.0, 0.0)]):
        base = 40000.0 - 1000.0 * index
        rows.append(
            {
                "raw_intensity": base + peak_a + peak_b,
                "A": base + peak_a,
                "B": base + peak_b,
                "background": base * background_factor,
            }
        )
    rows.append({"raw_intensity": 12457.8, "A": 0.0, "B": 0.0, "background": 12797.3})
    return rows


def test_edge_zero_components_take_the_background() -> None:
    rows = _rows(1.0)
    corrections = _reconcile_avantage_fit_columns(rows, ["A", "B"], has_background=True)
    assert corrections == [
        {
            "reason": "avantage_zero_components_outside_fit_region_set_to_background",
            "rows": 2,
            "background_extended_rows": 1,
        }
    ]
    # Zeroed background extends the nearest fitted value; components carry no peak.
    assert rows[0]["background"] == 40000.0 and rows[0]["A"] == 40000.0 and rows[0]["B"] == 40000.0
    assert rows[-1]["background"] == 12797.3 and rows[-1]["A"] == 12797.3
    assert all(row["A"] is not None for row in rows)


def test_doubled_background_is_divided_back() -> None:
    rows = _rows(2.0)
    corrections = _reconcile_avantage_fit_columns(rows, ["A", "B"], has_background=True)
    assert corrections[0] == {
        "reason": "avantage_background_column_multiple_divided",
        "factor": 2,
        "rows": 4,
        "fit_region_rows": 4,
    }
    assert [rows[index]["background"] for index in range(1, 5)] == [40000.0, 39000.0, 38000.0, 37000.0]
    assert rows[0]["background"] == 40000.0


def test_non_integer_excess_is_only_reported() -> None:
    rows = _rows(1.4)
    before = [row["background"] for row in rows]
    corrections = _reconcile_avantage_fit_columns(rows, ["A", "B"], has_background=True)
    assert corrections[0]["reason"] == "background_exceeds_fitted_components"
    assert [row["background"] for row in rows][1:5] == before[1:5]


def test_doubled_background_under_overlapping_peaks_is_divided_with_the_envelope() -> None:
    # Row 3 sits where both components carry a large peak: 2B is below the
    # lowest component, yet the envelope shows the background is doubled.
    rows = []
    for index, (peak_a, peak_b) in enumerate([(0.0, 0.0), (500.0, 10.0), (20.0, 800.0), (90000.0, 85000.0), (0.0, 0.0)]):
        base = 40000.0 - 1000.0 * index
        rows.append(
            {
                "raw_intensity": base + peak_a + peak_b,
                "A": base + peak_a,
                "B": base + peak_b,
                "envelope": base + peak_a + peak_b,
                "background": 2.0 * base,
            }
        )
    corrections = _reconcile_avantage_fit_columns(rows, ["A", "B"], has_background=True)
    assert corrections[0]["rows"] == 5
    assert [row["background"] for row in rows] == [40000.0, 39000.0, 38000.0, 37000.0, 36000.0]


def test_an_undoubled_row_inside_a_doubled_region_is_kept() -> None:
    # As in the real BC Bi 4f sheet: one fit-region row already carries the
    # plain background (ratio 1.0) and must not be halved.
    rows = []
    for index in range(4):
        base = 40000.0 - 1000.0 * index
        rows.append({"raw_intensity": base + 600.0, "A": base + 500.0, "B": base + 100.0,
                     "envelope": base + 600.0, "background": 2.0 * base})
    rows[-1]["background"] = rows[-1]["envelope"] - 600.0
    _reconcile_avantage_fit_columns(rows, ["A", "B"], has_background=True)
    assert [row["background"] for row in rows] == [40000.0, 39000.0, 38000.0, 37000.0]
