"""Shared processed-table alignment, interpolation, and candidate file helpers."""
from __future__ import annotations

import math
import re
from pathlib import Path

from src.core.template_product_common import TargetPairing
from src.core.template_product_tables import interpolate_sorted_grid
from src.processors.base import safe_name

from . import models as _models_mod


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


def _template_explicit_tabular_files(
    pairing: TargetPairing,
    *,
    missing_message: str,
    product_label: str,
) -> list[Path]:
    paths = _template_unique_paths(list(pairing.data_paths))
    if not paths:
        raise ValueError(missing_message)
    for path in paths:
        if not path.is_file() or path.suffix.casefold() not in {".txt", ".csv"}:
            raise ValueError(f"{product_label} explicit pairing contains an invalid source file: {path}")
    return paths


def _template_explicit_raman_files(pairing: TargetPairing) -> list[Path]:
    """Return only explicitly paired Raman text exports, in supplied order."""
    return _template_explicit_tabular_files(
        pairing,
        missing_message="Raman style construction requires at least one explicitly paired source file.",
        product_label="Raman",
    )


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
    return _template_explicit_tabular_files(
        pairing,
        missing_message="PL adaptive style mode requires at least one explicitly paired source file.",
        product_label="PL",
    )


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
    return _template_explicit_tabular_files(
        pairing,
        missing_message="Photocurrent adaptive style mode requires at least one explicitly paired source file.",
        product_label="Photocurrent",
    )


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
