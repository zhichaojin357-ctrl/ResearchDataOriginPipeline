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


def test_edge_zero_components_become_missing() -> None:
    rows = _rows(1.0)
    corrections = _reconcile_avantage_fit_columns(rows, ["A", "B"], has_background=True)
    assert [c["reason"] for c in corrections] == ["avantage_zero_components_outside_fit_region_treated_as_missing"]
    assert rows[0]["A"] is None and rows[0]["B"] is None and rows[0]["background"] is None
    assert rows[-1]["A"] is None and rows[-1]["background"] == 12797.3
    assert rows[1]["background"] == 40000.0


def test_doubled_background_is_divided_back() -> None:
    rows = _rows(2.0)
    corrections = _reconcile_avantage_fit_columns(rows, ["A", "B"], has_background=True)
    doubled = [c for c in corrections if c["reason"] == "avantage_background_column_multiple_divided"]
    assert doubled == [{"reason": "avantage_background_column_multiple_divided", "factor": 2, "rows": 4, "fit_region_rows": 4}]
    assert [rows[index]["background"] for index in range(1, 5)] == [40000.0, 39000.0, 38000.0, 37000.0]


def test_non_integer_excess_is_only_reported() -> None:
    rows = _rows(1.4)
    before = [row["background"] for row in rows]
    corrections = _reconcile_avantage_fit_columns(rows, ["A", "B"], has_background=True)
    assert corrections[-1]["reason"] == "background_exceeds_fitted_components_manual_check"
    assert [row["background"] for row in rows][1:5] == before[1:5]
