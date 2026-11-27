from __future__ import annotations

from .common import capacitance_matching_key, first_numeric, linear_r_squared, linear_regression, matching_key, to_float


def mott_schottky_linear_results(numeric: list[tuple[float, float]]) -> dict:
    if len(numeric) < 2:
        return {}
    ordered = sorted(numeric, key=lambda item: item[0])
    slope, intercept = linear_regression(ordered)
    result = {
        "linear_interval_candidate": [ordered[0][0], ordered[-1][0]],
        "linear_slope_candidate": slope,
        "linear_intercept_candidate": intercept,
        "linear_fit_point_count": len(ordered),
        "linear_region_candidates": [
            {
                "potential_interval": [ordered[0][0], ordered[-1][0]],
                "slope": slope,
                "intercept": intercept,
                "r_squared": linear_r_squared(ordered, slope, intercept),
                "fit_point_count": len(ordered),
                "fit_method": "ordinary_least_squares_candidate",
            }
        ],
    }
    if slope:
        result["linear_x_intercept_candidate"] = -intercept / slope
    return result


def mott_schottky_frequency_groups(rows: list[dict[str, str]]) -> list[dict]:
    groups: dict[float, list[tuple[float, float]]] = {}
    for row in rows:
        potential, one_over_c2 = mott_schottky_row_values(row)
        frequency = first_numeric(row, ["frequency", "freq", "hz"])
        if potential is None or one_over_c2 is None or frequency is None:
            continue
        groups.setdefault(frequency, []).append((potential, one_over_c2))

    output = []
    for frequency in sorted(groups):
        numeric = sorted(groups[frequency], key=lambda item: item[0])
        group = {
            "frequency": frequency,
            "point_count": len(numeric),
            "potential_interval": [numeric[0][0], numeric[-1][0]] if numeric else [],
        }
        if len(numeric) >= 2:
            slope, intercept = linear_regression(numeric)
            group.update(
                {
                    "linear_slope_candidate": slope,
                    "linear_intercept_candidate": intercept,
                    "r_squared": linear_r_squared(numeric, slope, intercept),
                }
            )
            if slope:
                group["linear_x_intercept_candidate"] = -intercept / slope
        output.append(group)
    return output


def mott_schottky_numeric(rows: list[dict[str, str]], fallback: list[tuple[float, float]]) -> list[tuple[float, float]]:
    output = []
    for row in rows:
        potential, one_over_c2 = mott_schottky_row_values(row)
        if potential is not None and one_over_c2 is not None:
            output.append((potential, one_over_c2))
    if output:
        return output
    inferred = _validated_unlabeled_mott_schottky_rows(rows)
    if inferred:
        return [(potential, one_over_c2) for potential, one_over_c2, _frequency in inferred]
    if rows:
        return []
    return output or fallback


def mott_schottky_processed_rows(rows: list[dict[str, str]]) -> list[list[float | None]]:
    output = []
    for row in rows:
        potential, one_over_c2 = mott_schottky_row_values(row)
        if potential is not None and one_over_c2 is not None:
            output.append([potential, one_over_c2, first_numeric(row, ["frequency", "freq", "hz"])])
    if output:
        return output
    return [list(values) for values in _validated_unlabeled_mott_schottky_rows(rows)]


def mott_schottky_row_values(row: dict[str, str]) -> tuple[float | None, float | None]:
    potential = first_numeric(row, ["potential", "voltage", "ewe", "v"])
    one_over_c2 = first_numeric(row, ["1/c2", "1/c^2", "one_over_c"])
    if one_over_c2 is None:
        capacitance_key = capacitance_matching_key(row)
        capacitance = to_float(row.get(capacitance_key, "")) if capacitance_key else None
        if capacitance and capacitance != 0:
            one_over_c2 = 1.0 / (capacitance * capacitance)
    return potential, one_over_c2


def _validated_unlabeled_mott_schottky_rows(
    rows: list[dict[str, str]],
) -> list[tuple[float, float, None]]:
    if not rows:
        return []
    potential_key = matching_key(rows[0], ["potential", "voltage", "ewe"])
    if potential_key is None:
        return []
    unlabeled_keys = [
        key
        for key in rows[0]
        if key != potential_key and (not key.strip() or "unnamed" in key.casefold())
    ]
    if len(unlabeled_keys) < 2:
        return []

    valid_potential_rows = sum(to_float(row.get(potential_key, "")) is not None for row in rows)
    required_matches = max(3, int(valid_potential_rows * 0.8 + 0.999999))
    best: tuple[int, float, str, str] | None = None
    for capacitance_key in unlabeled_keys:
        for derived_key in unlabeled_keys:
            if capacitance_key == derived_key:
                continue
            errors: list[float] = []
            for row in rows:
                capacitance = to_float(row.get(capacitance_key, ""))
                derived = to_float(row.get(derived_key, ""))
                if capacitance is None or derived is None or capacitance == 0 or derived <= 0:
                    continue
                expected = 1.0 / (capacitance * capacitance)
                relative_error = abs(derived - expected) / max(abs(derived), abs(expected), 1e-300)
                if relative_error <= 1e-6:
                    errors.append(relative_error)
            if len(errors) < required_matches:
                continue
            score = (len(errors), -(sum(errors) / len(errors)), capacitance_key, derived_key)
            if best is None or score[:2] > best[:2]:
                best = score
    if best is None:
        return []

    _match_count, _negative_mean_error, _capacitance_key, derived_key = best
    output: list[tuple[float, float, None]] = []
    for row in rows:
        potential = to_float(row.get(potential_key, ""))
        derived = to_float(row.get(derived_key, ""))
        if potential is not None and derived is not None and derived > 0:
            output.append((potential, derived, None))
    return output
