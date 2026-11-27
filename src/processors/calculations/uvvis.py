from __future__ import annotations

from math import isfinite, log10

from .common import matching_key


def uvvis_results(numeric: list[tuple[float, float]], rows: list[dict[str, str]]) -> dict:
    signal = uvvis_signal_type(rows)
    if signal == "transmittance":
        raise ValueError(
            "UV-vis transmittance cannot be treated as diffuse reflectance or absorbance "
            "without an explicit, reviewed conversion."
        )
    reflectance_is_percent = uvvis_reflectance_is_percent(rows)
    converted = []
    photon_energies = []
    for wavelength_nm, reflectance in numeric:
        if wavelength_nm <= 0:
            continue
        photon_energy = 1239.7 / wavelength_nm
        value = reflectance
        if signal == "absorbance":
            tauc_y = (value * photon_energy) ** 2
            if isfinite(tauc_y):
                converted.append((wavelength_nm, value))
                photon_energies.append(photon_energy)
            continue
        reflectance_fraction = uvvis_reflectance_fraction(value, input_is_percent=reflectance_is_percent)
        if reflectance_fraction <= 0:
            continue
        kubelka_munk = ((1 - reflectance_fraction) ** 2) / (2 * reflectance_fraction)
        if isfinite(kubelka_munk):
            converted.append((wavelength_nm, kubelka_munk))
            photon_energies.append(photon_energy)
    result = {
        "uvvis_input_signal": signal,
        "kubelka_munk_points": len(converted),
        "photon_energy_range_eV": [min(photon_energies), max(photon_energies)] if photon_energies else [],
        "tauc_interval_candidate_eV": [min(photon_energies), max(photon_energies)] if len(photon_energies) >= 2 else [],
        "Eg_candidate": None,
    }
    if signal == "reflectance":
        result["uvvis_reflectance_input_scale"] = "percent" if reflectance_is_percent else "inferred_from_values"
    return result


def uvvis_processed_table(
    numeric: list[tuple[float, float]],
    rows: list[dict[str, str]],
) -> tuple[list[str], list[list[float | str | None]]]:
    signal = uvvis_signal_type(rows)
    if signal == "transmittance":
        raise ValueError(
            "UV-vis transmittance cannot be treated as diffuse reflectance or absorbance "
            "without an explicit, reviewed conversion."
        )
    reflectance_is_percent = uvvis_reflectance_is_percent(rows)
    output = []
    if signal == "absorbance":
        for wavelength_nm, absorbance in numeric:
            photon_energy = 1239.7 / wavelength_nm if wavelength_nm > 0 else None
            tauc_y = (absorbance * photon_energy) ** 2 if photon_energy is not None else None
            output.append([wavelength_nm, absorbance, photon_energy, tauc_y])
        return ["wavelength_nm", "absorbance", "photon_energy_eV", "tauc_y_absorbance_direct_candidate"], output

    for wavelength_nm, reflectance in numeric:
        reflectance_fraction = uvvis_reflectance_fraction(
            reflectance,
            input_is_percent=reflectance_is_percent,
        )
        photon_energy = 1239.7 / wavelength_nm if wavelength_nm > 0 else None
        kubelka_munk = None
        tauc_y = None
        if reflectance_fraction > 0:
            kubelka_munk = ((1 - reflectance_fraction) ** 2) / (2 * reflectance_fraction)
            if photon_energy is not None:
                tauc_y = (kubelka_munk * photon_energy) ** 2
        output.append([wavelength_nm, reflectance, reflectance_fraction, kubelka_munk, photon_energy, tauc_y])
    return ["wavelength_nm", "reflectance", "reflectance_fraction", "kubelka_munk", "photon_energy_eV", "tauc_y_direct_candidate"], output


def uvvis_transmittance_percent_processed_table(
    numeric: list[tuple[float, float]],
    rows: list[dict[str, str]],
) -> tuple[list[str], list[list[float | str | None]]]:
    """Explicit percent-T conversion; keep T>100 and its negative absorbance.

    This is an opt-in calculation for confirmed transmission data. The normal
    UV-vis processor still refuses to reinterpret transmittance automatically.
    """
    key = matching_key(rows[0], ["transmittance", "%t"]) if rows else None
    if key is None or not any(marker in key.casefold() for marker in ("%", "percent")):
        raise ValueError("Explicit percent-transmittance headers are required")
    output = []
    for wavelength, percent in numeric:
        if not isfinite(wavelength) or wavelength <= 0 or not isfinite(percent) or percent <= 0:
            raise ValueError("Transmittance conversion requires positive finite wavelength and %T")
        fraction = percent / 100.0
        absorbance = -log10(fraction)
        energy = 1239.7 / wavelength
        output.append([wavelength, percent, fraction, absorbance, energy, (absorbance * energy) ** 2])
    return ["wavelength_nm", "transmittance_percent", "transmittance_fraction", "absorbance", "photon_energy_eV", "tauc_y_absorbance_direct_candidate"], output


def uvvis_signal_type(rows: list[dict[str, str]]) -> str:
    if rows and matching_key(rows[0], ["absorbance", "abs"]):
        return "absorbance"
    if rows and matching_key(rows[0], ["transmittance", "%t"]):
        return "transmittance"
    return "reflectance"


def uvvis_reflectance_is_percent(rows: list[dict[str, str]]) -> bool:
    if not rows:
        return False
    key = matching_key(rows[0], ["reflectance", "反射率"])
    if key is None:
        return False
    normalized = key.casefold()
    return "%" in normalized or "percent" in normalized


def uvvis_reflectance_fraction(value: float, *, input_is_percent: bool) -> float:
    if input_is_percent:
        return value / 100.0
    return value / 100.0 if value > 1 else value
