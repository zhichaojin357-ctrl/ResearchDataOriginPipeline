from __future__ import annotations

from .common import local_peak_positions


def xrd_peak_positions(
    numeric: list[tuple[float, float]],
    *,
    xrd_peak_parameters: tuple[float, float] | None = None,
) -> tuple[list[float], dict[str, object]]:
    if xrd_peak_parameters is None:
        peak_positions = local_peak_positions(numeric)
        return peak_positions, {
            "method": "legacy_local_peak_positions",
            "candidate_count": len(peak_positions),
            "parameters": None,
        }

    from src.core.xrd_jade import (
        detect_observed_peaks,
    )

    prominence, distance_deg = xrd_peak_parameters
    candidates, provenance = detect_observed_peaks(
        numeric,
        prominence=prominence,
        distance_deg=distance_deg,
    )
    return [peak.two_theta_deg for peak in candidates], provenance
