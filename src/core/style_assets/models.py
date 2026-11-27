"""Data models, manifest helpers, and path utilities for Origin style assets."""
from __future__ import annotations

import json
import hashlib
import math
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from src.core.file_utils import file_sha256
from src.origin.operations import safe_origin_name
from src.origin import style_registry as _style_registry_mod
from src.origin.style_registry import load_origin_style_manifest


DEFAULT_STYLE_ASSET_ROOT = Path("templates") / "origin_styles"

PLOT_STYLE_READBACK_OPTIONS = {
    "color": "-c",
    "line_color": "-cl",
    "line_width_origin_units": "-w",
    "line_width_pt": "-wp",
    "line_style": "-l",
    "symbol_shape": "-k",
    "symbol_size": "-z",
    # Keep these two legacy keys for compatibility with harvested snapshots.
    # They historically represented the first-pattern background and
    # foreground colours, not the Fill Area Under Curve enable/mode flags.
    "fill_area": "-pfb",
    "fill_color": "-pfc",
    "fill_enabled": "-pf",
    "fill_mode": "-pfv",
    "fill_above_color": "-pfb",
    "fill_below_color": "-p2fb",
    "fill_above_pattern_color": "-pfc",
    "fill_below_pattern_color": "-p2fc",
    "fill_above_pattern": "-pfp",
    "fill_below_pattern": "-p2fp",
    "fill_transparency": "-paaf",
    "border_color": "-pbc",
    "border_width": "-pbw",
}

PREVIEW_MANIFEST_FIELDS = {
    "preview_png",
    "reference_preview_png",
    "template_preview_comparison_png",
    "preview_rms",
}

DIRECT_TEMPLATE_CLEARABLE_FIELDS = PREVIEW_MANIFEST_FIELDS | {"graph_template"}


@dataclass(frozen=True)
class OriginStyleAssetExportItem:
    product_key: str
    data_type: str
    status: str
    graph_page: str
    origin_file: Path
    format_theme_path: Path
    graph_template_path: Path | None = None
    style_snapshot_path: Path | None = None
    data_snapshot_path: Path | None = None
    template_opju_path: Path | None = None
    preview_png: Path | None = None
    reference_preview_png: Path | None = None
    comparison_png: Path | None = None
    preview_rms: float | None = None
    source_mode: str = "run_harvest"
    style_source_product_key: str = ""
    style_source_theme_path: Path | None = None

    def manifest_entry(self, asset_root: Path) -> dict[str, object]:
        file_paths = {
            "format_theme": self.format_theme_path,
            "graph_template": self.graph_template_path,
            "style_snapshot": self.style_snapshot_path,
            "data_snapshot": self.data_snapshot_path,
            "template_opju": self.template_opju_path,
            "preview_png": self.preview_png,
            "reference_preview_png": self.reference_preview_png,
            "template_preview_comparison_png": self.comparison_png,
            "style_source_theme": self.style_source_theme_path,
        }
        readable_files = {
            field: path
            for field, path in file_paths.items()
            if path is not None and path.is_file()
        }
        primary = readable_files.get("format_theme") or readable_files.get("graph_template")
        layer_count, plot_count = _manifest_snapshot_counts(self.style_snapshot_path)
        entry = {
            "product_key": self.product_key,
            "data_type": self.data_type,
            "status": self.status,
            "graph_page": self.graph_page,
            "source_mode": self.source_mode,
            "format_theme": _relative_or_absolute(self.format_theme_path, asset_root),
            "graph_template": _relative_or_absolute(self.graph_template_path, asset_root)
            if self.graph_template_path
            else "",
            "style_snapshot": _relative_or_absolute(self.style_snapshot_path, asset_root)
            if self.style_snapshot_path
            else "",
            "data_snapshot": _relative_or_absolute(self.data_snapshot_path, asset_root)
            if self.data_snapshot_path
            else "",
            "template_opju": _relative_or_absolute(self.template_opju_path, asset_root)
            if self.template_opju_path
            else "",
            "preview_png": _relative_or_absolute(self.preview_png, asset_root) if self.preview_png else "",
            "reference_preview_png": _relative_or_absolute(self.reference_preview_png, asset_root) if self.reference_preview_png else "",
            "template_preview_comparison_png": _relative_or_absolute(self.comparison_png, asset_root) if self.comparison_png else "",
            "preview_rms": self.preview_rms,
            "style_source_product_key": self.style_source_product_key,
            "style_source_theme": _relative_or_absolute(self.style_source_theme_path, asset_root)
            if self.style_source_theme_path
            else "",
        }
        entry.update(
            {
                "asset_kind": primary.suffix.casefold().lstrip(".") if primary is not None else "",
                "sha256": file_sha256(primary) if primary is not None else "",
                "file_size_bytes": primary.stat().st_size if primary is not None else 0,
                "expected_layer_count": layer_count,
                "expected_plot_count": plot_count,
                "origin_version": "",
                "origin_build": "",
                "pipeline_git_commit": "",
                "harvested_at": datetime.now().isoformat(timespec="seconds"),
                "source_opju_hash": file_sha256(self.template_opju_path)
                if self.template_opju_path is not None and self.template_opju_path.is_file()
                else "",
                "exact_pixel_match": self.preview_rms == 0.0 if self.preview_rms is not None else None,
                "file_integrity": {
                    field: {
                        "kind": path.suffix.casefold().lstrip("."),
                        "sha256": file_sha256(path),
                        "size_bytes": path.stat().st_size,
                    }
                    for field, path in readable_files.items()
                },
            }
        )
        return entry


@dataclass(frozen=True)
class OriginStyleAssetExportPlan:
    project_root: Path
    run_root: Path
    asset_root: Path
    items: list[OriginStyleAssetExportItem]


@dataclass(frozen=True)
class OriginStyleAssetReplayItem:
    product_key: str
    data_type: str
    source_opju: Path
    graph_page: str
    comparison_mode: str = "reference_opju_comparison"
    graph_template_path: Path | None = None
    style_snapshot_path: Path | None = None
    binding_contract_path: Path | None = None
    style_source_product_key: str = ""
    style_source_theme_path: Path | None = None


@dataclass(frozen=True)
class OriginStyleAssetReplayPlan:
    project_root: Path
    output_dir: Path
    items: list[OriginStyleAssetReplayItem]


def _manifest_snapshot_counts(path: Path | None) -> tuple[int, int]:
    if path is None or not path.is_file():
        return 1, 1
    # An existing but unreadable snapshot must not be registered as a 1x1 graph.
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        layer_count = int(payload.get("layer_count") or 1) if isinstance(payload, dict) else 1
        plot_count = int(payload.get("plot_count") or 1) if isinstance(payload, dict) else 1
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        raise ValueError(f"Unreadable style snapshot {path}: {exc}") from exc
    return max(layer_count, 1), max(plot_count, 1)


def _load_template_plan_items(template_plan: Path) -> list[dict[str, object]]:
    loaded = json.loads(template_plan.read_text(encoding="utf-8"))
    raw_items = loaded.get("items") if isinstance(loaded, dict) else loaded
    if not isinstance(raw_items, list):
        raise ValueError("Template plan must be a JSON object with an items list or a JSON list.")
    return [dict(item) for item in raw_items if isinstance(item, dict)]


def _export_item_from_template_plan_row(
    project_root: Path,
    asset_root: Path,
    raw: dict[str, object],
) -> OriginStyleAssetExportItem:
    product_key = str(raw.get("product_key") or raw.get("data_type") or "").strip()
    source_text = str(raw.get("source_opju") or raw.get("template_opju") or "").strip()
    graph_page = str(raw.get("graph_page") or "").strip()
    if not product_key or not source_text or not graph_page:
        raise ValueError(f"Template plan item is missing product_key/source_opju/graph_page: {raw}")
    source = Path(source_text)
    if not source.is_absolute():
        source = project_root / source
    style_source_product_key = str(raw.get("style_source_product_key") or "").strip()
    style_source_theme_path = _style_source_theme_from_plan(project_root, raw, style_source_product_key)
    slug = safe_origin_name(product_key, "Style")
    return OriginStyleAssetExportItem(
        product_key=product_key,
        data_type=str(raw.get("data_type") or product_key),
        status=str(raw.get("status") or "accepted"),
        graph_page=graph_page,
        origin_file=source,
        format_theme_path=asset_root / "format_themes" / f"{slug}.oth",
        graph_template_path=asset_root / "graph_templates" / f"{slug}.otpu",
        style_snapshot_path=asset_root / "snapshots" / f"{slug}.json",
        data_snapshot_path=asset_root / "data_snapshots" / f"{slug}.json",
        template_opju_path=asset_root / "reference_opju" / f"{slug}.opju",
        source_mode=str(raw.get("source_mode") or "direct_template_opju"),
        style_source_product_key=style_source_product_key,
        style_source_theme_path=style_source_theme_path,
    )


def _style_source_theme_from_plan(
    project_root: Path,
    raw: dict[str, object],
    style_source_product_key: str,
) -> Path | None:
    style_theme_text = str(raw.get("style_source_theme") or raw.get("style_source_theme_path") or "").strip()
    if style_theme_text:
        style_theme = Path(style_theme_text)
        if not style_theme.is_absolute():
            style_theme = project_root / style_theme
        if not style_theme.is_file():
            raise ValueError(f"style_source_theme does not exist: {style_theme}")
        return style_theme
    if not style_source_product_key:
        return None
    asset = _style_registry_mod.resolve_origin_style_asset(project_root, style_source_product_key)
    if asset is None or asset.format_theme_path is None or not asset.format_theme_path.is_file():
        raise ValueError(f"style_source_product_key has no project-local format theme: {style_source_product_key}")
    return asset.format_theme_path


TEMPLATE_PRESERVABLE_FILL_COLOR_OPTIONS = (
    ("fill_above_color", "-pfb"),
    ("fill_below_color", "-p2fb"),
    ("fill_above_pattern_color", "-pfc"),
    ("fill_below_pattern_color", "-p2fc"),
)


def _origin_column_letters(zero_based_index: int) -> str:
    value = int(zero_based_index) + 1
    if value <= 0:
        return ""
    letters = ""
    while value:
        value, remainder = divmod(value - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


def _format_origin_dataset_reference(
    book_name: str,
    zero_based_column_index: int,
    sheet_index: int,
) -> str:
    suffix = f"@{int(sheet_index)}" if int(sheet_index) != 1 else ""
    return f"{book_name}_{_origin_column_letters(zero_based_column_index)}{suffix}"


def _stable_json_sha256(value: object) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _json_safe_value(value: object) -> object:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        text = str(value).strip()
        return text if text else None
    return number if math.isfinite(number) else None


def _merge_origin_style_manifest_entries(manifest_path: Path, new_entries: list[dict[str, object]]) -> list[dict[str, object]]:
    if not manifest_path.is_file():
        return new_entries
    existing = load_origin_style_manifest(manifest_path.parent, manifest_path)
    existing_entries = existing["assets"]
    by_key: dict[str, dict[str, object]] = {}
    order: list[str] = []
    for entry in existing_entries:
        if not isinstance(entry, dict):
            continue
        key = _entry_key(entry)
        if not key:
            continue
        by_key[key] = dict(entry)
        if key not in order:
            order.append(key)
    for entry in new_entries:
        key = _entry_key(entry)
        if not key:
            continue
        previous = by_key.get(key, {})
        merged = dict(previous)
        clear_previous_previews = _preview_fields_should_clear(entry)
        for field, value in entry.items():
            if clear_previous_previews and field in DIRECT_TEMPLATE_CLEARABLE_FIELDS:
                merged[field] = value
            elif value not in ("", None):
                merged[field] = value
            elif field not in merged:
                merged[field] = value
        by_key[key] = merged
        if key not in order:
            order.append(key)
    return [by_key[key] for key in order if key in by_key]


def _origin_style_manifest_schema_version_for_write(manifest_path: Path) -> int:
    if not manifest_path.is_file():
        return 2
    manifest = load_origin_style_manifest(manifest_path.parent, manifest_path)
    return int(manifest["schema_version"])


def _origin_style_manifest_for_write(manifest_path: Path) -> dict[str, object]:
    if not manifest_path.is_file():
        return {}
    return dict(load_origin_style_manifest(manifest_path.parent, manifest_path))


def _preview_fields_should_clear(entry: dict[str, object]) -> bool:
    return str(entry.get("source_mode") or "") == "direct_template_opju"


def _entry_key(entry: dict[str, object]) -> str:
    return _type_key(str(entry.get("product_key") or entry.get("data_type") or ""))


def _accepted_comparison_items(run_root: Path) -> dict[str, dict[str, object]]:
    path = run_root / "reports" / "template_preview_comparison.json"
    if not path.exists():
        return {}
    loaded = json.loads(path.read_text(encoding="utf-8"))
    items = loaded.get("items") if isinstance(loaded, dict) else []
    accepted: dict[str, dict[str, object]] = {}
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        product_type = str(item.get("type") or "")
        if product_type and item.get("status") == "accepted" and (bool(item.get("ready")) or bool(item.get("strict_visual_match"))):
            accepted[product_type] = item
    return accepted


def _metadata_for_product(run_root: Path, product_type: str) -> dict[str, Any]:
    product_dir = _product_dir_for_type(run_root, product_type)
    if product_dir is None:
        return {}
    metadata_dir = product_dir / "metadata"
    if not metadata_dir.exists():
        return {}
    candidates = [*sorted(metadata_dir.rglob("metadata.json")), *sorted(metadata_dir.glob("*.json"))]
    seen: set[Path] = set()
    for path in candidates:
        if path in seen:
            continue
        seen.add(path)
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if isinstance(loaded, dict) and loaded.get("origin_file") and loaded.get("product_key"):
            loaded["__metadata_file"] = str(path)
            loaded["__product_dir"] = str(product_dir)
            return loaded
    return {}


def _product_dir_for_type(run_root: Path, product_type: str) -> Path | None:
    direct = run_root / _type_key(product_type)
    if direct.exists():
        return direct
    requested = _type_key(product_type)
    for child in run_root.iterdir() if run_root.exists() else []:
        if child.is_dir() and _type_key(child.name) == requested:
            return child
    return None


def _graph_page_from_metadata(metadata: dict[str, Any]) -> str:
    origin_status = metadata.get("origin_status") if isinstance(metadata.get("origin_status"), dict) else {}
    return str(origin_status.get("reopened_graph") or metadata.get("template_graph") or "").strip()


def _theme_graph_page_from_metadata(metadata: dict[str, Any]) -> str:
    external_preview = metadata.get("external_reference_preview") if isinstance(metadata.get("external_reference_preview"), dict) else {}
    if external_preview.get("ok") and str(external_preview.get("graph_page") or "").strip():
        return str(external_preview.get("graph_page")).strip()
    external_template = metadata.get("external_reference_template") if isinstance(metadata.get("external_reference_template"), dict) else {}
    if external_template.get("selected") and str(external_template.get("graph_page") or "").strip():
        return str(external_template.get("graph_page")).strip()
    return _graph_page_from_metadata(metadata)


def _theme_source_opju_from_metadata(run_root: Path, metadata: dict[str, Any]) -> Path | None:
    external_preview = metadata.get("external_reference_preview") if isinstance(metadata.get("external_reference_preview"), dict) else {}
    external_template = metadata.get("external_reference_template") if isinstance(metadata.get("external_reference_template"), dict) else {}
    for value in (
        external_preview.get("source_opju"),
        external_template.get("source_opju"),
    ):
        path = _run_artifact_path(run_root, value)
        if path is not None:
            return path
    return None


def _type_key(product_type: str) -> str:
    text = str(product_type).casefold()
    return "".join(char if char.isalnum() else "_" for char in text).strip("_").replace("__", "_").replace("__", "_")


def _existing_path(value: object) -> Path | None:
    text = str(value or "").strip()
    if not text:
        return None
    path = Path(text)
    return path if path.is_file() else None


def _metadata_artifact_path(product_dir: Path, value: object, preferred_dir: str) -> Path | None:
    direct = _existing_path(value)
    if direct is not None:
        return direct
    text = str(value or "").strip()
    if not text or not product_dir.exists():
        return None
    name = Path(text).name
    if not name:
        return None
    preferred = product_dir / preferred_dir / name
    if preferred.is_file():
        return preferred
    matches = sorted(path for path in product_dir.rglob(name) if path.is_file())
    return matches[0] if matches else None


def _run_artifact_path(run_root: Path, value: object) -> Path | None:
    direct = _existing_path(value)
    if direct is not None:
        return direct
    text = str(value or "").strip()
    if not text:
        return None
    path = run_root / text
    return path if path.is_file() else None


def _copy_preview(source: Path | None, asset_root: Path, product_key: str, suffix: str) -> Path | None:
    if source is None or not source.is_file():
        return None
    target = asset_root / "previews" / f"{safe_origin_name(product_key, 'Style')}_{suffix}{source.suffix.lower()}"
    shutil.copy2(source, target)
    return target


def _relative_or_absolute(path: Path | None, base: Path) -> str:
    if path is None:
        return ""
    try:
        return str(path.relative_to(base)).replace("\\", "/")
    except ValueError:
        return str(path)


def _to_float(value: object) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
