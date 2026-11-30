from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import shutil

from src.core import origin_style_assets as _origin_style_assets_mod
from src.core import template_numeric as _template_numeric_mod
from src.core import template_product_builder as _template_product_builder_mod
from src.core.file_utils import file_sha256
from src.core.origin_runtime import copy_runtime_artifact as _copy_runtime_artifact
from src.core.template_inputs import invalidate_processed_table
from src.core.template_product_builder import _strict_style_readback
from src.core.template_product_common import ProductContext
from src.core.template_product_common import _product_output_path
from src.core.template_style_validation import _validate_raman_reopened_plot_styles
from src.core.template_style_validation import _validate_xps_in_situ_reopened_plot_styles
from src.core.template_style_validation import _validate_xps_non_in_situ_reopened_plot_styles
from src.origin import conformance as _origin_conformance_mod
from src.origin import operations as _origin_operations_mod
from src.origin import style_mimic as _origin_style_mimic_mod
from src.origin.operations import quote_labtalk
from src.origin.style_registry import origin_style_file_sha256
from src.origin.user_style import ResolvedPlotStyle
from src.core.template_format import conformance as _conformance_mod
from src.core.template_format import legends_styles
from src.core.template_format import objects_io
from src.core.template_format import otpu_binding
from src.core.template_format import otpu_workbook
from src.core.template_format import spectroscopy_policies
from src.core.template_format import user_style_overrides
from src.core.template_format.constants import VERIFIED_GRAPH_TEMPLATE_PRODUCTS


_XPS_KEYS = {"XPS_in_situ", "XPS_non_in_situ"}


@dataclass
class _VerifiedOtpuRun:
    """State carried through one verified-OTPU export, filled phase by phase."""

    product: ProductContext
    style: ResolvedPlotStyle
    template_path: Path
    template_sha256: str
    headers: list[str]
    rows: list[list[object]]
    binding: dict[str, object]
    plan_payload: dict[str, object]
    runtime_template: Path | None = None
    runtime_origin: Path | None = None
    runtime_png: Path | None = None
    runtime_tif: Path | None = None
    reference_style: dict[str, object] | None = None
    reference_data: object = None
    runtime_theme: Path | None = None
    runtime_reference: dict[str, object] | None = None
    # Set while plotting.
    workbook: dict[str, object] | None = None
    validation_rows: list[list[object]] | None = None
    graph_name: str = ""
    post_plot_style: dict[str, object] | None = None
    render_refresh: object = None
    # Set by the save/reopen audit.
    product_style: dict[str, object] | None = None
    tauc_guide_cleanup_validation: dict[str, object] | None = None
    product_axis_titles: dict[str, object] | None = None
    strict_readback: object = None
    conformance: dict[str, object] | None = None
    current_data_snapshot: object = None
    current_data_validation: dict[str, object] | None = None
    raman_plot_style_validation: dict[str, object] | None = None
    xps_plot_style_validation: dict[str, object] | None = None
    # The style with the user's explicit fields; ``style`` is its template baseline.
    user_style: ResolvedPlotStyle | None = None
    user_style_overrides: dict[str, object] | None = None

    def failure(self, message: object, **extra: object) -> dict[str, object]:
        return {"ok": False, "message": message, "template_format_plan": self.plan_payload, **extra}


def _export_verified_graph_template_product_with_origin(
    operations: object,
    product: ProductContext,
    style: ResolvedPlotStyle,
    style_asset: object,
    *,
    runtime_dir: Path,
) -> dict[str, object]:
    # The reviewed template is reproduced and audited with the baseline style;
    # the user's explicit overrides are applied and verified afterwards.
    run, failure = _prepare_verified_otpu_run(product, style.template_baseline(), style_asset, runtime_dir)
    if failure is not None:
        return failure
    run.user_style = style
    for phase in (
        _plot_verified_otpu_graph,
        _save_reopen_and_audit_verified_otpu_graph,
        _apply_verified_otpu_user_style_overrides,
    ):
        failure = phase(operations, run)
        if failure is not None:
            return failure
    return _export_verified_otpu_artifacts(operations, run)


def _apply_verified_otpu_user_style_overrides(operations: object, run: _VerifiedOtpuRun) -> dict[str, object] | None:
    record, message = user_style_overrides.apply_and_verify_user_style_overrides(
        operations,
        run.product,
        run.user_style or run.style,
        graph_name=run.graph_name,
        runtime_origin=run.runtime_origin,
    )
    if record.get("requested"):
        run.user_style_overrides = record
    if message:
        return run.failure(message, user_style_overrides=record)
    return None


def _prepare_verified_otpu_run(
    product: ProductContext,
    style: ResolvedPlotStyle,
    style_asset: object,
    runtime_dir: Path,
) -> tuple[_VerifiedOtpuRun | None, dict[str, object] | None]:
    """Check the asset, bind the current data and stage the runtime copies."""
    template_path = Path(str(getattr(style_asset, "runtime_asset_path", "") or ""))
    template_sha256 = str(getattr(style_asset, "runtime_asset_sha256", "") or "")
    if (
        product.product_key not in VERIFIED_GRAPH_TEMPLATE_PRODUCTS
        or str(getattr(style_asset, "runtime_asset_kind", "")) != "otpu"
        or not template_path.is_file()
        or template_path.suffix.casefold() != ".otpu"
    ):
        return None, {
            "ok": False,
            "message": "Verified graph-template export received an unsupported or missing runtime asset.",
        }
    if origin_style_file_sha256(template_path) != template_sha256:
        return None, {
            "ok": False,
            "message": "Verified graph-template asset hash changed before Origin execution.",
        }
    headers, rows = objects_io._read_processed_csv(product.processed_data)
    binding = otpu_binding._prepare_verified_otpu_binding(
        product,
        headers,
        rows,
        contract_path=getattr(style_asset, "binding_contract_path", None),
    )
    plan_payload = {
        "data_type": product.product_key,
        "status": "ready" if binding.get("ok") else "blocked",
        "mode": "verified_graph_template",
        "graph_page": binding.get("graph_page") or getattr(style_asset, "graph_page", ""),
        "style_package_path": _product_output_path(
            product.type_root.parent,
            template_path,
        ),
        "can_execute": bool(binding.get("ok")),
        "one_to_one_claim_allowed": False,
        "warnings": [] if binding.get("ok") else [binding.get("message")],
    }
    run = _VerifiedOtpuRun(
        product=product,
        style=style,
        template_path=template_path,
        template_sha256=template_sha256,
        headers=headers,
        rows=rows,
        binding=binding,
        plan_payload=plan_payload,
    )
    if not binding.get("ok"):
        return None, run.failure(
            str(binding.get("message") or f"{product.product_key} OTPU binding is blocked."),
            template_binding=binding,
        )

    runtime = Path(runtime_dir)
    run.runtime_template = runtime / template_path.name
    run.runtime_origin = runtime / product.origin_file.name
    run.runtime_png = runtime / product.preview_png.name
    run.runtime_tif = runtime / product.figure_tif.name
    shutil.copy2(template_path, run.runtime_template)
    reference_style_path = getattr(style_asset, "style_snapshot_path", None)
    reference_style = objects_io._load_json_object(reference_style_path)
    if not isinstance(reference_style, dict) or reference_style.get("status") != "extracted":
        return None, run.failure(f"Verified {product.product_key} OTPU export requires its saved style snapshot.")
    run.reference_style = reference_style
    reference_data_path = getattr(style_asset, "data_snapshot_path", None)
    reference_data = objects_io._load_json_object(reference_data_path)
    if product.product_key in {"Raman", "photocurrent", "Mott-Schottky", "UV-vis DRS", "Tauc", *_XPS_KEYS} and (
        not isinstance(reference_data, dict)
        or str(reference_data.get("status") or "") != "ready"
    ):
        return None, run.failure(f"Verified {product.product_key} OTPU export requires its saved data snapshot.")
    run.reference_data = reference_data
    if product.product_key == "photocurrent":
        reference_axis_titles = spectroscopy_policies._validate_photocurrent_axis_titles(reference_style, headers)
        if not reference_axis_titles.get("ok"):
            return None, run.failure(
                str(reference_axis_titles["message"]),
                photocurrent_axis_titles=reference_axis_titles,
            )
    if product.product_key in {"EIS", "EPR", "PL", "photocurrent"}:
        theme_path = Path(str(getattr(style_asset, "format_theme_path", "") or ""))
        if not theme_path.is_file() or theme_path.suffix.casefold() != ".oth":
            return None, run.failure(f"Verified {product.product_key} OTPU export requires its reviewed OTH asset.")
        run.runtime_theme = runtime / theme_path.name
        shutil.copy2(theme_path, run.runtime_theme)
    run.runtime_reference = {
        "ok": True,
        "reference_kind": "validated_project_style_snapshot",
        "style_snapshot_path": _product_output_path(
            product.type_root.parent,
            Path(reference_style_path),
        ),
        "reference_opju_loaded": False,
        "used_as_product_base": False,
    }
    return run, None


def _plot_verified_otpu_graph(operations: object, run: _VerifiedOtpuRun) -> dict[str, object] | None:
    """Fresh project, current-data workbook, template plot, post-plot styling and legend layout."""
    product = run.product
    binding = run.binding
    reset = operations.new_project()
    if not getattr(reset, "ok", False):
        return run.failure(getattr(reset, "message", "Could not start a fresh Origin project."))
    workbook = otpu_workbook._populate_verified_otpu_workbook(
        operations,
        product,
        run.headers,
        run.rows,
        binding,
    )
    if not workbook.get("ok"):
        return run.failure(
            str(workbook.get("message") or f"Processed {product.product_key} workbook preparation failed."),
            template_binding=binding,
        )
    run.workbook = workbook
    # EPR writes through the shared Origin processor; XPS writes through
    # _write_processed_csv below.  Later readback must use the transformed data.
    if product.product_key == "EPR":
        invalidate_processed_table(product.processed_data)
    _validation_headers, validation_rows = objects_io._read_processed_csv(product.processed_data)
    if product.product_key == "Raman":
        # The worksheet stores the top spectrum with its recorded display shift.
        validation_rows = spectroscopy_policies._raman_display_rows(
            validation_rows,
            dict(workbook.get("raman_band_layout") or {}),
        )
    run.validation_rows = validation_rows
    book_name = str(workbook["book_name"])
    created = operations.create_graph_from_xy_pairs_template(
        str(binding["graph_page"]),
        run.runtime_template,
        book_name,
        list(binding["xy_ranges"]),
        plot_type=str(binding["plot_type"]),
        rescale=False,
        legend=False,
        group_plots=bool(binding.get("group_plots", False)),
        plot_format_contracts=list(binding.get("plot_format_contracts") or []),
    )
    if not getattr(created, "ok", False):
        return run.failure(getattr(created, "message", f"Verified {product.product_key} OTPU plot failed."))
    graph_name = str(created.payload.get("graph_name") or binding["graph_page"])
    run.graph_name = graph_name
    page_mask_override = binding.get("page_mask_override")
    if page_mask_override is not None:
        mask_display = operations.run_labtalk(
            f'win -a "{quote_labtalk(graph_name)}"; page.mask={int(page_mask_override)};'
        )
        if not getattr(mask_display, "ok", False):
            return run.failure(f"Verified {product.product_key} masked-point display policy failed.")
    post_plot_style = otpu_workbook._apply_verified_otpu_post_plot_style(
        operations,
        product,
        graph_name,
        run.reference_style,
        run.style,
        runtime_theme=run.runtime_theme,
        reference_data=run.reference_data,
    )
    if not post_plot_style.get("ok"):
        return run.failure(
            str(post_plot_style.get("message") or f"Verified {product.product_key} detached style replay failed."),
            template_binding=binding,
            post_plot_style=post_plot_style,
        )
    run.post_plot_style = post_plot_style
    run.render_refresh = objects_io._refresh_graph_for_export(operations, graph_name)
    legend_layout = legends_styles._place_native_legend(operations, graph_name, product)
    if not getattr(legend_layout, "ok", False):
        return run.failure(
            getattr(legend_layout, "message", "native legend layout failed"),
            native_legend_layout=getattr(legend_layout, "payload", {}),
        )
    widened = (getattr(legend_layout, "payload", {}) or {}).get("axes_widened_for_legend")
    if widened:
        # The axes now differ from the reviewed ones; audit them as current-data ranges.
        axis_range_policy = dict(run.post_plot_style.get("axis_range_policy") or {})
        run.post_plot_style = {
            **run.post_plot_style,
            "axis_range_policy": {**axis_range_policy, "range_changed": True, "widened_for_legend": widened},
        }
    return None


def _save_reopen_and_audit_verified_otpu_graph(operations: object, run: _VerifiedOtpuRun) -> dict[str, object] | None:
    """Save, reopen and check the reopened graph's style and data against the reference."""
    product = run.product
    graph_name = run.graph_name
    post_plot_style = run.post_plot_style
    reference_style = run.reference_style
    saved = operations.save_project(run.runtime_origin)
    if not getattr(saved, "ok", False) or not run.runtime_origin.is_file():
        return run.failure(getattr(saved, "message", f"Verified {product.product_key} OPJU save failed."))
    operations.new_project()
    reopened = operations.load_project(run.runtime_origin)
    if not getattr(reopened, "ok", False):
        return run.failure(getattr(reopened, "message", f"Verified {product.product_key} OPJU reopen failed."))
    pages_result = operations.list_worksheets()
    pages = getattr(pages_result, "payload", {}).get("pages", [])
    graph_pages = [
        str(page.get("name"))
        for page in pages
        if isinstance(page, dict) and page.get("type") == "graph"
    ]
    if graph_pages.count(graph_name) != 1:
        return run.failure(
            f"Saved {product.product_key} graph page {graph_name!r} was not uniquely present after reopen.",
            available_graph_pages=graph_pages,
        )
    product_snapshot = _origin_style_mimic_mod.read_graph_style_snapshot(
        operations,
        graph_name,
        source_label=product.origin_file.name,
        graph_pages=graph_pages,
        prefer_custom_rgb=product.product_key == "Mott-Schottky",
    )
    product_style = product_snapshot.to_dict()
    run.product_style = product_style
    run.tauc_guide_cleanup_validation = {"ok": True, "status": "not_required"}
    if product.product_key == "Tauc" and not bool(post_plot_style.get("reference_fit_guides_preserved")):
        run.tauc_guide_cleanup_validation = spectroscopy_policies._validate_tauc_reference_guides_removed(
            operations,
            graph_name,
            product_style,
        )
        if not run.tauc_guide_cleanup_validation.get("ok"):
            return run.failure(
                "Changed-data Tauc reference guides remained after save/reopen.",
                product_style=product_style,
                tauc_guide_cleanup_validation=run.tauc_guide_cleanup_validation,
            )
    if product.product_key == "BET":
        expected_y_title = str(post_plot_style.get("y_title") or "")
        actual_y_title = str((product_style.get("audit_string_values") or {}).get("yl.text$") or "")
        if not expected_y_title or actual_y_title != expected_y_title:
            return run.failure(
                f"Verified BET Y-axis title after reopen is {actual_y_title!r}, expected {expected_y_title!r}.",
                product_style=product_style,
            )
    if product.product_key == "photocurrent":
        run.product_axis_titles = spectroscopy_policies._validate_photocurrent_axis_titles(
            product_style,
            run.headers,
        )
        if not run.product_axis_titles.get("ok"):
            return run.failure(
                str(run.product_axis_titles["message"]),
                photocurrent_axis_titles=run.product_axis_titles,
            )
    run.strict_readback = _strict_style_readback(product_style)
    axis_range_policy = post_plot_style.get("axis_range_policy")
    conformance = _origin_conformance_mod.compare_style_snapshots(
        _conformance_mod._verified_otpu_conformance_reference(
            product.product_key,
            reference_style,
            product_style,
            data_range_changed=bool(
                (axis_range_policy or {}).get("range_changed") if isinstance(axis_range_policy, dict) else False
            ),
        ),
        product_snapshot,
        required_line_width_pt=_conformance_mod._verified_otpu_required_line_width_pt(
            product.product_key,
            run.style,
        ),
        require_axis_title_bold=_conformance_mod._verified_otpu_axis_title_bold_policy(
            product.product_key,
            reference_style,
        ),
    ).to_dict()
    conformance["reference_source"] = run.runtime_reference["reference_kind"]
    run.conformance = conformance
    if (
        product.product_key in {"Raman", "Mott-Schottky", "UV-vis DRS", "Tauc", *_XPS_KEYS}
        and str(conformance.get("status") or "").casefold() == "fail"
    ):
        return run.failure(
            f"Verified {product.product_key} style conformance failed after save/reopen.",
            conformance=conformance,
            product_style=product_style,
        )
    run.current_data_snapshot = _origin_style_assets_mod.read_graph_data_snapshot(
        operations,
        graph_name,
        source_label=product.origin_file.name,
    )
    run.current_data_validation = _template_numeric_mod._validate_verified_current_data(
        product.product_key,
        run.validation_rows,
        list(run.binding["xy_ranges"]),
        run.current_data_snapshot,
    )
    if not run.current_data_validation.get("ok"):
        return run.failure(
            str(
                run.current_data_validation.get("message")
                or f"Reopened {product.product_key} graph data did not match the processed CSV."
            ),
            current_data_validation=run.current_data_validation,
        )
    run.raman_plot_style_validation = (
        _validate_raman_reopened_plot_styles(run.reference_data, run.current_data_snapshot)
        if product.product_key == "Raman"
        else {"ok": True, "status": "not_required"}
    )
    if not run.raman_plot_style_validation.get("ok"):
        return run.failure(
            str(
                run.raman_plot_style_validation.get("message")
                or "Reopened Raman per-layer plot styles differ from the reviewed snapshot."
            ),
            raman_plot_style_validation=run.raman_plot_style_validation,
        )
    run.xps_plot_style_validation = (
        _validate_xps_in_situ_reopened_plot_styles(run.reference_data, run.current_data_snapshot)
        if product.product_key == "XPS_in_situ"
        else _validate_xps_non_in_situ_reopened_plot_styles(run.reference_data, run.current_data_snapshot)
        if product.product_key == "XPS_non_in_situ"
        else {"ok": True, "status": "not_required"}
    )
    if not run.xps_plot_style_validation.get("ok"):
        return run.failure(
            str(
                run.xps_plot_style_validation.get("message")
                or "Reopened XPS plot styles differ from the reviewed snapshot."
            ),
            xps_plot_style_validation=run.xps_plot_style_validation,
        )
    return None


def _export_verified_otpu_artifacts(operations: object, run: _VerifiedOtpuRun) -> dict[str, object]:
    """Export PNG/TIF, confirm the OTPU source is unchanged, publish and report."""
    product = run.product
    style = run.style
    graph_name = run.graph_name
    runtime_origin, runtime_png, runtime_tif = run.runtime_origin, run.runtime_png, run.runtime_tif
    png = operations.export_graph(graph_name, runtime_png, "png", dpi=style.export_dpi)
    tif = _template_product_builder_mod._export_native_tif_with_physical_validation(
        operations,
        graph_name,
        runtime_tif,
        dpi=style.export_dpi,
    )
    metadata_warning = (
        objects_io._strip_raster_metadata(runtime_png, dpi=style.export_dpi)
        if runtime_png.exists()
        else ""
    )
    if (
        not getattr(png, "ok", False)
        or not bool(tif.get("ok"))
        or any(
            not path.is_file() or path.stat().st_size == 0
            for path in (runtime_origin, runtime_png, runtime_tif)
        )
    ):
        return run.failure(
            f"Verified {product.product_key} Origin artifact export failed.",
            tif_resolution_evidence=tif.get("evidence", {}),
        )
    if file_sha256(run.template_path) != run.template_sha256:
        return run.failure(f"Verified {product.product_key} OTPU source changed during Origin execution.")
    operations.new_project()
    _copy_runtime_artifact(runtime_origin, product.origin_file)
    _copy_runtime_artifact(runtime_png, product.preview_png)
    _copy_runtime_artifact(runtime_tif, product.figure_tif)
    is_xps = product.product_key in _XPS_KEYS
    return {
        "ok": True,
        "message": (
            f"Origin verified-OTPU {product.product_key} export succeeded without loading "
            "a reference OPJU."
        ),
        "template_format_plan": run.plan_payload,
        "origin_processing": {
            "required": True,
            "applied": True,
            "method": "fresh_graph_verified_otpu_explicit_xy",
            "processing_location": "Origin fresh project with verified project-local OTPU and explicit current-data X/Y ranges",
            "style_contract": _conformance_mod._verified_otpu_style_contract(product.product_key),
            "runtime_asset_kind": "otpu",
            "runtime_asset_path": _product_output_path(
                product.type_root.parent,
                run.template_path,
            ),
            "runtime_asset_sha256": run.template_sha256,
            "graph_page": graph_name,
            "neutral_runtime": True,
            "reference_opju_used_as_product_base": False,
            "reference_opju_loaded": False,
            "current_data_validation": run.current_data_validation,
            "raman_plot_style_validation": run.raman_plot_style_validation,
            "xps_plot_style_validation": run.xps_plot_style_validation,
            "template_binding": run.binding,
            "workbook_preparation": run.workbook,
            "post_plot_style": run.post_plot_style,
            "tauc_guide_cleanup_validation": run.tauc_guide_cleanup_validation,
            "photocurrent_axis_titles": run.product_axis_titles,
            "render_refresh": run.render_refresh,
            "raster_metadata_stripped": not bool(metadata_warning),
            "metadata_warnings": [metadata_warning] if metadata_warning else [],
            "tif_resolution_evidence": tif.get("evidence", {}),
            **({"user_style_overrides": run.user_style_overrides} if run.user_style_overrides else {}),
        },
        "external_reference_preview": run.runtime_reference,
        "exemplar_style": run.reference_style,
        "product_style": run.product_style,
        "strict_style_readback": run.strict_readback,
        "conformance": run.conformance,
        "current_data_snapshot": run.current_data_snapshot,
        "current_data_validation": run.current_data_validation,
        "raman_plot_style_validation": run.raman_plot_style_validation,
        "xps_plot_style_validation": run.xps_plot_style_validation,
        "reopened_graph": graph_name,
        "tif_resolution_evidence": tif.get("evidence", {}),
        "line_width_policy_pt": _conformance_mod._verified_otpu_required_line_width_pt(
            product.product_key,
            style,
        ),
        "axis_title_bold_policy": _conformance_mod._verified_otpu_axis_title_bold_policy(
            product.product_key,
            run.reference_style,
        ),
        "photocurrent_axis_titles": run.product_axis_titles,
        "xps_component_fill": {
            "required": is_xps,
            "applied": is_xps and bool(run.xps_plot_style_validation.get("ok")),
            "method": (
                "verified_otpu_native_component_fill_with_shared_background_helpers"
                if is_xps
                else "not_required"
            ),
        },
    }
