from __future__ import annotations

from .common import _cached_calculation, first_numeric


def spectral_auxiliary_results(rows: list[dict[str, str]]) -> dict[str, bool]:
    columns = spectral_auxiliary_columns(rows)
    if not columns:
        return {}
    result = {}
    if any(spectral_auxiliary_kind(key) in {"baseline", "background"} for key in columns):
        result["baseline_column_preserved"] = True
    if any(spectral_auxiliary_kind(key) == "corrected" for key in columns):
        result["baseline_corrected_signal_present"] = True
    if any(spectral_auxiliary_kind(key) == "raw" for key in columns):
        result["raw_signal_present"] = True
    return result


def spectral_package_results(
    numeric: list[tuple[float, float]],
    *,
    calculation_cache: dict[str, object] | None = None,
) -> dict[str, str | bool]:
    baseline_records = _cached_calculation(
        calculation_cache,
        "spectral_baseline_records",
        lambda: spectral_package_baseline_records(numeric),
    )
    if baseline_records:
        return {
            "pybaselines_baseline_correction_available": True,
            "pybaselines_method": "asls_candidate",
        }
    return {}


def spectral_package_baseline_records(numeric: list[tuple[float, float]]) -> list[tuple[float, float]]:
    if len(numeric) < 3:
        return []
    from src.adapters import baseline_adapter

    x_values = [x for x, _ in numeric]
    y_values = [y for _, y in numeric]
    result = baseline_adapter.process_or_analyze(x_values, y_values, lam=1e5, p=0.01)
    baseline = result.get("baseline", [])
    corrected = result.get("corrected_signal", [])
    if not result.get("ok") or len(baseline) != len(y_values) or len(corrected) != len(y_values):
        return []
    return [(float(base), float(value)) for base, value in zip(baseline, corrected)]


def spectral_auxiliary_columns(rows: list[dict[str, str]]) -> list[str]:
    if not rows:
        return []
    columns = []
    for key in rows[0]:
        if spectral_auxiliary_kind(key) and any(first_numeric(row, [key]) is not None for row in rows):
            columns.append(key)
    return columns


def spectral_auxiliary_kind(key: str) -> str | None:
    normalized = key.lower().replace(" ", "")
    if "corrected" in normalized and ("intensity" in normalized or "signal" in normalized or "counts" in normalized):
        return "corrected"
    if "raw" in normalized and ("intensity" in normalized or "signal" in normalized or "counts" in normalized):
        return "raw"
    if "baseline" in normalized:
        return "baseline"
    if "background" in normalized:
        return "background"
    return None


def spectral_auxiliary_values(
    rows: list[dict[str, str]],
    columns: list[str],
    index: int,
) -> list[float | str | None]:
    if not columns:
        return []
    if index >= len(rows):
        return [None for _ in columns]
    return [first_numeric(rows[index], [key]) for key in columns]
