from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import json

from src.core.output_sanitizer import render_output_path
from src.core.template_product_builder import TemplateProductBuilderOptions
from src.core.template_product_builder import run_template_product_builder_all_types
from src.origin.operations import shared_origin_session
from src.origin.style_registry import origin_style_asset_read_scope
from src.core.template_format import export_base
from src.core.template_format import routing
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
    routing._normalize_origin_style_mode(options.origin_style_mode)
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
