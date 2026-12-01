"""Top-level orchestration for all template product types."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Callable

from src.core.template_product_common import (
    _load_pairing_items,
    build_default_root_map,
    load_target_pairings,
    _relative_to_run,
    _copy_reference,
    TargetPairing,
)
from src.core.remaining_template_products import load_remaining_pairings
from src.core.project import ensure_output_path_separate_from_inputs
from src.core.runtime_paths import resolve_output_root, create_run_output_layout
from src.origin.operations import run_origin_jobs, auto_origin_workers
from src.origin.style_registry import origin_style_asset_read_scope
from src.origin.user_style import load_user_plot_style, resolve_user_plot_style

from . import models as _models_mod
from . import helpers as _helpers_mod
from . import discovery as _discovery_mod
from . import tables as _tables_mod
from . import plans as _plans_mod
from . import acceptance as _acceptance_mod
from . import reports as _reports_mod


@origin_style_asset_read_scope()
def run_template_product_builder_all_types(
    project_root: Path,
    options: _models_mod.TemplateProductBuilderOptions,
    *,
    root_map: dict[str, Path] | None = None,
    origin_exporter: _models_mod.OriginExporter | None = None,
    template_validator: Callable[[list[_models_mod.TemplateCandidate], Path], list[_models_mod.TemplateCandidate]] | None = None,
) -> dict[str, object]:
    if options.asset_only and options.exemplar_driven:
        raise ValueError("asset_only and exemplar_driven are mutually exclusive")
    origin_style_mode = _models_mod._normalized_origin_style_mode(options.origin_style_mode)
    project_root = project_root.resolve()
    roots = root_map or build_default_root_map(project_root)
    output_root = resolve_output_root(project_root, explicit=options.output_root)
    timestamp = options.timestamp or datetime.now().strftime("%Y%m%d_%H%M%S")
    target_types = _helpers_mod._template_target_types(options)
    style_replay_evidence = _acceptance_mod._load_independent_style_replay_evidence(
        project_root,
        options.style_replay_report,
    )
    pairing_items = _load_pairing_items(options.pairing_path)
    first_pairings = {item.product_key: item for item in load_target_pairings(options.pairing_path, roots, items=pairing_items)}
    remaining_pairings = {item.product_key: item for item in load_remaining_pairings(options.pairing_path, roots, items=pairing_items)}
    remaining_pairings = _repair_mott_pairings(remaining_pairings, roots)
    if options.exemplar_driven:
        first_pairings, remaining_pairings = _repair_exemplar_driven_pairings(first_pairings, remaining_pairings, roots)
    pairings_by_key = {**remaining_pairings, **first_pairings}
    if not options.only_type:
        # Without an explicit type selection the run covers the products the
        # pairing plan defines; absent types are not reported as blocked
        # placeholder products.
        target_types = tuple(product_key for product_key in target_types if product_key in pairings_by_key)
    if options.asset_only:
        # A promoted OTPU is self-describing: the manifest binds the runtime
        # asset to its exact same-data replay evidence.  Only explicitly
        # selected types, or otherwise the products this pairing plan actually
        # generates, are checked; an unrelated asset's evidence cannot block
        # another data type.  An explicit adaptive OTH+JSON request never
        # executes the fixed OTPU, so its OTPU replay evidence is not a
        # precondition for that route.
        style_replay_evidence.update(
            _acceptance_mod._require_asset_only_style_integrity(
                project_root,
                target_types,
                require_otpu_replay_evidence=origin_style_mode != "oth-json",
            )
        )
    explicit_jade_database_dirs = _tables_mod._template_xrd_explicit_jade_database_dirs(pairings_by_key.values())
    # A local Jade card database is an explicit read-only input.  Keep a
    # configured output root from being selected inside (or around) it before
    # creating the run layout, just as for the reviewed experimental inputs.
    if explicit_jade_database_dirs:
        ensure_output_path_separate_from_inputs(
            project_root,
            output_root,
            explicit_jade_database_dirs,
        )
    use_project_style_assets_only = options.asset_only or ((not options.exemplar_driven) and options.project_style_asset_fallback and (
        options.prefer_project_style_assets
        or (
            options.f_drive_template_root is None
            and options.xps_reference_template_root is None
            and options.xps_non_in_situ_template_root is None
            and not options.external_reference_preview_comparison
        )
    ))
    local_style_root = project_root / "templates" / "origin_styles"
    f_drive_root = local_style_root if options.asset_only else (options.f_drive_template_root or Path("F:/") / "\u8bfe\u9898" / "LL" / "\u68c0\u6d4b")
    xps_reference_root = local_style_root if options.asset_only else (options.xps_reference_template_root or roots.get("workspace_xps_reference") or (project_root.parent / "xps\u53c2\u8003\u56fe\u50cf"))
    xps_non_in_situ_root = None if options.asset_only else options.xps_non_in_situ_template_root
    candidates, template_source_root, external_reference_candidates = _collect_template_candidates(
        project_root,
        options,
        pairings_by_key,
        target_types,
        use_project_style_assets_only=use_project_style_assets_only,
        f_drive_root=f_drive_root,
        xps_reference_root=xps_reference_root,
        xps_non_in_situ_root=xps_non_in_situ_root,
    )
    layout = create_run_output_layout(
        project_root,
        scope=options.run_scope,
        command=options.command_name,
        mode=("asset_only_with_origin" if options.with_origin else "asset_only_no_origin")
        if options.asset_only
        else ("with_origin" if options.with_origin else "no_origin"),
        input_paths=(
            [options.pairing_path, template_source_root]
            if options.asset_only
            else [options.pairing_path, template_source_root, xps_reference_root]
        )
        + explicit_jade_database_dirs
        + ([options.style_replay_report] if options.style_replay_report else []),
        timestamp=timestamp,
        no_origin=not options.with_origin,
        dry_run=False,
        output_base=output_root / "runs",
    )
    for product_key in target_types:
        _helpers_mod._ensure_template_type_dirs(_helpers_mod._template_type_root(layout.root, product_key, compact=options.compact_output), compact=options.compact_output)
    selections, external_reference_selections = _validate_and_select_templates(
        project_root,
        options,
        layout,
        target_types,
        candidates,
        external_reference_candidates,
        template_source_root,
        template_validator,
    )

    user_config = load_user_plot_style(project_root, options.user_style_path)
    if options.global_style_override:
        user_config = _discovery_mod._merge_global_style_override(user_config, options.global_style_override)
    if options.with_origin and origin_exporter is None:
        raise ValueError("Origin export needs the template-format exporter (run template-format-products).")
    exporter = origin_exporter
    products: list[dict[str, object]] = []
    failures: list[dict[str, str]] = []
    uvvis_cache: _models_mod.UvvisProcessedCache = {}

    # Phase 1: prepare every product's data in order (shared UV-vis cache).
    entries: list[dict[str, object]] = [
        _prepare_template_entry(
            layout,
            options,
            product_key,
            selections,
            external_reference_selections,
            first_pairings,
            remaining_pairings,
            origin_style_mode=origin_style_mode,
            uvvis_cache=uvvis_cache,
            user_config=user_config,
        )
        for product_key in target_types
    ]

    # Phase 2: Origin export.  Products are independent, so they may run on
    # parallel task-owned Origin processes; results keep the input order.
    exportable = [entry for entry in entries if "product" in entry]
    if options.with_origin and exportable:
        outcomes = run_origin_jobs(
            [
                (lambda entry=entry: exporter(entry["product"], entry["style"]))
                for entry in exportable
            ],
            max_workers=(
                options.origin_workers
                if options.origin_workers > 0
                else auto_origin_workers(len(exportable))
            ),
        )
        for entry, outcome in zip(exportable, outcomes):
            if isinstance(outcome, Exception):
                entry["error"] = str(outcome)
            else:
                entry["export_status"] = outcome

    # Phase 3: acceptance, metadata and reports in the original product order.
    for entry in entries:
        products.append(_finalize_template_entry(layout, options, entry, failures))

    label_audit = _reports_mod._write_template_no_label_audit(layout.root)
    products = [_acceptance_mod._with_label_audit_status(product, label_audit) for product in products]
    template_preview_audit = _reports_mod._write_template_preview_comparison(
        layout.root,
        products,
        label_audit=label_audit,
        style_replay_evidence=style_replay_evidence,
    )
    skipped = _skipped_template_types(options, roots)
    _reports_mod._write_template_run_reports(layout.root, products, failures, selections, label_audit, template_preview_audit, skipped, target_types=target_types)
    if options.compact_output:
        _helpers_mod._cleanup_compact_transient_dirs(layout.root)
    if options.cleanup_empty_run_layout_dirs:
        _helpers_mod._cleanup_empty_run_layout_dirs(layout)
    return _template_run_result(layout, options, products, failures, skipped, label_audit, template_preview_audit)


def _collect_template_candidates(
    project_root: Path,
    options: _models_mod.TemplateProductBuilderOptions,
    pairings_by_key: dict[str, TargetPairing],
    target_types: tuple[str, ...],
    *,
    use_project_style_assets_only: bool,
    f_drive_root: Path,
    xps_reference_root: Path,
    xps_non_in_situ_root: Path | None,
) -> tuple[list[_models_mod.TemplateCandidate], Path, list[_models_mod.TemplateCandidate]]:
    """Template candidates to validate, the root they come from, and external reference candidates."""
    opju_paths: list[Path] | None = None
    xps_reference_paths: list[Path] | None = None
    xps_non_in_situ_paths: list[Path] | None = None
    if options.exemplar_driven:
        candidates = _discovery_mod._build_pairing_template_candidates(pairings_by_key, target_types)
        template_source_root = options.pairing_path
    elif use_project_style_assets_only:
        candidates: list[_models_mod.TemplateCandidate] = []
        template_source_root = project_root / "templates" / "origin_styles"
    else:
        opju_paths = _discovery_mod.scan_template_f_drive_template_paths(f_drive_root)
        xps_reference_paths = _discovery_mod.scan_template_optional_template_paths(xps_reference_root)
        xps_non_in_situ_paths = _discovery_mod.scan_template_optional_template_paths(xps_non_in_situ_root)
        candidates = _discovery_mod.build_template_candidate_pool(
            opju_paths,
            xps_reference_paths,
            f_drive_root=f_drive_root,
            xps_reference_root=xps_reference_root,
            xps_non_in_situ_paths=xps_non_in_situ_paths,
            xps_non_in_situ_root=xps_non_in_situ_root,
            xps_reference_templates_for_all_xps=options.xps_reference_templates_for_all_xps,
            xps_templates_from_reference_only=options.xps_templates_from_reference_only,
        )
        template_source_root = f_drive_root
    external_reference_candidates: list[_models_mod.TemplateCandidate] = []
    if options.external_reference_preview_comparison and not options.exemplar_driven and not options.asset_only:
        external_opju_paths = opju_paths
        if external_opju_paths is None:
            external_opju_paths = _discovery_mod.scan_template_f_drive_template_paths(f_drive_root) if f_drive_root.exists() else []
        external_xps_reference_paths = xps_reference_paths
        if external_xps_reference_paths is None:
            external_xps_reference_paths = _discovery_mod.scan_template_optional_template_paths(xps_reference_root)
        external_xps_non_in_situ_paths = xps_non_in_situ_paths
        if external_xps_non_in_situ_paths is None:
            external_xps_non_in_situ_paths = _discovery_mod.scan_template_optional_template_paths(xps_non_in_situ_root)
        external_reference_candidates = _discovery_mod.build_external_reference_candidate_pool(
            external_opju_paths,
            external_xps_reference_paths,
            f_drive_root=f_drive_root,
            xps_reference_root=xps_reference_root,
            xps_non_in_situ_paths=external_xps_non_in_situ_paths,
            xps_non_in_situ_root=xps_non_in_situ_root,
            xps_reference_templates_for_all_xps=options.xps_reference_templates_for_all_xps,
            xps_templates_from_reference_only=options.xps_templates_from_reference_only,
        )
    return candidates, template_source_root, external_reference_candidates


def _validate_and_select_templates(
    project_root: Path,
    options: _models_mod.TemplateProductBuilderOptions,
    layout: object,
    target_types: tuple[str, ...],
    candidates: list[_models_mod.TemplateCandidate],
    external_reference_candidates: list[_models_mod.TemplateCandidate],
    template_source_root: Path,
    template_validator: Callable[[list[_models_mod.TemplateCandidate], Path], list[_models_mod.TemplateCandidate]] | None,
) -> tuple[dict[str, object], dict[str, object]]:
    """Validate candidates, select one template per type and write the selection reports."""
    validator = template_validator or _discovery_mod.validate_template_candidates
    max_validation_per_type = len(candidates) if options.exemplar_driven else 5
    if candidates:
        if template_validator is None:
            validated = _discovery_mod.validate_template_candidates(
                candidates,
                layout.root / "template_scan_copies",
                max_per_type=max_validation_per_type,
            )
        else:
            validated = validator(candidates, layout.root / "template_scan_copies")
    else:
        validated = []
    external_validated = (
        _discovery_mod.validate_template_candidates(
            external_reference_candidates,
            layout.root / "template_reference_scan_copies",
            max_per_type=len(external_reference_candidates) if options.exemplar_driven else 5,
        )
        if external_reference_candidates and template_validator is None
        else (
            validator(external_reference_candidates, layout.root / "template_reference_scan_copies")
            if external_reference_candidates
            else []
        )
    )
    if (options.project_style_asset_fallback or options.asset_only) and not options.exemplar_driven:
        project_style_candidates = _discovery_mod.classify_template_project_style_asset_candidates(project_root, target_types=target_types)
        if options.prefer_project_style_assets and project_style_candidates:
            validated = project_style_candidates
        else:
            validated.extend(project_style_candidates)
    selections = {product_key: _discovery_mod.select_template(product_key, validated) for product_key in target_types}
    external_reference_selections = {
        product_key: _discovery_mod.select_template(product_key, external_validated)
        for product_key in target_types
    } if external_validated else {}
    _reports_mod._write_template_discovery_doc(
        layout.root / "reports" / "template_discovery_and_selection.md",
        template_source_root,
        validated,
        selections,
        target_types=target_types,
    )
    if external_reference_selections:
        _reports_mod._write_template_selection_summary(
            layout.root / "reports" / "external_reference_template_selection_summary.md",
            external_reference_selections,
            target_types=target_types,
        )
    return selections, external_reference_selections


def _prepare_template_entry(
    layout: object,
    options: _models_mod.TemplateProductBuilderOptions,
    product_key: str,
    selections: dict[str, object],
    external_reference_selections: dict[str, object],
    first_pairings: dict[str, TargetPairing],
    remaining_pairings: dict[str, TargetPairing],
    *,
    origin_style_mode: str,
    uvvis_cache: _models_mod.UvvisProcessedCache,
    user_config: object,
) -> dict[str, object]:
    """Phase 1 for one product: a blocked record, a preparation error, or the prepared product."""
    selection = selections[product_key]
    if selection.status != "selected" or selection.selected is None:
        return {"record": _acceptance_mod._blocked_product_record(
            layout.root,
            product_key,
            selection,
            compact=options.compact_output,
            asset_only=options.asset_only,
        )}
    pairing = first_pairings.get(product_key) or remaining_pairings.get(product_key)
    if pairing is None:
        return {"record": _acceptance_mod._blocked_product_record(
            layout.root,
            product_key,
            selection,
            reason="No reviewed real-data pairing found.",
            compact=options.compact_output,
            asset_only=options.asset_only,
        )}
    try:
        product, extra = _plans_mod.prepare_template_product(
            layout.root,
            pairing,
            selection.selected,
            slug_version=options.product_slug_version,
            eis_strict_semicircle_branch=options.eis_strict_semicircle_branch,
            xps_smooth_gradient_fill=options.xps_smooth_gradient_fill,
            compact_output=options.compact_output,
            origin_style_mode=origin_style_mode,
            uvvis_cache=uvvis_cache,
        )
        active_template = _discovery_mod._select_template_xps_template_for_product(product, selection)
        if active_template.path != selection.selected.path:
            reference_dir = "reference_opju" if active_template.path.suffix.casefold() in {".opju", ".opj"} else "format_assets"
            product = replace(
                product,
                reference_opju_copy=_copy_reference(active_template.path, product.type_root / reference_dir),
            )
        if active_template.path != selection.selected.path or active_template.graph_page != selection.selected.graph_page:
            extra["template"] = _helpers_mod._candidate_to_dict(active_template)
        external_reference = _discovery_mod._select_external_reference_template(product, external_reference_selections)
        if external_reference is not None:
            external_reference_source = _discovery_mod._external_reference_source_path(external_reference)
            product = replace(
                product,
                external_reference_opju=external_reference_source,
                external_reference_graph=external_reference.graph_page,
                external_reference_source=external_reference.source,
            )
            external_reference_payload = _helpers_mod._candidate_to_dict(external_reference)
            external_reference_payload["scan_copy"] = _relative_to_run(layout.root, external_reference_source)
            extra["external_reference_template"] = external_reference_payload
        elif options.external_reference_preview_comparison:
            if product.reference_preview_png.exists():
                product.reference_preview_png.unlink()
            extra["external_reference_template"] = {
                "status": "missing_external_reference",
                "reason": "No validated F-drive/reference OPJU was selected for direct reference preview export.",
            }
        style = resolve_user_plot_style(product_key, exemplar=active_template.metadata.get("snapshot"), user_config=user_config)
    except Exception as exc:
        return {"product_key": product_key, "selection": selection, "error": str(exc)}
    return {
        "product_key": product_key,
        "selection": selection,
        "product": product,
        "extra": extra,
        "active_template": active_template,
        "style": style,
    }


def _finalize_template_entry(
    layout: object,
    options: _models_mod.TemplateProductBuilderOptions,
    entry: dict[str, object],
    failures: list[dict[str, str]],
) -> dict[str, object]:
    """Phase 3 for one product: acceptance, metadata, report and its summary record."""
    if "record" in entry:
        return entry["record"]
    product_key = str(entry["product_key"])
    selection = entry["selection"]
    try:
        if "error" in entry:
            raise RuntimeError(str(entry["error"]))
        product = entry["product"]
        extra = entry["extra"]
        active_template = entry["active_template"]
        style = entry["style"]
        export_status: dict[str, object] = entry.get("export_status") or {
            "ok": False,
            "message": "Origin export skipped",
        }
        acceptance = _acceptance_mod._build_template_acceptance(product, export_status, active_template, extra)
        metadata = _acceptance_mod._write_template_product_metadata(
            layout.root,
            product,
            export_status,
            style,
            extra,
            active_template,
            acceptance,
            asset_only=options.asset_only,
        )
        report = _acceptance_mod._write_template_per_type_report(layout.root, product, export_status, style, extra, active_template, acceptance)
        return _acceptance_mod._template_product_summary(
            layout.root,
            product,
            export_status,
            metadata,
            report,
            active_template,
            acceptance,
            asset_only=options.asset_only,
        )
    except Exception as exc:
        failures.append({"product_key": product_key, "message": str(exc)})
        return _acceptance_mod._failed_product_record(
            layout.root,
            product_key,
            selection,
            str(exc),
            compact=options.compact_output,
            asset_only=options.asset_only,
        )


def _template_run_result(
    layout: object,
    options: _models_mod.TemplateProductBuilderOptions,
    products: list[dict[str, object]],
    failures: list[dict[str, str]],
    skipped: object,
    label_audit: dict[str, object],
    template_preview_audit: dict[str, object],
) -> dict[str, object]:
    return {
        "run_root": str(layout.root),
        "products": products,
        "failures": failures,
        "skipped": skipped,
        "summary": {
            "product_count": len(products),
            "accepted_count": sum(1 for item in products if item.get("status") == "accepted"),
            "blocked_count": sum(1 for item in products if item.get("status") == "blocked"),
            "failed_count": sum(1 for item in products if item.get("status") == "failed"),
            "required_product_count": len(products),
            "with_origin": bool(options.with_origin),
            "label_audit_pass": _acceptance_mod._label_audit_passes(label_audit),
            "template_preview_comparison_ready": int(template_preview_audit.get("ready_count", 0)) == len(products),
            "asset_only": bool(options.asset_only),
            "external_template_dependency": False if options.asset_only else any(
                bool(item.get("external_template_dependency")) for item in products
            ),
            "exemplar_driven": bool(options.exemplar_driven),
            "compact_output": bool(options.compact_output),
        },
    }



def _repair_exemplar_driven_pairings(
    first_pairings: dict[str, TargetPairing],
    remaining_pairings: dict[str, TargetPairing],
    roots: dict[str, Path],
) -> tuple[dict[str, TargetPairing], dict[str, TargetPairing]]:
    repaired_first = dict(first_pairings)
    epr = repaired_first.get("EPR")
    if epr is not None:
        repaired = _select_preferred_epr_exemplar_pairing(epr, roots)
        if repaired is not None:
            repaired_first["EPR"] = repaired
    repaired_remaining = _repair_mott_pairings(remaining_pairings, roots)
    return repaired_first, repaired_remaining


def _repair_mott_pairings(
    remaining_pairings: dict[str, TargetPairing],
    roots: dict[str, Path],
) -> dict[str, TargetPairing]:
    repaired_remaining = dict(remaining_pairings)
    mott = repaired_remaining.get("Mott-Schottky")
    if mott is not None and _mott_pairing_needs_repair(mott):
        repaired = _select_mott_exemplar_pairing(mott, roots)
        if repaired is not None:
            if mott.data_paths and all(path.is_file() for path in mott.data_paths):
                # Explicitly paired measurements are never swapped for the
                # files next to another OPJU; only the reference is repaired.
                raw = dict(repaired.raw)
                raw["selected_data_root_label"] = mott.raw.get("selected_data_root_label", "")
                raw["selected_data_relative_paths"] = mott.raw.get("selected_data_relative_paths", [])
                repaired = replace(
                    repaired,
                    data_root_label=mott.data_root_label,
                    data_paths=list(mott.data_paths),
                    raw=raw,
                )
            repaired_remaining["Mott-Schottky"] = repaired
    return repaired_remaining


def _select_preferred_epr_exemplar_pairing(pairing: TargetPairing, roots: dict[str, Path]) -> TargetPairing | None:
    group_root = roots.get("workspace_group_data")
    if group_root is None:
        return None
    template_dir = group_root.joinpath(*_models_mod.PREFERRED_EPR_TEMPLATE_DIR_PARTS)
    if not template_dir.exists():
        return None
    opjus = [path for path in template_dir.iterdir() if path.is_file() and path.suffix.casefold() in {".opju", ".opj"}]
    if not opjus:
        return None
    selected = max(opjus, key=_preferred_epr_exemplar_score)
    if pairing.reference_opju == selected:
        return None
    raw = dict(pairing.raw)
    raw.update(
        {
            "selected_opju_root_label": "workspace_group_data",
            "selected_opju_relative_path": _helpers_mod._relative_to_root(group_root, selected),
            "exemplar_driven_repair": "epr_pairing_reference_replaced_with_group_meeting_origin_package",
            "original_selected_opju_relative_path": pairing.raw.get("selected_opju_relative_path", ""),
        }
    )
    return replace(
        pairing,
        opju_root_label="workspace_group_data",
        reference_opju=selected,
        raw=raw,
    )


def _preferred_epr_exemplar_score(path: Path) -> tuple[int, str]:
    text = path.name.casefold()
    score = 0
    if "oh" in text:
        score += 100
    if "light_overlay" in text:
        score += 20
    if "overlay" in text:
        score += 10
    if "20260519" in text:
        score += 5
    return score, path.name


def _mott_pairing_needs_repair(pairing: TargetPairing) -> bool:
    if pairing.opju_root_label == "origin_manual_save" and pairing.reference_opju.name.casefold().startswith("mott_schottky"):
        # The project's reviewed Mott-Schottky reference needs no repair.
        return False
    text = str(pairing.reference_opju).replace("\\", "/").casefold()
    if "xrd/" in text or "没有明显峰" in text or "標準" in text or "标准卡片" in text:
        return True
    return "莫特肖特基" not in str(pairing.reference_opju)


def _select_mott_exemplar_pairing(pairing: TargetPairing, roots: dict[str, Path]) -> TargetPairing | None:
    f_root = roots.get("f_drive_detection")
    if f_root is None:
        return None
    mott_root = f_root / "莫特肖特基"
    if not mott_root.exists():
        return None
    opjus = [path for path in mott_root.rglob("*") if path.is_file() and path.suffix.casefold() in {".opju", ".opj"}]
    if not opjus:
        return None
    selected = max(opjus, key=_mott_exemplar_score)
    if _mott_exemplar_score(selected) < 0:
        return None
    data_paths = _mott_adjacent_data_files(selected)
    if not data_paths:
        return None
    raw = dict(pairing.raw)
    raw.update(
        {
            "selected_data_root_label": "f_drive_detection",
            "selected_data_relative_paths": [_helpers_mod._relative_to_root(f_root, path) for path in data_paths],
            "selected_opju_root_label": "f_drive_detection",
            "selected_opju_relative_path": _helpers_mod._relative_to_root(f_root, selected),
            "exemplar_driven_repair": "mott_pairing_reference_replaced_with_mott_folder_opju",
            "original_selected_opju_relative_path": pairing.raw.get("selected_opju_relative_path", ""),
        }
    )
    return replace(
        pairing,
        data_root_label="f_drive_detection",
        data_paths=data_paths,
        opju_root_label="f_drive_detection",
        reference_opju=selected,
        raw=raw,
    )


def _mott_exemplar_score(path: Path) -> int:
    text = str(path).casefold()
    name = path.name.casefold()
    score = 0
    if "没有明显峰" in text or "xrd" in text:
        score -= 1000
    if "莫特肖特基" not in str(path):
        score -= 200
    if "格式美化" in name:
        score += 120
    if "数据美化" in name:
        score += 90
    if "bobc" in text:
        score += 45
    if "cwo新" in name:
        score += 20
    if "mose2mt" in text or "ms.opju" == name:
        score += 15
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    if size >= 100_000:
        score += 10
    if size < 70_000:
        score -= 30
    if "cwo mt-2 +0.3.opju" == name:
        score -= 80
    return score


def _mott_adjacent_data_files(opju_path: Path) -> list[Path]:
    suffixes = {".csv", ".xlsx", ".xls", ".txt"}
    candidates = [
        path
        for path in sorted(opju_path.parent.glob("*"), key=lambda item: item.name.casefold())
        if path.is_file() and path.suffix.casefold() in suffixes
    ]
    if candidates:
        return candidates[:8]
    return [
        path
        for path in sorted(opju_path.parent.rglob("*"), key=lambda item: str(item).casefold())
        if path.is_file() and path.suffix.casefold() in suffixes
    ][:8]


def _skipped_template_types(options: _models_mod.TemplateProductBuilderOptions, roots: dict[str, Path]) -> list[dict[str, object]]:
    skipped = list(_models_mod.SKIPPED_TEMPLATE_TYPES)
    if options.exemplar_driven:
        skipped.extend(_reports_mod._unfinished_or_unpaired_exemplar_report_items(roots))
    return skipped
