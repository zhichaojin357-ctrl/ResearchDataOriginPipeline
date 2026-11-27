"""XRD multisource and explicit Jade reference card table builders."""
from __future__ import annotations

import math
from pathlib import Path

from src.core.plot_labels import XRD_X_AXIS_TITLE, XRD_Y_AXIS_TITLE
from src.core.template_product_common import TargetPairing, extract_xrd_raw_data_rows
from src.core.remaining_template_products import _coerced_xy_rows
from src.core.xrd_no_card_overlay import xrd_no_card_offset_for_index
from src.core import xrd_jade as _xrd_jade_mod
from src.core.xrd_jade import DEFAULT_DATABASE_STEM

from . import models as _models_mod
from . import helpers as _helpers_mod

from . import tables_common as _tables_common_mod


def _build_template_xrd_multisource_table(pairing: TargetPairing, template: _models_mod.TemplateCandidate) -> dict[str, object] | None:
    # A reviewed pairing is the complete XRD source authorization.  Do not scan
    # its directory (or a template directory) to fill a template's plot count:
    # doing so silently changes the selected experiment.  A fixed-cardinality
    # template with fewer explicitly selected samples is handled by the
    # existing adaptive route, not by adding sibling files here.
    candidates = _tables_common_mod._template_unique_paths(list(pairing.data_paths))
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
        series.append((_tables_common_mod._template_xy_series_label(pairing.product_key, path), rows))
        used_files.append(path)
    if len(series) < 1:
        return None
    pairing_labels = (
        _tables_common_mod._template_pairing_display_labels(pairing, len(series), "XRD")
        if len(used_files) == len(candidates)
        else None
    )
    if pairing_labels is not None:
        series = [(label, values) for label, (_old, values) in zip(pairing_labels, series, strict=True)]
    reference_card_evidence: dict[str, object] = {}
    reference_card = _template_xrd_reference_stick_series(pairing, template, series[0][1], evidence=reference_card_evidence)
    if reference_card is not None:
        series.append(reference_card[0])
        used_files.append(reference_card[1])
    headers, rows = _tables_common_mod._template_same_x_overlay_table("two_theta_deg", series)
    rows = _template_xrd_normalized_offset_rows(headers, rows)
    legend_entries = (
        list(pairing_labels)
        if pairing_labels is not None
        else [
            _xrd_legend_label(label)
            for label, _values in series
            if not _models_mod.is_template_xrd_reference_stick_header(label)
        ]
    )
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
            return ((f"{_tables_common_mod._template_series_label_from_path(card)}_JCPDS_card_sticks", rows), card)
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
    roots = [
        *([pairing.reference_opju.parent] if pairing.reference_opju is not None else []),
        template.path.parent,
        *[path.parent for path in pairing.data_paths],
    ]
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
