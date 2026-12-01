"""Pure table and numeric helpers for both Origin template routes.

The executor re-exports these private names for existing callers.  No Origin
objects or rendering policy are involved here.
"""
from __future__ import annotations

import math


def _paired_numeric_row_bounds(
    rows: list[list[object]],
    x_index: int,
    y_index: int,
) -> tuple[int, int] | None:
    first = last = count = 0
    for row_index, row in enumerate(rows, start=1):
        if (
            x_index < len(row)
            and y_index < len(row)
            and _finite_numeric_value(row[x_index]) is not None
            and _finite_numeric_value(row[y_index]) is not None
        ):
            if not count:
                first = row_index
            last = row_index
            count += 1
    if not count or count != last - first + 1:
        return None
    return first, last


def _finite_numeric_value(value: object) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _validate_verified_current_data(
    product_key: str,
    rows: list[list[object]],
    xy_ranges: list[dict[str, object]],
    graph_snapshot: dict[str, object],
) -> dict[str, object]:
    plots = [
        dict(plot)
        for plot in graph_snapshot.get("plots", [])
        if isinstance(plot, dict)
    ]
    reasons: list[str] = []
    if str(graph_snapshot.get("status") or "") != "ready":
        reasons.append("reopened graph data snapshot is not ready")
    if len(plots) != len(xy_ranges):
        reasons.append(
            f"reopened graph has {len(plots)} plots; expected {len(xy_ranges)}"
        )
    for index, expected in enumerate(xy_ranges):
        if index >= len(plots):
            break
        plot = plots[index]
        source_x_index = int(expected.get("source_x_index", expected["x_col"] - 1))
        source_y_index = int(expected.get("source_y_index", expected["y_col"] - 1))
        source_row_from = int(expected.get("source_row_from", expected["row_from"]))
        source_row_to = int(expected.get("source_row_to", expected["row_to"]))
        expected_x_raw = [
            _finite_numeric_value(rows[row_index - 1][source_x_index])
            for row_index in range(source_row_from, source_row_to + 1)
        ]
        expected_y_raw = [
            _finite_numeric_value(rows[row_index - 1][source_y_index])
            for row_index in range(source_row_from, source_row_to + 1)
        ]
        actual_x_raw = [
            _finite_numeric_value(value)
            for value in (plot.get("x_values") or [])
        ]
        actual_y_raw = [
            _finite_numeric_value(value)
            for value in (plot.get("y_values") or [])
        ]
        if any(value is None for value in expected_x_raw) or any(value is None for value in expected_y_raw):
            reasons.append(f"plot {index + 1} expected CSV range contains a nonfinite X/Y value")
            continue
        if any(value is None for value in actual_x_raw) or any(value is None for value in actual_y_raw):
            reasons.append(f"plot {index + 1} reopened X/Y range contains a nonfinite value")
            continue
        if actual_x_raw != expected_x_raw:
            reasons.append(f"plot {index + 1} X values differ from processed CSV")
        if actual_y_raw != expected_y_raw:
            reasons.append(f"plot {index + 1} Y values differ from processed CSV")
        if (
            int(plot.get("plot_row_from") or 0) != expected["row_from"]
            or int(plot.get("plot_row_to") or 0) != expected["row_to"]
        ):
            reasons.append(f"plot {index + 1} displayed row range differs")
        expected_x_letter = str(expected.get("expected_x_col_letter") or "")
        expected_y_letter = str(expected.get("expected_y_col_letter") or "")
        if expected_x_letter and str(plot.get("x_col_letter") or "").upper() != expected_x_letter:
            reasons.append(f"plot {index + 1} X dataset column differs")
        if expected_y_letter and str(plot.get("y_col_letter") or "").upper() != expected_y_letter:
            reasons.append(f"plot {index + 1} Y dataset column differs")
        if expected_x_letter and str(plot.get("x_mapping_source") or "") != "graph_plot_mapping":
            reasons.append(f"plot {index + 1} lacks explicit graph X mapping readback")
        if "expected_y_masked_rows" in expected:
            expected_masked_rows = [
                int(value) for value in list(expected.get("expected_y_masked_rows") or [])
            ]
            actual_masked_rows = [
                int(value) for value in list(plot.get("y_masked_rows") or [])
            ]
            if str(plot.get("mask_readback_status") or "") != "ready":
                reasons.append(f"plot {index + 1} lacks native mask-state readback")
            elif actual_masked_rows != expected_masked_rows:
                reasons.append(f"plot {index + 1} Y masked rows differ")
    return {
        "ok": not reasons,
        "status": "matched" if not reasons else "mismatch",
        "message": (
            f"Reopened {product_key} graph contains the exact processed CSV X/Y values "
            "and displayed row ranges."
            if not reasons
            else "; ".join(reasons)
        ),
        "expected_plot_count": len(xy_ranges),
        "actual_plot_count": len(plots),
        "reasons": reasons,
    }


MOTT_GUIDE_MIN_POINTS = 4
MOTT_GUIDE_R_SQUARED_GATE = 0.98
MOTT_GUIDE_R_SQUARED_TIE = 0.001
MOTT_GUIDE_FOOT_SLOPE_FRACTION = 0.5
MOTT_GUIDE_JUMP_STEP_FRACTION = 0.3
MOTT_GUIDE_JUMP_RMS_FACTOR = 4.0


def _mott_best_linear_window(points: list[tuple[float, float]]) -> dict[str, object] | None:
    """Return the best straight segment on the rising side of one Mott-Schottky curve.

    ``points`` are the displayed (potential, 1/C^2) points in potential order.
    Leading points flatter than half the steepest step (the second-largest, so
    a single jump cannot inflate it) are the dense low end of the curve and are
    skipped.  Inside a window one interior point may be
    dropped as a jump, but only when it lies far off the line through the others
    (four times their scatter and at least 30% of one potential step).  Among
    windows of at least four kept points that pass the R^2 gate, the best R^2
    wins; a longer window wins a near tie.
    """
    if len(points) < MOTT_GUIDE_MIN_POINTS:
        return None
    peak = max(range(len(points)), key=lambda index: points[index][1])
    rising = points[: peak + 1]
    if len(rising) < MOTT_GUIDE_MIN_POINTS:
        return None
    # A repeated potential has no slope to its neighbour (None); it never
    # sets the reference slope and counts as flat for the low-end skip.
    steps = [
        None
        if rising[index + 1][0] == rising[index][0]
        else (rising[index + 1][1] - rising[index][1]) / (rising[index + 1][0] - rising[index][0])
        for index in range(len(rising) - 1)
    ]
    slopes = sorted(step for step in steps if step is not None)
    if not slopes:
        return None
    # The second-largest step, so one jump cannot inflate the reference slope.
    steepest = slopes[-2] if len(slopes) >= 2 else slopes[0]
    if steepest <= 0:
        return None
    foot = 0
    while foot < len(steps) and (steps[foot] is None or steps[foot] < MOTT_GUIDE_FOOT_SLOPE_FRACTION * steepest):
        foot += 1

    # (r_squared, kept count, start, stop, dropped index or None), in the
    # order windows and drops are tried; fits come from running sums.
    candidates: list[tuple[float, int, int, int, int | None]] = []
    for start in range(foot, len(rising)):
        x0, y0 = rising[start]
        sums = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]  # n, sx, sy, sxx, sxy, syy (relative to the window start)
        for stop in range(start + 1, len(rising) + 1):
            x_value, y_value = rising[stop - 1][0] - x0, rising[stop - 1][1] - y0
            _add_fit_point(sums, x_value, y_value, 1.0)
            if stop - start < MOTT_GUIDE_MIN_POINTS:
                continue
            fit = _fit_from_sums(sums)
            if fit is not None and fit[0] > 0 and fit[2] >= MOTT_GUIDE_R_SQUARED_GATE:
                candidates.append((fit[2], stop - start, start, stop, None))
            if stop - start - 1 < MOTT_GUIDE_MIN_POINTS:
                continue
            gaps = [rising[index + 1][0] - rising[index][0] for index in range(start, stop - 1)]
            prefix_min = list(gaps)
            for index in range(1, len(gaps)):
                prefix_min[index] = min(prefix_min[index - 1], gaps[index])
            suffix_min = list(gaps)
            for index in range(len(gaps) - 2, -1, -1):
                suffix_min[index] = min(suffix_min[index + 1], gaps[index])
            for drop in range(start + 1, stop - 1):
                dx, dy = rising[drop][0] - x0, rising[drop][1] - y0
                kept_sums = list(sums)
                _add_fit_point(kept_sums, dx, dy, -1.0)
                fit = _fit_from_sums(kept_sums)
                if fit is None or fit[0] <= 0 or fit[2] < MOTT_GUIDE_R_SQUARED_GATE:
                    continue
                slope, intercept, r_squared, residual = fit
                scatter = math.sqrt(max(residual, 0.0) / kept_sums[0])
                jump = abs(dy - (slope * dx + intercept))
                local = drop - start  # gaps[local - 1] and gaps[local] merge when it is dropped
                step = gaps[local - 1] + gaps[local]
                if local - 2 >= 0:
                    step = min(step, prefix_min[local - 2])
                if local + 1 < len(gaps):
                    step = min(step, suffix_min[local + 1])
                if (
                    jump < MOTT_GUIDE_JUMP_RMS_FACTOR * scatter
                    or jump < MOTT_GUIDE_JUMP_STEP_FRACTION * slope * step
                ):
                    continue
                candidates.append((r_squared, stop - start - 1, start, stop, drop))
    if not candidates:
        return None
    top = max(candidate[0] for candidate in candidates)
    _r_squared, _count, start, stop, drop = max(
        (candidate for candidate in candidates if candidate[0] >= top - MOTT_GUIDE_R_SQUARED_TIE),
        key=lambda candidate: (candidate[1], candidate[0]),
    )
    kept = [point for index, point in enumerate(rising[start:stop], start=start) if index != drop]
    dropped = None if drop is None else rising[drop]
    # The reported fit is the direct least-squares fit of the chosen points.
    fit = _linear_fit([point[0] for point in kept], [point[1] for point in kept])
    r_squared = fit["r_squared"]
    last = stop - 1  # the last point of a window is never the dropped one
    guide_x_end = rising[min(last + 1, len(rising) - 1)][0]
    return {
        "fit_potentials": [point[0] for point in kept],
        "dropped_jump_potentials": [] if dropped is None else [dropped[0]],
        "skipped_low_end_potentials": [point[0] for point in rising[:foot]],
        "slope": fit["slope"],
        "intercept": fit["intercept"],
        "r_squared": r_squared,
        "x_intercept": -fit["intercept"] / fit["slope"],
        "guide_x_end": guide_x_end,
        "kept_points": kept,
    }


def _add_fit_point(sums: list[float], x_value: float, y_value: float, weight: float) -> None:
    sums[0] += weight
    sums[1] += weight * x_value
    sums[2] += weight * y_value
    sums[3] += weight * x_value * x_value
    sums[4] += weight * x_value * y_value
    sums[5] += weight * y_value * y_value


def _fit_from_sums(sums: list[float]) -> tuple[float, float, float, float] | None:
    """(slope, intercept, r_squared, residual sum of squares), as ``_linear_fit`` defines them."""
    count, sx, sy, sxx, sxy, syy = sums
    if count < 2:
        return None
    centered_xx = sxx - sx * sx / count
    if centered_xx <= 0:
        return None
    centered_xy = sxy - sx * sy / count
    centered_yy = syy - sy * sy / count
    slope = centered_xy / centered_xx
    intercept = (sy - slope * sx) / count
    residual = centered_yy - slope * centered_xy
    r_squared = 1.0 if centered_yy <= 0 else 1.0 - residual / centered_yy
    return slope, intercept, r_squared, residual


def _mott_schottky_candidate_guides(
    headers: list[str],
    rows: list[list[object]],
    *,
    series_count: int,
) -> dict[str, object]:
    """Fit candidate Mott-Schottky tangent guides, one per curve.

    Each displayed curve (potential >= 0; column 0 is the shared potential) gets
    its own best linear window.  When one common x-intercept still fits every
    selected window within the R^2 gate, the guides converge on it and it is
    the single annotation; otherwise each guide runs to its own intercept and
    no single value is annotated.  Curves without a defensible window get no
    guide.  Returns {} when no curve has one.
    """
    if series_count < 1 or len(headers) < series_count + 1:
        return {}
    series_points: list[list[tuple[float, float]]] = [[] for _ in range(series_count)]
    for row in rows:
        if len(row) < series_count + 1:
            continue
        x_value = _finite_float(row[0])
        if x_value is None or x_value < -1.0e-8:
            continue
        for index in range(series_count):
            y_value = _finite_float(row[index + 1])
            if y_value is not None:
                series_points[index].append((x_value, y_value))
    series: list[dict[str, object]] = []
    fitted: list[dict[str, object]] = []
    for index, points in enumerate(series_points):
        points.sort(key=lambda point: point[0])
        window = _mott_best_linear_window(points)
        record: dict[str, object] = {"header": headers[index + 1], "series_index": index + 1}
        if window is None:
            record["status"] = "no_defensible_linear_window"
        else:
            record.update({"status": "fitted", **{k: v for k, v in window.items() if k != "kept_points"}})
            fitted.append({**record, "kept_points": window["kept_points"]})
        series.append(record)
    if not fitted:
        return {}

    all_points = [point for points in series_points for point in points]
    data_x_span = max(point[0] for point in all_points) - min(point[0] for point in all_points)
    shared = (
        _shared_x_intercept_fit(
            [([point[0] for point in item["kept_points"]], [point[1] for point in item["kept_points"]]) for item in fitted],
            full_x_span=data_x_span,
        )
        if len(fitted) >= 2
        else {}
    )
    converging = bool(shared) and min(shared["r_squared"]) >= MOTT_GUIDE_R_SQUARED_GATE
    guides: list[dict[str, object]] = []
    for position, item in enumerate(fitted):
        x_end = float(item["guide_x_end"])
        if converging:
            x_start = float(shared["x_intercept"])
            y_end = float(shared["slopes"][position]) * (x_end - x_start)
        else:
            x_start = float(item["x_intercept"])
            y_end = float(item["slope"]) * x_end + float(item["intercept"])
        guides.append({"header": item["header"], "x_start": x_start, "x_end": x_end, "y_end": y_end})
    if converging:
        annotation_x = float(shared["x_intercept"])
    elif len(fitted) == 1:
        annotation_x = float(fitted[0]["x_intercept"])
    else:
        annotation_x = None
    return {
        "method": "per_curve_best_linear_window",
        "mode": "shared_x_intercept" if converging else "independent_x_intercepts",
        "series": series,
        "fitted_series_count": len(fitted),
        "unfitted_series": [item["header"] for item in series if item["status"] != "fitted"],
        "shared_x_intercept_test": (
            {"x_intercept": shared["x_intercept"], "r_squared": shared["r_squared"], "passed": converging}
            if shared
            else {"passed": False}
        ),
        "annotation_x_intercept": annotation_x,
        "guides": guides,
        "data_x_span": data_x_span,
        "visible_y_max": max(point[1] for point in all_points),
    }


def _linear_fit(x_values: list[float], y_values: list[float]) -> dict[str, float]:
    if len(x_values) != len(y_values) or len(x_values) < 2:
        return {}
    mean_x = sum(x_values) / len(x_values)
    mean_y = sum(y_values) / len(y_values)
    denominator = sum((value - mean_x) ** 2 for value in x_values)
    if denominator <= 0:
        return {}
    slope = sum((x_value - mean_x) * (y_value - mean_y) for x_value, y_value in zip(x_values, y_values)) / denominator
    intercept = mean_y - slope * mean_x
    total = sum((value - mean_y) ** 2 for value in y_values)
    residual = sum((y_value - (slope * x_value + intercept)) ** 2 for x_value, y_value in zip(x_values, y_values))
    r_squared = 1.0 if total <= 0 else 1.0 - residual / total
    return {"slope": slope, "intercept": intercept, "r_squared": r_squared}


def _shared_x_intercept_fit(
    series: list[tuple[list[float], list[float]]],
    *,
    full_x_span: float,
) -> dict[str, object]:
    """Fit lines with free slopes through one common x-intercept left of all points."""
    if (
        full_x_span <= 0
        or not series
        or any(len(x_values) < 3 or len(x_values) != len(y_values) for x_values, y_values in series)
    ):
        return {}
    first_x = min(min(x_values) for x_values, _ in series)
    last_x = max(max(x_values) for x_values, _ in series)
    upper = first_x - max(full_x_span * 1e-6, abs(last_x - first_x) * 0.01)
    lower = first_x - 5.0 * full_x_span
    grid_count = 4000
    step = (upper - lower) / grid_count

    # These totals depend only on the selected points, not the candidate intercept.
    totals = [
        sum((y_value - sum(y_values) / len(y_values)) ** 2 for y_value in y_values)
        for _x_values, y_values in series
    ]

    def evaluate(x_intercept: float) -> tuple[float, list[float], list[float]]:
        slopes: list[float] = []
        r_squared_values: list[float] = []
        objective = 0.0
        for (x_values, y_values), total in zip(series, totals):
            offsets = [x_value - x_intercept for x_value in x_values]
            denominator = sum(value * value for value in offsets)
            if denominator <= 0 or total <= 0:
                return math.inf, [], []
            slope = sum(offset * y_value for offset, y_value in zip(offsets, y_values)) / denominator
            if slope <= 0:
                return math.inf, [], []
            residual = sum((y_value - slope * offset) ** 2 for offset, y_value in zip(offsets, y_values))
            objective += residual / total
            slopes.append(slope)
            r_squared_values.append(1.0 - residual / total)
        return objective, slopes, r_squared_values

    best_index = -1
    best: tuple[float, list[float], list[float]] = (math.inf, [], [])
    for index in range(grid_count + 1):
        candidate = evaluate(lower + index * step)
        if candidate[0] < best[0]:
            best = candidate
            best_index = index
    if best_index <= 0 or best_index >= grid_count:
        return {}

    left = lower + (best_index - 1) * step
    right = lower + (best_index + 1) * step
    for _ in range(50):
        first = left + (right - left) / 3.0
        second = right - (right - left) / 3.0
        if evaluate(first)[0] <= evaluate(second)[0]:
            right = second
        else:
            left = first
    x_intercept = (left + right) / 2.0
    objective, slopes, r_squared_values = evaluate(x_intercept)
    if not math.isfinite(objective) or not slopes:
        return {}
    return {
        "x_intercept": x_intercept,
        "slopes": slopes,
        "r_squared": r_squared_values,
        "normalized_residual_objective": objective,
    }


def _padded_axis_bounds(min_value: float, max_value: float, *, zero_floor: bool = False) -> tuple[float, float]:
    if max_value <= min_value:
        span = max(abs(max_value), abs(min_value), 1.0)
    else:
        span = max_value - min_value
    pad = max(span * 0.08, 1e-9)
    lower = min_value - pad
    upper = max_value + pad
    if zero_floor and min_value >= 0:
        lower = 0.0
    return lower, upper


def _photocurrent_xy_series(
    rows: list[list[object]],
    pairs: list[tuple[int, int]],
) -> list[tuple[list[float], list[float]]]:
    """Return strict contiguous finite X/Y runs for each processed photocurrent pair."""
    series: list[tuple[list[float], list[float]]] = []
    for x_column, y_column in pairs:
        x_index = x_column - 1
        y_index = y_column - 1
        x_values: list[float] = []
        y_values: list[float] = []
        finite_run_ended = False
        for row in rows:
            x_value = _finite_numeric_value(row[x_index]) if x_index < len(row) else None
            y_value = _finite_numeric_value(row[y_index]) if y_index < len(row) else None
            if x_value is None and y_value is None:
                if x_values:
                    finite_run_ended = True
                continue
            if x_value is None or y_value is None or finite_run_ended:
                return []
            x_values.append(float(x_value))
            y_values.append(float(y_value))
        if not x_values or len(x_values) != len(y_values):
            return []
        series.append((x_values, y_values))
    return series


def _shared_x_contiguous_y_series(
    rows: list[list[object]],
    pairs: list[tuple[int, int]],
) -> list[tuple[list[float], list[float]]]:
    """Return contiguous shared-X series while allowing different Y run lengths."""
    series: list[tuple[list[float], list[float]]] = []
    for x_column, y_column in pairs:
        x_index = x_column - 1
        y_index = y_column - 1
        bounds = _paired_numeric_row_bounds(rows, x_index, y_index)
        if bounds is None:
            return []
        first_row, last_row = bounds
        x_values: list[float] = []
        y_values: list[float] = []
        for row_index, row in enumerate(rows, start=1):
            x_value = _finite_numeric_value(row[x_index]) if x_index < len(row) else None
            y_value = _finite_numeric_value(row[y_index]) if y_index < len(row) else None
            if y_value is not None and x_value is None:
                return []
            if first_row <= row_index <= last_row:
                if x_value is None or y_value is None:
                    return []
                x_values.append(float(x_value))
                y_values.append(float(y_value))
            elif y_value is not None:
                return []
        if not x_values or len(x_values) != len(y_values):
            return []
        series.append((x_values, y_values))
    return series


def _photocurrent_reference_xy_series(
    snapshot: dict[str, object] | None,
) -> list[tuple[list[float], list[float]]]:
    if not isinstance(snapshot, dict):
        return []
    plots = snapshot.get("plots")
    if not isinstance(plots, list) or not plots:
        return []
    series: list[tuple[list[float], list[float]]] = []
    for plot in plots:
        if not isinstance(plot, dict):
            return []
        raw_x = plot.get("x_values")
        raw_y = plot.get("y_values")
        if not isinstance(raw_x, list) or not isinstance(raw_y, list) or len(raw_x) != len(raw_y):
            return []
        x_values: list[float] = []
        y_values: list[float] = []
        finite_run_ended = False
        for raw_x_value, raw_y_value in zip(raw_x, raw_y):
            x_value = _finite_numeric_value(raw_x_value)
            y_value = _finite_numeric_value(raw_y_value)
            if x_value is None and y_value is None:
                if x_values:
                    finite_run_ended = True
                continue
            if x_value is None or y_value is None or finite_run_ended:
                return []
            x_values.append(float(x_value))
            y_values.append(float(y_value))
        if not x_values:
            return []
        series.append((x_values, y_values))
    return series


def _photocurrent_axis_series_match(
    current: list[tuple[list[float], list[float]]],
    reference: list[tuple[list[float], list[float]]],
    *,
    axis: str,
) -> bool:
    if axis not in {"x", "y"} or len(current) != len(reference):
        return False
    axis_index = 0 if axis == "x" else 1
    reference_values = [value for series in reference for value in series[axis_index]]
    if not reference_values:
        return False
    reference_span = max(reference_values) - min(reference_values)
    absolute_tolerance = max(abs(reference_span) * 1e-12, 1e-15)
    for current_series, reference_series in zip(current, reference):
        current_values = current_series[axis_index]
        expected_values = reference_series[axis_index]
        if len(current_values) != len(expected_values):
            return False
        if any(
            not math.isclose(
                actual,
                expected,
                rel_tol=1e-9,
                abs_tol=absolute_tolerance,
            )
            for actual, expected in zip(current_values, expected_values)
        ):
            return False
    return True


_finite_float = _finite_numeric_value
