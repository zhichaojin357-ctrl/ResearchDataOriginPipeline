"""Origin style asset export plan building and execution."""
from __future__ import annotations

import json
import shutil
import tempfile
from datetime import datetime
from pathlib import Path

from src.core.output_sanitizer import render_output_path, scrub_output_text
from src.origin import operations as _origin_operations_mod
from src.origin.operations import safe_origin_name
from src.origin import style_mimic as _style_mimic_mod

from . import models as _models_mod
from . import data_snapshot as _data_snapshot_mod


def build_origin_style_asset_export_plan(
    project_root: Path,
    run_root: Path | None,
    asset_root: Path | None = None,
    *,
    template_plan: Path | None = None,
    template_opju: Path | None = None,
    product_key: str | None = None,
    data_type: str | None = None,
    graph_page: str | None = None,
) -> _models_mod.OriginStyleAssetExportPlan:
    root = asset_root or project_root / _models_mod.DEFAULT_STYLE_ASSET_ROOT
    if template_plan is not None:
        items = [
            _models_mod._export_item_from_template_plan_row(project_root, root, raw)
            for raw in _models_mod._load_template_plan_items(template_plan)
        ]
        return _models_mod.OriginStyleAssetExportPlan(project_root=project_root, run_root=run_root or Path(), asset_root=root, items=items)
    if template_opju is not None:
        if not product_key or not graph_page:
            raise ValueError("--product-key and --graph-page are required with --template-opju")
        source = template_opju if template_opju.is_absolute() else project_root / template_opju
        slug = safe_origin_name(product_key, "Style")
        item = _models_mod.OriginStyleAssetExportItem(
            product_key=product_key,
            data_type=data_type or product_key,
            status="accepted",
            graph_page=graph_page,
            origin_file=source,
            format_theme_path=root / "format_themes" / f"{slug}.oth",
            graph_template_path=root / "graph_templates" / f"{slug}.otpu",
            style_snapshot_path=root / "snapshots" / f"{slug}.json",
            data_snapshot_path=root / "data_snapshots" / f"{slug}.json",
            template_opju_path=root / "reference_opju" / f"{slug}.opju",
            source_mode="direct_template_opju",
        )
        return _models_mod.OriginStyleAssetExportPlan(project_root=project_root, run_root=run_root or Path(), asset_root=root, items=[item])
    if run_root is None:
        raise ValueError("--run-root is required unless --template-opju is supplied")
    accepted = _models_mod._accepted_comparison_items(run_root)
    items: list[_models_mod.OriginStyleAssetExportItem] = []
    for product_type, comparison in accepted.items():
        metadata = _models_mod._metadata_for_product(run_root, product_type)
        if not metadata:
            continue
        product_dir = Path(str(metadata.get("__product_dir") or ""))
        generated_origin_file = _models_mod._metadata_artifact_path(product_dir, metadata.get("origin_file"), "origin_files")
        theme_source = _models_mod._theme_source_opju_from_metadata(run_root, metadata) or generated_origin_file
        if theme_source is None or not theme_source.is_file():
            continue
        product_key = str(metadata.get("product_key") or product_type)
        data_type = str(metadata.get("data_type") or product_type)
        graph_page = _models_mod._theme_graph_page_from_metadata(metadata)
        if not graph_page:
            continue
        slug = safe_origin_name(product_key, "Style")
        items.append(
            _models_mod.OriginStyleAssetExportItem(
                product_key=product_key,
                data_type=data_type,
                status=str(metadata.get("status") or comparison.get("status") or ""),
                graph_page=graph_page,
                origin_file=theme_source,
                format_theme_path=root / "format_themes" / f"{slug}.oth",
                graph_template_path=root / "graph_templates" / f"{slug}.otpu",
                style_snapshot_path=root / "snapshots" / f"{slug}.json",
                data_snapshot_path=root / "data_snapshots" / f"{slug}.json",
                template_opju_path=root / "reference_opju" / f"{slug}.opju",
                preview_png=_models_mod._metadata_artifact_path(product_dir, metadata.get("preview_png"), "figures_preview"),
                reference_preview_png=_models_mod._metadata_artifact_path(product_dir, metadata.get("reference_preview_png"), "reference_exports"),
                comparison_png=_models_mod._run_artifact_path(run_root, comparison.get("side_by_side_png")),
                preview_rms=_models_mod._to_float(comparison.get("preview_rms")),
            )
        )
    return _models_mod.OriginStyleAssetExportPlan(project_root=project_root, run_root=run_root, asset_root=root, items=items)


def export_origin_style_assets(
    project_root: Path,
    run_root: Path | None = None,
    *,
    asset_root: Path | None = None,
    with_origin: bool = False,
    template_plan: Path | None = None,
    template_opju: Path | None = None,
    product_key: str | None = None,
    data_type: str | None = None,
    graph_page: str | None = None,
) -> dict[str, object]:
    plan = build_origin_style_asset_export_plan(
        project_root,
        run_root,
        asset_root,
        template_plan=template_plan,
        template_opju=template_opju,
        product_key=product_key,
        data_type=data_type,
        graph_page=graph_page,
    )
    plan.asset_root.mkdir(parents=True, exist_ok=True)
    (plan.asset_root / "format_themes").mkdir(parents=True, exist_ok=True)
    (plan.asset_root / "graph_templates").mkdir(parents=True, exist_ok=True)
    (plan.asset_root / "snapshots").mkdir(parents=True, exist_ok=True)
    (plan.asset_root / "data_snapshots").mkdir(parents=True, exist_ok=True)
    (plan.asset_root / "reference_opju").mkdir(parents=True, exist_ok=True)
    (plan.asset_root / "previews").mkdir(parents=True, exist_ok=True)
    exported: list[dict[str, object]] = []
    exported_items: list[_models_mod.OriginStyleAssetExportItem] = []
    failures: list[dict[str, object]] = []
    if with_origin:
        operations = _origin_operations_mod.connect_origin(entrypoint="Origin.Application", isolated=True, visible=False)
        runtime_dirs_to_cleanup: list[Path] = []
        try:
            for item in plan.items:
                runtime_dir = Path(tempfile.mkdtemp(prefix="rdop_style_asset_"))
                runtime_dirs_to_cleanup.append(runtime_dir)
                runtime_source = runtime_dir / f"{safe_origin_name(item.product_key, 'Template')}{item.origin_file.suffix}"
                try:
                    shutil.copy2(item.origin_file, runtime_source)
                except OSError as exc:
                    failures.append(
                        {
                            "product_key": item.product_key,
                            "message": scrub_output_text(
                                f"template OPJU working-copy creation failed: {exc}",
                                project_root=project_root,
                            ),
                        }
                    )
                    continue
                operations.new_project()
                loaded = operations.load_project(runtime_source)
                if not getattr(loaded, "ok", False):
                    failures.append({"product_key": item.product_key, "message": getattr(loaded, "message", "load failed")})
                    continue
                if item.style_source_theme_path is not None:
                    applied = operations.apply_graph_theme(item.graph_page, item.style_source_theme_path)
                    if not getattr(applied, "ok", False):
                        failures.append(
                            {
                                "product_key": item.product_key,
                                "message": scrub_output_text(
                                    getattr(applied, "message", "style source theme apply failed"),
                                    project_root=project_root,
                                ),
                                "style_source_theme": render_output_path(
                                    item.style_source_theme_path,
                                    project_root=project_root,
                                ),
                            }
                        )
                        continue
                if item.template_opju_path is not None:
                    item.template_opju_path.parent.mkdir(parents=True, exist_ok=True)
                    runtime_template_opju = runtime_dir / f"{safe_origin_name(item.product_key, 'Template')}_reference{item.template_opju_path.suffix}"
                    saved_project = operations.save_project(runtime_template_opju)
                    if not getattr(saved_project, "ok", False):
                        failures.append({"product_key": item.product_key, "message": scrub_output_text(getattr(saved_project, "message", "project-local template OPJU save failed"), project_root=project_root)})
                        continue
                    if not runtime_template_opju.is_file():
                        failures.append({"product_key": item.product_key, "message": "project-local template OPJU save did not produce a file"})
                        continue
                    shutil.copy2(runtime_template_opju, item.template_opju_path)
                if item.style_snapshot_path is not None:
                    item.style_snapshot_path.parent.mkdir(parents=True, exist_ok=True)
                    item.style_snapshot_path.write_text(
                        json.dumps(
                            _style_mimic_mod.read_graph_style_snapshot(
                                operations,
                                item.graph_page,
                                source_label=item.origin_file.name,
                                prefer_custom_rgb=item.product_key == "Mott-Schottky",
                            ).to_dict(),
                            ensure_ascii=False,
                            indent=2,
                        ),
                        encoding="utf-8",
                    )
                if item.data_snapshot_path is not None:
                    item.data_snapshot_path.parent.mkdir(parents=True, exist_ok=True)
                    item.data_snapshot_path.write_text(
                        json.dumps(_data_snapshot_mod.read_graph_data_snapshot(operations, item.graph_page, source_label=item.origin_file.name), ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                saved = operations.save_graph_theme(item.graph_page, item.format_theme_path)
                if not getattr(saved, "ok", False):
                    failures.append({"product_key": item.product_key, "message": scrub_output_text(getattr(saved, "message", "format theme save failed"), project_root=project_root)})
                    continue
                if not item.format_theme_path.is_file() or item.format_theme_path.stat().st_size <= 0:
                    failures.append({"product_key": item.product_key, "message": "format theme save did not produce a non-empty file"})
                    continue
                saved_template = None
                if item.graph_template_path is not None:
                    runtime_graph_template = runtime_dir / f"{safe_origin_name(item.product_key, 'Template')}.otpu"
                    saved_template = operations.save_graph_template(item.graph_page, runtime_graph_template)
                graph_template_warning = ""
                if saved_template is not None and not getattr(saved_template, "ok", False):
                    graph_template_warning = scrub_output_text(
                        getattr(saved_template, "message", "graph template save failed"),
                        project_root=project_root,
                    )
                if item.graph_template_path is not None:
                    if runtime_graph_template.is_file():
                        item.graph_template_path.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(runtime_graph_template, item.graph_template_path)
                    elif not graph_template_warning:
                        graph_template_warning = "graph template save did not produce a file"
                exported.append(
                    {
                        "product_key": item.product_key,
                        "format_theme": render_output_path(item.format_theme_path, project_root=project_root),
                        "graph_template": render_output_path(item.graph_template_path, project_root=project_root)
                        if item.graph_template_path and item.graph_template_path.is_file()
                        else "",
                        "graph_template_warning": graph_template_warning,
                        "style_snapshot": render_output_path(item.style_snapshot_path, project_root=project_root)
                        if item.style_snapshot_path
                        else "",
                        "data_snapshot": render_output_path(item.data_snapshot_path, project_root=project_root)
                        if item.data_snapshot_path
                        else "",
                        "template_opju": render_output_path(item.template_opju_path, project_root=project_root)
                        if item.template_opju_path
                        else "",
                        "style_source_product_key": item.style_source_product_key,
                        "style_source_theme": render_output_path(item.style_source_theme_path, project_root=project_root)
                        if item.style_source_theme_path
                        else "",
                    }
                )
                exported_items.append(item)
        finally:
            try:
                close_result = operations.close()
            except Exception as exc:
                failures.append(
                    {
                        "message": scrub_output_text(
                            f"Origin lifecycle close failed: {type(exc).__name__}: {exc}",
                            project_root=project_root,
                        ),
                        "failure_stage": "origin_close",
                    }
                )
            else:
                if not getattr(close_result, "ok", False):
                    failures.append(
                        {
                            "message": scrub_output_text(
                                getattr(
                                    close_result,
                                    "message",
                                    "Origin lifecycle close did not confirm success.",
                                ),
                                project_root=project_root,
                            ),
                            "failure_stage": "origin_close",
                        }
                    )
            for runtime_dir in runtime_dirs_to_cleanup:
                shutil.rmtree(runtime_dir, ignore_errors=True)
    else:
        failures.append({"message": "Origin export was not requested; pass --with-origin to create .oth format theme files."})

    manifest_path = plan.asset_root / "manifest.json"
    entries = []
    for item in exported_items:
        preview = _models_mod._copy_preview(item.preview_png, plan.asset_root, item.product_key, "preview")
        reference = _models_mod._copy_preview(item.reference_preview_png, plan.asset_root, item.product_key, "reference")
        comparison = _models_mod._copy_preview(item.comparison_png, plan.asset_root, item.product_key, "comparison")
        manifest_item = _models_mod.OriginStyleAssetExportItem(
            product_key=item.product_key,
            data_type=item.data_type,
            status=item.status,
            graph_page=item.graph_page,
            origin_file=item.origin_file,
            format_theme_path=item.format_theme_path,
            graph_template_path=item.graph_template_path if item.graph_template_path and item.graph_template_path.is_file() else None,
            style_snapshot_path=item.style_snapshot_path if item.style_snapshot_path and item.style_snapshot_path.is_file() else None,
            data_snapshot_path=item.data_snapshot_path if item.data_snapshot_path and item.data_snapshot_path.is_file() else None,
            template_opju_path=item.template_opju_path if item.template_opju_path and item.template_opju_path.is_file() else None,
            preview_png=preview,
            reference_preview_png=reference,
            comparison_png=comparison,
            preview_rms=item.preview_rms,
            source_mode=item.source_mode,
            style_source_product_key=item.style_source_product_key,
            style_source_theme_path=item.style_source_theme_path,
        )
        entries.append(manifest_item.manifest_entry(plan.asset_root))

    if entries:
        entries = _models_mod._merge_origin_style_manifest_entries(manifest_path, entries)
        manifest = _models_mod._origin_style_manifest_for_write(manifest_path)
        manifest.update(
            {
                "schema_version": _models_mod._origin_style_manifest_schema_version_for_write(manifest_path),
                "generated_at": datetime.now().isoformat(timespec="seconds"),
                "asset_root": render_output_path(plan.asset_root, project_root=project_root),
                "origin_dependency_boundary": "Formal plotting dispatch is manifest-driven: accepted products use their validated fixed .otpu route or accepted OTH+JSON adaptive route, while reference_opju copies remain isolated evidence/recovery assets. Newly harvested .oth/.otpu assets remain quarantined until a fresh-project replay uses identical explicit per-plot X/Y data and mappings, saves and reopens the generated OPJU, exports native 600 dpi, has zero decoded-pixel difference, passes the axis-title gate, and passes manual preview.",
                "assets": entries,
            }
        )
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "asset_root": render_output_path(plan.asset_root, project_root=project_root),
        "manifest": render_output_path(manifest_path, project_root=project_root),
        "planned_count": len(plan.items),
        "exported_count": len(exported),
        "failure_count": len(failures),
        "exported": exported,
        "failures": failures,
    }
