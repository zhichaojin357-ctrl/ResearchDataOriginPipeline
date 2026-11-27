from __future__ import annotations

import re
from bisect import bisect_left
from collections.abc import Callable
from functools import lru_cache
from math import isfinite
from typing import TypeVar, cast



_T = TypeVar("_T")


_CACHE_MISSING = object()


def _cached_calculation(
    cache: dict[str, object] | None,
    key: str,
    factory: Callable[[], _T],
) -> _T:
    if cache is None:
        return factory()
    cached = cache.get(key, _CACHE_MISSING)
    if cached is _CACHE_MISSING:
        cached = factory()
        cache[key] = cached
    return cast(_T, cached)


def _dedupe_points(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    deduped: dict[float, float] = {}
    for x_value, y_value in points:
        deduped[float(x_value)] = float(y_value)
    return [(x_value, deduped[x_value]) for x_value in deduped]


def _interpolated_y(points: list[tuple[float, float]], x_value: float) -> float | None:
    if not points:
        return None
    if x_value <= points[0][0]:
        return points[0][1]
    if x_value >= points[-1][0]:
        return points[-1][1]
    right_index = bisect_left(points, (x_value, float("-inf")))
    if points[right_index][0] == x_value:
        return points[right_index][1]
    x0, y0 = points[right_index - 1]
    x1, y1 = points[right_index]
    if x1 == x0:
        return y0
    ratio = (x_value - x0) / (x1 - x0)
    return y0 + ratio * (y1 - y0)


def linear_regression(numeric: list[tuple[float, float]]) -> tuple[float, float]:
    n = len(numeric)
    mean_x = sum(x for x, _ in numeric) / n
    mean_y = sum(y for _, y in numeric) / n
    denominator = sum((x - mean_x) ** 2 for x, _ in numeric)
    if denominator == 0:
        return 0.0, mean_y
    slope = sum((x - mean_x) * (y - mean_y) for x, y in numeric) / denominator
    intercept = mean_y - slope * mean_x
    return float(slope), float(intercept)


def linear_r_squared(numeric: list[tuple[float, float]], slope: float, intercept: float) -> float:
    if len(numeric) < 2:
        return 1.0
    mean_y = sum(y for _, y in numeric) / len(numeric)
    total = sum((y - mean_y) ** 2 for _, y in numeric)
    if total == 0:
        return 1.0
    residual = sum((y - (slope * x + intercept)) ** 2 for x, y in numeric)
    return float(1 - residual / total)


def local_peak_positions(numeric: list[tuple[float, float]]) -> list[float]:
    if len(numeric) < 3:
        return []
    scipy_positions = scipy_peak_positions(numeric)
    if scipy_positions:
        return scipy_positions
    peaks = []
    for index in range(1, len(numeric) - 1):
        previous_y = numeric[index - 1][1]
        x_value, y_value = numeric[index]
        next_y = numeric[index + 1][1]
        if y_value >= previous_y and y_value >= next_y and (y_value > previous_y or y_value > next_y):
            peaks.append(float(x_value))
    return peaks


def scipy_peak_positions(numeric: list[tuple[float, float]]) -> list[float]:
    from src.adapters import peak_detection_adapter

    x_values = [x for x, _ in numeric]
    y_values = [y for _, y in numeric]
    result = peak_detection_adapter.process_or_analyze(x_values, y_values)
    # The adapter already ran scipy.signal.find_peaks (or recorded why it fell
    # back to neighbour peaks); an empty result is final.  local_peak_positions
    # still applies its existing neighbour fallback where required.
    return [float(item["x"]) for item in result.get("candidate_peaks") or []]


def local_valley_positions(numeric: list[tuple[float, float]]) -> list[float]:
    if len(numeric) < 3:
        return []
    valleys = []
    for index in range(1, len(numeric) - 1):
        previous_y = numeric[index - 1][1]
        x_value, y_value = numeric[index]
        next_y = numeric[index + 1][1]
        if y_value <= previous_y and y_value <= next_y and (y_value < previous_y or y_value < next_y):
            valleys.append(float(x_value))
    return valleys


def x_at_min_abs_y(numeric: list[tuple[float, float]]) -> float | None:
    if not numeric:
        return None
    return float(min(numeric, key=lambda item: abs(item[1]))[0])


def trapezoid_area(numeric: list[tuple[float, float]]) -> float | None:
    if len(numeric) < 2:
        return None
    area = 0.0
    ordered = sorted(numeric, key=lambda item: item[0])
    for (x0, y0), (x1, y1) in zip(ordered, ordered[1:]):
        area += (x1 - x0) * (y0 + y1) / 2.0
    return float(area)


def column_values(rows: list[dict[str, str]], needles: list[str]) -> list[float]:
    values = []
    for row in rows:
        key = matching_key(row, needles)
        if key is None:
            continue
        value = to_float(row.get(key, ""))
        if value is not None:
            values.append(abs(value) if key.lower().replace(" ", "") == "im(z)" else value)
    return values


def capacitance_matching_key(row: dict[str, str]) -> str | None:
    for key in row:
        normalized = key.lower().replace(" ", "")
        if "current" in normalized:
            continue
        if any(token in normalized for token in ["capacitance", "c/f", "c(f)", "cap/f"]):
            return key
        if normalized in {"c", "cf", "c_f"}:
            return key
    return None


def first_numeric(row: dict[str, str], needles: list[str]) -> float | None:
    key = matching_key(row, needles)
    if key is None:
        return None
    return to_float(row.get(key, ""))


def matching_key(row: dict[str, str], needles: list[str]) -> str | None:
    return _matching_key_for_columns(tuple(row), tuple(needles))


@lru_cache(maxsize=2048)
def _matching_key_for_columns(columns: tuple[str, ...], needles: tuple[str, ...]) -> str | None:
    for key in columns:
        normalized = key.lower().replace(" ", "")
        for needle in needles:
            normalized_needle = needle.lower().replace(" ", "")
            if re.fullmatch(r"[a-z0-9]", normalized_needle):
                tokens = re.findall(r"[a-z0-9]+", key.casefold())
                if normalized_needle in tokens:
                    return key
            elif normalized_needle in normalized:
                return key
    return None


def light_states(rows: list[dict[str, str]]) -> list[str]:
    if not rows:
        return []
    key = matching_key(rows[0], ["light", "on/off", "illumination"])
    if key is None:
        return []
    states = []
    for row in rows:
        value = str(row.get(key, "")).strip().lower()
        if value in {"on", "1", "true", "light"}:
            states.append("on")
        elif value in {"off", "0", "false", "dark"}:
            states.append("off")
        else:
            states.append(value or "")
    return states


def safe_column_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]+", "_", value.strip()).strip("_") or "component"


def to_float(value: str) -> float | None:
    try:
        parsed = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return parsed if isfinite(parsed) else None


def _resolved_numeric(row: dict[str, str], key: str) -> float | None:
    if key in row:
        return to_float(row.get(key, ""))
    return first_numeric(row, [key])
