"""BET isotherm and UV-vis DRS/Tauc processed table builders."""
from __future__ import annotations

import re
from pathlib import Path

from src.core.template_product_common import TargetPairing
from src.core import table_reader as _table_reader_mod
from src.core.table_reader import coerce_numeric_rows
from src.processors.base import safe_name
from src.processors.calculations import (
    bet_processed_table,
    uvvis_transmittance_percent_processed_table,
    uvvis_processed_table,
)

from . import models as _models_mod
from . import helpers as _helpers_mod

from . import tables_common as _tables_common_mod


def _build_template_bet_multisource_table(
    pairing: TargetPairing,
    template: _models_mod.TemplateCandidate,
    *,
    origin_style_mode: str = "auto",
) -> dict[str, object] | None:
    """Build BET pairs from the explicitly paired real exports only.

    The reviewed six-plot OTPU contract has three material-local adsorption /
    desorption pairs.  It is safe to use only when the explicitly paired input
    itself supplies that shape; selecting a nearby export to fill a missing
    branch would silently change the submitted data cohort.
    """

    origin_style_mode = _models_mod._normalized_origin_style_mode(origin_style_mode)
    candidates = _template_explicit_bet_files(pairing)
    series: list[tuple[str, list[list[float | str | None]]]] = []
    used_files: list[Path] = []
    parsed: list[tuple[Path, str, list[list[float | str | None]], list[list[float | str | None]]]] = []
    for path in candidates:
        try:
            source_rows = _table_reader_mod.read_table(path)
            headers, rows = bet_processed_table(source_rows)
            if headers[:2] != ["relative_pressure_p_p0", "adsorbed_volume"]:
                rows = _template_bet_generic_isotherm_rows(source_rows)
                headers = ["relative_pressure_p_p0", "adsorbed_volume", "desorption_volume_optional"] if rows else headers
        except Exception as exc:
            raise ValueError(f"BET explicit pairing contains an unreadable source file: {path}") from exc
        if headers[:2] != ["relative_pressure_p_p0", "adsorbed_volume"] or len(rows) < 2:
            raise ValueError(f"BET explicit pairing contains a non-isotherm or unreadable source file: {path}")
        label = _template_bet_series_label_from_path(path)
        adsorption = [[row[0], row[1]] for row in rows if len(row) >= 2 and row[0] not in {"", None} and row[1] not in {"", None}]
        if len(adsorption) < 2:
            raise ValueError(f"BET explicit pairing contains fewer than two adsorption points: {path}")
        desorption = [[row[0], row[2]] for row in rows if len(row) >= 3 and row[0] not in {"", None} and row[2] not in {"", None}]
        parsed.append((path, label, adsorption, desorption))

    fixed_contract_series_count = int(template.plot_count or 0)
    # For the verified six-curve contract, make the material order deterministic
    # while retaining each material's adsorption/desorption adjacency.  Smaller
    # adaptive products retain the user's explicit pairing order.
    if len(parsed) == 3 and sum(1 + int(bool(desorption)) for _path, _label, _adsorption, desorption in parsed) == 6:
        parsed.sort(key=lambda item: _template_bet_contract_sort_key(item[1], item[0]))

    for path, label, adsorption, desorption in parsed:
        series.append((f"{label}_adsorption", adsorption))
        if len(desorption) >= 2:
            series.append((f"{label}_desorption", desorption))
        used_files.append(path)
    if len(series) < 2:
        raise ValueError("BET explicit pairing must provide at least two valid adsorption/desorption curves.")
    headers, rows = _tables_common_mod._template_independent_xy_table(
        "relative_pressure_p_p0",
        "quantity_adsorbed_cm3_g_stp",
        series,
    )
    labels = {
        "x_label": "Relative Pressure (P/P_0)",
        "y_label": "Quantity Adsorbed (cm3/g STP)",
        "title": "BET isotherm exemplar",
        "plot_type": "line+symbol",
        "legend_entries": [label.replace("_", " ") for label, _values in series],
        "notes": "Only explicitly paired real BET source exports are used; no BET model conclusion is generated.",
    }
    alignment = _helpers_mod._template_alignment_payload(
        pairing,
        template,
        used_files,
        len(series),
        "template_aligned_bet_independent_xy_explicit_material_branches",
    )
    alignment["selected_materials"] = [_template_bet_series_label_from_path(path) for path in used_files]
    alignment.update(
        _helpers_mod._template_style_shape_payload(
            requested_mode=origin_style_mode,
            current_series_count=len(series),
            fixed_contract_series_count=fixed_contract_series_count,
        )
    )
    alignment.update(
        {
            "interpolation": "not_applied",
            "smoothing": "not_applied",
            "normalization": "not_applied",
        }
    )
    return {
        "headers": headers,
        "rows": rows,
        "labels": labels,
        "alignment": alignment,
    }


def _build_template_uvvis_table(
    pairing: TargetPairing,
    template: _models_mod.TemplateCandidate,
    *,
    origin_style_mode: str,
    processed_cache: _models_mod.UvvisProcessedCache | None = None,
) -> dict[str, object]:
    """Build DRS or Tauc plot pairs from the same explicit UV-vis sources.

    Each file is processed by the existing UV-vis calculation module, then
    retained on its own X grid.  The graph builder never sorts, interpolates,
    smooths, normalizes, or duplicates a spectrum to satisfy a template shape.
    """

    origin_style_mode = _models_mod._normalized_origin_style_mode(origin_style_mode)
    paths = _tables_common_mod._template_unique_paths(list(pairing.data_paths))
    if not paths:
        raise ValueError(f"{pairing.product_key} requires at least one explicitly paired UV-vis source file.")
    display_labels = pairing.raw.get("legend_entries")
    if display_labels is not None and (
        not isinstance(display_labels, list)
        or len(display_labels) != len(paths)
        or any(not isinstance(label, str) or not label.strip() for label in display_labels)
    ):
        raise ValueError("UV-vis legend_entries must contain one nonempty sample name per explicit source.")
    series: list[tuple[str, list[list[float | str | None]]]] = []
    signal_headers: set[str] = set()
    used_files: list[Path] = []
    conversion = pairing.raw.get("transmittance_conversion", "none")
    if conversion not in {"none", "percent_to_absorbance_log10"}:
        raise ValueError("Unsupported explicit UV-vis transmittance_conversion")
    transmission_audit = []
    for source_index, path in enumerate(paths):
        if not path.is_file() or path.suffix.casefold() not in {".txt", ".csv", ".xlsx", ".xls"}:
            raise ValueError(f"UV-vis explicit pairing contains an invalid source file: {path}")
        cache_key = (path.resolve(), conversion)
        cached = processed_cache.get(cache_key) if processed_cache is not None else None
        if cached is None:
            source_rows = _table_reader_mod.read_table(path)
            numeric = coerce_numeric_rows(source_rows)
            if len(numeric) < 2:
                raise ValueError(f"UV-vis source contains fewer than two numeric rows: {path}")
            cached = (
                uvvis_transmittance_percent_processed_table(numeric, source_rows)
                if conversion == "percent_to_absorbance_log10"
                else uvvis_processed_table(numeric, source_rows)
            )
            if processed_cache is not None:
                processed_cache[cache_key] = cached
        processed_headers, processed_rows = cached
        index = {str(header): position for position, header in enumerate(processed_headers)}
        is_transmission = "transmittance_percent" in index
        if is_transmission:
            transmission_audit.append({
                "source": str(path), "point_count": len(processed_rows),
                "above_100_percent": sum(row[index["transmittance_percent"]] > 100 for row in processed_rows),
                "negative_absorbance_points": sum(row[index["absorbance"]] < 0 for row in processed_rows),
            })
        if pairing.product_key == "UV-vis DRS":
            signal_header = "transmittance_percent" if is_transmission else "absorbance" if "absorbance" in index else "reflectance"
            signal_headers.add(signal_header)
            x_index = index["wavelength_nm"]
            y_index = index[signal_header]
        else:
            x_index = index["photon_energy_eV"]
            if "tauc_y_absorbance_direct_candidate" in index:
                signal_headers.add("transmittance_to_absorbance" if is_transmission else "absorbance")
                y_header = "tauc_y_absorbance_direct_candidate"
            else:
                signal_headers.add("reflectance")
                y_header = "tauc_y_direct_candidate"
            y_index = index[y_header]
        values = [
            [row[x_index], row[y_index]]
            for row in processed_rows
            if row[x_index] not in {None, ""} and row[y_index] not in {None, ""}
        ]
        if len(values) < 2:
            raise ValueError(f"UV-vis processing produced fewer than two finite {pairing.product_key} points: {path}")
        label = display_labels[source_index].strip() if display_labels is not None else _tables_common_mod._template_xy_series_label(pairing.product_key, path)
        series.append((label, values))
        used_files.append(path)
    if len(signal_headers) != 1:
        raise ValueError(
            f"One {pairing.product_key} product cannot mix absorbance and reflectance or transmittance "
            "sources under a single Y-axis title."
        )
    if pairing.product_key == "UV-vis DRS":
        x_suffix, y_suffix = "wavelength_nm", "drs_signal"
        y_label = "Transmittance (%)" if signal_headers == {"transmittance_percent"} else "Absorbance (a.u.)" if signal_headers == {"absorbance"} else "Reflectance (a.u.)"
        labels = {
            "x_label": "Wavelength (nm)",
            "y_label": y_label,
            "title": "UV-vis DRS",
            "plot_type": "line",
            "notes": "Signal mode and wavelength range require manual confirmation; no band-edge conclusion is inferred.",
        }
    else:
        x_suffix, y_suffix = "photon_energy_eV", "tauc_y_direct_candidate"
        y_label = (
            "(αhν)^2"
            if signal_headers in ({"absorbance"}, {"transmittance_to_absorbance"})
            else "(F(R)hν)^2"
        )
        labels = {
            "x_label": "hν (eV)",
            "y_label": y_label,
            "title": "Tauc",
            "plot_type": "line",
            "notes": "Tauc transform and linear interval are candidates requiring manual review; no final bandgap is inferred.",
        }
    labels["legend_entries"] = [str(label).strip() for label, _values in series]
    headers, rows = _tables_common_mod._template_independent_xy_table(x_suffix, y_suffix, series)
    current_series_count = len(series)
    alignment = _helpers_mod._template_alignment_payload(
        pairing,
        template,
        used_files,
        current_series_count,
        f"explicit_{safe_name(pairing.product_key)}_processor_output_independent_xy",
    )
    alignment.update(
        _helpers_mod._template_style_shape_payload(
            requested_mode=origin_style_mode,
            current_series_count=current_series_count,
            fixed_contract_series_count=int(template.plot_count or 0),
        )
    )
    alignment.update(
        {
            "interpolation": "not_applied",
            "smoothing": "not_applied",
            "normalization": "not_applied",
            "numeric_transform": (
                "existing_uvvis_processor_tauc_candidate"
                if pairing.product_key == "Tauc"
                else "existing_uvvis_processor_drs_signal"
            ),
            "source_signal_mode": next(iter(signal_headers)),
            "transmittance_conversion": conversion,
            "transmission_audit": transmission_audit,
            "conversion_formula": "A=-log10(T_percent/100); Tauc=(A*1239.7/wavelength_nm)^2" if transmission_audit else "none",
            "clipping": "not_applied",
        }
    )
    return {"headers": headers, "rows": rows, "labels": labels, "alignment": alignment}


def _template_explicit_bet_files(pairing: TargetPairing) -> list[Path]:
    """Validate and return exactly the BET files authorized by the pairing."""

    paths = list(pairing.data_paths)
    if not paths:
        raise ValueError("BET adaptive style mode requires at least one explicitly paired source file.")
    seen: set[str] = set()
    for path in paths:
        if not path.is_file():
            raise ValueError(f"BET explicit pairing contains a missing source file: {path}")
        key = str(path.resolve()).casefold()
        if key in seen:
            raise ValueError(f"BET explicit pairing contains a duplicate source file: {path}")
        seen.add(key)
    return paths


def _template_bet_generic_isotherm_rows(rows: list[dict[str, str]]) -> list[list[float | None]]:
    """Accept conventional exported BET headers that the broad parser misses.

    This is deliberately a narrow header alias reader, not a generic XY
    fallback: a source remains invalid unless it explicitly identifies relative
    pressure and quantity adsorbed columns.
    """

    if not rows:
        return []
    columns = list(rows[0])

    def normalized(value: str) -> str:
        return re.sub(r"[^a-z0-9]+", "", str(value).casefold())

    normalized_columns = {normalized(column): column for column in columns}
    pressure_key = next(
        (
            original
            for key, original in normalized_columns.items()
            if key in {"relativepressurepp0", "relativepressure", "pp0", "poversep0"}
        ),
        None,
    )
    adsorption_key = next(
        (
            original
            for key, original in normalized_columns.items()
            if key in {"quantityadsorbed", "adsorbedvolume", "adsorptionvolume", "adsorbed"}
        ),
        None,
    )
    desorption_key = next(
        (original for key, original in normalized_columns.items() if "desorption" in key),
        None,
    )
    if pressure_key is None or adsorption_key is None:
        return []
    extracted: list[list[float | None]] = []
    for row in rows:
        pressure = _models_mod._to_float(row.get(pressure_key))
        adsorption = _models_mod._to_float(row.get(adsorption_key))
        desorption = _models_mod._to_float(row.get(desorption_key)) if desorption_key is not None else None
        if pressure is not None and adsorption is not None:
            extracted.append([pressure, adsorption, desorption])
    return extracted if len(extracted) >= 2 else []


def _template_bet_contract_sort_key(label: str, path: Path) -> tuple[int, str]:
    """Order the reviewed BOBC/CWO/BiCu six-curve cohort by Graph5 binding."""

    normalized = str(label).casefold().replace("-", "")
    rank = 3
    if normalized == "bobc":
        rank = 0
    elif normalized == "cwo":
        rank = 1
    elif normalized == "bicu":
        rank = 2
    return rank, str(path).casefold()


def _template_bet_series_label_from_path(path: Path) -> str:
    stem = path.stem.casefold()
    if "bobc-4-xin" in stem or "4-bobc-4-xin" in stem:
        return "BOBC-4-XIN"
    if "bicu" in stem:
        return "BiCu"
    if "cwo" in stem:
        return "CWO"
    if "bobc" in stem:
        return "BOBC"
    return _tables_common_mod._template_series_label_from_path(path)


def _select_template_bet_candidate_cohort(
    candidates: list[Path],
    target_files: int,
) -> tuple[list[Path], Path | None]:
    if target_files <= 0 or not candidates:
        return [], None
    unique = _tables_common_mod._template_unique_paths(candidates)
    groups: dict[Path, list[Path]] = {}
    for path in unique:
        for parent in path.parents:
            groups.setdefault(parent, []).append(path)

    eligible: list[tuple[tuple[int, int, int, int], Path, list[Path]]] = []
    for parent, paths in groups.items():
        material_count = len({_template_bet_series_label_from_path(path).casefold() for path in paths})
        if material_count < target_files:
            continue
        score = (
            min(material_count, target_files),
            -abs(len(paths) - target_files),
            len(parent.parts),
            -len(str(parent)),
        )
        eligible.append((score, parent, paths))
    if eligible:
        _score, cohort, pool = max(eligible, key=lambda item: item[0])
    else:
        cohort, pool = None, unique

    selected: list[Path] = []
    seen_materials: set[str] = set()
    for path in sorted(pool, key=lambda item: str(item).casefold()):
        material = _template_bet_series_label_from_path(path).casefold()
        if material in seen_materials:
            continue
        seen_materials.add(material)
        selected.append(path)
        if len(selected) >= target_files:
            return selected, cohort
    for path in unique:
        if path not in selected:
            selected.append(path)
        if len(selected) >= target_files:
            break
    return selected, cohort
