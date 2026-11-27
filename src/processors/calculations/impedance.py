from __future__ import annotations

from .common import column_values, first_numeric


def eis_results(numeric: list[tuple[float, float]], rows: list[dict[str, str]]) -> dict:
    neg_imaginary = eis_negative_imaginary_values(rows)
    frequency = column_values(rows, ["frequency", "freq", "hz"])
    return {
        "nyquist_points": len(numeric),
        "bode_points": len(frequency) if frequency else len(numeric),
        "max_negative_imaginary_impedance": max(neg_imaginary) if neg_imaginary else None,
    }


def eis_negative_imaginary_values(rows: list[dict[str, str]]) -> list[float]:
    values = []
    for row in rows:
        value = first_numeric(row, ["-im", "-im(z)", "negative imaginary", "-z\"", "-z''", "-z”", "zimag"])
        if value is None:
            value = first_numeric(row, ["im(z)", "imaginary", "z\"", "z''", "z”", "zimag"])
        if value is not None:
            values.append(abs(value))
    return values
