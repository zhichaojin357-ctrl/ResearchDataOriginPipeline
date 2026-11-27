from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import json
import re

from src.core.output_sanitizer import render_output_path
from src.core.template_inputs import load_template_binding_contracts
from src.core.template_product_builder import TemplateProductBuilderOptions
from src.core.template_product_builder import run_template_product_builder_all_types
from src.core.template_product_common import ProductContext
from src.core.template_product_common import _product_output_path
from src.origin import style_registry as _origin_style_registry_mod
from src.origin.operations import shared_origin_session
from src.origin.style_registry import origin_style_asset_read_scope
from src.core.template_format import objects_io
from src.core.template_format import otpu_binding
from src.core.template_format.constants import (
    FINAL_TEMPLATE_STYLE_OVERRIDE,
    TEMPLATE_FORMAT_COMMAND,
    TEMPLATE_FORMAT_SCOPE,
    TemplateFormatExecutorOptions,
)

def build_template_product_builder_options(options: TemplateFormatExecutorOptions) -> TemplateProductBuilderOptions:
    return TemplateProductBuilderOptions(
        pairing_path=options.pairing_path,
        output_root=options.output_root,
        with_origin=options.with_origin,
        timestamp=options.timestamp,
        f_drive_template_root=None if options.asset_only else options.f_drive_template_root,
        xps_reference_template_root=None if options.asset_only else options.xps_reference_template_root,
        xps_non_in_situ_template_root=None if options.asset_only else options.xps_non_in_situ_template_root,
        user_style_path=options.user_style_path,
        run_scope=TEMPLATE_FORMAT_SCOPE,
        command_name=TEMPLATE_FORMAT_COMMAND,
        product_slug_version="template_format",
        global_style_override={} if options.exemplar_driven else FINAL_TEMPLATE_STYLE_OVERRIDE,
        eis_strict_semicircle_branch=True,
        xps_reference_templates_for_all_xps=True,
        xps_templates_from_reference_only=True,
        xps_smooth_gradient_fill=True,
        cleanup_empty_run_layout_dirs=True,
        project_style_asset_fallback=True,
        prefer_project_style_assets=not options.exemplar_driven,
        external_reference_preview_comparison=not options.exemplar_driven and not options.asset_only,
        asset_only=options.asset_only,
        exemplar_driven=options.exemplar_driven,
        compact_output=options.compact_output,
        only_type=options.only_type,
        style_replay_report=options.style_replay_report,
        origin_style_mode=options.origin_style_mode,
        origin_workers=max(0, int(options.origin_workers or 0)),
    )


def run_template_format_executor(project_root: Path, options: TemplateFormatExecutorOptions) -> dict[str, object]:
    if options.uvvis_bundle and not options.with_origin:
        raise ValueError("--uvvis-bundle requires --with-origin")
    if options.asset_only and options.exemplar_driven:
        raise ValueError("--asset-only and --exemplar-driven are mutually exclusive")
    _normalize_origin_style_mode(options.origin_style_mode)
    from src.core.template_format import export_base

    options = _with_default_xps_non_in_situ_template_root(project_root, options)
    # All products of one command share a single task-owned Origin process;
    # every product still starts from, and returns to, a fresh project.
    with shared_origin_session() as origin_session:
        with origin_style_asset_read_scope():
            result = run_template_product_builder_all_types(
                project_root,
                build_template_product_builder_options(options),
                origin_exporter=lambda product, style: export_base.export_template_base_product_with_origin(
                    product,
                    style,
                    project_root=project_root,
                    prefer_project_style_asset=not options.exemplar_driven,
                    preserve_exemplar_style=options.exemplar_driven,
                    asset_only=options.asset_only,
                    origin_style_mode=options.origin_style_mode,
                ),
            )
        _write_template_format_docs(project_root, Path(str(result["run_root"])), result)
        summary = dict(result.get("summary", {}))
        summary["success_count"] = int(summary.get("accepted_count", 0))
        result["summary"] = summary
        if options.uvvis_bundle:
            from src.core.uvvis_bundle import export_uvvis_bundle

            result["uvvis_bundle"] = export_uvvis_bundle(project_root, result, options.pairing_path)
    result["origin_session"] = origin_session.summary()
    return result


def _with_default_xps_non_in_situ_template_root(
    project_root: Path,
    options: TemplateFormatExecutorOptions,
) -> TemplateFormatExecutorOptions:
    if options.asset_only:
        return options
    if options.xps_non_in_situ_template_root is not None:
        return options
    if options.f_drive_template_root is None and options.xps_reference_template_root is None:
        return options
    default_root = (
        project_root.resolve().parent
        / "26.6.3\u7ec4\u4f1a\u6570\u636e"
        / "\u7ed3\u679c\u6c47\u603b"
        / "XPS"
        / "xps_heterojunction_stacked"
        / "origin_projects"
    )
    if default_root.exists():
        return replace(options, xps_non_in_situ_template_root=default_root)
    return options


def _write_template_format_docs(project_root: Path, run_root: Path, result: dict[str, object]) -> None:
    reports = run_root / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    products = result.get("products") if isinstance(result.get("products"), list) else []
    summary = result.get("summary") if isinstance(result.get("summary"), dict) else {}
    payload = {
        "policy": "Each product records its selected Origin route. Verified fixed bindings use the accepted OTPU asset; adaptive bindings use the accepted OTH+JSON bundle. Explicit exemplar-driven mode uses an isolated reference OPJU copy. Asset registry, data, style and export acceptance gates remain required.",
        "one_to_one_policy": "No product may claim one-to-one replication unless reference and generated graphs use identical per-plot X/Y data and mappings, then pass save/reopen readback, native 600 dpi export, exact decoded-pixel comparison, and manual preview.",
        "summary": summary,
        "products": products,
    }
    (reports / "template_format_executor_summary.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    lines = [
        "# Template-format product executor",
        "",
        "- Origin route: each product below reports the actual selected route and decision; skipped or blocked exports do not claim a completed route.",
        "- Fixed route: a verified `.otpu` asset with the matching fixed data-binding contract.",
        "- Adaptive route: the accepted `.oth` + JSON bundle and the current product's validated data bindings.",
        "- Explicit exemplar-driven mode: an isolated reference OPJU copy with mapped worksheet replacement.",
        "- Asset rule: registry validation and the existing data, style and export acceptance gates apply to the selected route.",
        "- Exactness rule: compare only graphs built from identical per-plot X/Y data and mappings; one-to-one replication is not claimed until save/reopen readback, native 600 dpi export, zero decoded-pixel difference, and manual preview all pass.",
        "- Style rule: line width, fonts, axes, layers, plot types, legend geometry, and other graph formatting are compared with the selected exemplar rather than forced to global constants.",
        "",
        f"- Run root: {render_output_path(run_root, project_root=project_root)}",
        f"- Product count: {summary.get('product_count', '')}",
        f"- Accepted/success count: {summary.get('accepted_count', summary.get('success_count', ''))}",
        f"- Blocked count: {summary.get('blocked_count', '')}",
        f"- Failed count: {summary.get('failed_count', '')}",
    ]
    for product in products:
        if not isinstance(product, dict):
            continue
        decision = product.get("origin_style_decision")
        decision = decision if isinstance(decision, dict) else {}
        selected_mode = decision.get("selected_mode") or product.get("template_format_mode") or "not executed"
        reason = str(decision.get("reason_code") or "")
        lines.append(
            f"- {product.get('product_key') or product.get('type') or 'Product'}: "
            f"{selected_mode}" + (f" ({reason})" if reason else "")
        )
    (reports / "template_format_executor_summary.md").write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def _normalize_origin_style_mode(value: object) -> str:
    mode = str(value or "auto").strip().casefold()
    if mode not in {"auto", "otpu", "oth-json"}:
        raise ValueError(
            "origin_style_mode must be one of: auto, otpu, oth-json"
        )
    return mode


def _style_asset_display_path(product: ProductContext, path: object) -> str:
    if path is None:
        return ""
    text = str(path).strip()
    if not text:
        return ""
    return _product_output_path(product.type_root.parent, Path(text))


def _style_execution_decision(
    product: ProductContext,
    *,
    requested_mode: str,
    selected_mode: str,
    reason_code: str,
    message: str,
    current_series_count: int,
    contract_series_count: int,
    asset: object | None,
    ok: bool = True,
    fixed_binding_match: bool = False,
    candidate_assets_allowed: bool = False,
) -> dict[str, object]:
    runtime_kind = str(getattr(asset, "runtime_asset_kind", "") or "")
    selected_path = (
        getattr(asset, "runtime_asset_path", None)
        if runtime_kind == "otpu"
        else getattr(asset, "format_theme_path", None)
    )
    return {
        "ok": ok,
        "requested_mode": requested_mode,
        "selected_mode": selected_mode,
        "style_execution_mode": (
            "exact_contract_otpu"
            if selected_mode == "otpu"
            else (
                "variable_structure_oth_json"
                if selected_mode == "oth-json"
                else "existing_template_resolution"
            )
        ),
        "reason_code": reason_code,
        "message": message,
        "current_series_count": current_series_count,
        "contract_series_count": contract_series_count,
        "series_count_matches_contract": (
            contract_series_count > 0
            and current_series_count == contract_series_count
        ),
        "selected_asset_kind": runtime_kind,
        "selected_asset_path": _style_asset_display_path(product, selected_path),
        "selected_style_snapshot_path": _style_asset_display_path(
            product,
            getattr(asset, "style_snapshot_path", None),
        ),
        "selected_data_snapshot_path": _style_asset_display_path(
            product,
            getattr(asset, "data_snapshot_path", None),
        ),
        "automatic_error_fallback": False,
        "otpu_one_to_one_allowed": bool(
            selected_mode == "otpu" and fixed_binding_match
        ),
        "fixed_binding_match": bool(fixed_binding_match),
        "candidate_assets_allowed": bool(candidate_assets_allowed),
        "adaptive_series_cardinality": bool(
            selected_mode == "oth-json"
            and contract_series_count > 0
            and current_series_count != contract_series_count
        ),
    }


def _style_execution_metadata(decision: dict[str, object] | None) -> dict[str, object]:
    if not isinstance(decision, dict):
        return {}
    return {
        "style_execution_mode": decision.get("style_execution_mode", ""),
        "style_execution_reason_code": decision.get("reason_code", ""),
        "origin_style_mode_requested": decision.get("requested_mode", "auto"),
        "current_series_count": decision.get("current_series_count", 0),
        "contract_series_count": decision.get("contract_series_count", 0),
        "selected_style_asset_kind": decision.get("selected_asset_kind", ""),
        "selected_style_asset_path": decision.get("selected_asset_path", ""),
        "selected_style_snapshot_path": decision.get(
            "selected_style_snapshot_path", ""
        ),
        "selected_data_snapshot_path": decision.get(
            "selected_data_snapshot_path", ""
        ),
        "automatic_error_fallback": False,
        "otpu_one_to_one_allowed": bool(
            decision.get("otpu_one_to_one_allowed")
        ),
        "adaptive_series_cardinality": bool(
            decision.get("adaptive_series_cardinality")
        ),
    }


def _attach_style_execution_decision(
    result: dict[str, object],
    decision: dict[str, object] | None,
) -> dict[str, object]:
    if not isinstance(decision, dict):
        return result
    payload = dict(result)
    payload["origin_style_decision"] = dict(decision)
    processing = (
        dict(payload.get("origin_processing", {}))
        if isinstance(payload.get("origin_processing"), dict)
        else {}
    )
    processing.update(_style_execution_metadata(decision))
    payload["origin_processing"] = processing
    return payload


def _saved_theme_reference_policy(
    style_asset: object | None,
    decision: dict[str, object] | None,
    *,
    asset_only: bool,
) -> tuple[Path | None, str, bool]:
    if str((decision or {}).get("selected_mode") or "") == "oth-json":
        return None, "", False
    return (
        getattr(style_asset, "template_opju_path", None),
        str(getattr(style_asset, "graph_page", "") or ""),
        bool(asset_only),
    )


def _binding_contract_for_asset(
    product_key: str,
    asset: object | None,
) -> tuple[object | None, str]:
    contract_path = getattr(asset, "binding_contract_path", None)
    if contract_path is None:
        return None, "binding contract path is missing"
    try:
        contracts = load_template_binding_contracts(contract_path)
    except (OSError, ValueError) as exc:
        return None, str(exc)
    key = (
        str(product_key)
        .strip()
        .casefold()
        .replace("-", "_")
        .replace(" ", "_")
        .replace("/", "_")
    )
    contract = contracts.get(key)
    if contract is None:
        return None, f"binding contract does not contain {product_key}"
    if not bool(getattr(contract, "ready", False)):
        return None, str(getattr(contract, "reason", "") or "binding contract is not ready")
    return contract, ""


def _adaptive_asset_complete(asset: object | None) -> tuple[bool, str]:
    if asset is None:
        return False, "adaptive OTH+JSON asset is unavailable"
    if str(getattr(asset, "runtime_asset_kind", "") or "") != "oth_json":
        return False, "adaptive style resolver did not return runtime_asset_kind=oth_json"
    required = {
        "format_theme": getattr(asset, "format_theme_path", None),
        "style_snapshot": getattr(asset, "style_snapshot_path", None),
        "data_snapshot": getattr(asset, "data_snapshot_path", None),
    }
    missing = [
        name
        for name, value in required.items()
        if value is None or not Path(value).is_file()
    ]
    if missing:
        return False, "adaptive OTH+JSON asset is incomplete: " + ", ".join(missing)
    return True, ""


def _resolve_origin_style_execution_route(
    project_root: Path,
    product: ProductContext,
    *,
    requested_mode: str,
    asset_only: bool = False,
) -> tuple[dict[str, object], object | None]:
    mode = _normalize_origin_style_mode(requested_mode)
    try:
        headers, rows = objects_io._read_processed_csv(product.processed_data)
    except (OSError, ValueError) as exc:
        return (
            _style_execution_decision(
                product,
                requested_mode=mode,
                selected_mode="blocked",
                reason_code="processed_csv_invalid",
                message=str(exc),
                current_series_count=0,
                contract_series_count=0,
                asset=None,
                ok=False,
            ),
            None,
        )
    plot_pairs = objects_io._processed_csv_plot_pairs(product, headers)
    current_count = len(plot_pairs)
    if current_count <= 0:
        return (
            _style_execution_decision(
                product,
                requested_mode=mode,
                selected_mode="blocked",
                reason_code="processed_csv_binding_invalid",
                message="Processed CSV headers do not form valid plot pairs.",
                current_series_count=0,
                contract_series_count=0,
                asset=None,
                ok=False,
            ),
            None,
        )

    try:
        exact_asset = _origin_style_registry_mod.resolve_origin_runtime_style_asset(
            project_root,
            product.product_key,
        )
    except (OSError, ValueError) as exc:
        return (
            _style_execution_decision(
                product,
                requested_mode=mode,
                selected_mode="blocked",
                reason_code="runtime_asset_registry_invalid",
                message=str(exc),
                current_series_count=current_count,
                contract_series_count=0,
                asset=None,
                ok=False,
            ),
            None,
        )
    legacy_oth_asset = None
    if exact_asset is not None and str(
        getattr(exact_asset, "runtime_asset_kind", "") or ""
    ) != "otpu":
        if str(getattr(exact_asset, "runtime_asset_kind", "") or "") == "oth":
            legacy_oth_asset = exact_asset
        exact_asset = None

    adaptive_asset = None
    adaptive_resolved = False
    adaptive_error = ""

    def get_adaptive_asset():
        nonlocal adaptive_asset, adaptive_resolved, adaptive_error
        if not adaptive_resolved:
            adaptive_resolved = True
            try:
                adaptive_asset = _origin_style_registry_mod.resolve_origin_adaptive_style_asset(
                    project_root,
                    product.product_key,
                    allow_candidate=mode == "oth-json",
                )
            except (OSError, ValueError) as exc:
                adaptive_error = str(exc)
        return adaptive_asset

    # A matching fixed binding has no dependency on the adaptive candidate.
    if mode == "oth-json" or (mode == "auto" and exact_asset is None):
        get_adaptive_asset()
        if mode == "oth-json" and adaptive_error:
            return (
                _style_execution_decision(
                    product,
                    requested_mode=mode,
                    selected_mode="blocked",
                    reason_code="adaptive_asset_registry_invalid",
                    message=adaptive_error,
                    current_series_count=current_count,
                    contract_series_count=0,
                    asset=None,
                    ok=False,
                    candidate_assets_allowed=True,
                ),
                None,
            )

    contract_asset = exact_asset or adaptive_asset
    contract, contract_error = _binding_contract_for_asset(
        product.product_key,
        contract_asset,
    )
    contract_count = int(getattr(contract, "source_series_count", 0) or 0)
    xps_non_in_situ_bi4f_scope = bool(
        product.product_key != "XPS_non_in_situ"
        or re.search(r"\bBi\s*4f\b", str(product.graph_title), re.IGNORECASE)
    )

    if mode == "otpu":
        if exact_asset is None:
            decision = _style_execution_decision(
                product,
                requested_mode=mode,
                selected_mode="blocked",
                reason_code="verified_otpu_unavailable",
                message="A verified OTPU runtime asset is not available.",
                current_series_count=current_count,
                contract_series_count=contract_count,
                asset=None,
                ok=False,
            )
            return decision, None
        try:
            binding = otpu_binding._prepare_verified_otpu_binding(
                product,
                headers,
                rows,
                contract_path=getattr(exact_asset, "binding_contract_path", None),
            )
        except (OSError, ValueError) as exc:
            binding = {"ok": False, "message": str(exc)}
        if not bool(binding.get("ok")):
            return (
                _style_execution_decision(
                    product,
                    requested_mode=mode,
                    selected_mode="blocked",
                    reason_code="verified_otpu_binding_mismatch",
                    message=str(binding.get("message") or "OTPU binding failed."),
                    current_series_count=current_count,
                    contract_series_count=contract_count,
                    asset=exact_asset,
                    ok=False,
                ),
                None,
            )
        return (
            _style_execution_decision(
                product,
                requested_mode=mode,
                selected_mode="otpu",
                reason_code="explicit_verified_otpu",
                message="Explicit OTPU mode selected the exact fixed binding.",
                current_series_count=current_count,
                contract_series_count=contract_count,
                asset=exact_asset,
                fixed_binding_match=True,
            ),
            exact_asset,
        )

    if mode == "oth-json":
        if not xps_non_in_situ_bi4f_scope:
            return (
                _style_execution_decision(
                    product,
                    requested_mode=mode,
                    selected_mode="blocked",
                    reason_code="xps_non_in_situ_bi4f_scope_mismatch",
                    message=(
                        "The accepted XPS non-in-situ OTH+JSON asset is reviewed for Bi 4f only; "
                        "a different XPS region requires its own reviewed style and annotation contract."
                    ),
                    current_series_count=current_count,
                    contract_series_count=contract_count,
                    asset=adaptive_asset,
                    ok=False,
                    candidate_assets_allowed=True,
                ),
                None,
            )
        complete, message = _adaptive_asset_complete(get_adaptive_asset())
        if not complete:
            return (
                _style_execution_decision(
                    product,
                    requested_mode=mode,
                    selected_mode="blocked",
                    reason_code="adaptive_oth_json_unavailable",
                    message=message,
                    current_series_count=current_count,
                    contract_series_count=contract_count,
                    asset=adaptive_asset,
                    ok=False,
                    candidate_assets_allowed=True,
                ),
                None,
            )
        if contract is None:
            return (
                _style_execution_decision(
                    product,
                    requested_mode=mode,
                    selected_mode="blocked",
                    reason_code="adaptive_binding_contract_invalid",
                    message=contract_error,
                    current_series_count=current_count,
                    contract_series_count=0,
                    asset=adaptive_asset,
                    ok=False,
                    candidate_assets_allowed=True,
                ),
                None,
            )
        explicit_source_validation = otpu_binding._strict_adaptive_source_validation(
            contract,
            headers,
            rows,
            [(x_col - 1, y_col - 1) for x_col, y_col in plot_pairs],
        )
        if not bool(explicit_source_validation.get("ok")):
            return (
                _style_execution_decision(
                    product,
                    requested_mode=mode,
                    selected_mode="blocked",
                    reason_code="adaptive_source_binding_invalid",
                    message=str(
                        explicit_source_validation.get("message")
                        or "Adaptive CSV binding is invalid."
                    ),
                    current_series_count=current_count,
                    contract_series_count=contract_count,
                    asset=adaptive_asset,
                    ok=False,
                    candidate_assets_allowed=True,
                ),
                None,
            )
        return (
            _style_execution_decision(
                product,
                requested_mode=mode,
                selected_mode="oth-json",
                reason_code="explicit_adaptive_oth_json",
                message="Explicit OTH+JSON mode selected the adaptive style path.",
                current_series_count=current_count,
                contract_series_count=contract_count,
                asset=adaptive_asset,
                candidate_assets_allowed=True,
            ),
            adaptive_asset,
        )

    if exact_asset is None:
        complete, _message = _adaptive_asset_complete(get_adaptive_asset())
        if complete:
            if not xps_non_in_situ_bi4f_scope:
                return (
                    _style_execution_decision(
                        product,
                        requested_mode=mode,
                        selected_mode="blocked",
                        reason_code="xps_non_in_situ_bi4f_scope_mismatch",
                        message=(
                            "The accepted XPS non-in-situ adaptive asset is reviewed for Bi 4f only."
                        ),
                        current_series_count=current_count,
                        contract_series_count=contract_count,
                        asset=adaptive_asset,
                        ok=False,
                    ),
                    None,
                )
            return (
                _style_execution_decision(
                    product,
                    requested_mode=mode,
                    selected_mode="oth-json",
                    reason_code="accepted_adaptive_asset_without_fixed_otpu",
                    message="No fixed OTPU runtime exists; accepted adaptive OTH+JSON was selected.",
                    current_series_count=current_count,
                    contract_series_count=contract_count,
                    asset=adaptive_asset,
                ),
                adaptive_asset,
            )
        if legacy_oth_asset is not None:
            return (
                _style_execution_decision(
                    product,
                    requested_mode=mode,
                    selected_mode="legacy-oth",
                    reason_code="accepted_legacy_oth_runtime",
                    message="Accepted legacy OTH runtime behavior was preserved.",
                    current_series_count=current_count,
                    contract_series_count=0,
                    asset=legacy_oth_asset,
                ),
                legacy_oth_asset,
            )
        if not asset_only:
            return (
                _style_execution_decision(
                    product,
                    requested_mode=mode,
                    selected_mode="existing-template",
                    reason_code="no_project_runtime_asset",
                    message="No project runtime asset was selected; existing template resolution remains active.",
                    current_series_count=current_count,
                    contract_series_count=0,
                    asset=None,
                ),
                None,
            )
        return (
            _style_execution_decision(
                product,
                requested_mode=mode,
                selected_mode="blocked",
                reason_code="asset_only_runtime_asset_unavailable",
                message="Asset-only mode requires a verified OTPU or accepted adaptive OTH+JSON asset.",
                current_series_count=current_count,
                contract_series_count=0,
                asset=None,
                ok=False,
            ),
            None,
        )
    if contract is None:
        return (
            _style_execution_decision(
                product,
                requested_mode=mode,
                selected_mode="blocked",
                reason_code="fixed_binding_contract_invalid",
                message=contract_error,
                current_series_count=current_count,
                contract_series_count=0,
                asset=exact_asset,
                ok=False,
            ),
            None,
        )
    if current_count == contract_count:
        try:
            binding = otpu_binding._prepare_verified_otpu_binding(
                product,
                headers,
                rows,
                contract_path=getattr(exact_asset, "binding_contract_path", None),
            )
        except (OSError, ValueError) as exc:
            binding = {"ok": False, "message": str(exc)}
        if not bool(binding.get("ok")):
            if product.product_key in {"UV-vis DRS", "Tauc", "XRD"}:
                source_validation = otpu_binding._strict_adaptive_source_validation(
                    contract,
                    headers,
                    rows,
                    [(x_col - 1, y_col - 1) for x_col, y_col in plot_pairs],
                )
                adaptive_complete, adaptive_error = _adaptive_asset_complete(get_adaptive_asset())
                if source_validation.get("ok") and adaptive_complete:
                    return (
                        _style_execution_decision(
                            product,
                            requested_mode=mode,
                            selected_mode="oth-json",
                            reason_code=(
                                "fixed_cardinality_semantics_select_adaptive_xrd"
                                if product.product_key == "XRD"
                                else "fixed_cardinality_semantics_select_adaptive_uvvis"
                            ),
                            message=(
                                "Current XRD shared-X columns carry one final reference-card role but "
                                "do not carry the reviewed fixed multi-book/layer binding; accepted OTH+JSON was selected."
                                if product.product_key == "XRD"
                                else "Current UV-vis columns are valid spectra but do not carry the "
                                "reviewed hidden/visible fixed-template roles; accepted OTH+JSON was selected."
                            ),
                            current_series_count=current_count,
                            contract_series_count=contract_count,
                            asset=adaptive_asset,
                        ),
                        adaptive_asset,
                    )
                if source_validation.get("ok") and not adaptive_complete:
                    binding = {
                        **binding,
                        "message": str(binding.get("message") or "OTPU binding failed.")
                        + f" Adaptive route unavailable: {adaptive_error}",
                    }
            return (
                _style_execution_decision(
                    product,
                    requested_mode=mode,
                    selected_mode="blocked",
                    reason_code="fixed_cardinality_semantic_binding_mismatch",
                    message=str(binding.get("message") or "OTPU binding failed."),
                    current_series_count=current_count,
                    contract_series_count=contract_count,
                    asset=exact_asset,
                    ok=False,
                ),
                None,
            )
        return (
            _style_execution_decision(
                product,
                requested_mode=mode,
                selected_mode="otpu",
                reason_code="auto_exact_fixed_binding_match",
                message="Current CSV exactly matches the fixed OTPU binding contract.",
                current_series_count=current_count,
                contract_series_count=contract_count,
                asset=exact_asset,
                fixed_binding_match=True,
            ),
            exact_asset,
        )

    source_pairs = [
        (x_col - 1, y_col - 1) for x_col, y_col in plot_pairs
    ]
    if not xps_non_in_situ_bi4f_scope:
        return (
            _style_execution_decision(
                product,
                requested_mode=mode,
                selected_mode="blocked",
                reason_code="xps_non_in_situ_bi4f_scope_mismatch",
                message=(
                    "The accepted XPS non-in-situ adaptive asset is reviewed for Bi 4f only."
                ),
                current_series_count=current_count,
                contract_series_count=contract_count,
                asset=adaptive_asset,
                ok=False,
            ),
            None,
        )
    source_validation = otpu_binding._strict_adaptive_source_validation(
        contract,
        headers,
        rows,
        source_pairs,
    )
    if not bool(source_validation.get("ok")):
        return (
            _style_execution_decision(
                product,
                requested_mode=mode,
                selected_mode="blocked",
                reason_code="cardinality_and_semantic_binding_mismatch",
                message=str(source_validation.get("message") or "CSV binding is invalid."),
                current_series_count=current_count,
                contract_series_count=contract_count,
                asset=exact_asset,
                ok=False,
            ),
            None,
        )
    complete, adaptive_error = _adaptive_asset_complete(get_adaptive_asset())
    if not complete:
        return (
            _style_execution_decision(
                product,
                requested_mode=mode,
                selected_mode="blocked",
                reason_code="cardinality_mismatch_without_accepted_adaptive_asset",
                message=adaptive_error,
                current_series_count=current_count,
                contract_series_count=contract_count,
                asset=exact_asset,
                ok=False,
            ),
            None,
        )
    return (
        _style_execution_decision(
            product,
            requested_mode=mode,
            selected_mode="oth-json",
            reason_code="auto_series_cardinality_mismatch_only",
            message=(
                "The current CSV is semantically valid and differs from the fixed OTPU "
                "contract only in series cardinality; accepted adaptive OTH+JSON was selected."
            ),
            current_series_count=current_count,
            contract_series_count=contract_count,
            asset=adaptive_asset,
        ),
        adaptive_asset,
    )
