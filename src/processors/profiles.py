from __future__ import annotations

from types import MappingProxyType


def _profile(
    data_type: str,
    selected_processor: str,
    forbidden_claims: tuple[str, ...],
    plot_type_hints: tuple[str, ...],
) -> dict[str, object]:
    return {
        "data_type": data_type,
        "selected_processor": selected_processor,
        "forbidden_claims": forbidden_claims,
        "plot_type_hints": plot_type_hints,
    }


SUPPORTED_PROCESSOR_PROFILES = MappingProxyType(
    {
        "GC calibration exported data": _profile(
            "GC calibration exported data", "gc_calibration_processor",
            ("do not claim validated analytical linearity from selected R-squared alone", "do not infer identity, conversion, selectivity or yield from a selected calibration"),
            ("calibration scatter with equation and R-squared",),
        ),
        "photocurrent": _profile(
            "photocurrent",
            "photocurrent_processor",
            ("do not equate higher photocurrent with better carrier separation",),
            ("current-time line plot",),
        ),
        "BET": _profile(
            "BET",
            "bet_processor",
            ("do not infer pore structure from exported tables alone",),
            ("adsorption-desorption isotherm", "pore size distribution if exported"),
        ),
        "EPR": _profile(
            "EPR",
            "epr_processor",
            ("do not assign radical species automatically",),
            ("magnetic-field intensity spectrum",),
        ),
        "PL": _profile(
            "PL",
            "pl_processor",
            ("do not equate lower PL intensity with reduced recombination",),
            ("wavelength-intensity overlay",),
        ),
        "XPS": _profile(
            "XPS",
            "xps_processor",
            (
                "do not assign valence states automatically",
                "do not infer electron-transfer direction or heterojunction mechanism",
            ),
            ("binding-energy spectrum", "exported fit components if present"),
        ),
        "XRD": _profile(
            "XRD",
            "xrd_processor",
            (
                "do not present candidate card rankings as confirmed phase identity, label crystal planes, or claim phase purity automatically",
            ),
            ("2theta-intensity line plot", "stacked pattern overlay"),
        ),
        "UV-vis DRS": _profile(
            "UV-vis DRS",
            "uvvis_drs_processor",
            ("do not confirm final band gap or band-structure mechanism automatically",),
            ("DRS spectrum", "Tauc candidate plot"),
        ),
        "photocurrent_response": _profile(
            "photocurrent_response",
            "photocurrent_processor",
            ("do not equate response magnitude with carrier separation efficiency",),
            ("current-time response plot",),
        ),
        "reaction_condition_screening": _profile(
            "reaction_condition_screening",
            "condition_screening_processor",
            ("do not claim final optimal conditions automatically",),
            ("bar chart", "condition trend line plot"),
        ),
        "FTIR": _profile(
            "FTIR",
            "ftir_processor",
            ("do not assign chemical bonds automatically",),
            ("wavenumber-intensity spectrum",),
        ),
        "Raman": _profile(
            "Raman",
            "raman_processor",
            ("do not infer defect type automatically",),
            ("Raman-shift intensity spectrum",),
        ),
        "Mott-Schottky": _profile(
            "Mott-Schottky",
            "mott_schottky_processor",
            ("do not equate flat-band potential with CB or VB automatically",),
            ("1/C^2-potential plot",),
        ),
        "HPLC/LC exported data": _profile(
            "HPLC/LC exported data",
            "lc_exported_data_processor",
            ("do not identify products or compute conversion without complete calibration input",),
            ("chromatogram", "peak table summary"),
        ),
        "HPLC/LC OpenLab raw data": _profile(
            "HPLC/LC OpenLab raw data",
            "hplc_openlab_raw_exporter",
            (
                "do not promote vendor peak rows or retention times to chemical identity",
                "do not compute conversion, selectivity, or yield without complete calibration and role mapping",
            ),
            ("no plot; compact summary and batch-specific data-only Excel workbooks",),
        ),
        "EIS": _profile(
            "EIS",
            "eis_processor",
            ("do not select equivalent circuits or infer mechanism automatically",),
            ("Nyquist plot", "Bode magnitude and phase plots"),
        ),
    }
)
