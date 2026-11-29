"""FTIR binding contract and generic XY multisource table builders."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

from src.core.template_product_common import TargetPairing
from src.core.remaining_template_products import _coerced_xy_rows
from src.core import table_reader as _table_reader_mod
from src.origin import style_registry as _style_registry_mod
from src.origin.style_registry import read_origin_style_json
from src.processors.base import safe_name
from src.processors.calculations import mott_schottky_numeric

from . import models as _models_mod
from . import helpers as _helpers_mod

from . import tables_common as _tables_common_mod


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
        candidates = _tables_common_mod._template_explicit_raman_files(pairing)
    elif pairing.product_key == "photocurrent":
        if origin_style_mode == "otpu":
            candidates = _tables_common_mod._template_photocurrent_candidate_files(pairing, template, target_series)
        else:
            candidates = _tables_common_mod._template_explicit_photocurrent_files(pairing)
            explicit_sources = True
            if origin_style_mode == "auto" and len(candidates) == target_series:
                candidates.sort(key=_tables_common_mod._template_photocurrent_series_sort_key)
    elif pairing.product_key == "PL":
        explicit_sources = origin_style_mode != "otpu"
        candidates = (
            _tables_common_mod._template_pl_candidate_files(pairing, template, target_series)
            if origin_style_mode == "otpu"
            else _tables_common_mod._template_explicit_pl_files(pairing)
        )
    else:
        # Only compatibility routes that consume these candidates should scan.
        # Raman, PL and photocurrent select their sources above independently.
        candidates = _tables_common_mod._template_candidate_files(
            pairing,
            template,
            suffixes=_tables_common_mod._template_xy_suffixes(pairing.product_key),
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
        series.append((_tables_common_mod._template_xy_series_label(pairing.product_key, path), rows))
        used_files.append(path)
        preserve_variable_cardinality = pairing.product_key in {"Raman", "Mott-Schottky"} or (
            pairing.product_key in {"PL", "photocurrent"}
            and origin_style_mode != "otpu"
        )
        if not preserve_variable_cardinality and len(series) >= target_series:
            break
    if not series:
        return None
    x_header, y_suffix, labels = _tables_common_mod._template_xy_labels(pairing.product_key)
    labels = dict(labels)
    pairing_labels = (
        _tables_common_mod._template_pairing_display_labels(pairing, len(series), pairing.product_key)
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
        paired_names = _template_mott_pairing_names(pairing)
        labels["legend_entries"] = (
            _compact_shared_material_names([paired_names[path.resolve()] for path in used_files])
            if paired_names and all(path.resolve() in paired_names for path in used_files)
            else [
                _template_mott_schottky_legend_label(path, label)
                for (label, _values), path in zip(series, used_files, strict=True)
            ]
        )
    if pairing.product_key in {"Raman", "photocurrent"}:
        # Both reviewed products bind independent adjacent X/Y pairs.  Keep
        # each source's row order, repeated X values, and original sampling
        # grid; only pad shorter sources after their final supplied row.
        labels["legend_entries"] = [str(label).strip() for label, _values in series]
        headers, rows = _tables_common_mod._template_independent_xy_table(x_header, y_suffix, series)
        product_series_count = len(series)
    else:
        named_series = [
            (f"{label}_{y_suffix}", values)
            for label, values in series
        ]
        if pairing.product_key == "Mott-Schottky":
            headers, rows = _tables_common_mod._template_exact_shared_x_overlay_table(
                x_header,
                named_series,
            )
        else:
            headers, rows = _tables_common_mod._template_same_x_overlay_table(x_header, named_series)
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
    headers, rows = _tables_common_mod._template_independent_xy_table(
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
    _x_header, _y_suffix, labels = _tables_common_mod._template_xy_labels("FTIR")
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


def _template_mott_candidate_files(
    pairing: TargetPairing,
    candidates: list[Path],
    _target_series: int,
) -> list[Path]:
    preferred = [path for path in pairing.data_paths if path.is_file()]
    pool = preferred if preferred else _tables_common_mod._template_unique_paths(candidates)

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


def _template_mott_pairing_names(pairing: TargetPairing) -> dict[Path, str]:
    """The pairing's legend names keyed by their explicitly paired source file.

    Sources are re-ordered by frequency, so names follow their file, not their
    position.  Returns {} unless every paired file has one nonempty name.
    """
    raw = pairing.raw.get("legend_entries") if isinstance(pairing.raw, dict) else None
    paths = list(pairing.data_paths)
    if (
        not isinstance(raw, list)
        or not paths
        or len(raw) != len(paths)
        or any(not isinstance(name, str) or not name.strip() for name in raw)
    ):
        return {}
    return {path.resolve(): name.strip() for path, name in zip(paths, raw)}


MOTT_FULL_NAME_LEGEND_ROWS = 3


def _compact_shared_material_names(names: list[str]) -> list[str]:
    """Drop a material shared by every name once the legend outgrows the reviewed one.

    The reviewed Mott-Schottky legend shows three rows such as
    "1500Hz BiOBr0.5Cl0.5".  With more rows, a trailing part common to every
    name (the same material) is dropped, leaving the user's own distinguishing
    text ("1500Hz"), so the legend stays compact.  Names are kept whole when
    nothing is shared or the shortened names would not stay unique.
    """
    if len(names) <= MOTT_FULL_NAME_LEGEND_ROWS:
        return names
    token_lists = [name.split() for name in names]
    shared = 0
    while all(len(tokens) > shared + 1 for tokens in token_lists) and len(
        {tokens[-1 - shared] for tokens in token_lists}
    ) == 1:
        shared += 1
    if shared == 0:
        return names
    compact = [" ".join(tokens[:-shared]) for tokens in token_lists]
    if len({value.casefold() for value in compact}) != len(compact):
        return names
    return compact


def _template_mott_schottky_legend_label(path: Path, fallback: str) -> str:
    """Use only the selected source filename; never invent a material or frequency."""
    label = path.stem.replace("_", " ").strip()
    return label or str(fallback).replace("_", " ").strip()
