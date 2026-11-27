"""Instrument-specific processed table builders."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

from src.core.plot_labels import XRD_X_AXIS_TITLE, XRD_Y_AXIS_TITLE
from src.core.template_product_common import (
    TargetPairing,
    _build_processed_plot_table,
    extract_xrd_raw_data_rows,
    _write_csv,
)
from src.core import epr_jeol as _epr_jeol_mod
from src.core import epr_overlay as _epr_overlay_mod
from src.core.remaining_template_products import (
    _build_remaining_processed_plot_table,
    _coerced_xy_rows,
)
from src.core import table_reader as _table_reader_mod
from src.core.table_reader import coerce_numeric_rows
from src.core.template_product_tables import interpolate_sorted_grid
from src.core.xrd_no_card_overlay import xrd_no_card_offset_for_index
from src.core import xrd_jade as _xrd_jade_mod
from src.core.xrd_jade import DEFAULT_DATABASE_STEM
from src.core.xps_heterojunction import XpsFitRecord
from src.origin import style_registry as _style_registry_mod
from src.origin.style_registry import read_origin_style_json
from src.processors.base import safe_name
from src.processors.calculations import (
    bet_processed_table,
    uvvis_transmittance_percent_processed_table,
    uvvis_processed_table,
    mott_schottky_numeric,
)
from src.processors import eis as _eis_mod

from . import models as _models_mod
from . import helpers as _helpers_mod


def _build_template_aligned_first_batch_table(
    pairing: TargetPairing,
    template: _models_mod.TemplateCandidate,
    *,
    xps_component_fill_mode: str,
    origin_style_mode: str = "auto",
    xps_records: list[XpsFitRecord] | None = None,
) -> dict[str, object]:
    if pairing.product_key == "BET":
        aligned = _build_template_bet_multisource_table(
            pairing,
            template,
            origin_style_mode=origin_style_mode,
        )
        if aligned is not None:
            return aligned
    if pairing.product_key == "XRD":
        aligned = _build_template_xrd_multisource_table(pairing, template)
        if aligned is not None:
            return aligned
    headers, rows, labels = _build_processed_plot_table(
        pairing,
        xps_component_fill_mode=xps_component_fill_mode,
        xps_records=xps_records,
    )
    plotted_series_count = (
        sum(
            1
            for header in headers
            if not str(header).casefold().endswith("_binding_energy_ev")
        )
        if pairing.product_key == "XPS_in_situ"
        else len(headers) - 1
    )
    return {
        "headers": headers,
        "rows": rows,
        "labels": labels,
        "alignment": _helpers_mod._template_alignment_payload(pairing, template, pairing.data_paths, plotted_series_count, "fallback_existing_first_batch_builder"),
    }


def _build_template_aligned_remaining_table(
    pairing: TargetPairing,
    template: _models_mod.TemplateCandidate,
    *,
    origin_style_mode: str = "otpu",
    uvvis_cache: _models_mod.UvvisProcessedCache | None = None,
) -> dict[str, object]:
    if pairing.product_key in {"UV-vis DRS", "Tauc"}:
        return _build_template_uvvis_table(pairing, template, origin_style_mode=origin_style_mode, processed_cache=uvvis_cache)
    if pairing.product_key in {"Raman", "PL", "photocurrent", "FTIR", "Mott-Schottky"}:
        aligned = _build_template_xy_multisource_table(
            pairing,
            template,
            origin_style_mode=origin_style_mode,
        )
        if aligned is not None:
            return aligned
    headers, rows, labels = _build_remaining_processed_plot_table(pairing)
    return {
        "headers": headers,
        "rows": rows,
        "labels": labels,
        "alignment": _helpers_mod._template_alignment_payload(pairing, template, pairing.data_paths, len(headers) - 1, "fallback_existing_remaining_builder"),
    }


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
    headers, rows = _template_independent_xy_table(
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
    paths = _template_unique_paths(list(pairing.data_paths))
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
        label = display_labels[source_index].strip() if display_labels is not None else _template_xy_series_label(pairing.product_key, path)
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
    headers, rows = _template_independent_xy_table(x_suffix, y_suffix, series)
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
    return _template_series_label_from_path(path)


def _select_template_bet_candidate_cohort(
    candidates: list[Path],
    target_files: int,
) -> tuple[list[Path], Path | None]:
    if target_files <= 0 or not candidates:
        return [], None
    unique = _template_unique_paths(candidates)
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


def _build_template_xrd_multisource_table(pairing: TargetPairing, template: _models_mod.TemplateCandidate) -> dict[str, object] | None:
    # A reviewed pairing is the complete XRD source authorization.  Do not scan
    # its directory (or a template directory) to fill a template's plot count:
    # doing so silently changes the selected experiment.  A fixed-cardinality
    # template with fewer explicitly selected samples is handled by the
    # existing adaptive route, not by adding sibling files here.
    candidates = _template_unique_paths(list(pairing.data_paths))
    series: list[tuple[str, list[list[float | str | None]]]] = []
    used_files: list[Path] = []
    for path in candidates:
        try:
            rows = extract_xrd_raw_data_rows(path)
        except Exception:
            try:
                rows = _coerced_xy_rows(path)
            except Exception:
                continue
        if len(rows) < 2:
            continue
        series.append((_template_xy_series_label(pairing.product_key, path), rows))
        used_files.append(path)
    if len(series) < 1:
        return None
    reference_card_evidence: dict[str, object] = {}
    reference_card = _template_xrd_reference_stick_series(pairing, template, series[0][1], evidence=reference_card_evidence)
    if reference_card is not None:
        series.append(reference_card[0])
        used_files.append(reference_card[1])
    headers, rows = _template_same_x_overlay_table("two_theta_deg", series)
    rows = _template_xrd_normalized_offset_rows(headers, rows)
    legend_entries = [
        _xrd_legend_label(label)
        for label, _values in series
        if not _models_mod.is_template_xrd_reference_stick_header(label)
    ]
    visual_plot_count = len(series)
    labels = {
        "x_label": XRD_X_AXIS_TITLE,
        "y_label": XRD_Y_AXIS_TITLE,
        "title": "XRD exemplar",
        "plot_type": "line",
        "y_tick_values": "false",
        "legend_entries": legend_entries,
        "notes": "Multiple real XRD source exports were used where available; PDF/JCPDS reference sticks are plotted with card traceability, while automated local-database phase matches may be recorded separately with confidence.",
    }
    alignment = _helpers_mod._template_alignment_payload(pairing, template, used_files, len(headers) - 1, "template_aligned_xrd_stacked_patterns_with_reference_sticks")
    alignment["visual_template_plot_count"] = max(visual_plot_count, int(template.plot_count or 0))
    alignment["reference_stick_included"] = reference_card is not None
    if reference_card_evidence:
        alignment["reference_card"] = reference_card_evidence
    alignment["normalization"] = "XRD sample traces are min-max normalized and vertically offset using the reviewed no-card overlay spacing."
    alignment["offset_step"] = 1.15
    return {
        "headers": headers,
        "rows": rows,
        "labels": labels,
        "alignment": alignment,
    }


def _template_xrd_target_sample_series_count(pairing: TargetPairing, template: _models_mod.TemplateCandidate) -> int:
    target = max(int(template.plot_count or 0), 1)
    if pairing.product_key == "XRD" and _template_xrd_has_reference_card(pairing, template):
        # The reviewed standard-card XRD template has extra plot/layer entries for
        # the card, so page plot_count is not the sample count.
        target = 4
    return target


def _template_xrd_normalized_offset_rows(
    headers: list[str],
    rows: list[list[float | str | None]],
) -> list[list[float | str | None]]:
    if len(headers) < 2 or not rows:
        return rows
    y_headers = headers[1:]
    reference_flags = [_models_mod.is_template_xrd_reference_stick_header(header) for header in y_headers]
    sample_count = sum(1 for is_reference in reference_flags if not is_reference)
    if sample_count <= 0:
        return rows
    offset_count = sample_count + (1 if any(reference_flags) else 0)
    bounds: dict[int, tuple[float, float]] = {}
    sample_index = 0
    offsets: dict[int, float] = {}
    for column_offset, is_reference in enumerate(reference_flags, start=1):
        if is_reference:
            continue
        values: list[float] = []
        for row in rows:
            if column_offset >= len(row):
                continue
            value = _models_mod._to_float(row[column_offset])
            if value is not None and math.isfinite(value):
                values.append(value)
        if values:
            bounds[column_offset] = (min(values), max(values))
            offsets[column_offset] = xrd_no_card_offset_for_index(sample_index, offset_count)
        sample_index += 1
    normalized: list[list[float | str | None]] = []
    for row in rows:
        output = list(row)
        for column_offset, (min_value, max_value) in bounds.items():
            if column_offset >= len(output):
                continue
            value = _models_mod._to_float(output[column_offset])
            if value is None or not math.isfinite(value):
                output[column_offset] = None
                continue
            span = max_value - min_value
            if span <= 0:
                span = 1.0
            output[column_offset] = (value - min_value) / span + offsets[column_offset]
        normalized.append(output)
    return normalized


def _template_xrd_reference_stick_series(
    pairing: TargetPairing,
    template: _models_mod.TemplateCandidate,
    sample_rows: list[list[float | str | None]],
    *,
    evidence: dict[str, object] | None = None,
) -> tuple[tuple[str, list[list[float | str | None]]], Path] | None:
    explicit_card = _template_xrd_explicit_jade_card_config(pairing)
    if explicit_card is not None:
        return _template_xrd_explicit_jade_reference_stick_series(explicit_card, sample_rows, evidence=evidence)
    cards = _template_xrd_reference_card_files(pairing, template)
    if not cards:
        return None
    x_values = [_models_mod._to_float(row[0]) for row in sample_rows if row]
    grid = [value for value in x_values if value is not None and math.isfinite(value)]
    if len(grid) < 2:
        return None
    for card in cards:
        peaks = _template_xrd_reference_card_peaks(card)
        if not peaks:
            continue
        y_values = _template_xrd_reference_stick_values(grid, peaks)
        if any(value > 0 for value in y_values):
            rows = [[x_value, y_value] for x_value, y_value in zip(grid, y_values)]
            return ((f"{_template_series_label_from_path(card)}_JCPDS_card_sticks", rows), card)
    return None


def _template_xrd_has_reference_card(pairing: TargetPairing, template: _models_mod.TemplateCandidate) -> bool:
    """Recognize an explicit Jade card without probing sibling directories."""
    return (
        _template_xrd_explicit_jade_card_config(pairing) is not None
        or bool(_template_xrd_reference_card_files(pairing, template))
    )


def _template_xrd_explicit_jade_card_config(pairing: TargetPairing) -> dict[str, object] | None:
    """Validate the optional reviewed Jade card declaration on an XRD pairing."""
    raw_card = pairing.raw.get("xrd_reference_card")
    if raw_card is None:
        return None
    if not isinstance(raw_card, dict):
        raise ValueError("xrd_reference_card must be a dictionary")

    database_dir_value = raw_card.get("database_dir")
    database_dir_text = str(database_dir_value or "").strip()
    if not database_dir_text:
        raise ValueError("xrd_reference_card.database_dir is required")
    database_dir = Path(database_dir_text).expanduser()
    if not database_dir.is_absolute():
        raise ValueError("xrd_reference_card.database_dir must be an absolute path")

    card_id_value = raw_card.get("card_id")
    card_id = str(card_id_value or "").strip()
    if not card_id:
        raise ValueError("xrd_reference_card.card_id is required")
    if isinstance(card_id_value, bool):
        raise ValueError("xrd_reference_card.card_id must be a Jade/PDF card identifier")

    database_stem = str(raw_card.get("database_stem") or DEFAULT_DATABASE_STEM).strip()
    if not database_stem:
        raise ValueError("xrd_reference_card.database_stem must not be empty")
    wavelength = _models_mod._to_float(raw_card.get("wavelength_angstrom", 1.5406))
    if wavelength is None or not math.isfinite(wavelength) or wavelength <= 0:
        raise ValueError("xrd_reference_card.wavelength_angstrom must be a positive number")
    label = str(raw_card.get("label") or "").strip()
    return {
        "database_dir": database_dir.resolve(strict=False),
        "database_stem": database_stem,
        "card_id": card_id,
        "wavelength_angstrom": wavelength,
        "label": label,
    }


def _template_xrd_explicit_jade_database_dirs(pairings: object) -> list[Path]:
    """Return unique configured Jade input directories for output isolation."""
    if not hasattr(pairings, "__iter__"):
        return []
    directories: list[Path] = []
    seen: set[str] = set()
    for pairing in pairings:  # type: ignore[union-attr]
        if not isinstance(pairing, TargetPairing) or pairing.product_key != "XRD":
            continue
        config = _template_xrd_explicit_jade_card_config(pairing)
        if config is None:
            continue
        directory = config["database_dir"]
        assert isinstance(directory, Path)
        key = str(directory).casefold()
        if key not in seen:
            seen.add(key)
            directories.append(directory)
    return directories


def _template_xrd_explicit_jade_reference_stick_series(
    card: dict[str, object],
    sample_rows: list[list[float | str | None]],
    *,
    evidence: dict[str, object] | None = None,
) -> tuple[tuple[str, list[list[float | str | None]]], Path] | None:
    x_values = [_models_mod._to_float(row[0]) for row in sample_rows if row]
    grid = [value for value in x_values if value is not None and math.isfinite(value)]
    if len(grid) < 2:
        raise ValueError("Explicit Jade reference card requires at least two finite sample angles")
    database_dir = card["database_dir"]
    database_stem = card["database_stem"]
    card_id = card["card_id"]
    wavelength = card["wavelength_angstrom"]
    assert isinstance(database_dir, Path)
    assert isinstance(database_stem, str)
    assert isinstance(card_id, str)
    assert isinstance(wavelength, float)
    with _xrd_jade_mod.JadeIndex(database_dir, database_stem) as database:
        index = database.index_for_pdf(card_id)
        metadata = database.metadata(index)
        jade_peaks = database.peaks(
            index,
            wavelength_angstrom=wavelength,
            x_min=min(grid),
            x_max=max(grid),
        )
        peaks = [
            (float(peak["two_theta_deg"]), float(peak["relative_intensity"]))
            for peak in jade_peaks
        ]
        trace_path = database.xid_path
    y_values = _template_xrd_reference_stick_values(grid, peaks)
    if not any(value > 0 for value in y_values):
        raise ValueError("Explicit Jade reference card has no positive peaks in the sample scan range")
    if evidence is not None:
        evidence.update({
            "database_stem": database_stem,
            "card": metadata,
            "wavelength_angstrom": wavelength,
            "reference_peaks": jade_peaks,
            "stick_mapping": "nearest measured angle; sample scan grid retained",
            "manual_check_required": True,
            "status": "candidate_reference_not_confirmed_phase",
        })
    card_label = str(card["label"] or metadata.get("formula") or metadata.get("database_name") or "XRD reference card").strip()
    actual_card_id = str(metadata.get("card_id") or card_id).strip()
    label = f"{card_label} PDF {actual_card_id} candidate_JCPDS_card_sticks"
    rows = [[x_value, y_value] for x_value, y_value in zip(grid, y_values)]
    return ((label, rows), trace_path)


def _template_xrd_reference_card_files(pairing: TargetPairing, template: _models_mod.TemplateCandidate) -> list[Path]:
    roots = [pairing.reference_opju.parent, template.path.parent, *[path.parent for path in pairing.data_paths]]
    candidates: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        if not root.exists():
            continue
        for path in sorted(root.rglob("*.txt"), key=lambda item: str(item)):
            key = str(path.resolve())
            if key in seen:
                continue
            seen.add(key)
            name = path.name.casefold()
            if "pdf#" in name or "jcpds" in name:
                candidates.append(path)
    return candidates


def _template_xrd_reference_card_peaks(path: Path) -> list[tuple[float, float]]:
    peaks: list[tuple[float, float]] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except Exception:
        return peaks
    for line in lines:
        parts = line.split()
        if len(parts) < 3:
            continue
        two_theta = _models_mod._to_float(parts[0])
        intensity = _models_mod._to_float(parts[2])
        if two_theta is None or intensity is None:
            continue
        if not (5 <= two_theta <= 90) or intensity <= 0:
            continue
        peaks.append((two_theta, intensity))
    return peaks


def _template_xrd_reference_stick_values(grid: list[float], peaks: list[tuple[float, float]]) -> list[float]:
    if not grid or not peaks:
        return []
    max_intensity = max(intensity for _two_theta, intensity in peaks)
    if max_intensity <= 0:
        return [0.0 for _value in grid]
    values = [0.0 for _value in grid]
    low, high = min(grid), max(grid)
    for two_theta, intensity in peaks:
        if two_theta < low or two_theta > high:
            continue
        index = min(range(len(grid)), key=lambda item: abs(grid[item] - two_theta))
        height = 0.75 * intensity / max_intensity
        values[index] = max(values[index], height)
    return values


def _xrd_legend_label(label: str) -> str:
    cleaned = str(label).replace("_intensity", "").replace("_", " ").strip()
    return cleaned[:42] or "XRD"


def _build_template_xy_multisource_table(
    pairing: TargetPairing,
    template: _models_mod.TemplateCandidate,
    *,
    origin_style_mode: str = "otpu",
) -> dict[str, object] | None:
    origin_style_mode = _models_mod._normalized_origin_style_mode(origin_style_mode)
    if pairing.product_key == "FTIR":
        # FTIR is not a shared-X overlay.  Its reviewed reference binds three
        # independent pairs to non-adjacent Origin columns and includes
        # reference-derived vertical offsets.  Keep this route separate so the
        # generic candidate scanner can never silently substitute a nearby DPT
        # file or interpolate the three source grids.
        return _build_template_ftir_multisource_table(
            pairing,
            template,
            origin_style_mode=origin_style_mode,
        )
    target_series = max(int(template.plot_count or 0), 1)
    explicit_sources = False
    if pairing.product_key == "Raman":
        explicit_sources = True
        # Raman products must contain exactly the files selected for the
        # current product.  Scanning adjacent folders can silently mix a
        # different material cohort, and projecting independent spectra onto
        # a union X grid changes supplied measurements.  Fixed-cardinality
        # OTPU and adaptive OTH+JSON therefore share this explicit-only,
        # independent-pair source table.
        candidates = _template_explicit_raman_files(pairing)
    elif pairing.product_key == "photocurrent":
        if origin_style_mode == "otpu":
            candidates = _template_photocurrent_candidate_files(pairing, template, target_series)
        else:
            candidates = _template_explicit_photocurrent_files(pairing)
            explicit_sources = True
            if origin_style_mode == "auto" and len(candidates) == target_series:
                candidates.sort(key=_template_photocurrent_series_sort_key)
    elif pairing.product_key == "PL":
        explicit_sources = origin_style_mode != "otpu"
        candidates = (
            _template_pl_candidate_files(pairing, template, target_series)
            if origin_style_mode == "otpu"
            else _template_explicit_pl_files(pairing)
        )
    else:
        # Only compatibility routes that consume these candidates should scan.
        # Raman, PL and photocurrent select their sources above independently.
        candidates = _template_candidate_files(
            pairing,
            template,
            suffixes=_template_xy_suffixes(pairing.product_key),
            prefer_template_parent=pairing.product_key == "Mott-Schottky" or bool(pairing.raw.get("exemplar_driven_repair")),
            limit=max(target_series * 4, 12),
        )
        if pairing.product_key == "Mott-Schottky":
            candidates = _template_mott_candidate_files(pairing, candidates, target_series)
    series: list[tuple[str, list[list[float | str | None]]]] = []
    used_files: list[Path] = []
    for path in candidates:
        try:
            if pairing.product_key == "Mott-Schottky":
                rows = _template_mott_schottky_rows(path)
            else:
                rows = _coerced_xy_rows(path)
        except Exception:
            if pairing.product_key == "photocurrent" and origin_style_mode != "otpu":
                raise
            continue
        if len(rows) < 2:
            continue
        series.append((_template_xy_series_label(pairing.product_key, path), rows))
        used_files.append(path)
        preserve_variable_cardinality = pairing.product_key in {"Raman", "Mott-Schottky"} or (
            pairing.product_key in {"PL", "photocurrent"}
            and origin_style_mode != "otpu"
        )
        if not preserve_variable_cardinality and len(series) >= target_series:
            break
    if not series:
        return None
    x_header, y_suffix, labels = _template_xy_labels(pairing.product_key)
    labels = dict(labels)
    pairing_labels = (
        _template_pairing_display_labels(pairing, len(series), pairing.product_key)
        if explicit_sources and len(used_files) == len(candidates)
        else None
    )
    if pairing_labels is not None:
        series = [(label, values) for label, (_old, values) in zip(pairing_labels, series, strict=True)]
    if pairing.product_key == "PL":
        labels["legend_entries"] = [
            str(label).strip()
            for label, _values in series
        ]
    if pairing.product_key == "Mott-Schottky":
        labels["legend_entries"] = [
            _template_mott_schottky_legend_label(path, label)
            for (label, _values), path in zip(series, used_files, strict=True)
        ]
    if pairing.product_key in {"Raman", "photocurrent"}:
        # Both reviewed products bind independent adjacent X/Y pairs.  Keep
        # each source's row order, repeated X values, and original sampling
        # grid; only pad shorter sources after their final supplied row.
        labels["legend_entries"] = [str(label).strip() for label, _values in series]
        headers, rows = _template_independent_xy_table(x_header, y_suffix, series)
        product_series_count = len(series)
    else:
        named_series = [
            (f"{label}_{y_suffix}", values)
            for label, values in series
        ]
        if pairing.product_key == "Mott-Schottky":
            headers, rows = _template_exact_shared_x_overlay_table(
                x_header,
                named_series,
            )
        else:
            headers, rows = _template_same_x_overlay_table(x_header, named_series)
        product_series_count = len(headers) - 1
    alignment = _helpers_mod._template_alignment_payload(
        pairing,
        template,
        used_files,
        product_series_count,
        f"template_aligned_{safe_name(pairing.product_key)}_adjacent_sources",
    )
    alignment.update(
        _helpers_mod._template_style_shape_payload(
            requested_mode=origin_style_mode,
            current_series_count=product_series_count,
            fixed_contract_series_count=int(template.plot_count or 0),
        )
    )
    if pairing.product_key in {"Raman", "photocurrent"}:
        alignment.update(
            {
                "interpolation": "not_applied",
                "smoothing": "not_applied",
                "normalization": "not_applied",
            }
        )
    if pairing.product_key == "Mott-Schottky":
        alignment.update(
            {
                "interpolation": "not_applied_exact_shared_x_required",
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


def _project_ftir_binding_contract_path() -> Path:
    project_root = Path(__file__).resolve().parents[3]
    return _style_registry_mod.origin_style_manifest_path(project_root).parent / "binding_contracts" / "FTIR.json"


def _load_ftir_verified_binding_contract() -> dict[str, object]:
    """Load and validate the reviewed FTIR source-to-plot contract.

    The vertical shifts are measurements of the reviewed reference's plotted
    values.  They are deliberately not duplicated in code: a missing, stale,
    or structurally incompatible contract must prevent FTIR construction.
    """

    contract_path = _project_ftir_binding_contract_path()
    try:
        raw = read_origin_style_json(contract_path)
    except FileNotFoundError as exc:
        raise ValueError(f"Reviewed FTIR binding contract is unavailable: {contract_path}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Reviewed FTIR binding contract is unreadable: {contract_path}") from exc
    contracts = raw.get("contracts") if isinstance(raw, dict) else None
    matching = [item for item in contracts or [] if isinstance(item, dict) and item.get("product_key") == "FTIR"]
    if len(matching) != 1:
        raise ValueError("Reviewed FTIR binding contract must contain exactly one FTIR entry.")
    contract = matching[0]
    source_schema = contract.get("source_schema")
    if not isinstance(source_schema, dict):
        raise ValueError("Reviewed FTIR binding contract has no source_schema.")

    required_labels = ["BiOBr0.5Cl0.5", "CuWO4", "BiCu-10"]
    required_plot_bindings = [
        (1, 1, "Book2_A", "Book2_B", 1),
        (1, 2, "Book2_E", "Book2_F", 2),
        (1, 3, "Book2_G", "Book2_H", 3),
    ]
    expected_schema = {
        "status": "ready",
        "layout": "paired_xy_columns",
        "worksheet_layout": "one_sheet_three_independent_xy_pairs_with_reserved_cd",
        "source_csv_indices": [0, 1, 2, 3, 4, 5],
        "x_header_suffix": "_wavenumber_cm-1",
        "y_header_suffix": "_transmittance",
        "source_series_labels": required_labels,
        "plot_type": "line",
        "group_plots": False,
    }
    for key, expected in expected_schema.items():
        if source_schema.get(key) != expected:
            raise ValueError(f"Reviewed FTIR binding contract has incompatible {key!r}.")
    if int(contract.get("source_series_count") or 0) != len(required_labels):
        raise ValueError("Reviewed FTIR binding contract must bind exactly three source series.")
    transform = str(source_schema.get("transform") or "").casefold()
    if not all(token in transform for token in ("independent", "without_interpolation", "smoothing", "normalization")):
        raise ValueError("Reviewed FTIR binding contract does not prohibit grid-altering transforms.")

    raw_to_plotted = source_schema.get("raw_to_plotted_vertical_offsets")
    annotations = source_schema.get("last_origin_curve_translate_annotations")
    if not isinstance(raw_to_plotted, list) or not isinstance(annotations, list) or len(raw_to_plotted) != 3 or len(annotations) != 3:
        raise ValueError("Reviewed FTIR binding contract has incomplete vertical-offset evidence.")
    try:
        raw_offsets = [float(value) for value in raw_to_plotted]
        translate_annotations = [float(value) for value in annotations]
    except (TypeError, ValueError) as exc:
        raise ValueError("Reviewed FTIR binding contract contains nonnumeric vertical offsets.") from exc
    if not all(math.isfinite(value) for value in [*raw_offsets, *translate_annotations]):
        raise ValueError("Reviewed FTIR binding contract contains nonfinite vertical offsets.")

    plots = contract.get("plots")
    if not isinstance(plots, list):
        raise ValueError("Reviewed FTIR binding contract has no plot bindings.")
    actual_plot_bindings = sorted(
        (
            int(item.get("layer_index") or 0),
            int(item.get("plot_index") or 0),
            str(item.get("x_dataset") or ""),
            str(item.get("y_dataset") or ""),
            int(item.get("source_series_index") or 0),
        )
        for item in plots
        if isinstance(item, dict)
    )
    if actual_plot_bindings != required_plot_bindings:
        raise ValueError("Reviewed FTIR binding contract has incompatible Book2 X/Y plot bindings.")
    return {
        "source_schema": source_schema,
        "raw_to_plotted_vertical_offsets": raw_offsets,
        "last_origin_curve_translate_annotations": translate_annotations,
    }


def _template_ftir_series_label(path: Path) -> str:
    """Map only the reviewed FTIR cohort's material aliases to stable labels."""

    # Deliberately inspect the filename first, then only its direct material
    # directory.  A cohort directory may contain all three aliases (for
    # example ``BOBC+CWO+BiCu-10``) and must not decide every source's label.
    for value in (path.stem, path.parent.name):
        text = value.casefold()
        compact = re.sub(r"[^a-z0-9]+", "", text)
        if "bobc" in compact:
            return "BiOBr0.5Cl0.5"
        if "cwo" in compact or "cuwo4" in compact:
            return "CuWO4"
        if "bicu" in compact or re.search(r"(?:^|[^a-z0-9])bc(?:[._-]|$)", text):
            return "BiCu-10"
    raise ValueError(f"FTIR explicit pairing path cannot be assigned to a reviewed material: {path}")


def _template_ftir_candidate_files(
    pairing: TargetPairing,
    *,
    require_full_contract: bool = True,
) -> list[Path]:
    """Use only explicitly paired FTIR sources, ordered by the reviewed contract."""

    contract = _load_ftir_verified_binding_contract()
    labels = list(contract["source_schema"]["source_series_labels"])
    explicit_paths = list(pairing.data_paths)
    if require_full_contract and len(explicit_paths) != len(labels):
        raise ValueError(f"FTIR requires exactly {len(labels)} explicitly paired .dpt files; got {len(explicit_paths)}.")
    if not explicit_paths:
        raise ValueError("FTIR requires at least one explicitly paired .dpt file.")
    if len(explicit_paths) > len(labels):
        raise ValueError(f"FTIR supports only the {len(labels)} reviewed material labels; got {len(explicit_paths)} files.")
    labelled: dict[str, Path] = {}
    for path in explicit_paths:
        if not path.is_file() or path.suffix.casefold() != ".dpt":
            raise ValueError(f"FTIR explicit pairing must contain an existing .dpt file: {path}")
        label = _template_ftir_series_label(path)
        if label in labelled:
            raise ValueError(f"FTIR explicit pairing contains more than one {label} source.")
        labelled[label] = path
    missing = [label for label in labels if label not in labelled]
    if require_full_contract and missing:
        raise ValueError(f"FTIR explicit pairing is missing reviewed materials: {', '.join(missing)}.")
    return [labelled[label] for label in labels if label in labelled]


def _build_template_ftir_multisource_table(
    pairing: TargetPairing,
    template: _models_mod.TemplateCandidate,
    *,
    origin_style_mode: str = "otpu",
) -> dict[str, object]:
    origin_style_mode = _models_mod._normalized_origin_style_mode(origin_style_mode)
    contract = _load_ftir_verified_binding_contract()
    source_schema = dict(contract["source_schema"])
    labels_in_contract = list(source_schema["source_series_labels"])
    fixed_contract_count = len(labels_in_contract)
    if int(template.plot_count or fixed_contract_count) != fixed_contract_count:
        raise ValueError("FTIR template plot count is incompatible with the reviewed three-series binding contract.")
    files = _template_ftir_candidate_files(
        pairing,
        require_full_contract=origin_style_mode == "otpu",
    )
    active_labels = [_template_ftir_series_label(path) for path in files]
    offsets = list(contract["raw_to_plotted_vertical_offsets"])
    offsets_by_label = dict(zip(labels_in_contract, offsets, strict=True))
    annotations_by_label = dict(
        zip(labels_in_contract, list(contract["last_origin_curve_translate_annotations"]), strict=True)
    )
    series: list[tuple[str, list[list[float | str | None]]]] = []
    for label, path in zip(active_labels, files, strict=True):
        offset = offsets_by_label[label]
        source_rows = _coerced_xy_rows(path)
        plotted_rows: list[list[float | str | None]] = []
        for row in source_rows:
            y_value = _models_mod._to_float(row[1]) if len(row) >= 2 else None
            if y_value is None:
                raise ValueError(f"FTIR source row is not a numeric X/Y pair: {path}")
            # Apply the reviewed raw-to-final-plot offset pointwise.  X values,
            # order, duplicate positions, and independent sampling grids stay
            # exactly as supplied by this source file.
            plotted_rows.append([row[0], y_value + offset])
        series.append((str(label), plotted_rows))
    headers, rows = _template_independent_xy_table(
        str(source_schema["x_header_suffix"])[1:],
        str(source_schema["y_header_suffix"])[1:],
        series,
    )
    expected_headers = [
        f"{label}{source_schema['x_header_suffix']}"
        for label in active_labels
    ]
    expected_headers = [item for pair in zip(expected_headers, [f"{label}{source_schema['y_header_suffix']}" for label in active_labels], strict=True) for item in pair]
    if headers != expected_headers:
        raise ValueError("FTIR processed CSV headers are incompatible with the reviewed binding contract.")
    _x_header, _y_suffix, labels = _template_xy_labels("FTIR")
    labels = dict(labels)
    labels["legend_entries"] = [str(label) for label in active_labels]
    alignment = _helpers_mod._template_alignment_payload(
        pairing,
        template,
        files,
        len(series),
        "template_aligned_ftir_explicit_independent_xy_with_reviewed_raw_to_plotted_offsets",
    )
    alignment.update(
        {
            "binding_contract": "templates/origin_styles/binding_contracts/FTIR.json",
            "source_schema_layout": source_schema["layout"],
            "source_column_indices": list(range(len(active_labels) * 2)),
            "raw_to_plotted_vertical_offsets": [offsets_by_label[label] for label in active_labels],
            "last_origin_curve_translate_annotations": [annotations_by_label[label] for label in active_labels],
            "offset_application": "pointwise_y_plus_raw_to_plotted_offset",
            "interpolation": "not_applied",
            "smoothing": "not_applied",
            "normalization": "not_applied",
        }
    )
    alignment.update(
        _helpers_mod._template_style_shape_payload(
            requested_mode=origin_style_mode,
            current_series_count=len(series),
            fixed_contract_series_count=fixed_contract_count,
        )
    )
    return {"headers": headers, "rows": rows, "labels": labels, "alignment": alignment}


def _template_same_x_overlay_table(
    x_header: str,
    series: list[tuple[str, list[list[float | str | None]]]],
) -> tuple[list[str], list[list[float | str | None]]]:
    headers = [x_header, *[safe_name(label) for label, _rows in series]]
    numeric_series = [_numeric_xy_points(rows) for _label, rows in series]
    grid = sorted({x_value for points in numeric_series for x_value, _y_value in points})
    if grid and all(points for points in numeric_series):
        output: list[list[float | str | None]] = [[x_value] for x_value in grid]
        for points in numeric_series:
            for row, y_value in zip(output, interpolate_sorted_grid(points, grid)):
                row.append(y_value)
        return headers, output
    point_count = min(len(rows) for _label, rows in series)
    output: list[list[float | str | None]] = []
    for index in range(point_count):
        row: list[float | str | None] = [series[0][1][index][0]]
        for _label, rows in series:
            row.append(rows[index][1])
        output.append(row)
    return headers, output


def _template_exact_shared_x_overlay_table(
    x_header: str,
    series: list[tuple[str, list[list[float | str | None]]]],
) -> tuple[list[str], list[list[float | str | None]]]:
    """Build a shared-X Mott table without sorting, merging, or interpolation."""

    if not series:
        raise ValueError("Mott-Schottky requires at least one explicit source series.")
    headers = [x_header, *[safe_name(label) for label, _rows in series]]
    normalized: list[list[tuple[float, float]]] = []
    for label, source_rows in series:
        points: list[tuple[float, float]] = []
        for row_index, row in enumerate(source_rows, start=1):
            if len(row) < 2:
                raise ValueError(
                    f"Mott-Schottky series {label!r} row {row_index} is incomplete."
                )
            x_value = _models_mod._to_float(row[0])
            y_value = _models_mod._to_float(row[1])
            if (
                x_value is None
                or y_value is None
                or not math.isfinite(x_value)
                or not math.isfinite(y_value)
            ):
                raise ValueError(
                    f"Mott-Schottky series {label!r} row {row_index} is not finite."
                )
            points.append((float(x_value), float(y_value)))
        if len(points) < 2:
            raise ValueError(
                f"Mott-Schottky series {label!r} has fewer than two finite points."
            )
        normalized.append(points)

    reference_x = [value[0] for value in normalized[0]]
    for (label, _source_rows), points in zip(series[1:], normalized[1:]):
        current_x = [value[0] for value in points]
        if current_x != reference_x:
            raise ValueError(
                "Mott-Schottky source grids must match exactly; interpolation is forbidden "
                f"for series {label!r}."
            )
    output = [
        [
            reference_x[row_index],
            *[points[row_index][1] for points in normalized],
        ]
        for row_index in range(len(reference_x))
    ]
    return headers, output


def _template_independent_xy_table(
    x_suffix: str,
    y_suffix: str,
    series: list[tuple[str, list[list[float | str | None]]]],
) -> tuple[list[str], list[list[float | str | None]]]:
    """Preserve every source series as its own adjacent X/Y column pair.

    This table intentionally performs no sorting, de-duplication, interpolation,
    or shared-grid projection.  Shorter series are padded only after their last
    supplied pair so strict Origin row-range binding can reject any nonmissing
    value that would otherwise be dropped.
    """

    headers: list[str] = []
    normalized: list[list[list[float | str | None]]] = []
    for label, source_rows in series:
        identity = safe_name(label)
        headers.extend((f"{identity}_{x_suffix}", f"{identity}_{y_suffix}"))
        normalized.append(
            [
                [row[0], row[1]]
                for row in source_rows
                if len(row) >= 2
            ]
        )
    row_count = max((len(source_rows) for source_rows in normalized), default=0)
    output: list[list[float | str | None]] = []
    for row_index in range(row_count):
        output_row: list[float | str | None] = []
        for source_rows in normalized:
            if row_index < len(source_rows):
                output_row.extend(source_rows[row_index])
            else:
                output_row.extend((None, None))
        output.append(output_row)
    return headers, output


def _numeric_xy_points(rows: list[list[float | str | None]]) -> list[tuple[float, float]]:
    points: dict[float, float] = {}
    for row in rows:
        if len(row) < 2:
            continue
        x_value = _models_mod._to_float(row[0])
        y_value = _models_mod._to_float(row[1])
        if x_value is None or y_value is None:
            continue
        if math.isfinite(x_value) and math.isfinite(y_value):
            points[float(x_value)] = float(y_value)
    return sorted(points.items(), key=lambda item: item[0])


def _interpolated_series_y(points: list[tuple[float, float]], x_value: float) -> float | None:
    if not points:
        return None
    if x_value < points[0][0] or x_value > points[-1][0]:
        return None
    for index, (point_x, point_y) in enumerate(points):
        if abs(point_x - x_value) <= 1e-12:
            return point_y
        if point_x > x_value and index > 0:
            prev_x, prev_y = points[index - 1]
            span = point_x - prev_x
            if span == 0:
                return point_y
            fraction = (x_value - prev_x) / span
            return prev_y + fraction * (point_y - prev_y)
    return points[-1][1]


def _template_candidate_files(
    pairing: TargetPairing,
    template: _models_mod.TemplateCandidate,
    *,
    suffixes: tuple[str, ...],
    exclude_name_tokens: tuple[str, ...] = (),
    prefer_template_parent: bool = False,
    limit: int = 12,
) -> list[Path]:
    roots: list[Path] = []
    candidates: list[Path] = _template_data_hint_paths(template, suffixes=suffixes)
    seen_candidates = {str(path.resolve()) for path in candidates if path.exists()}
    if prefer_template_parent:
        roots.append(template.path.parent)
    roots.extend(path.parent for path in pairing.data_paths)
    if len(pairing.data_paths) == 1:
        roots.append(pairing.data_paths[0].parent.parent)
    roots.append(template.path.parent)
    seen_roots: set[str] = set()
    for root in roots:
        if not root.exists():
            continue
        root_key = str(root.resolve())
        if root_key in seen_roots:
            continue
        seen_roots.add(root_key)
        for path in sorted(root.rglob("*"), key=lambda item: str(item)):
            if not path.is_file() or path.suffix.casefold() not in suffixes:
                continue
            name = path.name.casefold()
            if any(token in name for token in exclude_name_tokens):
                continue
            if path.suffix.casefold() == ".txt" and any(token in name for token in ("澶囨敞", "readme", "璇存槑")):
                continue
            candidate_key = str(path.resolve())
            if candidate_key in seen_candidates:
                continue
            seen_candidates.add(candidate_key)
            candidates.append(path)
            if len(candidates) >= limit:
                return _template_ordered_candidate_paths(pairing, candidates, prefer_template_parent=prefer_template_parent)
    return _template_ordered_candidate_paths(pairing, candidates, prefer_template_parent=prefer_template_parent)


def _template_ordered_candidate_paths(pairing: TargetPairing, candidates: list[Path], *, prefer_template_parent: bool) -> list[Path]:
    if prefer_template_parent:
        return _template_unique_paths([*candidates, *pairing.data_paths])
    return _template_unique_paths([*pairing.data_paths, *candidates])


def _template_data_hint_paths(template: _models_mod.TemplateCandidate, *, suffixes: tuple[str, ...]) -> list[Path]:
    manifest_entry = template.metadata.get("manifest_entry") if isinstance(template.metadata.get("manifest_entry"), dict) else {}
    raw_paths = manifest_entry.get("data_hint_paths") if isinstance(manifest_entry.get("data_hint_paths"), list) else []
    paths: list[Path] = []
    seen: set[str] = set()
    for raw in raw_paths:
        path = Path(str(raw))
        if not path.is_file() or path.suffix.casefold() not in suffixes:
            continue
        key = str(path.resolve())
        if key in seen:
            continue
        seen.add(key)
        paths.append(path)
    return paths


def _template_unique_paths(paths: list[Path]) -> list[Path]:
    seen: set[str] = set()
    unique: list[Path] = []
    for path in paths:
        key = str(path.resolve()) if path.exists() else str(path)
        if key in seen:
            continue
        seen.add(key)
        unique.append(path)
    return unique


def _template_xy_suffixes(product_key: str) -> tuple[str, ...]:
    if product_key == "FTIR":
        return (".dpt", ".txt")
    if product_key == "Mott-Schottky":
        return (".csv", ".xlsx", ".xls", ".txt")
    return (".txt", ".csv")


def _template_explicit_raman_files(pairing: TargetPairing) -> list[Path]:
    """Return only explicitly paired Raman text exports, in supplied order."""

    paths = _template_unique_paths(list(pairing.data_paths))
    if not paths:
        raise ValueError("Raman style construction requires at least one explicitly paired source file.")
    for path in paths:
        if not path.is_file() or path.suffix.casefold() not in {".txt", ".csv"}:
            raise ValueError(f"Raman explicit pairing contains an invalid source file: {path}")
    return paths


def _template_pl_candidate_files(pairing: TargetPairing, template: _models_mod.TemplateCandidate, target_series: int) -> list[Path]:
    graph = str(template.graph_page or "").casefold()
    preferred = "EX" if graph.startswith("ex") else "EM"
    parent = pairing.data_paths[0].parent if pairing.data_paths else template.path.parent
    scan_pattern = re.compile(rf"^\s*\d+\s*-\s*{preferred}\s*-", re.IGNORECASE)
    files = sorted(
        (path for path in parent.glob("*.txt") if scan_pattern.search(path.stem)),
        key=_template_numbered_series_sort_key,
    )
    if files:
        return files[:target_series]
    candidates = _template_candidate_files(pairing, template, suffixes=(".txt",), limit=max(target_series * 3, 9))
    return [path for path in candidates if scan_pattern.search(path.stem)][:target_series]


def _template_explicit_pl_files(pairing: TargetPairing) -> list[Path]:
    """Return exactly the PL text tables explicitly paired for adaptive mode."""

    paths = _template_unique_paths(list(pairing.data_paths))
    if not paths:
        raise ValueError("PL adaptive style mode requires at least one explicitly paired source file.")
    for path in paths:
        if not path.is_file() or path.suffix.casefold() not in {".txt", ".csv"}:
            raise ValueError(f"PL explicit pairing contains an invalid source file: {path}")
    return paths


def _template_photocurrent_candidate_files(pairing: TargetPairing, template: _models_mod.TemplateCandidate, target_series: int) -> list[Path]:
    roots: list[Path] = []
    if pairing.data_paths:
        roots.append(pairing.data_paths[0].parent.parent)
        roots.append(pairing.data_paths[0].parent)
    roots.append(template.path.parent)
    candidates: list[Path] = []
    for root in roots:
        if not root.exists():
            continue
        for path in sorted(root.rglob("*.txt"), key=lambda item: str(item)):
            if "ocp" in path.name.casefold():
                candidates.append(path)
    candidates = _template_unique_paths([*pairing.data_paths, *candidates])
    candidates.sort(key=lambda path: _template_photocurrent_series_sort_key(path))
    return candidates[:target_series]


def _template_explicit_photocurrent_files(pairing: TargetPairing) -> list[Path]:
    """Return exactly explicitly paired photocurrent sources; never scan neighbours."""

    paths = _template_unique_paths(list(pairing.data_paths))
    if not paths:
        raise ValueError("Photocurrent adaptive style mode requires at least one explicitly paired source file.")
    for path in paths:
        if not path.is_file() or path.suffix.casefold() not in {".txt", ".csv"}:
            raise ValueError(f"Photocurrent explicit pairing contains an invalid source file: {path}")
    return paths


def _template_numbered_series_sort_key(path: Path) -> tuple[int, str]:
    match = re.match(r"^\s*(\d+)", path.stem)
    return (int(match.group(1)) if match else 10_000, path.name.casefold())


def _template_xy_series_label(product_key: str, path: Path) -> str:
    if product_key in {"UV-vis DRS", "Tauc"}:
        # Display names are sample identities, not filesystem identifiers.
        # Keep concentrations (%) and Unicode; table headers are sanitized
        # separately by _template_independent_xy_table.
        return path.stem.strip() or "series"
    if product_key == "PL":
        match = re.match(r"^\s*(\d+)", path.stem)
        cohort = [part.strip() for part in path.parent.name.split("+") if part.strip()]
        if match and len(cohort) >= int(match.group(1)):
            return _canonical_material_label(cohort[int(match.group(1)) - 1])
    if product_key == "photocurrent":
        return _template_photocurrent_series_label(path)
    return _template_series_label_from_path(path)


def _template_photocurrent_series_sort_key(path: Path) -> tuple[int, str]:
    label = _template_photocurrent_series_label(path).casefold()
    rank = {"bobc": 0, "cwo": 1, "bicu-10": 2, "bicu": 2}.get(label, 100)
    return (rank, str(path).casefold())


def _template_photocurrent_series_label(path: Path) -> str:
    parent_label = _canonical_material_label(path.parent.name)
    parent_key = parent_label.casefold()
    if parent_key == "bicu":
        for parent in path.parents:
            match = re.search(r"bicu\s*[-_]?\s*(\d+(?:\.\d+)?)", parent.name, re.IGNORECASE)
            if match:
                return f"BiCu-{match.group(1)}"
    if parent_key in {"bobc", "cwo", "bc", "bicu"} or re.fullmatch(
        r"bicu-\d+(?:\.\d+)?",
        parent_key,
    ):
        return parent_label

    # A valid photocurrent batch can store several explicitly selected samples
    # in one cohort directory.  Such a directory name often lists all materials
    # and therefore cannot identify an individual trace.  Prefer the material
    # token in each file name after removing the acquisition index and OCP tag;
    # fall back to the full file stem so the resulting CSV headers remain
    # current-sample-specific and unique instead of duplicating the parent name.
    stem_without_ocp = re.sub(
        r"(?i)(?:[-_\s]*\(?\s*ocp\s*\)?)+",
        "",
        path.stem,
    ).strip(" -_()")
    without_index = re.sub(r"^\s*\d+\s*[-_]\s*", "", stem_without_ocp).strip(
        " -_()"
    )
    filename_label = _canonical_material_label(without_index or stem_without_ocp)
    return filename_label or _template_series_label_from_path(path)


def _canonical_material_label(value: str) -> str:
    text = str(value).strip().replace("_", "-")
    compact = re.sub(r"\s+", "", text).casefold()
    if compact == "bobc":
        return "BOBC"
    if compact == "cwo":
        return "CWO"
    if compact == "bc":
        return "BC"
    if compact == "bicu":
        return "BiCu"
    match = re.fullmatch(r"bicu-?(\d+(?:\.\d+)?)", compact)
    if match:
        return f"BiCu-{match.group(1)}"
    return text


def _template_mott_candidate_files(
    pairing: TargetPairing,
    candidates: list[Path],
    _target_series: int,
) -> list[Path]:
    preferred = [path for path in pairing.data_paths if path.is_file()]
    pool = preferred if preferred else _template_unique_paths(candidates)

    def frequency_key(path: Path) -> tuple[int, float, str]:
        values = re.findall(r"\d+(?:\.\d+)?", path.stem)
        if not values:
            return (1, 0.0, path.name.casefold())
        return (0, float(values[-1]), path.name.casefold())

    ordered = sorted(pool, key=frequency_key)
    return ordered


def _template_mott_schottky_rows(path: Path) -> list[list[float | str | None]]:
    numeric = mott_schottky_numeric(_table_reader_mod.read_table(path), [])
    if len(numeric) < 2:
        raise ValueError(f"Mott-Schottky source does not contain a validated potential/1-C-squared pair: {path}")
    return [[potential, one_over_c2] for potential, one_over_c2 in numeric]


def _template_mott_schottky_legend_label(path: Path, fallback: str) -> str:
    """Use only the selected source filename; never invent a material or frequency."""
    label = path.stem.replace("_", " ").strip()
    return label or str(fallback).replace("_", " ").strip()


def _template_xy_labels(product_key: str) -> tuple[str, str, dict[str, str]]:
    if product_key == "Raman":
        return "raman_shift_cm-1", "intensity", {
            "x_label": "Raman shift (cm-1)",
            "y_label": "Intensity (a.u.)",
            "title": "Raman draft",
            "plot_type": "line",
        }
    if product_key == "PL":
        return "wavelength_nm", "counts", {
            "x_label": "Wavelength (nm)",
            "y_label": "Counts",
            "title": "PL draft",
            "plot_type": "line",
        }
    if product_key == "photocurrent":
        return "time_s", "current_a", {
            "x_label": "Time (s)",
            "y_label": "Current (A)",
            "title": "Photocurrent draft",
            "plot_type": "line",
            "notes": "Light on/off segmentation requires manual review if labels are needed.",
        }
    if product_key == "FTIR":
        return "wavenumber_cm-1", "transmittance", {
            "x_label": "Wavenumber (cm-1)",
            "y_label": "Transmittance (a.u.)",
            "title": "FTIR draft",
            "plot_type": "line",
            "x_descending": "true",
            "notes": "Wavenumber direction and peak labels require manual review.",
        }
    if product_key == "Mott-Schottky":
        return "potential_v", "one_over_c_squared", {
            "x_label": "Potential (V vs Ag/AgCl)",
            "y_label": "C^-2 (10^8 cm^4 F^-2)",
            "title": "Mott-Schottky draft",
            "plot_type": "line+symbol",
            "notes": "Potential/capacitance-derived columns require manual confirmation; no carrier type, carrier density, or band position is inferred.",
        }
    raise ValueError(f"Unsupported XY product key: {product_key}")


def _template_series_label_from_path(path: Path) -> str:
    label = safe_name(path.stem)
    return label[:42] or "series"


def _build_template_eis_table(
    pairing: TargetPairing,
    type_root: Path,
    template: _models_mod.TemplateCandidate | None = None,
    *,
    strict_semicircle_branch: bool = False,
    compact_output: bool = False,
    origin_style_mode: str = "auto",
) -> tuple[list[str], list[list[float | None]], dict[str, str], dict[str, object]]:
    origin_style_mode = _models_mod._normalized_origin_style_mode(origin_style_mode)
    expected_plot_count = int(template.plot_count or 0) if template is not None else 0
    # The pairing is the complete source authority for every route: multi-curve
    # templates, adaptive OTH+JSON and multi-file pairings all plot exactly the
    # explicitly paired files in their supplied order.  Only a single explicit
    # file against a one/two-plot template keeps the formal single-curve table.
    if (
        origin_style_mode == "oth-json"
        or expected_plot_count > 2
        or len(pairing.data_paths) != 1
    ):
        return _build_template_eis_explicit_overlay_table(
            pairing,
            type_root,
            expected_plot_count=expected_plot_count,
            strict_semicircle_branch_requested=strict_semicircle_branch,
            compact_output=compact_output,
        )
    display_labels = _template_pairing_display_labels(pairing, 1)
    cleaning = _eis_mod.clean_eis_file(pairing.data_paths[0])
    measured_points = list(cleaning.raw_points)
    if len(measured_points) < 2:
        raise ValueError("EIS template product requires at least two measured Nyquist points")
    plot_scale = 0.001
    plot_headers = ["measured_z_real_kohm", "measured_minus_z_imag_kohm"]
    plot_labels = {
        "x_label": "Z' (kOhm)",
        "y_label": "-Z'' (kOhm)",
        "title": "EIS measured data",
        "plot_type": "line+symbol",
        "notes": (
            "Formal template product retains every parsed measured Nyquist point. "
            "Equivalent-circuit fitting, semicircle-branch selection, and automatic point exclusion are not run."
        ),
    }
    if display_labels is not None:
        plot_labels["legend_entries"] = display_labels
    eis_metadata = {
        "mode": "formal_measured_points_only",
        "cleaning": {
            **cleaning.to_metadata(),
            "used_for_formal_plot": False,
            "purpose": "parse diagnostics only",
        },
        "fit": {
            "status": "not_run",
            "reason": "Formal template-format-products requires an explicit diagnostic opt-in before equivalent-circuit fitting.",
        },
        "full_fit": {},
        "raw_data": "",
        "cleaned_data": "",
        "ignored_points": "",
        "fit_curve": "",
        "fit_parameters": "",
        "ignored_points_report": "",
        "full_fit_curve_debug": "",
        "strict_semicircle_branch": False,
        "strict_semicircle_branch_requested": bool(strict_semicircle_branch),
        "raw_point_count": len(measured_points),
        "plotted_point_count": len(measured_points),
        "main_plot_curve_policy": "Retain all parsed measured sweep points in source order; do not select a branch or generate a fit curve.",
        "equivalent_circuit_policy": "No automatic equivalent-circuit fit or mechanistic interpretation is generated.",
    }
    return (
        plot_headers,
        [
            [point.z_real_ohm * plot_scale, point.minus_z_imag_ohm * plot_scale]
            for point in measured_points
        ],
        plot_labels,
        {"eis_cleaning": eis_metadata},
    )


def _template_pairing_display_labels(
    pairing: TargetPairing,
    source_count: int,
    product_name: str = "EIS",
) -> list[str] | None:
    """Return validated pairing ``legend_entries`` for explicit sources.

    Mirrors the explicit UV-vis convention: a pairing's ``legend_entries`` are
    the sample names, one per explicit source in the supplied order.  Without
    them the caller falls back to source file-name labels.
    """

    raw = pairing.raw.get("legend_entries") if isinstance(pairing.raw, dict) else None
    if raw is None:
        return None
    if (
        not isinstance(raw, list)
        or len(raw) != source_count
        or any(not isinstance(label, str) or not label.strip() for label in raw)
    ):
        raise ValueError(f"{product_name} legend_entries must contain one nonempty sample name per explicit source file.")
    labels = [label.strip() for label in raw]
    if len({label.casefold() for label in labels}) != len(labels):
        raise ValueError(f"{product_name} legend_entries must be unique sample names.")
    return labels


def _build_template_eis_overlay_table(
    pairing: TargetPairing,
    type_root: Path,
    *,
    source_files: list[Path],
    expected_plot_count: int,
    strict_semicircle_branch_requested: bool,
    compact_output: bool,
) -> tuple[list[str], list[list[float | None]], dict[str, str], dict[str, object]]:
    source_files = list(source_files)
    display_labels = _template_pairing_display_labels(pairing, len(source_files))
    cleanings = []
    for path in source_files:
        try:
            cleanings.append((path, _eis_mod.clean_eis_file(path)))
        except Exception as exc:
            raise ValueError(f"EIS overlay contains an unreadable source file: {path}: {exc}") from exc
    if any(len(cleaning.raw_points) < 2 for _path, cleaning in cleanings):
        raise ValueError("EIS template overlay contains a source with fewer than two measured points")

    headers: list[str] = []
    columns: list[list[float | None]] = []
    legend_entries: list[str] = []
    used_labels: set[str] = set()
    scale = 0.001
    for index, (path, cleaning) in enumerate(cleanings):
        # Header identities stay filesystem/Origin safe and unique; the legend
        # keeps the pairing's sample names verbatim.
        base = (
            safe_name(display_labels[index])[:42]
            if display_labels is not None
            else _template_series_label_from_path(path)
        ) or "series"
        label = base
        suffix = 2
        while label.casefold() in used_labels:
            label = f"{base[: max(1, 42 - len(str(suffix)) - 1)]}_{suffix}"
            suffix += 1
        used_labels.add(label.casefold())
        headers.extend((f"{label}_z_real_kohm", f"{label}_minus_z_imag_kohm"))
        columns.extend(
            (
                [point.z_real_ohm * scale for point in cleaning.raw_points],
                [point.minus_z_imag_ohm * scale for point in cleaning.raw_points],
            )
        )
        legend_entries.append(
            display_labels[index] if display_labels is not None else label.replace("_", " ")
        )
    row_count = max((len(column) for column in columns), default=0)
    rows = [
        [column[row_index] if row_index < len(column) else None for column in columns]
        for row_index in range(row_count)
    ]

    sidecar_root = type_root / "debug" if compact_output else type_root / "processed_data"
    metadata_root = type_root / "debug" if compact_output else type_root / "metadata"
    report_root = type_root / "debug" if compact_output else type_root / "reports"
    raw_path = sidecar_root / "raw_eis_data.csv"
    cleaned_path = sidecar_root / "cleaned_eis_data.csv"
    ignored_path = sidecar_root / "ignored_eis_points.csv"
    metadata_path = metadata_root / "eis_cleaning_and_fit_metadata.json"
    fit_parameters_path = metadata_root / "eis_fit_parameters.json"
    ignored_report_path = report_root / "ignored_points_report.md"
    _write_csv(raw_path, headers, rows)

    cleaned_columns: list[list[float | None]] = []
    for _path, cleaning in cleanings:
        cleaned_columns.extend(
            (
                [point.z_real_ohm * scale for point in cleaning.cleaned_points],
                [point.minus_z_imag_ohm * scale for point in cleaning.cleaned_points],
            )
        )
    cleaned_row_count = max((len(column) for column in cleaned_columns), default=0)
    cleaned_rows = [
        [column[row_index] if row_index < len(column) else None for column in cleaned_columns]
        for row_index in range(cleaned_row_count)
    ]
    _write_csv(cleaned_path, headers, cleaned_rows)

    ignored_headers = ["source_file", "source_index", "frequency_hz", "z_real_ohm", "minus_z_imag_ohm", "reason"]
    ignored_rows: list[list[float | str | None]] = []
    for path, cleaning in cleanings:
        for ignored in cleaning.ignored_points:
            point = ignored.point
            ignored_rows.append(
                [path.name, point.source_index, point.frequency_hz, point.z_real_ohm, point.minus_z_imag_ohm, ignored.reason]
            )
    _write_csv(ignored_path, ignored_headers, ignored_rows)

    series_metadata = [
        {
            "source_file": str(path),
            "plot_label": legend_entries[index],
            "raw_point_count": len(cleaning.raw_points),
            "cleaned_point_count": len(cleaning.cleaned_points),
            "ignored_point_count": len(cleaning.ignored_points),
            "cleaning": cleaning.to_metadata(),
        }
        for index, (path, cleaning) in enumerate(cleanings)
    ]
    aggregate_cleaning = {
        "source_count": len(cleanings),
        "raw_point_count": sum(len(cleaning.raw_points) for _path, cleaning in cleanings),
        "cleaned_point_count": sum(len(cleaning.cleaned_points) for _path, cleaning in cleanings),
        "ignored_point_count": sum(len(cleaning.ignored_points) for _path, cleaning in cleanings),
    }
    eis_metadata = {
        "mode": "reviewed_template_multi_source_overlay",
        "cleaning": aggregate_cleaning,
        "series": series_metadata,
        "fit": {"status": "not_run", "reason": "The reviewed EIS template is a measured multi-source overlay, not a fitted-curve product."},
        "full_fit": {},
        "raw_data": _helpers_mod._template_run_relative_path(type_root, raw_path),
        "cleaned_data": _helpers_mod._template_run_relative_path(type_root, cleaned_path),
        "ignored_points": _helpers_mod._template_run_relative_path(type_root, ignored_path),
        "fit_curve": "",
        "fit_parameters": _helpers_mod._template_run_relative_path(type_root, fit_parameters_path),
        "ignored_points_report": _helpers_mod._template_run_relative_path(type_root, ignored_report_path),
        "full_fit_curve_debug": "",
        "strict_semicircle_branch": False,
        "strict_semicircle_branch_requested": bool(strict_semicircle_branch_requested),
        "expected_plot_count": expected_plot_count,
        "plotted_source_count": len(source_files),
        "main_plot_curve_policy": "All real measured sweep points are retained because the reviewed template overlays measured Nyquist curves without a draft fit.",
        "equivalent_circuit_policy": "No equivalent-circuit fit or mechanistic interpretation is generated for this template overlay.",
    }
    metadata_path.parent.mkdir(parents=True, exist_ok=True)
    metadata_path.write_text(json.dumps(eis_metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    fit_parameters_path.write_text(json.dumps(eis_metadata["fit"], ensure_ascii=False, indent=2), encoding="utf-8")
    ignored_report_path.parent.mkdir(parents=True, exist_ok=True)
    ignored_lines = [
        "# EIS ignored points report",
        "",
        f"- Source curves: {len(source_files)}",
        f"- Raw points: {aggregate_cleaning['raw_point_count']}",
        f"- Cleaned diagnostic points: {aggregate_cleaning['cleaned_point_count']}",
        f"- Ignored diagnostic points: {aggregate_cleaning['ignored_point_count']}",
        "- Main plot policy: retain all real measured sweep points to match the reviewed multi-source template.",
        "",
        "| source_file | source_index | frequency_hz | z_real_ohm | minus_z_imag_ohm | reason |",
        "|---|---:|---:|---:|---:|---|",
    ]
    ignored_lines.extend(
        f"| {row[0]} | {row[1]} | {row[2]} | {row[3]} | {row[4]} | {row[5]} |"
        for row in ignored_rows
    )
    ignored_report_path.write_text("\n".join(ignored_lines).rstrip() + "\n", encoding="utf-8")

    labels = {
        "x_label": "Z' (kOhm)",
        "y_label": "-Z'' (kOhm)",
        "title": "EIS measured overlay",
        "plot_type": "line+symbol",
        "legend_entries": legend_entries,
        "notes": "Measured multi-source Nyquist overlay; equivalent-circuit interpretation requires manual review.",
    }
    overlay = {
        "source_files": [str(path) for path in source_files],
        "expected_plot_count": expected_plot_count,
        "plotted_source_count": len(source_files),
        "series_labels": legend_entries,
        "legend_label_source": (
            "pairing.legend_entries" if display_labels is not None else "source_file_stem"
        ),
        "selection_policy": (
            "Use exactly pairing.data_paths in supplied order; never scan neighbouring files, "
            "duplicate curves, or synthesize missing points. The Origin style route decides "
            "plot visibility (reviewed fixed-OTPU slots or every adaptive plot)."
        ),
        "source_selection_mode": "explicit_pairing_data_paths",
    }
    return headers, rows, labels, {"eis_cleaning": eis_metadata, "eis_overlay": overlay}


def _build_template_eis_explicit_overlay_table(
    pairing: TargetPairing,
    type_root: Path,
    *,
    expected_plot_count: int,
    strict_semicircle_branch_requested: bool,
    compact_output: bool,
) -> tuple[list[str], list[list[float | None]], dict[str, str], dict[str, object]]:
    """Build the EIS overlay table from only the explicitly paired sources.

    The pairing is the complete authority for every Origin route (fixed OTPU
    and adaptive OTH+JSON): no neighbouring data directory, reference-OPJU
    folder or project template folder is scanned, and curves are never
    substituted, duplicated or fabricated.
    """

    paths = list(pairing.data_paths)
    if not paths:
        raise ValueError("EIS template product requires at least one explicitly paired source file.")
    seen: set[str] = set()
    allowed_suffixes = {".txt", ".csv", ".xls", ".xlsx", ".xlsm"}
    for path in paths:
        if not path.is_file():
            raise ValueError(f"EIS explicit pairing contains a missing source file: {path}")
        key = str(path.resolve()).casefold()
        if key in seen:
            raise ValueError(f"EIS explicit pairing contains a duplicate source file: {path}")
        seen.add(key)
        if path.suffix.casefold() not in allowed_suffixes:
            raise ValueError(f"EIS explicit pairing contains a non-tabular source file: {path}")
    return _build_template_eis_overlay_table(
        pairing,
        type_root,
        source_files=paths,
        expected_plot_count=expected_plot_count,
        strict_semicircle_branch_requested=strict_semicircle_branch_requested,
        compact_output=compact_output,
    )


def _build_template_epr_table(
    pairing: TargetPairing,
    type_root: Path,
    template: _models_mod.TemplateCandidate,
    slug: str,
    *,
    compact_output: bool = False,
    origin_style_mode: str = "auto",
) -> tuple[list[str], list[list[float | str | None]], dict[str, str], dict[str, object]]:
    origin_style_mode = _models_mod._normalized_origin_style_mode(origin_style_mode)
    group_name = _select_template_epr_group(pairing, template)
    reference_dir: Path | None = None
    if origin_style_mode == "oth-json":
        traces = _template_explicit_epr_traces(pairing)
        selected_group_rule = "explicit oth-json pairing.data_paths only; no neighbouring directory scan"
        source_selection_mode = "explicit_pairing_adaptive_oth_json"
    else:
        reference_dir = _infer_template_epr_reference_dir(pairing.data_paths, group_name)
        entries = _epr_overlay_mod.DEFAULT_EPR_GROUPS[group_name]
        traces = []
        for label, file_name in entries:
            path = reference_dir / file_name
            if not path.is_file():
                raise FileNotFoundError(f"EPR overlay input missing for {group_name}: {path}")
            export = _epr_jeol_mod.read_verified_jeol_export_series(path)
            traces.append(
                {
                    "label": label,
                    "file_name": file_name,
                    "path": path,
                    "x": export.x_values,
                    "y": export.y_values,
                    "field_unit": export.x_unit,
                    "field_axis_source": export.axis_source,
                    "raw_source": export.raw_source,
                }
            )
        selected_group_rule = "template graph page takes priority over the single seed pairing file"
        source_selection_mode = "reviewed_template_group_fixed_three_trace"
    _validate_template_epr_common_x([trace["x"] for trace in traces])
    field_units = {str(trace["field_unit"]) for trace in traces if str(trace["field_unit"]).strip()}
    if len(field_units) > 1:
        raise ValueError(f"EPR template inputs use inconsistent field units: {sorted(field_units)}")
    field_unit = next(iter(field_units), "G")
    sidecar_root = type_root / "debug" if compact_output else type_root / "processed_data"
    plan_root = type_root / "debug" if compact_output else type_root / "metadata"
    file_token = group_name.lower() if origin_style_mode != "oth-json" else "adaptive"
    raw_csv = sidecar_root / f"epr_{file_token}_overlay_origin_raw_input.csv"
    detail_csv = sidecar_root / f"epr_{file_token}_overlay_origin_detail.csv"
    plan_path = plan_root / "epr_origin_processing_plan.json"
    final_csv = type_root / f"{slug}.csv" if compact_output else type_root / "processed_data" / f"{slug}.csv"
    raw_headers = ["magnetic_field", *[f"{trace['label']}_raw" for trace in traces]]
    raw_rows = [
        [x_value, *[trace["y"][row_index] for trace in traces]]
        for row_index, x_value in enumerate(traces[0]["x"])
    ]
    _write_csv(raw_csv, raw_headers, raw_rows)
    trace_count = len(traces)
    final_start = 3 * trace_count + 2
    output_column_layout = {
        "magnetic_field": 1,
        "raw_columns": list(range(2, trace_count + 2)),
        "baseline_corrected_columns": list(range(trace_count + 2, 2 * trace_count + 2)),
        "smoothed_columns": list(range(2 * trace_count + 2, 3 * trace_count + 2)),
        "final_offset_columns": list(range(final_start, final_start + trace_count)),
        "baseline_edge_columns": list(range(4 * trace_count + 2, 5 * trace_count + 2)),
    }
    processing_plan = {
        "processing_location": "Origin LabTalk workbook after raw data import",
        "raw_origin_input_csv": _helpers_mod._template_plan_relative_path(plan_path, raw_csv),
        "origin_detail_csv": _helpers_mod._template_plan_relative_path(plan_path, detail_csv),
        "final_product_processed_csv": _helpers_mod._template_plan_relative_path(plan_path, final_csv),
        "group": group_name,
        "origin_style_mode_requested": origin_style_mode,
        "source_selection_mode": source_selection_mode,
        "trace_count": trace_count,
        "input_files": [str(trace["path"]) for trace in traces],
        "labels": [str(trace["label"]) for trace in traces],
        "raw_headers": raw_headers,
        "final_headers": ["magnetic_field", *[str(trace["label"]) for trace in traces]],
        "output_column_layout": output_column_layout,
        "field_unit": field_unit,
        "field_axis_sources": {str(trace["label"]): str(trace["field_axis_source"]) for trace in traces},
        "verified_raw_sources": {
            str(trace["label"]): Path(str(trace["raw_source"])).name
            for trace in traces
            if trace["raw_source"] is not None
        },
        "baseline_correction": "Origin LabTalk edge-region median baseline subtraction",
        "smoothing": "Origin smooth X-Function, adjacent averaging, npts=7",
        "normalization": "none",
        "background_subtraction": "none",
        "offset_rule": (
            "Origin LabTalk median peak-to-peak range * 0.85 rounded to readable step; input trace order is top-to-bottom"
            if origin_style_mode == "oth-json"
            else "Origin LabTalk median peak-to-peak range * 0.85 rounded to readable step; BC top, CWO middle, BOBC bottom"
        ),
        "review_policy": "processed in Origin for visualization/manual review only; no radical assignment or mechanism conclusion",
    }
    plan_path.parent.mkdir(parents=True, exist_ok=True)
    plan_path.write_text(
        json.dumps(_helpers_mod._safe_metadata_payload(processing_plan), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    headers = ["magnetic_field", *[str(trace["label"]) for trace in traces]]
    rows = [[row[0], *row[1:]] for row in raw_rows]
    labels = {
        "x_label": f"Magnetic Field ({field_unit})",
        "y_label": "Intensity (a.u.)",
        "title": f"EPR {group_name} overlay exemplar",
        "plot_type": "line",
        "notes": (
            "EPR overlay imports all template-matched raw trace groups into Origin, then applies edge-region median baseline "
            "correction, Origin adjacent-average smoothing, and offset inside Origin. No radical assignment or mechanism conclusion is emitted."
        ),
    }
    return headers, rows, labels, {
        "epr_overlay": {
            **processing_plan,
            "selected_group_rule": selected_group_rule,
            "template_graph_page": template.graph_page,
            "reference_dir": str(reference_dir) if reference_dir is not None else "",
            "point_count": len(raw_rows),
            "x_min": min(traces[0]["x"]),
            "x_max": max(traces[0]["x"]),
            "draft_processing_warning": "Baseline correction and smoothing are executed in Origin for visualization/manual review only.",
            "forbidden_claims": ["no radical species assignment", "no mechanism conclusion"],
        }
    }


def _template_explicit_epr_traces(pairing: TargetPairing) -> list[dict[str, object]]:
    """Read only the EPR files the caller explicitly paired for adaptive mode."""

    paths = _template_unique_paths(list(pairing.data_paths))
    if not paths:
        raise ValueError("EPR adaptive oth-json mode requires at least one explicitly paired source file")
    traces: list[dict[str, object]] = []
    used_labels: set[str] = set()
    for index, path in enumerate(paths, start=1):
        if not path.is_file():
            raise ValueError(f"EPR adaptive oth-json pairing contains a missing source file: {path}")
        try:
            export = _epr_jeol_mod.read_verified_jeol_export_series(path)
        except Exception as exc:
            raise ValueError(f"EPR adaptive oth-json pairing contains an unreadable EPR export: {path}") from exc
        label = _template_epr_explicit_label(path, used_labels, index)
        traces.append(
            {
                "label": label,
                "file_name": path.name,
                "path": path,
                "x": export.x_values,
                "y": export.y_values,
                "field_unit": export.x_unit,
                "field_axis_source": export.axis_source,
                "raw_source": export.raw_source,
            }
        )
    return traces


def _template_epr_explicit_label(path: Path, used_labels: set[str], index: int) -> str:
    """Derive a CSV/Origin-safe, non-empty and case-insensitively unique label."""

    base = safe_name(path.stem) or f"trace_{index}"
    condition_suffix = re.compile(
        r"[-_](?:O3|OH)[-_](?:light\d*|dark(?:\d*|[-_]none)?)$",
        flags=re.IGNORECASE,
    )
    sample_only = condition_suffix.sub("", base).strip("-_")
    candidate = (sample_only or base)[:42] or f"trace_{index}"
    if candidate.casefold() in used_labels:
        candidate = base[:42] or f"trace_{index}"
    suffix = 2
    while candidate.casefold() in used_labels:
        suffix_text = f"_{suffix}"
        candidate = f"{base[: max(1, 42 - len(suffix_text))]}{suffix_text}"
        suffix += 1
    used_labels.add(candidate.casefold())
    return candidate


def _validate_template_epr_common_x(series: list[list[float]]) -> None:
    first = series[0]
    for values in series[1:]:
        if len(values) != len(first):
            raise ValueError("EPR overlay traces have different row counts")
        max_delta = max(abs(a - b) for a, b in zip(first, values))
        if max_delta > 0.0001:
            raise ValueError(f"EPR overlay traces have different magnetic field grids; max delta={max_delta}")


def _select_template_epr_group(pairing: TargetPairing, template: _models_mod.TemplateCandidate) -> str:
    candidates = [template.graph_page, template.path.stem, " ".join(path.stem for path in pairing.data_paths)]
    joined = " ".join(value for value in candidates if value).casefold()
    if "oh" in joined:
        return "OH"
    if "o3" in joined or "o_3" in joined:
        return "O3"
    return "OH"


def _infer_template_epr_reference_dir(data_paths: list[Path], group_name: str) -> Path:
    candidate_dirs: list[Path] = []
    for path in data_paths:
        base = path.parent if path.suffix else path
        candidate_dirs.append(base)
        for parent in [base, *base.parents]:
            if parent.name.casefold() == "epr":
                candidate_dirs.append(parent / "导出后的数据")
                export_roots = sorted(parent.glob("EPR_Excel*"), key=lambda item: item.name)
                for export_root in export_roots:
                    if export_root.is_dir():
                        candidate_dirs.extend(item for item in export_root.rglob("*") if item.is_dir())
                break
    required = [file_name for _label, file_name in _epr_overlay_mod.DEFAULT_EPR_GROUPS[group_name]]
    seen: set[str] = set()
    for candidate in candidate_dirs:
        key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        if candidate.is_dir() and all((candidate / file_name).is_file() for file_name in required):
            return candidate
    raise FileNotFoundError(
        f"Could not find EPR {group_name} reference directory containing all required files: {', '.join(required)}"
    )
