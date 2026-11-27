from __future__ import annotations

import re

from .common import first_numeric, light_states, matching_key


def photocurrent_results(rows: list[dict[str, str]], values: list[float]) -> dict:
    states = light_states(rows)
    input_unit, multiplier, assumed = photocurrent_current_unit(rows)
    result = {
        "on_off_ratio_candidate": on_off_ratio_candidate(values),
        "photocurrent_input_current_unit": input_unit,
        "photocurrent_output_current_unit": "uA",
        "photocurrent_to_uA_multiplier": multiplier,
    }
    if assumed:
        result["photocurrent_assumed_current_unit"] = "A"
    if states:
        on_values = [first_numeric(row, ["current"]) for row, state in zip(rows, states) if state == "on"]
        off_values = [first_numeric(row, ["current"]) for row, state in zip(rows, states) if state == "off"]
        on_values = [value for value in on_values if value is not None]
        off_values = [value for value in off_values if value is not None]
        result["light_on_points"] = len(on_values)
        result["light_off_points"] = len(off_values)
        if on_values and off_values:
            off_mean = sum(off_values) / len(off_values)
            result["on_off_ratio_candidate"] = (sum(on_values) / len(on_values)) / off_mean if off_mean > 0 else None
    return result


def photocurrent_processed_table(
    numeric: list[tuple[float, float]],
    rows: list[dict[str, str]],
) -> tuple[list[str], list[list[float | str | None]]]:
    states = light_states(rows)
    _, multiplier, _ = photocurrent_current_unit(rows)
    if not states:
        output = []
        for index, (time_value, current) in enumerate(numeric):
            output.append([time_value, current * multiplier, index // 2 + 1])
        return ["time_s", "photocurrent_uA", "cycle_candidate_id"], output

    output = []
    cycle = 1
    previous = states[0]
    for index, (time_value, current) in enumerate(numeric):
        state = states[index] if index < len(states) else ""
        if index and state != previous:
            cycle += 1
            previous = state
        area = first_numeric(rows[index], ["area_cm2", "area"]) if index < len(rows) else None
        density = current / area if area and area != 0 else None
        density_uA = density * multiplier if density is not None else None
        output.append([time_value, current * multiplier, state, cycle, density_uA])
    return ["time_s", "photocurrent_uA", "light_state", "cycle_candidate_id", "current_density_uA_cm2_optional"], output


def photocurrent_current_unit(rows: list[dict[str, str]]) -> tuple[str, float, bool]:
    current_key = matching_key(rows[0], ["current"]) if rows else None
    if current_key is not None:
        normalized = current_key.replace("µ", "u").replace("μ", "u")
        unit_patterns = (
            ("uA", 1.0, r"(?<![a-z0-9])ua(?![a-z0-9])"),
            ("mA", 1_000.0, r"(?<![a-z0-9])ma(?![a-z0-9])"),
            ("A", 1_000_000.0, r"(?<![a-z0-9])a(?![a-z0-9])"),
        )
        for unit, multiplier, pattern in unit_patterns:
            if re.search(pattern, normalized, flags=re.IGNORECASE):
                return unit, multiplier, False
    return "unknown", 1_000_000.0, True


def on_off_ratio_candidate(values: list[float]) -> float | None:
    if not values:
        return None
    low = min(values)
    high = max(values)
    if low <= 0:
        return None
    return float(high / low)
