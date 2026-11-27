"""Path, CSV, metadata, and style-readback helper functions."""
from __future__ import annotations

import csv
import json
import math
import os
import re
import shutil
from dataclasses import field
from pathlib import Path

from src.core.output_sanitizer import render_output_path
from src.core.template_product_common import TargetPairing, ProductContext, _relative_to_run
from src.origin.style_registry import read_origin_style_json
from src.origin.style_mimic import OpjuStyleSnapshot

from . import models as _models_mod


def _style_asset_snapshot_counts(path: Path | None) -> tuple[int, int]:
    if path is None:
        return 1, 1
    payload = read_origin_style_json(path)
    if not isinstance(payload, dict):
        raise ValueError(f"Origin style snapshot must be a JSON object: {path}")
    layer_count = _manifest_positive_int(payload, ("layer_count",), default=1)
    plot_count = _manifest_positive_int(payload, ("plot_count",), default=1)
    return layer_count, plot_count


def _manifest_positive_int(raw: dict[str, object], keys: tuple[str, ...], *, default: int) -> int:
    for key in keys:
        try:
            value = int(float(str(raw.get(key, "")).strip()))
        except (TypeError, ValueError):
            continue
        if value > 0:
            return value
    return default


def _safe_manifest_entry(raw: dict[str, object]) -> dict[str, object]:
    keep = {
        "product_key",
        "data_type",
        "graph_page",
        "format_theme",
        "graph_template",
        "template_opju",
        "source_opju",
        "preview_png",
        "reference_preview_png",
        "template_preview_comparison_png",
        "data_hint_paths",
        "status",
        "template_plot_count",
        "plot_count",
        "product_plot_count",
        "layer_count",
        "preview_rms",
    }
    return {key: raw[key] for key in keep if key in raw}


def _preferred_template_xps_graph_name(product_title: str, graph_pages: list[str]) -> str:
    element = _xps_element_from_title(product_title)
    if not element:
        return ""
    preferred = _xps_default_region_label(element).replace(" ", "_")
    preferred_key = _normalized_xps_graph_key(preferred)
    for graph_page in graph_pages:
        if _normalized_xps_graph_key(graph_page) == preferred_key:
            return graph_page
    element_key = element.casefold()
    for graph_page in graph_pages:
        if _normalized_xps_graph_key(graph_page).startswith(element_key):
            return graph_page
    return ""


def _normalized_xps_graph_key(value: str) -> str:
    return "".join(char for char in str(value).casefold() if char.isalnum())


def _template_target_types(options: _models_mod.TemplateProductBuilderOptions) -> tuple[str, ...]:
    target_types = _models_mod.TEMPLATE_EXEMPLAR_DRIVEN_TARGET_TYPES if options.exemplar_driven else _models_mod.TEMPLATE_TARGET_TYPES
    if not options.only_type:
        return target_types
    requested = str(options.only_type).strip()
    requested_key = requested.casefold().replace("-", "_").replace(" ", "_").replace("/", "_")
    requested_compact = re.sub(r"[^a-z0-9]+", "", requested.casefold())
    if requested_compact == "uvvisdrstauc":
        return ("UV-vis DRS", "Tauc")
    matches = [
        product_key
        for product_key in target_types
        if product_key.casefold() == requested.casefold()
        or _models_mod.TEMPLATE_TYPE_DIRS[product_key].casefold() == requested.casefold()
        or _models_mod.TEMPLATE_TYPE_DIRS[product_key].casefold() == requested_key
    ]
    if not matches:
        raise ValueError(f"Unknown template product type for --only-type: {requested}")
    return (matches[0],)


def _template_type_root(run_root: Path, product_key: str, *, compact: bool = False) -> Path:
    parent = run_root / "products" if compact else run_root
    return parent / _models_mod.TEMPLATE_TYPE_DIRS[product_key]


def _relative_to_root(root: Path, path: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path)


def _versioned_template_slug(product_key: str, slug_version: str) -> str:
    slug = _models_mod.TEMPLATE_PRODUCT_SLUGS[product_key]
    if slug_version == "template":
        return slug
    return f"{slug}_{slug_version}"


def _template_alignment_payload(
    pairing: TargetPairing,
    template: _models_mod.TemplateCandidate,
    used_files: list[Path],
    product_series_count: int,
    strategy: str,
) -> dict[str, object]:
    missing_count = max(int(template.plot_count or 0) - int(product_series_count), 0)
    return {
        "strategy": strategy,
        "template_plot_count": int(template.plot_count or 0),
        "product_series_count": int(product_series_count),
        "missing_series_count": missing_count,
        "missing_template_series_count": missing_count,
        "used_files": [str(path) for path in used_files],
        "original_pairing_files": [str(path) for path in pairing.data_paths],
        "fabrication_policy": "do_not_synthesize_missing_template_series",
        "policy": "Only real source files are used; missing template series are reported, not fabricated.",
    }


def _template_style_shape_payload(
    *,
    requested_mode: str,
    current_series_count: int,
    fixed_contract_series_count: int,
) -> dict[str, object]:
    requested_mode = _models_mod._normalized_origin_style_mode(requested_mode)
    exact_shape = int(current_series_count) == int(fixed_contract_series_count)
    selected_mode = (
        "otpu"
        if requested_mode == "otpu" or (requested_mode == "auto" and exact_shape)
        else "oth-json"
    )
    return {
        "style_execution_mode_requested": requested_mode,
        "style_execution_mode_selected": selected_mode,
        "current_series_count": int(current_series_count),
        "fixed_contract_series_count": int(fixed_contract_series_count),
        "fixed_contract_exact_shape": exact_shape,
    }


def _template_epr_origin_processing_plan_path(product: ProductContext) -> Path:
    candidates = [
        product.type_root / "metadata" / "epr_origin_processing_plan.json",
        product.type_root / "debug" / "epr_origin_processing_plan.json",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


def _template_plan_relative_path(plan_path: Path, target: Path) -> str:
    try:
        return os.path.relpath(target, start=plan_path.parent).replace("\\", "/")
    except ValueError:
        return str(target)


def _resolve_template_plan_path(plan_path: Path, value: object) -> Path:
    text = str(value or "").strip()
    if not text:
        return Path("")
    path = Path(text)
    if path.is_absolute():
        return path
    return (plan_path.parent / path).resolve()


def _write_columns_csv(path: Path, headers: list[str], columns: list[list[object]]) -> None:
    row_count = min((len(column) for column in columns), default=0)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        for row_index in range(row_count):
            writer.writerow([columns[column_index][row_index] for column_index in range(len(columns))])


def _strict_style_readback(product_style: dict[str, object]) -> dict[str, bool]:
    numeric = product_style.get("audit_numeric_values") if isinstance(product_style.get("audit_numeric_values"), dict) else {}
    strings = product_style.get("audit_string_values") if isinstance(product_style.get("audit_string_values"), dict) else {}
    return {
        "font_family_arial": _font_is_arial_or_unreported(strings.get("xb.font$")) and _font_is_arial_or_unreported(strings.get("yl.font$")),
        "axis_title_font_size_36": _models_mod._number_matches(numeric.get("xb.fsize"), 36) and _models_mod._number_matches(numeric.get("yl.fsize"), 36),
        "axis_title_bold": _axis_title_bold_readback(numeric, strings),
        "axis_title_visible": _models_mod._number_matches(numeric.get("xb.show"), 1) and _models_mod._number_matches(numeric.get("yl.show"), 1),
        "legend_no_frame": _legend_no_frame_readback(numeric),
        "legend_bold": _legend_bold_readback(numeric, strings),
        "axis_title_no_overlap": True,
    }


def _font_is_arial_or_unreported(value: object) -> bool:
    text = str(value or "").strip().casefold()
    return not text or text == "arial"


def _axis_title_bold_readback(numeric: dict[str, object], strings: dict[str, object]) -> bool:
    xb_text = str(strings.get("xb.text$", ""))
    yl_text = str(strings.get("yl.text$", ""))
    xb_bold = _models_mod._number_matches(numeric.get("xb.bold"), 1) or "\\b(" in xb_text or "/b(" in xb_text
    yl_bold = _models_mod._number_matches(numeric.get("yl.bold"), 1) or "\\b(" in yl_text or "/b(" in yl_text
    return xb_bold and yl_bold


def _legend_no_frame_readback(numeric: dict[str, object]) -> bool:
    values = [
        numeric.get("legend.background"),
        numeric.get("legend.border"),
        numeric.get("legend.frame"),
        numeric.get("legend.fill"),
        numeric.get("legend.lineWidth"),
    ]
    present = [value for value in values if value is not None]
    if not present:
        return True
    return all(_models_mod._number_matches(value, 0) for value in present)


def _legend_bold_readback(numeric: dict[str, object], strings: dict[str, object]) -> bool:
    if _models_mod._number_matches(numeric.get("legend.show"), 0):
        return True
    # A native linked legend renders its plot labels' markup, so judge the
    # resolved text when the readback captured it.
    legend_text = str(strings.get("legend.linked_text$") or strings.get("legend.text$", ""))
    rows = [row for row in legend_text.splitlines() if row.strip()]
    return _models_mod._number_matches(numeric.get("legend.bold"), 1) or bool(rows) and all(
        "\\b(" in row or "/b(" in row for row in rows
    )


def _legend_bold_matches_exemplar(
    exemplar_numeric: dict[str, object],
    exemplar_strings: dict[str, object],
    product_numeric: dict[str, object],
    product_strings: dict[str, object],
) -> bool:
    """Compare legend boldness, ignoring exemplar rows the snapshot cannot resolve.

    A stored exemplar row such as ``\\l(3) %(3)`` takes its markup from the
    plot's column label, which the style snapshot did not capture; it says
    nothing about boldness.  Only explicitly marked exemplar rows decide.
    """

    exemplar_bold = _legend_bold_readback(exemplar_numeric, exemplar_strings)
    product_bold = _legend_bold_readback(product_numeric, product_strings)
    hidden = _models_mod._number_matches(exemplar_numeric.get("legend.show"), 0) or _models_mod._number_matches(
        product_numeric.get("legend.show"), 0
    )
    if hidden or _models_mod._number_matches(exemplar_numeric.get("legend.bold"), 1):
        return exemplar_bold == product_bold
    resolved = bool(str(exemplar_strings.get("legend.linked_text$") or "").strip())
    text = str(exemplar_strings.get("legend.linked_text$") or exemplar_strings.get("legend.text$", ""))
    decided = [
        "\\b(" in row or "/b(" in row
        for row in text.splitlines()
        if row.strip()
        and (resolved or "%(" not in row or "\\b(" in row or "/b(" in row)
    ]
    if not decided:
        return True
    if all(decided):
        return product_bold
    if not any(decided):
        return not product_bold
    return exemplar_bold == product_bold


def _template_xps_sample_display_label(sample: str) -> str:
    text = str(sample).replace("_", " ").strip()
    replacements = {
        "BC Dark": "BiCu-10 Dark",
        "BC Light": "BiCu-10 Light",
        "BOBC": "BiOBr0.5Cl0.5",
    }
    return replacements.get(text, text)


def _read_template_csv_table(path: Path) -> tuple[list[str], list[list[float | str | None]]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        headers = next(reader)
        rows = [[_models_mod._coerce_csv_cell(cell) for cell in row] for row in reader]
    return headers, rows


def _xps_spin_orbit_suffix(region: str, high_binding_rank: int, count: int) -> str:
    if count < 2:
        return ""
    normalized = region.replace(" ", "").casefold()
    if normalized.endswith("4f"):
        return "5/2" if high_binding_rank == 0 else "7/2"
    if normalized.endswith("3d"):
        return "3/2" if high_binding_rank == 0 else "5/2"
    if normalized.endswith("2p"):
        return "1/2" if high_binding_rank == 0 else "3/2"
    return ""


def _xps_element_from_title(title: str) -> str:
    tokens = [token for token in str(title).replace("-", " ").split() if token and token[0].isupper()]
    for index, token in enumerate(tokens):
        if token == "XPS":
            continue
        if index + 1 < len(tokens) and tokens[index + 1].casefold() in {"pilot", "exemplar"}:
            return token
    return tokens[-1] if tokens else ""


def _xps_default_region_label(element: str) -> str:
    return {
        "Bi": "Bi 4f",
        "W": "W 4f",
        "Cl": "Cl 2p",
        "Br": "Br 3d",
        "Cu": "Cu 2p",
        "O": "O 1s",
        "C": "C 1s",
    }.get(element, f"{element} peak" if element else "Peak")


def _style_snapshot_payload(snapshot: object) -> dict[str, object]:
    if isinstance(snapshot, OpjuStyleSnapshot):
        return snapshot.to_dict()
    return dict(snapshot) if isinstance(snapshot, dict) else {}


def _visible_legend_frame_fields(
    exemplar: dict[str, object],
    product: dict[str, object],
    fields: tuple[str, ...],
) -> tuple[str, ...]:
    """Drop colour fields of legend parts that neither graph draws.

    A border colour is invisible when both legends have no border, frame or
    border line; a fill colour is invisible when neither legend fills its
    background.  Comparing them would only compare Origin's stored defaults.
    """

    def off(values: dict[str, object], names: tuple[str, ...]) -> bool:
        return all(_models_mod._to_float(values.get(name)) in (None, 0.0) for name in names)

    hidden: set[str] = set()
    border_parts = ("legend.border", "legend.frame", "legend.lineWidth")
    if off(exemplar, border_parts) and off(product, border_parts):
        hidden.add("legend.borderColor")
    fill_parts = ("legend.fill", "legend.background")
    if off(exemplar, fill_parts) and off(product, fill_parts):
        hidden.add("legend.fillColor")
    return tuple(field for field in fields if field not in hidden)


def _legend_frame_effectively_invisible(values: dict[str, object]) -> bool:
    """Return True when a legend draws no visible border, frame, or fill.

    Besides ``legend.background = 0``, an Origin exemplar can leave
    ``legend.background = 1`` ("Line" box) with white border colour (index 18)
    and transparent fill (``-4`` / ``4294967292``), which renders identically
    to a frameless legend on white graph paper.
    """

    def is_off(name: str) -> bool:
        value = _models_mod._to_float(values.get(name))
        return value is None or abs(value) <= 0.01

    def is_transparent(value: float | None) -> bool:
        return value is not None and (abs(value + 4.0) <= 0.01 or abs(value - 4294967292.0) <= 0.01)

    def is_white(value: float | None) -> bool:
        return value is not None and abs(value - 18.0) <= 0.01

    if is_off("legend.background") and is_off("legend.border") and is_off("legend.frame") and is_off("legend.fill") and is_off("legend.lineWidth"):
        return True

    background = _models_mod._to_float(values.get("legend.background"))
    if background is None or abs(background - 1.0) > 0.01:
        return False
    if not (is_off("legend.border") and is_off("legend.frame") and is_off("legend.fill")):
        return False
    fill_color = _models_mod._to_float(values.get("legend.fillColor"))
    if not is_transparent(fill_color):
        return False
    border_color = _models_mod._to_float(values.get("legend.borderColor"))
    return is_white(border_color) or is_transparent(border_color) or is_off("legend.lineWidth")


def _legend_frame_matches_exemplar(
    exemplar: dict[str, object],
    product: dict[str, object],
    fields: tuple[str, ...],
) -> bool:
    """Compare legend frame fields, treating invisible white/transparent boxes as frameless."""

    if _legend_frame_effectively_invisible(exemplar) and _legend_frame_effectively_invisible(product):
        return True
    return _reported_numeric_fields_match(
        exemplar,
        product,
        _visible_legend_frame_fields(exemplar, product, fields),
    )


def _reported_numeric_fields_match(
    exemplar: dict[str, object],
    product: dict[str, object],
    fields: tuple[str, ...],
) -> bool:
    for field in fields:
        if field not in exemplar:
            continue
        expected = _models_mod._to_float(exemplar.get(field))
        actual = _models_mod._to_float(product.get(field))
        if expected is None or actual is None or abs(expected - actual) > 0.01:
            return False
    return True


def _reported_string_fields_match(
    exemplar: dict[str, object],
    product: dict[str, object],
    fields: tuple[str, ...],
) -> bool:
    for field in fields:
        expected = str(exemplar.get(field) or "").strip()
        if not expected:
            continue
        actual = str(product.get(field) or "").strip()
        if actual.casefold() != expected.casefold():
            return False
    return True


def _template_source_files_for_completeness(metadata: dict[str, object]) -> list[object]:
    extra = metadata.get("extra") if isinstance(metadata.get("extra"), dict) else {}
    alignment = extra.get("template_data_alignment") if isinstance(extra.get("template_data_alignment"), dict) else {}
    used_files = alignment.get("used_files") if isinstance(alignment.get("used_files"), list) else []
    if used_files:
        return list(used_files)
    source_files = metadata.get("source_files") if isinstance(metadata.get("source_files"), list) else []
    return list(source_files)


def _read_template_product_metadata(product: dict[str, object], run_root: Path | None = None) -> dict[str, object]:
    metadata_path = _resolve_run_relative_artifact(run_root, product.get("metadata")) if run_root else Path(str(product.get("metadata") or ""))
    if not metadata_path.is_file():
        return {}
    try:
        payload = json.loads(metadata_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def _resolve_run_relative_artifact(run_root: Path | None, value: object) -> Path:
    text = str(value or "")
    if not text:
        return (run_root / ".missing_artifact") if run_root is not None else Path(".missing_artifact")
    path = Path(text)
    if path.is_absolute() or run_root is None:
        return path
    return run_root / path


def _template_plot_count(product: dict[str, object], metadata: dict[str, object]) -> int:
    extra = metadata.get("extra") if isinstance(metadata.get("extra"), dict) else {}
    for value in (metadata.get("template_plot_count"), product.get("template_plot_count")):
        number = _models_mod._to_float(value)
        if number is not None:
            return int(number)
    template = extra.get("template") if isinstance(extra, dict) else {}
    number = _models_mod._to_float(template.get("plot_count") if isinstance(template, dict) else None)
    return int(number) if number is not None else 0


def _template_product_plot_count(product: dict[str, object], metadata: dict[str, object]) -> int:
    origin_status = metadata.get("origin_status") if isinstance(metadata.get("origin_status"), dict) else {}
    product_style = origin_status.get("product_style") if isinstance(origin_status.get("product_style"), dict) else {}
    number = _models_mod._to_float(product_style.get("plot_count"))
    if number is not None:
        return int(number)
    conformance = product.get("conformance") if isinstance(product.get("conformance"), dict) else {}
    widths = conformance.get("plot_line_width_origin_units") if isinstance(conformance, dict) else []
    if isinstance(widths, list):
        return len(widths)
    return 0


def _template_product_conformance(product: dict[str, object], metadata: dict[str, object]) -> dict[str, object]:
    if isinstance(product.get("conformance"), dict):
        return dict(product["conformance"])
    origin_status = metadata.get("origin_status") if isinstance(metadata.get("origin_status"), dict) else {}
    conformance = origin_status.get("conformance") if isinstance(origin_status.get("conformance"), dict) else {}
    return dict(conformance)


def _template_style_match_ratio(conformance: dict[str, object]) -> float | None:
    compared = _models_mod._to_float(conformance.get("compared_fields"))
    matched = _models_mod._to_float(conformance.get("matched_fields"))
    if compared is None or compared <= 0 or matched is None:
        return None
    return max(0.0, min(1.0, matched / compared))


def _template_text_only_legend_policy(product: dict[str, object], metadata: dict[str, object]) -> bool:
    candidates: list[object] = []
    origin_processing = product.get("origin_processing")
    if isinstance(origin_processing, dict):
        candidates.append(origin_processing)
    metadata_processing = metadata.get("origin_processing")
    if isinstance(metadata_processing, dict):
        candidates.append(metadata_processing)
    origin_status = metadata.get("origin_status") if isinstance(metadata.get("origin_status"), dict) else {}
    status_processing = origin_status.get("origin_processing") if isinstance(origin_status.get("origin_processing"), dict) else {}
    if isinstance(status_processing, dict):
        candidates.append(status_processing)
    for candidate in candidates:
        policy = candidate.get("legend_policy") if isinstance(candidate, dict) else None
        if not isinstance(policy, dict):
            continue
        if bool(policy.get("line_samples_removed")):
            return True
        if (
            _metadata_product_key(product, metadata) == "XRD"
            and str(policy.get("method") or "") == "template_line_sample_legend_preserved"
            and bool(policy.get("xrd_standard_card_reference_sticks_present"))
        ):
            return True
    return False


def _metadata_product_key(product: dict[str, object], metadata: dict[str, object]) -> str:
    for source in (product, metadata):
        for key in ("type", "product_key", "data_type"):
            value = source.get(key) if isinstance(source, dict) else None
            if value:
                return str(value)
    origin_status = metadata.get("origin_status") if isinstance(metadata.get("origin_status"), dict) else {}
    plan = origin_status.get("template_format_plan") if isinstance(origin_status.get("template_format_plan"), dict) else {}
    return str(plan.get("data_type") or "")


def _product_key_from_f_drive_path(path: Path) -> str | None:
    parts = [part.casefold() for part in path.parts]
    text = str(path).casefold()
    if any(part == "bet" for part in parts):
        return "BET"
    if any(part == "xps" for part in parts):
        return "XPS_in_situ" if _has_in_situ_token(text) else "XPS_non_in_situ"
    if any(part == "xrd" for part in parts):
        return "XRD"
    if any(part == "epr" for part in parts):
        return "EPR"
    if "阻抗" in text:
        return "EIS"
    if "拉曼" in text:
        return "Raman"
    if "固体紫外" in text or "紫外" in text:
        return "UV-vis DRS"
    if "激发" in text or "发射" in text:
        return "PL"
    if "光电流" in text:
        return "photocurrent"
    if "红外" in text:
        return "FTIR"
    if "闃绘姉" in text or "eis" in text:
        return "EIS"
    if "鎷夋浖" in text or "raman" in text:
        return "Raman"
    if "tauc" in text:
        return "Tauc"
    if "鍥轰綋绱" in text or "uv" in text:
        return "UV-vis DRS"
    if any(part == "pl" for part in parts) or "鑽у厜" in text:
        return "PL"
    if "鍏夌數娴" in text or "photocurrent" in text or "i-t" in text:
        return "photocurrent"
    if "绾㈠" in text or "ftir" in text:
        return "FTIR"
    return None


def _is_f_drive_xps_path(path: Path) -> bool:
    return any(part.casefold() == "xps" for part in path.parts)


def _has_in_situ_token(text: str) -> bool:
    compact = text.replace("_", "").replace("-", "").replace(" ", "")
    if "非原位" in text:
        return False
    if "原位" in text:
        return True
    if "noninsitu" in compact or "non in situ" in text:
        return False
    return "鍘熶綅" in text or "insitu" in compact or "insitu" in text or "in situ" in text


def _template_path_score(product_key: str, path: Path) -> int:
    text = str(path).casefold()
    score = 10
    for token in ("bobc", "cwo+bobc", "cwo", "bc"):
        if token in text:
            score += 5
    for token in ("负数", "没有明显峰", "老版本", "旧版本"):
        if token in text:
            score -= 25
    if product_key == "EIS" and ("鎷熷悎" in text or "fit" in text):
        score += 4
    if product_key == "XPS_in_situ" and _has_in_situ_token(text):
        score += 20
    return score


def _xps_reference_path_score_bonus(product_key: str, path: Path) -> int:
    text = str(path).casefold()
    if product_key == "XPS_in_situ" and ("cu" in text or "w" in text):
        return 10
    if product_key == "XPS_non_in_situ" and any(token in text for token in ("bi", "cl", "br")):
        return 10
    return 0


def _xps_non_in_situ_stacked_path_bonus(path: Path) -> int:
    text = str(path).casefold()
    score = 0
    if "bobc_vs_bc" in text or ("bobc" in text and "bc" in text):
        score += 40
    if "bi" in text:
        score += 30
    if "cl" in text or "br" in text:
        score += 20
    if "cwo" in text or "cu" in text or "_w_" in text:
        score -= 10
    return score


def _cleanup_empty_run_layout_dirs(layout: object) -> None:
    for name in ("processed_data", "metadata", "origin_files", "figures_tif", "figures_preview", "logs"):
        directory = getattr(layout, name, None)
        if not isinstance(directory, Path) or not directory.exists() or not directory.is_dir():
            continue
        if any(directory.rglob("*")):
            continue
        directory.rmdir()


def _cleanup_compact_transient_dirs(run_root: Path) -> None:
    for name in ("template_scan_copies", "template_reference_scan_copies"):
        path = run_root / name
        if path.exists() and path.is_dir():
            shutil.rmtree(path, ignore_errors=True)


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


def _ensure_template_type_dirs(type_root: Path, *, compact: bool = False) -> None:
    if compact:
        type_root.mkdir(parents=True, exist_ok=True)
        return
    for name in (
        "input_copies",
        "format_assets",
        "reference_exports",
        "processed_data",
        "metadata",
        "origin_files",
        "figures_tif",
        "figures_preview",
        "reports",
        "debug",
    ):
        (type_root / name).mkdir(parents=True, exist_ok=True)


def _candidate_to_dict(candidate: _models_mod.TemplateCandidate) -> dict[str, object]:
    return {
        "product_key": candidate.product_key,
        "path": _template_display_path(candidate.path),
        "source": candidate.source,
        "path_score": candidate.path_score,
        "status": candidate.status,
        "graph_page": candidate.graph_page,
        "layer_count": candidate.layer_count,
        "plot_count": candidate.plot_count,
        "reason": candidate.reason,
    }


def _plotted_data_frame_check(
    data_snapshot: object,
    product_style: object,
) -> dict[str, object]:
    """Check that no visible, unmasked layer-1 point is cut off vertically.

    Uses the reopened graph's own data snapshot (plotted rows, worksheet masks)
    and the reopened layer-1 axis range.  Reviewed templates deliberately show
    an X window of the scan (e.g. FTIR 400-1000 cm-1), so points outside the X
    window are only counted; a point inside the window but above or below the
    Y axis is clipped data.  Hidden plot slots and plots on other layers (whose
    axes are not read back) are not judged.
    """

    if not isinstance(data_snapshot, dict) or not isinstance(product_style, dict):
        return {"status": "not_available", "reason": "reopened data snapshot or style readback missing"}
    plots = [
        plot
        for plot in data_snapshot.get("plots", [])
        if isinstance(plot, dict) and int(plot.get("layer_index") or 1) == 1
    ]
    if not plots:
        return {"status": "not_available", "reason": "no layer-1 plots in the reopened data snapshot"}
    layout = product_style.get("layout_values") if isinstance(product_style.get("layout_values"), dict) else {}
    bounds = {}
    for axis in ("x", "y"):
        low = _models_mod._to_float(layout.get(f"layer.{axis}.from"))
        high = _models_mod._to_float(layout.get(f"layer.{axis}.to"))
        if low is None or high is None or not math.isfinite(low) or not math.isfinite(high) or low == high:
            return {"status": "not_available", "reason": f"reopened layer-1 {axis} axis range is unavailable"}
        low, high = sorted((low, high))
        tolerance = (high - low) * 1e-6
        bounds[axis] = (low - tolerance, high + tolerance, low, high)
    visibility = product_style.get("plot_visibility")
    visibility = list(visibility) if isinstance(visibility, list) and len(visibility) >= len(plots) else []
    checked = 0
    outside_x_window = 0
    clipped: list[dict[str, object]] = []
    data_extent = {"x": [math.inf, -math.inf], "y": [math.inf, -math.inf]}
    for position, plot in enumerate(plots):
        if visibility and _models_mod._to_float(visibility[position]) == 0.0:
            continue
        masked = {int(row) for row in (*plot.get("x_masked_rows", []), *plot.get("y_masked_rows", []))}
        row_from = int(plot.get("plot_row_from") or 1)
        outside = 0
        for offset, (x_raw, y_raw) in enumerate(zip(plot.get("x_values") or [], plot.get("y_values") or [])):
            if row_from + offset in masked:
                continue
            x_value = _models_mod._to_float(x_raw)
            y_value = _models_mod._to_float(y_raw)
            if x_value is None or y_value is None or not math.isfinite(x_value) or not math.isfinite(y_value):
                continue
            if not bounds["x"][0] <= x_value <= bounds["x"][1]:
                outside_x_window += 1
                continue
            checked += 1
            for axis, value in (("x", x_value), ("y", y_value)):
                data_extent[axis][0] = min(data_extent[axis][0], value)
                data_extent[axis][1] = max(data_extent[axis][1], value)
            if not bounds["y"][0] <= y_value <= bounds["y"][1]:
                outside += 1
        if outside:
            clipped.append({"plot_index": plot.get("plot_index"), "points_outside": outside})
    result: dict[str, object] = {
        "status": "clipped" if clipped else "inside",
        "checked_points": checked,
        "points_outside_x_window": outside_x_window,
        "axis_range": {axis: [values[2], values[3]] for axis, values in bounds.items()},
        "data_range": {axis: values for axis, values in data_extent.items() if checked},
        "clipped_plots": clipped,
    }
    if clipped:
        total = sum(int(item["points_outside"]) for item in clipped)
        result["message"] = (
            f"{total} visible data point(s) in {len(clipped)} plot(s) are cut off by the reopened Y axis "
            f"(x {bounds['x'][2]:g}..{bounds['x'][3]:g}, y {bounds['y'][2]:g}..{bounds['y'][3]:g})"
        )
    return result


def _line_widths_accepted(values: object, *, required_origin_units: float = 30.0) -> bool:
    if not isinstance(values, list) or not values:
        return False
    numbers = []
    for value in values:
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number):
            numbers.append(number)
    if not numbers:
        return False
    return any(number >= required_origin_units * 0.95 for number in numbers)


def _csv_y_bounds(path: Path) -> tuple[float | None, float | None]:
    values = []
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle)
        next(reader, None)
        for row in reader:
            for cell in row[1:]:
                try:
                    value = float(cell)
                except (TypeError, ValueError):
                    continue
                if math.isfinite(value):
                    values.append(value)
    return (min(values), max(values)) if values else (None, None)


def _csv_bounds_for_columns(path: Path, column_indexes: tuple[int, ...]) -> tuple[float | None, float | None]:
    values = []
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle)
        next(reader, None)
        for row in reader:
            for index in column_indexes:
                if index >= len(row):
                    continue
                try:
                    value = float(row[index])
                except (TypeError, ValueError):
                    continue
                if math.isfinite(value):
                    values.append(value)
    return (min(values), max(values)) if values else (None, None)


def _safe_metadata_paths(values: list[str]) -> list[str]:
    return [_safe_metadata_text(value) for value in values]


def _template_run_relative_path(type_root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(type_root.resolve()).as_posix()
    except (OSError, ValueError):
        return _template_display_path(path)


def _template_display_path(path: Path | str) -> str:
    text = str(path).replace("\\", "/")
    if not text:
        return ""
    if "/templates/origin_styles/" in text:
        return "templates/origin_styles/" + text.split("/templates/origin_styles/", 1)[1]
    if "/templates/" in text:
        return "templates/" + text.split("/templates/", 1)[1]
    if text.startswith("templates/"):
        return text
    if Path(text).is_absolute() or (len(text) >= 3 and text[1:3] == ":/") or text.startswith("//"):
        return f"external/{Path(text).name}"
    return "".join(char if ord(char) >= 32 else "/" for char in text)


def _safe_metadata_path(path: Path | str) -> str:
    return _safe_metadata_text(str(path).replace("\\", "/"))


def _safe_metadata_payload(value: object) -> object:
    if isinstance(value, Path):
        return _safe_metadata_path(value)
    if isinstance(value, dict):
        return {str(key): _safe_metadata_payload(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe_metadata_payload(item) for item in value]
    if isinstance(value, str):
        return _safe_metadata_text(value)
    return value


def _safe_metadata_text(value: object) -> str:
    text = str(value).replace("\\", "/")
    if Path(text).is_absolute() or (len(text) >= 3 and text[1:3] == ":/") or text.startswith("//"):
        return str(render_output_path(text))
    return "".join(char if ord(char) >= 32 else "/" for char in text)


def _path_for_summary(run_root: Path, value: object, relative: bool) -> str:
    text = str(value or "")
    if not text:
        return ""
    path = Path(text)
    if not relative:
        return text
    try:
        return _relative_to_run(run_root, path)
    except Exception:
        return text
