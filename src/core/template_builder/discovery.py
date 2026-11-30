"""Template candidate discovery, validation, and selection."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

from src.core.template_product_common import ProductContext, TargetPairing
from src.origin.embedded_template_snapshots import (
    embedded_template_snapshot_dict,
    embedded_template_path,
)
from src.origin import style_registry as _style_registry_mod
from src.origin import style_mimic as _style_mimic_mod
from src.origin.style_mimic import OpjuStyleSnapshot, extract_style_snapshot
from src.origin.user_style import SYSTEM_GLOBAL_KEY
from src.processors.base import safe_name

from . import models as _models_mod
from . import helpers as _helpers_mod


def classify_template_candidates(paths: list[Path], *, f_drive_root: Path) -> list[_models_mod.TemplateCandidate]:
    candidates: list[_models_mod.TemplateCandidate] = []
    for path in paths:
        if path.suffix.casefold() not in {".opju", ".opj"}:
            continue
        if not _helpers_mod._is_relative_to(path, f_drive_root):
            continue
        product_key = _helpers_mod._product_key_from_f_drive_path(path)
        if product_key is None:
            continue
        candidates.append(
            _models_mod.TemplateCandidate(
                product_key=product_key,
                path=path,
                source="f_drive_scan",
                path_score=_helpers_mod._template_path_score(product_key, path),
                reason="classified by F-drive path keywords",
            )
        )
    return candidates


def classify_template_xps_reference_candidates(
    paths: list[Path],
    *,
    reference_root: Path,
    include_all_xps_types: bool = False,
) -> list[_models_mod.TemplateCandidate]:
    candidates: list[_models_mod.TemplateCandidate] = []
    for path in paths:
        if path.suffix.casefold() not in {".opju", ".opj"}:
            continue
        if not _helpers_mod._is_relative_to(path, reference_root):
            continue
        if not include_all_xps_types and not _helpers_mod._has_in_situ_token(str(path).casefold()):
            continue
        product_keys = ("XPS_in_situ", "XPS_non_in_situ") if include_all_xps_types else ("XPS_in_situ",)
        for product_key in product_keys:
            candidates.append(
                _models_mod.TemplateCandidate(
                    product_key=product_key,
                    path=path,
                    source="xps_reference_scan",
                    path_score=_helpers_mod._template_path_score(product_key, path) + 15 + _helpers_mod._xps_reference_path_score_bonus(product_key, path),
                    reason=(
                        "classified by XPS reference root for all XPS subtypes"
                        if include_all_xps_types
                        else "classified by XPS reference root in-situ filename"
                    ),
                )
            )
    return candidates


def classify_template_xps_non_in_situ_candidates(
    paths: list[Path],
    *,
    reference_root: Path,
) -> list[_models_mod.TemplateCandidate]:
    candidates: list[_models_mod.TemplateCandidate] = []
    for path in paths:
        if path.suffix.casefold() not in {".opju", ".opj"}:
            continue
        if not _helpers_mod._is_relative_to(path, reference_root):
            continue
        candidates.append(
            _models_mod.TemplateCandidate(
                product_key="XPS_non_in_situ",
                path=path,
                source="xps_non_in_situ_reference_scan",
                path_score=_helpers_mod._template_path_score("XPS_non_in_situ", path) + 80 + _helpers_mod._xps_non_in_situ_stacked_path_bonus(path),
                reason="classified by non-in-situ XPS stacked OPJU reference root",
            )
        )
    return candidates


def build_template_candidate_pool(
    f_drive_paths: list[Path],
    xps_reference_paths: list[Path],
    *,
    f_drive_root: Path,
    xps_reference_root: Path,
    xps_non_in_situ_paths: list[Path] | None = None,
    xps_non_in_situ_root: Path | None = None,
    xps_reference_templates_for_all_xps: bool = False,
    xps_templates_from_reference_only: bool = False,
) -> list[_models_mod.TemplateCandidate]:
    candidates = classify_template_candidates(f_drive_paths, f_drive_root=f_drive_root)
    if xps_templates_from_reference_only:
        candidates = [candidate for candidate in candidates if not candidate.product_key.startswith("XPS")]
    candidates.extend(
        classify_template_xps_reference_candidates(
            xps_reference_paths,
            reference_root=xps_reference_root,
            include_all_xps_types=xps_reference_templates_for_all_xps,
        )
    )
    if xps_non_in_situ_paths and xps_non_in_situ_root is not None:
        candidates.extend(
            classify_template_xps_non_in_situ_candidates(
                xps_non_in_situ_paths,
                reference_root=xps_non_in_situ_root,
            )
        )
    return candidates


def build_external_reference_candidate_pool(
    f_drive_paths: list[Path],
    xps_reference_paths: list[Path],
    *,
    f_drive_root: Path,
    xps_reference_root: Path,
    xps_non_in_situ_paths: list[Path] | None = None,
    xps_non_in_situ_root: Path | None = None,
    xps_reference_templates_for_all_xps: bool = False,
    xps_templates_from_reference_only: bool = False,
) -> list[_models_mod.TemplateCandidate]:
    candidates = build_template_candidate_pool(
        f_drive_paths,
        xps_reference_paths,
        f_drive_root=f_drive_root,
        xps_reference_root=xps_reference_root,
        xps_non_in_situ_paths=xps_non_in_situ_paths,
        xps_non_in_situ_root=xps_non_in_situ_root,
        xps_reference_templates_for_all_xps=xps_reference_templates_for_all_xps,
        xps_templates_from_reference_only=xps_templates_from_reference_only,
    )
    candidates.extend(classify_template_f_drive_xps_reference_candidates(f_drive_paths, f_drive_root=f_drive_root))
    return candidates


def classify_template_f_drive_xps_reference_candidates(paths: list[Path], *, f_drive_root: Path) -> list[_models_mod.TemplateCandidate]:
    candidates: list[_models_mod.TemplateCandidate] = []
    for path in paths:
        if path.suffix.casefold() not in {".opju", ".opj"}:
            continue
        if not _helpers_mod._is_relative_to(path, f_drive_root):
            continue
        if not _helpers_mod._is_f_drive_xps_path(path):
            continue
        for product_key in ("XPS_in_situ", "XPS_non_in_situ"):
            candidates.append(
                _models_mod.TemplateCandidate(
                    product_key=product_key,
                    path=path,
                    source="f_drive_xps_reference_scan",
                    path_score=_helpers_mod._template_path_score(product_key, path) + 60 + _helpers_mod._xps_reference_path_score_bonus(product_key, path),
                    reason="classified by F-drive XPS folder for external reference comparison",
                )
            )
    return candidates


def classify_template_project_style_asset_candidates(
    project_root: Path,
    *,
    target_types: tuple[str, ...] = _models_mod.TEMPLATE_TARGET_TYPES,
) -> list[_models_mod.TemplateCandidate]:
    manifest_path = _style_registry_mod.origin_style_manifest_path(project_root)
    manifest = _style_registry_mod.load_origin_style_manifest(project_root, manifest_path)
    candidates: list[_models_mod.TemplateCandidate] = []
    for raw in manifest.get("assets", []):
        if not isinstance(raw, dict):
            continue
        product_key = str(raw.get("product_key") or raw.get("data_type") or "")
        if product_key not in target_types:
            continue
        asset = _style_registry_mod.resolve_origin_runtime_style_asset(
            project_root,
            product_key,
            manifest_path,
            loaded_manifest=manifest,
        )
        if asset is None:
            continue
        style_asset = asset.to_dict(project_root)
        runtime_path = asset.runtime_asset_path or asset.format_theme_path
        snapshot_layer_count, snapshot_plot_count = _helpers_mod._style_asset_snapshot_counts(asset.style_snapshot_path)
        candidates.append(
            _models_mod.TemplateCandidate(
                product_key=product_key,
                path=runtime_path,
                source="project_origin_style_asset",
                path_score=1,
                status="valid",
                graph_page=asset.graph_page or "Graph1",
                layer_count=_helpers_mod._manifest_positive_int(
                    raw,
                    ("layer_count", "template_layer_count"),
                    default=snapshot_layer_count,
                ),
                plot_count=_helpers_mod._manifest_positive_int(
                    raw,
                    ("template_plot_count", "plot_count", "product_plot_count"),
                    default=snapshot_plot_count,
                ),
                reason=(
                    "project-local independently validated Origin graph template"
                    if asset.runtime_asset_kind == "otpu"
                    else "project-local saved Origin format theme fallback"
                ),
                metadata={
                    "style_package": True,
                    "style_asset": style_asset,
                    "manifest_entry": _helpers_mod._safe_manifest_entry(raw),
                },
            )
        )
    return candidates


def scan_template_f_drive_template_paths(f_drive_root: Path) -> list[Path]:
    if not f_drive_root.exists():
        raise FileNotFoundError(f"F-drive template root not found: {f_drive_root}")
    return sorted(
        path for path in f_drive_root.rglob("*") if path.is_file() and path.suffix.casefold() in {".opju", ".opj"}
    )


def scan_template_optional_template_paths(template_root: Path | None) -> list[Path]:
    if template_root is None or not template_root.exists():
        return []
    return sorted(
        path for path in template_root.rglob("*") if path.is_file() and path.suffix.casefold() in {".opju", ".opj"}
    )


def validate_template_candidates(candidates: list[_models_mod.TemplateCandidate], scan_copy_root: Path, *, max_per_type: int = 5) -> list[_models_mod.TemplateCandidate]:
    if not candidates:
        return []
    scan_copy_root.mkdir(parents=True, exist_ok=True)
    validated: list[_models_mod.TemplateCandidate] = []
    validation_targets = _prioritized_template_validation_targets(candidates, max_per_type=max_per_type)
    target_ids = {id(candidate) for candidate in validation_targets}
    copy_index = 1
    for candidate in candidates:
        if candidate.source == "embedded_template_snapshot":
            validated.append(candidate)
            continue
        if id(candidate) not in target_ids:
            validated.append(
                _models_mod.TemplateCandidate(
                    product_key=candidate.product_key,
                    path=candidate.path,
                    source=candidate.source,
                    path_score=candidate.path_score,
                    status="not_opened_lower_priority_candidate",
                    reason="Recorded during F-drive scan but not opened because higher-priority candidates were validated first.",
                )
            )
            continue
        copied: Path | None = None
        try:
            copied = _copy_template_for_scan(candidate.path, scan_copy_root, copy_index)
            copy_index += 1
            snapshot_payload = _extract_template_snapshot_in_isolated_process(copied)
            status = _candidate_status_from_snapshot_payload(snapshot_payload)
            validated.append(
                _models_mod.TemplateCandidate(
                    product_key=candidate.product_key,
                    path=candidate.path,
                    source=candidate.source,
                    path_score=candidate.path_score,
                    status=status,
                    graph_page=str(snapshot_payload.get("graph_page") or ""),
                    layer_count=int(snapshot_payload.get("layer_count") or 0),
                    plot_count=int(snapshot_payload.get("plot_count") or 0),
                    reason=_candidate_reason_from_payload(snapshot_payload),
                    metadata={
                        "scan_copy": str(copied),
                        "snapshot": snapshot_payload,
                    },
                )
            )
        except Exception as exc:
            validated.append(
                _models_mod.TemplateCandidate(
                    product_key=candidate.product_key,
                    path=candidate.path,
                    source=candidate.source,
                    path_score=candidate.path_score,
                    status="load_failed",
                    reason=str(exc),
                    metadata={"scan_copy": str(copied) if copied is not None else ""},
                )
            )
    return validated


def select_template(product_key: str, candidates: list[_models_mod.TemplateCandidate]) -> _models_mod.TemplateSelection:
    scoped = [candidate for candidate in candidates if candidate.product_key == product_key]
    if not scoped:
        return _models_mod.TemplateSelection(
            product_key=product_key,
            status="blocked",
            candidates=(),
            reason=f"No OPJU/OPJ template or project-local style asset candidate found for {product_key}.",
        )
    usable = [
        candidate
        for candidate in scoped
        if candidate.status in {"extracted", "valid", "embedded"} and candidate.layer_count > 0 and candidate.plot_count > 0 and candidate.graph_page
    ]
    if not usable:
        data_only = any(candidate.status in {"data_only", "no_graph_pages"} for candidate in scoped)
        reason = "All template candidates are data-only or lack complete graph/layer/plot objects." if data_only else "No validated graph-bearing template candidate is available."
        return _models_mod.TemplateSelection(product_key=product_key, status="blocked", candidates=tuple(scoped), reason=reason)
    selected = max(usable, key=lambda item: (item.path_score, item.plot_count, item.layer_count, -len(str(item.path))))
    return _models_mod.TemplateSelection(
        product_key=product_key,
        status="selected",
        selected=selected,
        candidates=tuple(scoped),
        reason="Selected highest-scoring validated graph template or project-local style asset.",
    )


def _select_external_reference_template(
    product: ProductContext,
    selections: dict[str, _models_mod.TemplateSelection],
) -> _models_mod.TemplateCandidate | None:
    product_key = product.product_key
    selection = selections.get(product_key)
    if selection is None or selection.status != "selected" or selection.selected is None:
        return None
    candidate = _select_template_xps_template_for_product(product, selection) if product_key.startswith("XPS") else selection.selected
    if candidate.path.suffix.casefold() not in {".opju", ".opj"}:
        return None
    if candidate.status not in {"extracted", "valid"}:
        return None
    if not candidate.graph_page:
        return None
    return candidate


def _external_reference_source_path(candidate: _models_mod.TemplateCandidate) -> Path:
    scan_copy = candidate.metadata.get("scan_copy") if isinstance(candidate.metadata, dict) else None
    if scan_copy:
        path = Path(str(scan_copy))
        if path.is_file():
            return path
    return candidate.path


def _select_template_xps_template_for_product(product: ProductContext, selection: _models_mod.TemplateSelection) -> _models_mod.TemplateCandidate:
    selected = selection.selected
    if selected is None or not product.product_key.startswith("XPS"):
        if selected is None:
            raise ValueError(f"No selected template for {product.product_key}")
        return selected
    usable = [
        candidate
        for candidate in selection.candidates
        if candidate.status in {"extracted", "valid", "embedded"} and candidate.layer_count > 0 and candidate.plot_count > 0
    ]
    best: _models_mod.TemplateCandidate | None = None
    for candidate in usable:
        snapshot = candidate.metadata.get("snapshot") if isinstance(candidate.metadata, dict) else {}
        graph_pages = snapshot.get("graph_pages") if isinstance(snapshot, dict) else []
        if not isinstance(graph_pages, list):
            continue
        graph_page = _helpers_mod._preferred_template_xps_graph_name(product.graph_title, [str(item) for item in graph_pages])
        if not graph_page:
            continue
        updated = replace(
            candidate,
            graph_page=graph_page,
            reason=f"{candidate.reason}; selected graph page matching plotted XPS element",
        )
        if best is None or (updated.path_score, updated.plot_count, updated.layer_count) > (best.path_score, best.plot_count, best.layer_count):
            best = updated
    return best or selected


def _merge_global_style_override(user_config: dict[str, object], override: dict[str, object]) -> dict[str, object]:
    # The pipeline override sits under its own key: it still beats the
    # template-derived values, but values the user wrote in the YAML beat it
    # and stay recognisable as explicit user overrides.
    merged = dict(user_config)
    merged[SYSTEM_GLOBAL_KEY] = dict(override)
    return merged


def _build_pairing_template_candidates(
    pairings: dict[str, TargetPairing],
    target_types: tuple[str, ...],
) -> list[_models_mod.TemplateCandidate]:
    candidates: list[_models_mod.TemplateCandidate] = []
    for product_key in target_types:
        pairing = pairings.get(product_key)
        if pairing is not None and pairing.reference_opju:
            candidates.append(
                _models_mod.TemplateCandidate(
                    product_key=product_key,
                    path=pairing.reference_opju,
                    source="pairing_plan_exemplar",
                    path_score=1400,
                    reason="selected directly from reviewed OPJU/data pairing plan",
                    metadata={"pairing_plan_item": _helpers_mod._safe_metadata_payload(pairing.raw)},
                )
            )
        embedded = _embedded_template_candidate(product_key)
        if embedded is not None:
            candidates.append(embedded)
    return candidates


def _embedded_template_candidate(product_key: str) -> _models_mod.TemplateCandidate | None:
    snapshot = embedded_template_snapshot_dict(product_key)
    if not snapshot:
        return None
    return _models_mod.TemplateCandidate(
        product_key=product_key,
        path=embedded_template_path(product_key),
        source="embedded_template_snapshot",
        path_score=1200,
        status="embedded",
        graph_page=str(snapshot.get("graph_page") or ""),
        layer_count=int(snapshot.get("layer_count") or 0),
        plot_count=int(snapshot.get("plot_count") or 0),
        reason="selected from reviewed script-embedded Origin template snapshot; no external OPJU is required for plotting",
        metadata={"snapshot": snapshot, "embedded_template_snapshot": True},
    )


def _extract_template_product_reference_snapshot(operations: object, product: ProductContext) -> OpjuStyleSnapshot:
    if product.reference_opju_copy.suffix.casefold() not in {".opju", ".opj"}:
        return OpjuStyleSnapshot(
            product.reference_opju_copy.name,
            "format_theme_source",
            warnings=["Saved format theme asset is not loaded as an OPJU exemplar."],
        )
    if not product.product_key.startswith("XPS"):
        return extract_style_snapshot(operations, product.reference_opju_copy)
    load_result = operations.load_project(product.reference_opju_copy)
    if not getattr(load_result, "ok", False):
        return OpjuStyleSnapshot(str(product.reference_opju_copy), "load_failed", warnings=[str(getattr(load_result, "message", ""))])
    pages_result = operations.list_worksheets()
    graph_pages = [
        str(item["name"])
        for item in getattr(pages_result, "payload", {}).get("pages", [])
        if item.get("type") == "graph"
    ]
    if not graph_pages:
        return OpjuStyleSnapshot(str(product.reference_opju_copy), "no_graph_pages", warnings=["No graph pages were available in the copied exemplar."])
    graph_page = _helpers_mod._preferred_template_xps_graph_name(product.graph_title, graph_pages) or graph_pages[0]
    return _style_mimic_mod.read_graph_style_snapshot(
        operations,
        graph_page,
        source_label=product.reference_opju_copy.name,
        graph_pages=graph_pages,
        prefer_custom_rgb=product.product_key == "Mott-Schottky",
    )


def _copy_template_for_scan(source: Path, scan_copy_root: Path, index: int) -> Path:
    suffix = source.suffix or ".opju"
    target = scan_copy_root / f"{index:03d}_{safe_name(source.stem)[:60]}{suffix}"
    shutil.copy2(source, target)
    return target


def _candidate_status_from_snapshot_payload(snapshot: dict[str, object]) -> str:
    status = str(snapshot.get("status") or "")
    if status != "extracted":
        return status or "load_failed"
    if int(snapshot.get("layer_count") or 0) <= 0 or int(snapshot.get("plot_count") or 0) <= 0 or not snapshot.get("graph_page"):
        return "data_only"
    return "extracted"


def _candidate_reason_from_payload(snapshot: dict[str, object]) -> str:
    status = str(snapshot.get("status") or "")
    warnings = snapshot.get("warnings") if isinstance(snapshot.get("warnings"), list) else []
    if status != "extracted":
        return "; ".join(str(item) for item in warnings) or status
    if int(snapshot.get("layer_count") or 0) <= 0 or int(snapshot.get("plot_count") or 0) <= 0:
        return "data-only or incomplete graph object"
    return "graph/layer/plot object readback succeeded"


def _prioritized_template_validation_targets(candidates: list[_models_mod.TemplateCandidate], *, max_per_type: int) -> list[_models_mod.TemplateCandidate]:
    targets: list[_models_mod.TemplateCandidate] = []
    product_keys = tuple(dict.fromkeys(candidate.product_key for candidate in candidates))
    for product_key in product_keys:
        scoped = [candidate for candidate in candidates if candidate.product_key == product_key]
        targets.extend(sorted(scoped, key=lambda item: (item.path_score, -len(str(item.path))), reverse=True)[:max_per_type])
    return targets


def _extract_template_snapshot_in_isolated_process(opju_copy: Path, *, timeout_seconds: int = 75) -> dict[str, object]:
    """Read one template OPJU in a child process with its own task-owned Origin.

    The child closes its Origin itself.  It reports the PID it owns first, so a
    child killed by the timeout leaves no orphan: only that PID is cleaned up,
    never another task's or the user's Origin.
    """
    code = r"""
import json
import sys
from pathlib import Path
from src.origin.operations import connect_origin
from src.origin.style_mimic import extract_style_snapshot

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ops = connect_origin(entrypoint="Origin.Application", isolated=True, visible=False)
owned = [] if ops._ownership_ambiguous else sorted(ops._owned_process_ids)
print("ORIGIN_OWNED_PIDS=" + json.dumps(owned), flush=True)
try:
    snapshot = extract_style_snapshot(ops, Path(sys.argv[1]))
finally:
    ops.close()
print(json.dumps(snapshot.to_dict(), ensure_ascii=False))
"""
    owned_pids: set[int] = set()
    try:
        try:
            result = subprocess.run(
                [sys.executable, "-c", code, str(opju_copy)],
                cwd=Path(__file__).resolve().parents[3],
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                timeout=timeout_seconds,
            )
        except subprocess.TimeoutExpired as exc:
            owned_pids = _snapshot_helper_owned_pids(exc.stdout)
            raise RuntimeError(f"Origin snapshot helper timed out after {timeout_seconds} s") from exc
        owned_pids = _snapshot_helper_owned_pids(result.stdout)
        if result.returncode != 0:
            raise RuntimeError((result.stderr or result.stdout or "Origin snapshot helper failed").strip())
        lines = [line for line in result.stdout.splitlines() if line.strip() and not line.startswith("ORIGIN_OWNED_PIDS=")]
        if not lines:
            raise RuntimeError("Origin snapshot helper returned no JSON payload")
        return json.loads(lines[-1])
    finally:
        if owned_pids:
            from src.origin import operations as origin_operations

            leftover = origin_operations.origin_process_ids() & owned_pids
            if leftover:
                origin_operations._terminate_owned_origin_processes(leftover)


def _snapshot_helper_owned_pids(stdout: object) -> set[int]:
    if isinstance(stdout, bytes):
        stdout = stdout.decode("utf-8", errors="replace")
    for line in str(stdout or "").splitlines():
        if line.startswith("ORIGIN_OWNED_PIDS="):
            try:
                return {int(pid) for pid in json.loads(line.split("=", 1)[1]) if int(pid) > 0}
            except (TypeError, ValueError):
                return set()
    return set()
