from __future__ import annotations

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
from src.core.template_format import objects_io
from src.core.template_format import otpu_binding
from src.core.template_format import otpu_workbook
from src.core.template_format import spectroscopy_policies
from src.core.template_format.constants import VERIFIED_GRAPH_TEMPLATE_PRODUCTS

def _export_verified_graph_template_product_with_origin(
    operations: object,
    product: ProductContext,
    style: ResolvedPlotStyle,
    style_asset: object,
    *,
    runtime_dir: Path,
) -> dict[str, object]:
    template_path = Path(str(getattr(style_asset, "runtime_asset_path", "") or ""))
    template_sha256 = str(getattr(style_asset, "runtime_asset_sha256", "") or "")
    if (
        product.product_key not in VERIFIED_GRAPH_TEMPLATE_PRODUCTS
        or str(getattr(style_asset, "runtime_asset_kind", "")) != "otpu"
        or not template_path.is_file()
        or template_path.suffix.casefold() != ".otpu"
    ):
        return {
            "ok": False,
            "message": "Verified graph-template export received an unsupported or missing runtime asset.",
        }
    if origin_style_file_sha256(template_path) != template_sha256:
        return {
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
    if not binding.get("ok"):
        return {
            "ok": False,
            "message": str(
                binding.get("message")
                or f"{product.product_key} OTPU binding is blocked."
            ),
            "template_format_plan": plan_payload,
            "template_binding": binding,
        }

    runtime = Path(runtime_dir)
    runtime_template = runtime / template_path.name
    runtime_origin = runtime / product.origin_file.name
    runtime_png = runtime / product.preview_png.name
    runtime_tif = runtime / product.figure_tif.name
    shutil.copy2(template_path, runtime_template)
    reference_style_path = getattr(style_asset, "style_snapshot_path", None)
    reference_style = objects_io._load_json_object(reference_style_path)
    if not isinstance(reference_style, dict) or reference_style.get("status") != "extracted":
        return {
            "ok": False,
            "message": (
                f"Verified {product.product_key} OTPU export requires its saved style snapshot."
            ),
            "template_format_plan": plan_payload,
        }
    reference_data_path = getattr(style_asset, "data_snapshot_path", None)
    reference_data = objects_io._load_json_object(reference_data_path)
    if product.product_key in {"Raman", "photocurrent", "Mott-Schottky", "UV-vis DRS", "Tauc", "XPS_in_situ", "XPS_non_in_situ"} and (
        not isinstance(reference_data, dict)
        or str(reference_data.get("status") or "") != "ready"
    ):
        return {
            "ok": False,
            "message": (
                f"Verified {product.product_key} OTPU export requires its saved data snapshot."
            ),
            "template_format_plan": plan_payload,
        }
    reference_axis_titles: dict[str, object] | None = None
    if product.product_key == "photocurrent":
        reference_axis_titles = spectroscopy_policies._validate_photocurrent_axis_titles(
            reference_style,
            headers,
        )
        if not reference_axis_titles.get("ok"):
            return {
                "ok": False,
                "message": str(reference_axis_titles["message"]),
                "template_format_plan": plan_payload,
                "photocurrent_axis_titles": reference_axis_titles,
            }
    runtime_theme: Path | None = None
    if product.product_key in {"EIS", "EPR", "PL", "photocurrent"}:
        theme_path = Path(str(getattr(style_asset, "format_theme_path", "") or ""))
        if not theme_path.is_file() or theme_path.suffix.casefold() != ".oth":
            return {
                "ok": False,
                "message": f"Verified {product.product_key} OTPU export requires its reviewed OTH asset.",
                "template_format_plan": plan_payload,
            }
        runtime_theme = runtime / theme_path.name
        shutil.copy2(theme_path, runtime_theme)
    runtime_reference = {
        "ok": True,
        "reference_kind": "validated_project_style_snapshot",
        "style_snapshot_path": _product_output_path(
            product.type_root.parent,
            Path(reference_style_path),
        ),
        "reference_opju_loaded": False,
        "used_as_product_base": False,
    }

    reset = operations.new_project()
    if not getattr(reset, "ok", False):
        return {
            "ok": False,
            "message": getattr(reset, "message", "Could not start a fresh Origin project."),
            "template_format_plan": plan_payload,
        }
    workbook = otpu_workbook._populate_verified_otpu_workbook(
        operations,
        product,
        headers,
        rows,
        binding,
    )
    if not workbook.get("ok"):
        return {
            "ok": False,
            "message": str(
                workbook.get("message")
                or f"Processed {product.product_key} workbook preparation failed."
            ),
            "template_format_plan": plan_payload,
            "template_binding": binding,
        }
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
    book_name = str(workbook["book_name"])
    created = operations.create_graph_from_xy_pairs_template(
        str(binding["graph_page"]),
        runtime_template,
        book_name,
        list(binding["xy_ranges"]),
        plot_type=str(binding["plot_type"]),
        rescale=False,
        legend=False,
        group_plots=bool(binding.get("group_plots", False)),
        plot_format_contracts=list(binding.get("plot_format_contracts") or []),
    )
    if not getattr(created, "ok", False):
        return {
            "ok": False,
            "message": getattr(
                created,
                "message",
                f"Verified {product.product_key} OTPU plot failed.",
            ),
            "template_format_plan": plan_payload,
        }
    graph_name = str(created.payload.get("graph_name") or binding["graph_page"])
    page_mask_override = binding.get("page_mask_override")
    if page_mask_override is not None:
        mask_display = operations.run_labtalk(
            f'win -a "{quote_labtalk(graph_name)}"; page.mask={int(page_mask_override)};'
        )
        if not getattr(mask_display, "ok", False):
            return {
                "ok": False,
                "message": f"Verified {product.product_key} masked-point display policy failed.",
                "template_format_plan": plan_payload,
            }
    post_plot_style = otpu_workbook._apply_verified_otpu_post_plot_style(
        operations,
        product,
        graph_name,
        reference_style,
        style,
        runtime_theme=runtime_theme,
        reference_data=reference_data,
    )
    if not post_plot_style.get("ok"):
        return {
            "ok": False,
            "message": str(
                post_plot_style.get("message")
                or f"Verified {product.product_key} detached style replay failed."
            ),
            "template_format_plan": plan_payload,
            "template_binding": binding,
            "post_plot_style": post_plot_style,
        }
    render_refresh = objects_io._refresh_graph_for_export(operations, graph_name)
    legend_layout = _origin_operations_mod.avoid_native_legend_overlap(operations, graph_name)
    if not getattr(legend_layout, "ok", False):
        return {
            "ok": False,
            "message": getattr(legend_layout, "message", "native legend layout failed"),
            "template_format_plan": plan_payload,
            "native_legend_layout": getattr(legend_layout, "payload", {}),
        }
    saved = operations.save_project(runtime_origin)
    if not getattr(saved, "ok", False) or not runtime_origin.is_file():
        return {
            "ok": False,
            "message": getattr(
                saved,
                "message",
                f"Verified {product.product_key} OPJU save failed.",
            ),
            "template_format_plan": plan_payload,
        }
    operations.new_project()
    reopened = operations.load_project(runtime_origin)
    if not getattr(reopened, "ok", False):
        return {
            "ok": False,
            "message": getattr(
                reopened,
                "message",
                f"Verified {product.product_key} OPJU reopen failed.",
            ),
            "template_format_plan": plan_payload,
        }
    pages_result = operations.list_worksheets()
    pages = getattr(pages_result, "payload", {}).get("pages", [])
    graph_pages = [
        str(page.get("name"))
        for page in pages
        if isinstance(page, dict) and page.get("type") == "graph"
    ]
    if graph_pages.count(graph_name) != 1:
        return {
            "ok": False,
            "message": (
                f"Saved {product.product_key} graph page {graph_name!r} was not uniquely "
                "present after reopen."
            ),
            "template_format_plan": plan_payload,
            "available_graph_pages": graph_pages,
        }
    product_snapshot = _origin_style_mimic_mod.read_graph_style_snapshot(
        operations,
        graph_name,
        source_label=product.origin_file.name,
        graph_pages=graph_pages,
        prefer_custom_rgb=product.product_key == "Mott-Schottky",
    )
    product_style = product_snapshot.to_dict()
    tauc_guide_cleanup_validation: dict[str, object] = {
        "ok": True,
        "status": "not_required",
    }
    if (
        product.product_key == "Tauc"
        and not bool(post_plot_style.get("reference_fit_guides_preserved"))
    ):
        tauc_guide_cleanup_validation = spectroscopy_policies._validate_tauc_reference_guides_removed(
            operations,
            graph_name,
            product_style,
        )
        if not tauc_guide_cleanup_validation.get("ok"):
            return {
                "ok": False,
                "message": "Changed-data Tauc reference guides remained after save/reopen.",
                "template_format_plan": plan_payload,
                "product_style": product_style,
                "tauc_guide_cleanup_validation": tauc_guide_cleanup_validation,
            }
    product_axis_titles: dict[str, object] | None = None
    if product.product_key == "BET":
        expected_y_title = str(post_plot_style.get("y_title") or "")
        actual_y_title = str((product_style.get("audit_string_values") or {}).get("yl.text$") or "")
        if not expected_y_title or actual_y_title != expected_y_title:
            return {
                "ok": False,
                "message": f"Verified BET Y-axis title after reopen is {actual_y_title!r}, expected {expected_y_title!r}.",
                "template_format_plan": plan_payload,
                "product_style": product_style,
            }
    if product.product_key == "photocurrent":
        product_axis_titles = spectroscopy_policies._validate_photocurrent_axis_titles(
            product_style,
            headers,
        )
        if not product_axis_titles.get("ok"):
            return {
                "ok": False,
                "message": str(product_axis_titles["message"]),
                "template_format_plan": plan_payload,
                "photocurrent_axis_titles": product_axis_titles,
            }
    strict_readback = _strict_style_readback(product_style)
    conformance = _origin_conformance_mod.compare_style_snapshots(
        _conformance_mod._verified_otpu_conformance_reference(
            product.product_key,
            reference_style,
            product_style,
            data_range_changed=bool(
                (post_plot_style.get("axis_range_policy") or {}).get("range_changed")
                if isinstance(post_plot_style.get("axis_range_policy"), dict)
                else False
            ),
        ),
        product_snapshot,
        required_line_width_pt=_conformance_mod._verified_otpu_required_line_width_pt(
            product.product_key,
            style,
        ),
        require_axis_title_bold=_conformance_mod._verified_otpu_axis_title_bold_policy(
            product.product_key,
            reference_style,
        ),
    ).to_dict()
    conformance["reference_source"] = runtime_reference["reference_kind"]
    if (
        product.product_key in {"Raman", "Mott-Schottky", "UV-vis DRS", "Tauc", "XPS_in_situ", "XPS_non_in_situ"}
        and str(conformance.get("status") or "").casefold() == "fail"
    ):
        return {
            "ok": False,
            "message": (
                f"Verified {product.product_key} style conformance failed after save/reopen."
            ),
            "template_format_plan": plan_payload,
            "conformance": conformance,
            "product_style": product_style,
        }
    current_data_snapshot = _origin_style_assets_mod.read_graph_data_snapshot(
        operations,
        graph_name,
        source_label=product.origin_file.name,
    )
    current_data_validation = _template_numeric_mod._validate_verified_current_data(
        product.product_key,
        validation_rows,
        list(binding["xy_ranges"]),
        current_data_snapshot,
    )
    if not current_data_validation.get("ok"):
        return {
            "ok": False,
            "message": str(
                current_data_validation.get("message")
                or f"Reopened {product.product_key} graph data did not match the processed CSV."
            ),
            "template_format_plan": plan_payload,
            "current_data_validation": current_data_validation,
        }
    raman_plot_style_validation = (
        _validate_raman_reopened_plot_styles(reference_data, current_data_snapshot)
        if product.product_key == "Raman"
        else {"ok": True, "status": "not_required"}
    )
    if not raman_plot_style_validation.get("ok"):
        return {
            "ok": False,
            "message": str(
                raman_plot_style_validation.get("message")
                or "Reopened Raman per-layer plot styles differ from the reviewed snapshot."
            ),
            "template_format_plan": plan_payload,
            "raman_plot_style_validation": raman_plot_style_validation,
        }
    xps_plot_style_validation = (
        _validate_xps_in_situ_reopened_plot_styles(reference_data, current_data_snapshot)
        if product.product_key == "XPS_in_situ"
        else _validate_xps_non_in_situ_reopened_plot_styles(
            reference_data,
            current_data_snapshot,
        )
        if product.product_key == "XPS_non_in_situ"
        else {"ok": True, "status": "not_required"}
    )
    if not xps_plot_style_validation.get("ok"):
        return {
            "ok": False,
            "message": str(
                xps_plot_style_validation.get("message")
                or "Reopened XPS plot styles differ from the reviewed snapshot."
            ),
            "template_format_plan": plan_payload,
            "xps_plot_style_validation": xps_plot_style_validation,
        }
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
        return {
            "ok": False,
            "message": f"Verified {product.product_key} Origin artifact export failed.",
            "template_format_plan": plan_payload,
            "tif_resolution_evidence": tif.get("evidence", {}),
        }
    if file_sha256(template_path) != template_sha256:
        return {
            "ok": False,
            "message": (
                f"Verified {product.product_key} OTPU source changed during Origin execution."
            ),
            "template_format_plan": plan_payload,
        }
    operations.new_project()
    _copy_runtime_artifact(runtime_origin, product.origin_file)
    _copy_runtime_artifact(runtime_png, product.preview_png)
    _copy_runtime_artifact(runtime_tif, product.figure_tif)
    return {
        "ok": True,
        "message": (
            f"Origin verified-OTPU {product.product_key} export succeeded without loading "
            "a reference OPJU."
        ),
        "template_format_plan": plan_payload,
        "origin_processing": {
            "required": True,
            "applied": True,
            "method": "fresh_graph_verified_otpu_explicit_xy",
            "processing_location": "Origin fresh project with verified project-local OTPU and explicit current-data X/Y ranges",
            "style_contract": _conformance_mod._verified_otpu_style_contract(product.product_key),
            "runtime_asset_kind": "otpu",
            "runtime_asset_path": _product_output_path(
                product.type_root.parent,
                template_path,
            ),
            "runtime_asset_sha256": template_sha256,
            "graph_page": graph_name,
            "neutral_runtime": True,
            "reference_opju_used_as_product_base": False,
            "reference_opju_loaded": False,
            "current_data_validation": current_data_validation,
            "raman_plot_style_validation": raman_plot_style_validation,
            "xps_plot_style_validation": xps_plot_style_validation,
            "template_binding": binding,
            "workbook_preparation": workbook,
            "post_plot_style": post_plot_style,
            "tauc_guide_cleanup_validation": tauc_guide_cleanup_validation,
            "photocurrent_axis_titles": product_axis_titles,
            "render_refresh": render_refresh,
            "raster_metadata_stripped": not bool(metadata_warning),
            "metadata_warnings": [metadata_warning] if metadata_warning else [],
            "tif_resolution_evidence": tif.get("evidence", {}),
        },
        "external_reference_preview": runtime_reference,
        "exemplar_style": reference_style,
        "product_style": product_style,
        "strict_style_readback": strict_readback,
        "conformance": conformance,
        "current_data_snapshot": current_data_snapshot,
        "current_data_validation": current_data_validation,
        "raman_plot_style_validation": raman_plot_style_validation,
        "xps_plot_style_validation": xps_plot_style_validation,
        "reopened_graph": graph_name,
        "tif_resolution_evidence": tif.get("evidence", {}),
        "line_width_policy_pt": _conformance_mod._verified_otpu_required_line_width_pt(
            product.product_key,
            style,
        ),
        "axis_title_bold_policy": _conformance_mod._verified_otpu_axis_title_bold_policy(
            product.product_key,
            reference_style,
        ),
        "photocurrent_axis_titles": product_axis_titles,
        "xps_component_fill": {
            "required": product.product_key in {"XPS_in_situ", "XPS_non_in_situ"},
            "applied": product.product_key in {"XPS_in_situ", "XPS_non_in_situ"} and bool(xps_plot_style_validation.get("ok")),
            "method": (
                "verified_otpu_native_component_fill_with_shared_background_helpers"
                if product.product_key in {"XPS_in_situ", "XPS_non_in_situ"}
                else "not_required"
            ),
        },
    }
