from __future__ import annotations

from .common import matching_key, to_float


def condition_screening_numeric(rows: list[dict[str, str]]) -> list[tuple[float, float]]:
    return [(float(index + 1), response) for index, (_, response) in enumerate(condition_screening_records(rows))]


def condition_screening_records(rows: list[dict[str, str]]) -> list[tuple[str, float]]:
    records = []
    for row in rows:
        response_key = matching_key(row, ["yield", "conversion", "selectivity", "response", "value", "rate"])
        if response_key is None:
            continue
        response = to_float(row.get(response_key, ""))
        if response is None:
            continue
        labels = []
        for key, value in row.items():
            if key == response_key or not str(value).strip():
                continue
            if to_float(value) is None:
                labels.append(str(value).strip())
        condition = " | ".join(labels) if labels else str(len(records) + 1)
        records.append((condition, response))
    return records
