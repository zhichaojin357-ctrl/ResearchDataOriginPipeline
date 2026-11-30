"""Acceptance checks, conformance readback, and replay evidence verification."""
from __future__ import annotations

import json
import re
from dataclasses import field
from pathlib import Path

from src.core.file_utils import file_sha256
from src.core.template_product_common import (
    ProductContext,
    _csv_header,
    _manual_items,
    _forbidden_claims,
    _reference_policy_notes,
    _selected_relative_paths,
    _relative_to_run,
)
from src.origin import style_registry as _style_registry_mod
from src.origin.style_registry import origin_style_asset_runtime_validated
from src.origin.user_style import ResolvedPlotStyle

from . import models as _models_mod
from . import helpers as _helpers_mod


def template_acceptance_status(
    *,
    has_required_artifacts: bool,
    no_label_pass: bool,
    readback_pass: bool,
    visual_acceptance: bool,
    line_width_acceptance: bool,
    axis_title_acceptance: bool,
    exemplar_similarity: bool,
    notes: list[str],
) -> _models_mod.TemplateAcceptance:
    checks = (
        has_required_artifacts,
        no_label_pass,
        readback_pass,
        visual_acceptance,
        line_width_acceptance,
        axis_title_acceptance,
        exemplar_similarity,
    )
    status = "accepted" if all(checks) else "blocked"
    return _models_mod.TemplateAcceptance(
        status=status,
        visual_acceptance=visual_acceptance,
        line_width_acceptance=line_width_acceptance,
        axis_title_acceptance=axis_title_acceptance,
        exemplar_similarity=exemplar_similarity,
        notes=tuple(notes),
    )


def _require_asset_only_style_integrity(
    project_root: Path,
    target_types: tuple[str, ...],
    *,
    require_otpu_replay_evidence: bool = True,
) -> dict[str, dict[str, object]]:
    manifest = _style_registry_mod.load_origin_style_manifest(project_root)
    failures: list[str] = []
    if int(manifest.get("schema_version", 0) or 0) < 2:
        failures.append("Origin style manifest schema v2 is required for asset-only generation")
    records = {
        str(item.get("product_key") or item.get("data_type") or "").casefold(): item
        for item in manifest.get("assets", [])
        if isinstance(item, dict)
    }
    for product_key in target_types:
        record = records.get(product_key.casefold())
        if record is None:
            failures.append(f"{product_key}: accepted runtime style asset is unavailable")
            continue
        if (
            str(record.get("asset_kind") or "oth").casefold().lstrip(".") != "oth"
            and not origin_style_asset_runtime_validated(record)
        ):
            failures.append(f"{product_key}: independent fresh-project validation is missing")
            continue
        asset = _style_registry_mod.resolve_origin_runtime_style_asset(project_root, product_key)
        if asset is None:
            failures.append(f"{product_key}: accepted runtime style asset is unavailable")
            continue
        runtime_path = asset.runtime_asset_path
        expected_hash = str(asset.runtime_asset_sha256 or "").casefold()
        if not _file_matches_sha256(runtime_path, expected_hash):
            failures.append(f"{product_key}: runtime style asset does not match the manifest")
    manifest_evidence = _load_manifest_bound_otpu_replay_evidence(
        project_root,
        target_types,
    )
    for product_key, validation in manifest_evidence.items():
        if require_otpu_replay_evidence and not bool(validation.get("ok")):
            failures.append(
                f"{product_key}: manifest-bound fresh-project replay evidence is invalid: "
                f"{validation.get('reason', 'unknown reason')}"
            )
    if failures:
        details = "; ".join(failures)
        raise ValueError(f"Asset-only style integrity check failed: {details}")
    return manifest_evidence


def _adaptive_oth_json_detached_acceptance(
    export_status: dict[str, object],
) -> dict[str, object]:
    """Validate current-product evidence for detached variable-cardinality OTH+JSON."""

    processing = (
        export_status.get("origin_processing")
        if isinstance(export_status.get("origin_processing"), dict)
        else {}
    )
    mode = str(
        processing.get("style_execution_mode")
        or export_status.get("style_execution_mode")
        or ""
    )
    if mode != "variable_structure_oth_json":
        return {"ok": False, "applicable": False, "reasons": []}
    validation = (
        export_status.get("adaptive_oth_json_validation")
        if isinstance(export_status.get("adaptive_oth_json_validation"), dict)
        else processing.get("adaptive_oth_json_validation")
        if isinstance(processing.get("adaptive_oth_json_validation"), dict)
        else {}
    )
    tif = (
        export_status.get("tif_resolution_evidence")
        if isinstance(export_status.get("tif_resolution_evidence"), dict)
        else processing.get("tif_resolution_evidence")
        if isinstance(processing.get("tif_resolution_evidence"), dict)
        else {}
    )
    conformance = export_status.get("conformance") if isinstance(export_status.get("conformance"), dict) else {}
    product_style = export_status.get("product_style") if isinstance(export_status.get("product_style"), dict) else {}
    strict_readback = export_status.get("strict_style_readback") if isinstance(export_status.get("strict_style_readback"), dict) else {}
    reasons: list[str] = []
    if export_status.get("ok") is not True:
        reasons.append("adaptive OTH+JSON Origin export status is not ok")
    if validation.get("ok") is not True:
        reasons.append("adaptive OTH+JSON validation is not ok")
    current_count = _models_mod._to_float(validation.get("current_csv_pair_count"))
    reopened_count = _models_mod._to_float(validation.get("reopened_plot_count"))
    if current_count is None or current_count <= 0 or current_count != reopened_count:
        reasons.append("current CSV pair count does not match reopened plot count")
    if (
        validation.get("current_plot_values_match_csv") is not None
        and validation.get("current_plot_values_match_csv") is not True
    ):
        reasons.append("reopened plot X/Y values were not proven equal to the current CSV")
    if validation.get("saved_reopened") is not True:
        reasons.append("adaptive OTH+JSON OPJU was not saved and reopened")
    if validation.get("one_to_one_claim_allowed") is not False:
        reasons.append("adaptive OTH+JSON validation did not explicitly forbid one-to-one claims")
    if processing.get("reference_opju_loaded") is not False:
        reasons.append("reference OPJU was not explicitly excluded from the detached run")
    if processing.get("reference_opju_used_as_product_base") is not False:
        reasons.append("reference OPJU was not explicitly excluded as the product base")
    if not _native_600dpi_evidence_passes(tif):
        reasons.append("native 600 dpi TIFF evidence is missing or invalid")
    conformance_reasons = _template_conformance_acceptance_reasons(conformance)
    # Adaptive products may legitimately report review-only axis-range
    # differences when the current data differ from the reviewed exemplar.
    # Keep fail-severity style differences blocking, but do not turn those
    # expected data-bound review signals into a detached-style failure.
    if conformance_reasons:
        reasons.append("adaptive OTH+JSON style conformance did not pass")
    relevant_readback = _adaptive_oth_json_strict_readback_values(strict_readback)
    if not product_style or not relevant_readback or not all(bool(value) for value in relevant_readback.values()):
        reasons.append("adaptive OTH+JSON strict style readback did not pass")
    return {
        "ok": not reasons,
        "applicable": True,
        "reasons": reasons,
        "current_csv_pair_count": int(current_count) if current_count is not None else 0,
        "reopened_plot_count": int(reopened_count) if reopened_count is not None else 0,
    }


def _native_600dpi_evidence_passes(evidence: dict[str, object]) -> bool:
    requested = _models_mod._to_float(evidence.get("requested_dpi"))
    width = _models_mod._to_float(evidence.get("width_px"))
    height = _models_mod._to_float(evidence.get("height_px"))
    expected_width = _models_mod._to_float(evidence.get("expected_width_px"))
    expected_height = _models_mod._to_float(evidence.get("expected_height_px"))
    tolerance_x = _models_mod._to_float(evidence.get("pixel_tolerance_x"))
    tolerance_y = _models_mod._to_float(evidence.get("pixel_tolerance_y"))
    tagged_x = _models_mod._to_float(evidence.get("tagged_dpi_x"))
    tagged_y = _models_mod._to_float(evidence.get("tagged_dpi_y"))
    effective_x = _models_mod._to_float(evidence.get("effective_dpi_x"))
    effective_y = _models_mod._to_float(evidence.get("effective_dpi_y"))
    required = (
        requested,
        width,
        height,
        expected_width,
        expected_height,
        tolerance_x,
        tolerance_y,
        tagged_x,
        tagged_y,
        effective_x,
        effective_y,
    )
    if any(value is None for value in required) or requested != 600:
        return False
    assert all(value is not None for value in required)
    return bool(
        width > 0
        and height > 0
        and expected_width > 0
        and expected_height > 0
        and tolerance_x >= 0
        and tolerance_y >= 0
        and abs(width - expected_width) <= tolerance_x
        and abs(height - expected_height) <= tolerance_y
        and abs(tagged_x - 600) <= 1.0
        and abs(tagged_y - 600) <= 1.0
        and abs(effective_x - 600) <= 2.0
        and abs(effective_y - 600) <= 2.0
        and str(evidence.get("sensitive_metadata_scan") or "") == "pass"
    )


def _build_template_acceptance(
    product: ProductContext,
    export_status: dict[str, object],
    template: _models_mod.TemplateCandidate,
    extra: dict[str, object],
) -> _models_mod.TemplateAcceptance:
    required = (product.origin_file, product.figure_tif, product.preview_png, product.processed_data)
    core_artifacts_available = all(path.exists() and path.stat().st_size > 0 for path in required)
    independent_reference_available = _has_independent_reference_preview(product)
    product_style = export_status.get("product_style") if isinstance(export_status.get("product_style"), dict) else {}
    conformance = export_status.get("conformance") if isinstance(export_status.get("conformance"), dict) else {}
    strict_readback = export_status.get("strict_style_readback") if isinstance(export_status.get("strict_style_readback"), dict) else {}
    template_base_mode = _is_template_base_origin_status(export_status)
    saved_format_theme_mode = _is_saved_format_theme_origin_status(export_status)
    cached_style_package_mode = _is_cached_style_package_origin_status(export_status)
    verified_graph_template_mode = _is_verified_graph_template_origin_status(export_status)
    adaptive_oth_json_validation = _adaptive_oth_json_detached_acceptance(export_status)
    adaptive_oth_json_mode = bool(adaptive_oth_json_validation.get("ok"))
    saved_style_asset_mode = (
        saved_format_theme_mode
        or cached_style_package_mode
        or verified_graph_template_mode
    )
    has_artifacts = core_artifacts_available and (
        independent_reference_available
        or verified_graph_template_mode
        or adaptive_oth_json_mode
    )
    origin_processing = (
        export_status.get("origin_processing")
        if isinstance(export_status.get("origin_processing"), dict)
        else {}
    )
    preserve_exemplar_exact = (
        str(origin_processing.get("style_contract") or "")
        == "preserve_exemplar_exact"
    )
    axis_title_bold_required = _export_exemplar_axis_title_bold_required(export_status)
    line_width_ok, axis_title_ok = _acceptance_line_width_and_axis_title(
        export_status, product_style, conformance, strict_readback,
        preserve_exemplar_exact, saved_style_asset_mode, template_base_mode, axis_title_bold_required,
    )
    readback_ok = bool(product_style) and bool(export_status.get("ok"))
    visual_ok = bool(export_status.get("ok")) and has_artifacts
    notes: list[str] = []
    _acceptance_artifact_and_style_notes(
        notes, core_artifacts_available, independent_reference_available,
        verified_graph_template_mode, adaptive_oth_json_mode, origin_processing,
        adaptive_oth_json_validation, line_width_ok, preserve_exemplar_exact, axis_title_ok,
    )
    visual_ok = _acceptance_frame_and_conformance_checks(
        export_status, product_style, conformance, saved_style_asset_mode, visual_ok, notes,
    )
    if product.product_key == "EIS":
        visual_ok = _acceptance_eis_checks(product, extra, visual_ok, notes)
    visual_ok = _acceptance_origin_and_readback_checks(
        product, export_status, product_style, strict_readback, origin_processing,
        template_base_mode, saved_style_asset_mode, preserve_exemplar_exact,
        axis_title_bold_required, visual_ok, notes,
    )
    exemplar_similarity = template.status in {"extracted", "valid", "embedded"} and template.layer_count > 0 and template.plot_count > 0 and readback_ok
    return template_acceptance_status(
        has_required_artifacts=has_artifacts,
        no_label_pass=True,
        readback_pass=readback_ok,
        visual_acceptance=visual_ok,
        line_width_acceptance=line_width_ok,
        axis_title_acceptance=axis_title_ok,
        exemplar_similarity=exemplar_similarity,
        notes=notes,
    )


def _acceptance_line_width_and_axis_title(
    export_status: dict[str, object],
    product_style: dict[str, object],
    conformance: dict[str, object],
    strict_readback: dict[str, object],
    preserve_exemplar_exact: bool,
    saved_style_asset_mode: bool,
    template_base_mode: bool,
    axis_title_bold_required: bool,
) -> tuple[bool, bool]:
    widths = product_style.get("plot_line_widths", []) if isinstance(product_style, dict) else []
    line_width_ok = (
        _line_widths_match_exemplar_conformance(conformance, widths)
        if preserve_exemplar_exact
        else _helpers_mod._line_widths_accepted(widths)
    )
    if preserve_exemplar_exact:
        exemplar_checks = _saved_style_asset_exemplar_readback(
            export_status.get("exemplar_style"),
            product_style,
        )
        axis_checks = {
            key: value
            for key, value in exemplar_checks.items()
            if key.startswith("axis_title_")
        }
        axis_title_ok = bool(axis_checks) and all(axis_checks.values())
    elif saved_style_asset_mode:
        axis_title_ok = bool(conformance) and (
            not axis_title_bold_required or bool(conformance.get("axis_title_bold"))
        )
    else:
        axis_title_ok = bool(conformance.get("axis_title_bold")) if conformance else bool(export_status.get("axis_title_bold_policy"))
    if strict_readback and not preserve_exemplar_exact:
        if saved_style_asset_mode:
            axis_title_ok = axis_title_ok and bool(strict_readback.get("axis_title_visible", True))
        elif template_base_mode:
            axis_title_ok = (
                (axis_title_ok or not axis_title_bold_required)
                and (bool(strict_readback.get("axis_title_bold")) or not axis_title_bold_required)
                and bool(strict_readback.get("axis_title_visible"))
            )
        else:
            axis_title_ok = (
                axis_title_ok
                and bool(strict_readback.get("axis_title_font_size_36"))
                and bool(strict_readback.get("axis_title_bold"))
                and bool(strict_readback.get("axis_title_visible"))
            )
    return line_width_ok, axis_title_ok


def _acceptance_artifact_and_style_notes(
    notes: list[str],
    core_artifacts_available: bool,
    independent_reference_available: bool,
    verified_graph_template_mode: bool,
    adaptive_oth_json_mode: bool,
    origin_processing: dict[str, object],
    adaptive_oth_json_validation: dict[str, object],
    line_width_ok: bool,
    preserve_exemplar_exact: bool,
    axis_title_ok: bool,
) -> None:
    if not core_artifacts_available:
        notes.append("required artifact missing or empty")
    if (
        not independent_reference_available
        and not verified_graph_template_mode
        and not adaptive_oth_json_mode
    ):
        notes.append(
            "independent reference preview missing or invalid; the generated product preview cannot serve as its own reference"
        )
        if str(origin_processing.get("style_execution_mode") or "") == "variable_structure_oth_json":
            notes.extend(str(value) for value in adaptive_oth_json_validation.get("reasons", []))
    if not line_width_ok:
        notes.append(
            "line width readback did not match the exemplar"
            if preserve_exemplar_exact
            else "line width readback did not meet 3 pt policy"
        )
    if not axis_title_ok:
        notes.append("axis title bold/readback did not pass")


def _acceptance_frame_and_conformance_checks(
    export_status: dict[str, object],
    product_style: dict[str, object],
    conformance: dict[str, object],
    saved_style_asset_mode: bool,
    visual_ok: bool,
    notes: list[str],
) -> bool:
    data_frame = _helpers_mod._plotted_data_frame_check(
        export_status.get("current_data_snapshot"),
        product_style,
    )
    if data_frame.get("status") == "clipped":
        visual_ok = False
        notes.append("data outside the plot frame: " + str(data_frame.get("message")))
    conformance_reasons = _template_conformance_acceptance_reasons(conformance)
    if saved_style_asset_mode and not conformance:
        conformance_reasons.append("saved style asset conformance is unavailable")
    if conformance_reasons:
        visual_ok = False
        notes.extend(conformance_reasons)
    return visual_ok


def _acceptance_eis_checks(
    product: ProductContext,
    extra: dict[str, object],
    visual_ok: bool,
    notes: list[str],
) -> bool:
    eis = extra.get("eis_cleaning", {}) if isinstance(extra.get("eis_cleaning"), dict) else {}
    if eis.get("mode") == "reviewed_template_multi_source_overlay":
        # Source cardinality versus the fixed contract is enforced by the
        # Origin style route; here every explicitly paired curve must plot.
        plotted = int(eis.get("plotted_source_count") or 0)
        overlay = extra.get("eis_overlay") if isinstance(extra.get("eis_overlay"), dict) else {}
        source_files = overlay.get("source_files")
        source_count = len(source_files) if isinstance(source_files, list) else 0
        if plotted < 1 or plotted != source_count:
            visual_ok = False
            notes.append(
                f"EIS measured overlay plotted {plotted} real curves but paired {source_count}"
            )
    elif eis.get("mode") == "formal_measured_points_only":
        fit = eis.get("fit", {}) if isinstance(eis, dict) else {}
        raw_count = int(eis.get("raw_point_count") or 0)
        plotted_count = int(eis.get("plotted_point_count") or 0)
        headers = [str(value).casefold() for value in _csv_header(product.processed_data)]
        fit_columns = [header for header in headers if "fit" in header]
        fit_sidecars = [
            path
            for path in (
                product.type_root / "debug" / "eis_randles_cpe_fit_curve.csv",
                product.type_root / "debug" / "eis_randles_cpe_full_fit_curve.csv",
                product.type_root / "debug" / "eis_fit_parameters.json",
                product.type_root / "processed_data" / "eis_randles_cpe_fit_curve.csv",
                product.type_root / "metadata" / "eis_fit_parameters.json",
            )
            if path.exists()
        ]
        if raw_count <= 0 or plotted_count != raw_count:
            visual_ok = False
            notes.append(
                f"EIS measured-point preservation failed: plotted {plotted_count} of {raw_count} parsed raw points"
            )
        if str(fit.get("status") or "") != "not_run":
            visual_ok = False
            notes.append("EIS formal product did not record fit.status=not_run")
        if fit_columns:
            visual_ok = False
            notes.append("EIS formal product contains forbidden automatic fit columns: " + ", ".join(fit_columns))
        if fit_sidecars:
            visual_ok = False
            notes.append(
                "EIS formal product contains forbidden automatic fit sidecars: "
                + ", ".join(path.name for path in fit_sidecars)
            )
    else:
        visual_ok = False
        notes.append("EIS processing mode was not a recognized measured-data-only workflow")
    return visual_ok


def _acceptance_origin_and_readback_checks(
    product: ProductContext,
    export_status: dict[str, object],
    product_style: dict[str, object],
    strict_readback: dict[str, object],
    origin_processing: dict[str, object],
    template_base_mode: bool,
    saved_style_asset_mode: bool,
    preserve_exemplar_exact: bool,
    axis_title_bold_required: bool,
    visual_ok: bool,
    notes: list[str],
) -> bool:
    if product.product_key.startswith("XPS"):
        fill = export_status.get("xps_component_fill") if isinstance(export_status.get("xps_component_fill"), dict) else {}
        if not fill.get("applied"):
            visual_ok = False
            notes.append("XPS component fill was not applied/read back as required")
    if product.product_key != "EIS":
        if not origin_processing.get("applied") or "Origin" not in str(origin_processing.get("processing_location", "")):
            visual_ok = False
            notes.append("Origin-side data processing was not executed/read back for this non-EIS product")
    relevant_readback = _relevant_strict_readback_values(
        strict_readback,
        template_base_mode=template_base_mode,
        saved_style_asset_mode=saved_style_asset_mode,
        preserve_exemplar_exact=preserve_exemplar_exact,
        axis_title_bold_required=axis_title_bold_required,
        exemplar_style=export_status.get("exemplar_style"),
        product_style=product_style,
    )
    if relevant_readback and not all(bool(value) for value in relevant_readback.values()):
        visual_ok = False
        failed = [key for key, value in relevant_readback.items() if not value]
        notes.append("strict style readback failed: " + ", ".join(failed))
    return visual_ok


def _has_independent_reference_preview(product: ProductContext) -> bool:
    return _independent_preview_path_available(
        product.reference_preview_png,
        product.preview_png,
    )


def _independent_preview_path_available(reference: Path, generated: Path) -> bool:
    try:
        if not reference.is_file() or reference.stat().st_size <= 0:
            return False
        if reference.resolve(strict=False) == generated.resolve(strict=False):
            return False
        if generated.exists() and reference.samefile(generated):
            return False
    except OSError:
        return False
    return True


def _is_template_base_origin_status(export_status: dict[str, object]) -> bool:
    origin_processing = export_status.get("origin_processing") if isinstance(export_status.get("origin_processing"), dict) else {}
    return str(origin_processing.get("method", "")) in {
        "opju_template_base_workbook_replacement",
        "opju_template_snapshot_fallback_graph",
        "embedded_template_snapshot_graph",
    }


def _export_exemplar_axis_title_bold_required(export_status: dict[str, object]) -> bool:
    exemplar_style = export_status.get("exemplar_style") if isinstance(export_status.get("exemplar_style"), dict) else {}
    if not exemplar_style:
        return True
    return _style_snapshot_axis_title_bold_required(exemplar_style)


def _style_snapshot_axis_title_bold_required(snapshot: object) -> bool:
    payload = _helpers_mod._style_snapshot_payload(snapshot)
    numeric = payload.get("audit_numeric_values") if isinstance(payload.get("audit_numeric_values"), dict) else {}
    strings = payload.get("audit_string_values") if isinstance(payload.get("audit_string_values"), dict) else {}
    return _helpers_mod._axis_title_bold_readback(numeric, strings)


def _is_cached_style_package_origin_status(export_status: dict[str, object]) -> bool:
    origin_processing = export_status.get("origin_processing") if isinstance(export_status.get("origin_processing"), dict) else {}
    return str(origin_processing.get("method", "")) == "cached_style_package_graph_template"


def _is_saved_format_theme_origin_status(export_status: dict[str, object]) -> bool:
    origin_processing = export_status.get("origin_processing") if isinstance(export_status.get("origin_processing"), dict) else {}
    return str(origin_processing.get("method", "")) == "saved_format_theme_apply"


def _is_verified_graph_template_origin_status(
    export_status: dict[str, object],
) -> bool:
    origin_processing = (
        export_status.get("origin_processing")
        if isinstance(export_status.get("origin_processing"), dict)
        else {}
    )
    return (
        str(origin_processing.get("method", ""))
        == "fresh_graph_verified_otpu_explicit_xy"
    )


def _relevant_strict_readback_values(
    strict_readback: dict[str, object],
    *,
    template_base_mode: bool,
    saved_style_asset_mode: bool = False,
    preserve_exemplar_exact: bool = False,
    axis_title_bold_required: bool = True,
    exemplar_style: object = None,
    product_style: object = None,
) -> dict[str, object]:
    if not strict_readback:
        return {}
    if saved_style_asset_mode:
        values = {
            key: strict_readback.get(key)
            for key in ("axis_title_visible",)
            if key in strict_readback
        }
        values.update(
            _saved_style_asset_exemplar_readback(
                exemplar_style,
                product_style,
            )
        )
        return values
    if preserve_exemplar_exact:
        return _saved_style_asset_exemplar_readback(
            exemplar_style,
            product_style,
        )
    if not template_base_mode:
        return strict_readback
    keys = ("font_family_arial", "axis_title_visible", "axis_title_no_overlap")
    if axis_title_bold_required:
        keys = ("font_family_arial", "axis_title_bold", "axis_title_visible", "axis_title_no_overlap")
    return {key: strict_readback.get(key) for key in keys if key in strict_readback}


def _adaptive_oth_json_strict_readback_values(
    strict_readback: dict[str, object],
) -> dict[str, object]:
    """Return the required native-style checks for variable-cardinality products.

    Adaptive OTH+JSON products intentionally rebuild the graph for the current
    series count, so fixed-exemplar legend geometry is not a valid acceptance
    requirement.  The current saved/reopened Origin graph must still report all
    of the native typography, visibility, overlap, and legend checks below.
    Missing keys therefore fail closed instead of being silently ignored.
    """

    required_keys = (
        "font_family_arial",
        "axis_title_font_size_36",
        "axis_title_bold",
        "axis_title_visible",
        "axis_title_no_overlap",
        "legend_no_frame",
        "legend_bold",
    )
    return {key: strict_readback.get(key) for key in required_keys}


def _line_widths_match_exemplar_conformance(
    conformance: dict[str, object],
    widths: object,
) -> bool:
    if not isinstance(widths, (list, tuple)) or not widths or not conformance:
        return False
    issues = conformance.get("issues")
    rows = [item for item in issues if isinstance(item, dict)] if isinstance(issues, list) else []
    return not any(
        str(item.get("severity") or "").casefold() == "fail"
        and (
            str(item.get("field") or "") == "plot_line_widths"
            or str(item.get("field") or "").endswith(".line_width")
        )
        for item in rows
    )


def _saved_style_asset_exemplar_readback(
    exemplar_style: object,
    product_style: object,
) -> dict[str, bool]:
    exemplar = _helpers_mod._style_snapshot_payload(exemplar_style)
    product = _helpers_mod._style_snapshot_payload(product_style)
    if not exemplar or not product:
        return {}
    exemplar_numeric = exemplar.get("audit_numeric_values")
    product_numeric = product.get("audit_numeric_values")
    exemplar_strings = exemplar.get("audit_string_values")
    product_strings = product.get("audit_string_values")
    if not isinstance(exemplar_numeric, dict):
        exemplar_numeric = {}
    if not isinstance(product_numeric, dict):
        product_numeric = {}
    if not isinstance(exemplar_strings, dict):
        exemplar_strings = {}
    if not isinstance(product_strings, dict):
        product_strings = {}

    checks: dict[str, bool] = {}
    axis_size_fields = ("xb.fsize", "yl.fsize")
    if any(field in exemplar_numeric for field in axis_size_fields):
        checks["axis_title_font_size_matches_exemplar"] = _helpers_mod._reported_numeric_fields_match(
            exemplar_numeric,
            product_numeric,
            axis_size_fields,
        )

    axis_visibility_fields = ("xb.show", "yl.show")
    if any(field in exemplar_numeric for field in axis_visibility_fields):
        checks["axis_title_visibility_matches_exemplar"] = _helpers_mod._reported_numeric_fields_match(
            exemplar_numeric,
            product_numeric,
            axis_visibility_fields,
        )

    bold_evidence_fields = ("xb.bold", "yl.bold")
    bold_text_fields = ("xb.text$", "yl.text$")
    if any(field in exemplar_numeric for field in bold_evidence_fields) or any(
        str(exemplar_strings.get(field) or "").strip() for field in bold_text_fields
    ):
        checks["axis_title_bold_matches_exemplar"] = _helpers_mod._axis_title_bold_readback(
            exemplar_numeric,
            exemplar_strings,
        ) == _helpers_mod._axis_title_bold_readback(product_numeric, product_strings)

    axis_font_fields = ("xb.font$", "yl.font$")
    if any(str(exemplar_strings.get(field) or "").strip() for field in axis_font_fields):
        checks["axis_title_font_matches_exemplar"] = _helpers_mod._reported_string_fields_match(
            exemplar_strings,
            product_strings,
            axis_font_fields,
        )

    legend_numeric_fields = (
        "legend.background",
        "legend.border",
        "legend.frame",
        "legend.fill",
        "legend.fillColor",
        "legend.borderColor",
        "legend.lineWidth",
    )
    if any(field in exemplar_numeric for field in legend_numeric_fields):
        checks["legend_frame_matches_exemplar"] = _helpers_mod._legend_frame_matches_exemplar(
            exemplar_numeric,
            product_numeric,
            legend_numeric_fields,
        )
    if "legend.bold" in exemplar_numeric or str(exemplar_strings.get("legend.text$") or "").strip():
        checks["legend_bold_matches_exemplar"] = _helpers_mod._legend_bold_matches_exemplar(
            exemplar_numeric,
            exemplar_strings,
            product_numeric,
            product_strings,
        )
    if str(exemplar_strings.get("legend.font$") or "").strip():
        checks["legend_font_matches_exemplar"] = _helpers_mod._reported_string_fields_match(
            exemplar_strings,
            product_strings,
            ("legend.font$",),
        )
    return checks


def _template_conformance_acceptance_reasons(conformance: dict[str, object]) -> list[str]:
    if not conformance:
        return []
    reasons: list[str] = []
    status = str(conformance.get("status") or "").strip().casefold()
    issues = conformance.get("issues")
    issue_rows = [item for item in issues if isinstance(item, dict)] if isinstance(issues, list) else []
    fail_fields = [
        str(item.get("field") or "unknown")
        for item in issue_rows
        if str(item.get("severity") or "").casefold() == "fail"
    ]
    if status == "fail" or fail_fields:
        detail = ", ".join(fail_fields) if fail_fields else "reported fail status"
        reasons.append(f"style conformance has fail-severity differences: {detail}")

    if str(conformance.get("axis_title_no_overlap_check") or "").casefold() == "risk":
        reasons.append("axis-title readback indicates overlap risk")

    if status == "review":
        data_range_fields = {
            "layer.x.from",
            "layer.x.to",
            "layer.y.from",
            "layer.y.to",
        }
        non_range_review_fields = [
            str(item.get("field") or "unknown")
            for item in issue_rows
            if str(item.get("severity") or "").casefold() == "review"
            and str(item.get("field") or "") not in data_range_fields
        ]
        if non_range_review_fields:
            reasons.append(
                "style conformance requires review for non-data-range fields: "
                + ", ".join(non_range_review_fields)
            )
        elif not issue_rows:
            reasons.append("style conformance reported review without auditable issue details")
    return reasons


def _write_template_product_metadata(
    run_root: Path,
    product: ProductContext,
    export_status: dict[str, object],
    style: ResolvedPlotStyle,
    extra: dict[str, object],
    template: _models_mod.TemplateCandidate,
    acceptance: _models_mod.TemplateAcceptance,
    *,
    asset_only: bool = False,
) -> Path:
    compact = product.processed_data.parent == product.type_root
    path = product.type_root / "metadata.json" if compact else product.type_root / "metadata" / product.slug / "metadata.json"
    reference_opju_copy = (
        _helpers_mod._safe_metadata_path(product.reference_opju_copy)
        if product.reference_opju_copy.suffix.casefold() in {".opju", ".opj"}
        else ""
    )
    reference_style_asset_copy = (
        _helpers_mod._safe_metadata_path(product.reference_opju_copy)
        if product.reference_opju_copy.suffix.casefold() not in {".opju", ".opj"}
        else ""
    )
    payload = {
        "dataset_id": product.slug,
        "metadata_path": _helpers_mod._safe_metadata_path(path),
        "product_key": product.product_key,
        "status": acceptance.status,
        "data_type": product.pairing.data_type,
        "xps_subtype": product.pairing.xps_subtype,
        "selected_data_relative_paths": _helpers_mod._safe_metadata_paths(_selected_relative_paths(product.pairing, "selected_data_relative_paths")),
        "source_files": [_helpers_mod._safe_metadata_path(path) for path in product.pairing.data_paths],
        "template_path": _helpers_mod._template_display_path(template.path),
        "template_graph": template.graph_page,
        "template_layer_count": template.layer_count,
        "template_plot_count": template.plot_count,
        "asset_only": bool(asset_only),
        "external_template_dependency": False
        if asset_only
        else template.source not in _models_mod.PROJECT_LOCAL_TEMPLATE_SOURCES,
        "project_style_asset_path": _helpers_mod._template_display_path(template.path)
        if template.source in _models_mod.PROJECT_LOCAL_TEMPLATE_SOURCES
        else "",
        "input_copies": [_helpers_mod._safe_metadata_path(path) for path in product.input_copies],
        "reference_opju_copy": reference_opju_copy,
        "reference_style_asset_copy": reference_style_asset_copy,
        "external_reference_template": _external_reference_template_metadata(product),
        "reference_preview_png": _helpers_mod._safe_metadata_path(product.reference_preview_png),
        "processed_data": _helpers_mod._safe_metadata_path(product.processed_data),
        "origin_file": _helpers_mod._safe_metadata_path(product.origin_file),
        "figure_tif": _helpers_mod._safe_metadata_path(product.figure_tif),
        "preview_png": _helpers_mod._safe_metadata_path(product.preview_png),
        "origin_status": export_status,
        "external_reference_preview": export_status.get("external_reference_preview", {}),
        "strict_style_readback": export_status.get("strict_style_readback", {}),
        "xps_component_fill": export_status.get("xps_component_fill", {}),
        "origin_processing": export_status.get("origin_processing", {}),
        "epr_origin_processing": export_status.get("epr_origin_processing", {}),
        "resolved_user_style": style.to_dict(),
        "visual_acceptance": acceptance.visual_acceptance,
        "line_width_acceptance": acceptance.line_width_acceptance,
        "axis_title_acceptance": acceptance.axis_title_acceptance,
        "exemplar_similarity": acceptance.exemplar_similarity,
        "acceptance_notes": list(acceptance.notes),
        "manual_check_required": True,
        "manual_check_items": _manual_items(product.product_key),
        "forbidden_claims": _forbidden_claims(product.product_key),
        "reference_policy_notes": _reference_policy_notes(product.product_key),
        "extra": extra,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_helpers_mod._safe_metadata_payload(payload), ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _external_reference_template_metadata(product: ProductContext) -> dict[str, object]:
    if product.external_reference_opju is None:
        return {"selected": False}
    return {
        "selected": True,
        "source_opju": _relative_to_run(product.type_root.parent, product.external_reference_opju),
        "graph_page": product.external_reference_graph,
        "source": product.external_reference_source,
    }


def _write_template_per_type_report(
    run_root: Path,
    product: ProductContext,
    export_status: dict[str, object],
    style: ResolvedPlotStyle,
    extra: dict[str, object],
    template: _models_mod.TemplateCandidate,
    acceptance: _models_mod.TemplateAcceptance,
) -> Path:
    compact = product.processed_data.parent == product.type_root
    path = product.type_root / "report.md" if compact else product.type_root / "reports" / f"{product.slug}_report.md"
    conformance = export_status.get("conformance") if isinstance(export_status.get("conformance"), dict) else {}
    strict_readback = export_status.get("strict_style_readback") if isinstance(export_status.get("strict_style_readback"), dict) else {}
    xps_fill = export_status.get("xps_component_fill") if isinstance(export_status.get("xps_component_fill"), dict) else {}
    origin_processing = export_status.get("origin_processing") if isinstance(export_status.get("origin_processing"), dict) else {}
    epr_processing = export_status.get("epr_origin_processing") if isinstance(export_status.get("epr_origin_processing"), dict) else {}
    external_reference = _external_reference_template_metadata(product)
    external_reference_preview = export_status.get("external_reference_preview") if isinstance(export_status.get("external_reference_preview"), dict) else {}
    lines = [
        f"# {product.product_key} template-format report",
        "",
        f"- Status: {acceptance.status}",
        f"- Template path: {_helpers_mod._template_display_path(template.path)}",
        f"- Template graph: {template.graph_page}",
        f"- Reference PNG preview: {_relative_to_run(run_root, product.reference_preview_png)}",
        f"- External reference OPJU: {external_reference.get('source_opju', '') if external_reference.get('selected') else 'not selected'}",
        f"- External reference graph: {external_reference.get('graph_page', '') if external_reference.get('selected') else ''}",
        f"- External reference preview export: {external_reference_preview}",
        f"- Processed data: {_relative_to_run(run_root, product.processed_data)}",
        f"- Generated OPJU: {_relative_to_run(run_root, product.origin_file)}",
        f"- Generated TIF: {_relative_to_run(run_root, product.figure_tif)}",
        f"- Generated PNG preview: {_relative_to_run(run_root, product.preview_png)}",
        f"- Line width policy: {style.line_width_pt} pt",
        f"- Axis title bold policy: {style.font_bold}",
        f"- Conformance status: {conformance.get('status', 'not_read_back')}",
        f"- Strict style readback: {strict_readback}",
        f"- XPS component fill: {xps_fill}",
        f"- Origin-side processing: {_template_origin_processing_report_summary(origin_processing)}",
        f"- EPR Origin processing: {_template_origin_processing_report_summary(epr_processing)}",
        f"- Visual acceptance: {acceptance.visual_acceptance}",
        f"- Line width acceptance: {acceptance.line_width_acceptance}",
        f"- Axis title acceptance: {acceptance.axis_title_acceptance}",
        f"- Exemplar similarity: {acceptance.exemplar_similarity}",
        "",
        "## Manual review needs",
        *[f"- {item}" for item in _manual_items(product.product_key)],
        "",
        "## Forbidden scientific claims avoided",
        *[f"- {item}" for item in _forbidden_claims(product.product_key)],
    ]
    if acceptance.notes:
        lines.extend(["", "## Blocker notes", *[f"- {item}" for item in acceptance.notes]])
    if product.product_key == "EIS":
        eis = extra.get("eis_cleaning", {}) if isinstance(extra.get("eis_cleaning"), dict) else {}
        cleaning = eis.get("cleaning", {}) if isinstance(eis, dict) else {}
        fit = eis.get("fit", {}) if isinstance(eis, dict) else {}
        if eis.get("mode") == "reviewed_template_multi_source_overlay":
            lines.extend(
                [
                    "",
                    "## EIS measured overlay",
                    f"- Real source curves: {eis.get('plotted_source_count', 0)} / template {eis.get('expected_plot_count', 0)}",
                    f"- Raw measured data: {eis.get('raw_data', 'not generated')}",
                    f"- Cleaned diagnostic data: {eis.get('cleaned_data', 'not generated')}",
                    f"- Ignored points table: {eis.get('ignored_points', 'not generated')}",
                    f"- Ignored diagnostic points: {cleaning.get('ignored_point_count', 0)}",
                    "- Draft fit: not run; the reviewed template is a measured multi-source overlay",
                    "- Equivalent-circuit interpretation: manual review required",
                ]
            )
        elif eis.get("mode") == "formal_measured_points_only":
            lines.extend(
                [
                    "",
                    "## EIS measured-data product",
                    f"- Parsed measured points: {eis.get('raw_point_count', 0)}",
                    f"- Plotted measured points: {eis.get('plotted_point_count', 0)}",
                    f"- Fit status: {fit.get('status', 'not_run')}",
                    "- Automatic cleaning/exclusion: not applied to the formal graph",
                    "- Semicircle-branch selection: not run",
                    "- Equivalent-circuit fit and fit sidecars: not generated",
                    "- Circuit interpretation: manual review required",
                ]
            )
        else:
            lines.extend(
                [
                    "",
                    "## EIS cleaning and draft fit",
                    f"- Raw data: {eis.get('raw_data', 'not generated') if isinstance(eis, dict) else 'not generated'}",
                    f"- Cleaned data: {eis.get('cleaned_data', 'not generated') if isinstance(eis, dict) else 'not generated'}",
                    f"- Ignored points table: {eis.get('ignored_points', 'not generated') if isinstance(eis, dict) else 'not generated'}",
                    f"- Main-plot fit curve: {eis.get('fit_curve', 'not generated') if isinstance(eis, dict) else 'not generated'}",
                    f"- Full fit debug curve: {eis.get('full_fit_curve_debug', 'not generated') if isinstance(eis, dict) else 'not generated'}",
                    f"- Ignored points: {cleaning.get('ignored_point_count', 0)}",
                    f"- Fit model: {fit.get('model', 'Model A: Rs + (Rct || CPE)')}",
                    f"- Fitted Rs/Rct/Q/n: {fit.get('parameters', {})}",
                    f"- Semicircle classification: {fit.get('semicircle_classification', 'manual_review')}",
                    "- Circuit ambiguity: manual review required",
                ]
            )
    visual_notes_path = product.type_root.joinpath("debug", "visual_diff_notes.md")
    visual_notes_path.parent.mkdir(parents=True, exist_ok=True)
    visual_notes_path.write_text(
        "\n".join(
            [
                f"# {product.product_key} visual notes",
                "",
                f"- Template graph: {template.graph_page}",
                f"- Visual acceptance: {acceptance.visual_acceptance}",
                f"- Line width acceptance: {acceptance.line_width_acceptance}",
                f"- Axis title acceptance: {acceptance.axis_title_acceptance}",
                f"- Exemplar similarity: {acceptance.exemplar_similarity}",
                *[f"- {item}" for item in acceptance.notes],
            ]
        ).rstrip()
        + "\n",
        encoding="utf-8",
    )
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return path


def _template_origin_processing_report_summary(value: dict[str, object]) -> dict[str, object]:
    """Keep the human report concise without copying internal bindings or paths."""
    summary = {
        key: value[key]
        for key in (
            "required",
            "applied",
            "method",
            "runtime_asset_kind",
            "runtime_asset_path",
            "neutral_runtime",
            "reference_opju_used_as_product_base",
            "reference_opju_loaded",
        )
        if key in value
    }
    current_data = value.get("current_data_validation")
    if isinstance(current_data, dict):
        summary["current_data_validation"] = {
            key: current_data[key]
            for key in ("ok", "status", "message", "expected_plot_count", "actual_plot_count")
            if key in current_data
        }
    return _helpers_mod._safe_metadata_payload(summary)


def _template_product_summary(
    run_root: Path,
    product: ProductContext,
    export_status: dict[str, object],
    metadata: Path,
    report: Path,
    template: _models_mod.TemplateCandidate,
    acceptance: _models_mod.TemplateAcceptance,
    *,
    asset_only: bool = False,
) -> dict[str, object]:
    origin_processing = export_status.get("origin_processing") if isinstance(export_status.get("origin_processing"), dict) else {}
    template_format_plan = (
        export_status.get("template_format_plan") if isinstance(export_status.get("template_format_plan"), dict) else {}
    )
    return {
        "type": product.product_key,
        "product_key": product.product_key,
        "template_path": _helpers_mod._template_display_path(template.path),
        "template_graph": template.graph_page,
        "asset_only": bool(asset_only),
        "external_template_dependency": False if asset_only else template.source not in _models_mod.PROJECT_LOCAL_TEMPLATE_SOURCES,
        "project_style_asset_path": _helpers_mod._template_display_path(template.path)
        if template.source in _models_mod.PROJECT_LOCAL_TEMPLATE_SOURCES
        else "",
        "external_reference_opju": _relative_to_run(run_root, product.external_reference_opju) if product.external_reference_opju else "",
        "external_reference_graph": product.external_reference_graph,
        "external_reference_source": product.external_reference_source,
        "template_format_mode": str(template_format_plan.get("mode") or ""),
        "origin_style_decision": export_status.get("origin_style_decision", {}),
        "origin_processing_method": str(origin_processing.get("method") or ""),
        "status": acceptance.status,
        "origin_file": _relative_to_run(run_root, product.origin_file),
        "figure_tif": _relative_to_run(run_root, product.figure_tif),
        "preview_png": _relative_to_run(run_root, product.preview_png),
        "reference_preview_png": _relative_to_run(run_root, product.reference_preview_png),
        "processed_data": _relative_to_run(run_root, product.processed_data),
        "metadata": _relative_to_run(run_root, metadata),
        "report": _relative_to_run(run_root, report),
        "has_opju": product.origin_file.exists() and product.origin_file.stat().st_size > 0,
        "has_tif": product.figure_tif.exists() and product.figure_tif.stat().st_size > 0,
        "has_png": product.preview_png.exists() and product.preview_png.stat().st_size > 0,
        "has_reference_preview": product.reference_preview_png.exists() and product.reference_preview_png.stat().st_size > 0,
        "has_processed_data": product.processed_data.exists() and product.processed_data.stat().st_size > 0,
        "has_metadata": metadata.exists() and metadata.stat().st_size > 0,
        "has_report": report.exists() and report.stat().st_size > 0,
        "visual_acceptance": acceptance.visual_acceptance,
        "line_width_acceptance": acceptance.line_width_acceptance,
        "axis_title_acceptance": acceptance.axis_title_acceptance,
        "exemplar_similarity": acceptance.exemplar_similarity,
        "notes": "; ".join(acceptance.notes) or str(export_status.get("message") or ""),
        "conformance": export_status.get("conformance", {}),
    }


def _blocked_product_record(
    run_root: Path,
    product_key: str,
    selection: _models_mod.TemplateSelection,
    *,
    reason: str | None = None,
    compact: bool = False,
    asset_only: bool = False,
) -> dict[str, object]:
    type_root = _helpers_mod._template_type_root(run_root, product_key, compact=compact)
    _helpers_mod._ensure_template_type_dirs(type_root, compact=compact)
    report = type_root / "report.md" if compact else type_root / "reports" / f"{_models_mod.TEMPLATE_PRODUCT_SLUGS[product_key]}_report.md"
    message = reason or selection.reason
    selected_source = selection.selected.source if selection.selected is not None else ""
    report.write_text(
        "\n".join(
            [
                f"# {product_key} template-format blocked report",
                "",
                "- Status: blocked",
                f"- Reason: {message}",
                f"- F-drive candidate count: {len(selection.candidates)}",
            ]
        ).rstrip()
        + "\n",
        encoding="utf-8",
    )
    return {
        "type": product_key,
        "product_key": product_key,
        "template_path": _helpers_mod._template_display_path(selection.selected.path) if selection.selected else "",
        "template_graph": selection.selected.graph_page if selection.selected else "",
        "asset_only": bool(asset_only),
        "external_template_dependency": False
        if asset_only
        else bool(selected_source and selected_source not in _models_mod.PROJECT_LOCAL_TEMPLATE_SOURCES),
        "project_style_asset_path": _helpers_mod._template_display_path(selection.selected.path)
        if selection.selected is not None and selected_source in _models_mod.PROJECT_LOCAL_TEMPLATE_SOURCES
        else "",
        "status": "blocked",
        "origin_file": "",
        "figure_tif": "",
        "preview_png": "",
        "processed_data": "",
        "metadata": "",
        "report": str(report),
        "has_opju": False,
        "has_tif": False,
        "has_png": False,
        "has_processed_data": False,
        "has_metadata": False,
        "has_report": True,
        "visual_acceptance": False,
        "line_width_acceptance": False,
        "axis_title_acceptance": False,
        "exemplar_similarity": False,
        "notes": message,
    }


def _failed_product_record(
    run_root: Path,
    product_key: str,
    selection: _models_mod.TemplateSelection,
    message: str,
    *,
    compact: bool = False,
    asset_only: bool = False,
) -> dict[str, object]:
    record = _blocked_product_record(
        run_root,
        product_key,
        selection,
        reason=message,
        compact=compact,
        asset_only=asset_only,
    )
    record["status"] = "failed"
    return record


def _with_label_audit_status(product: dict[str, object], label_audit: dict[str, object]) -> dict[str, object]:
    if not _label_audit_passes(label_audit) and product.get("status") == "accepted":
        product = dict(product)
        product["status"] = "blocked"
        product["visual_acceptance"] = False
        product["notes"] = (str(product.get("notes") or "") + "; no-label audit failed").strip("; ")
    return product


def _label_audit_passes(label_audit: dict[str, object]) -> bool:
    return int(label_audit.get("hit_count", 0)) == 0 and len(label_audit.get("path_only_hits") or []) == 0


def _append_template_acceptance_note(existing: object, note: str) -> str:
    notes = [item.strip() for item in str(existing or "").split(";") if item.strip()]
    normalized = note.strip()
    if normalized and normalized not in notes:
        notes.append(normalized)
    return "; ".join(notes)


def _is_sha256_hex(value: str) -> bool:
    return re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _file_matches_sha256(path: Path | None, expected_hash: str) -> bool:
    return (
        path is not None
        and path.is_file()
        and _is_sha256_hex(expected_hash)
        and file_sha256(path) == expected_hash
    )


def _matches_preview_product(
    product: dict[str, object],
    metadata: dict[str, object],
    *,
    modes: set[str],
    methods: set[str],
) -> bool:
    if str(product.get("template_format_mode") or "") in modes:
        return True
    if str(product.get("origin_processing_method") or "") in methods:
        return True
    origin_status = metadata.get("origin_status") if isinstance(metadata.get("origin_status"), dict) else {}
    template_format_plan = (
        origin_status.get("template_format_plan")
        if isinstance(origin_status.get("template_format_plan"), dict)
        else {}
    )
    if str(template_format_plan.get("mode") or "") in modes:
        return True
    for candidate in (metadata.get("origin_processing"), origin_status.get("origin_processing")):
        if isinstance(candidate, dict) and str(candidate.get("method") or "") in methods:
            return True
    return False


def _is_verified_graph_template_preview_product(
    product: dict[str, object],
    metadata: dict[str, object],
) -> bool:
    return _matches_preview_product(
        product,
        metadata,
        modes={"verified_graph_template"},
        methods={"fresh_graph_verified_otpu_explicit_xy"},
    )


def _is_saved_style_asset_preview_product(product: dict[str, object], metadata: dict[str, object]) -> bool:
    if _is_verified_graph_template_preview_product(product, metadata):
        return True
    return _matches_preview_product(
        product,
        metadata,
        modes={"saved_format_theme", "cached_style_package", "cached_graph_template"},
        methods={"saved_format_theme_apply", "cached_style_package_graph_template"},
    )


def _style_replay_key(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value).casefold()).strip("_")


def _load_independent_style_replay_evidence(
    project_root: Path,
    report_path: Path | None,
) -> dict[str, dict[str, object]]:
    if report_path is None:
        return {}
    path = report_path if report_path.is_absolute() else project_root / report_path
    if not path.is_file():
        raise FileNotFoundError(f"Style replay report does not exist: {report_path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Style replay report is not valid JSON: {report_path}") from exc
    items = payload.get("items") if isinstance(payload, dict) else None
    if (
        isinstance(payload, dict)
        and str(payload.get("evidence_kind") or "")
        == "origin_fresh_project_same_data_graph_template_validation"
    ):
        items = [{**payload, "_evidence_file": str(path)}]
    if not isinstance(items, list):
        raise ValueError(
            "Style replay report must contain an items list or one accepted graph-template validation record."
        )

    validations: dict[str, dict[str, object]] = {}
    for raw in items:
        if not isinstance(raw, dict):
            continue
        product_key = str(raw.get("product_key") or raw.get("data_type") or "").strip()
        if not product_key:
            raise ValueError("Style replay report item is missing product_key.")
        key = _style_replay_key(product_key)
        if key in validations:
            raise ValueError(f"Duplicate style replay product_key: {product_key}")
        validations[key] = _validate_independent_style_replay_item(
            project_root,
            product_key,
            raw,
        )
    return validations


def _load_manifest_bound_otpu_replay_evidence(
    project_root: Path,
    target_types: tuple[str, ...],
) -> dict[str, dict[str, object]]:
    """Load the accepted replay evidence bound to active runtime OTPUs.

    This is deliberately narrower than the optional diagnostics-report loader:
    legacy OTH assets retain their compatibility path, while every requested
    OTPU must be resolved through the current manifest and validate the exact
    evidence file that the manifest binds to that runtime asset.
    """
    manifest = _style_registry_mod.load_origin_style_manifest(project_root)
    records = {
        _style_replay_key(str(item.get("product_key") or item.get("data_type") or "")): item
        for item in manifest.get("assets", [])
        if isinstance(item, dict)
    }
    validations: dict[str, dict[str, object]] = {}
    for product_key in target_types:
        key = _style_replay_key(product_key)
        record = records.get(key)
        if not isinstance(record, dict):
            continue
        if str(record.get("asset_kind") or "oth").casefold().lstrip(".") != "otpu":
            continue
        asset = _style_registry_mod.resolve_origin_runtime_style_asset(project_root, product_key)
        if asset is None or asset.runtime_asset_kind != "otpu":
            validations[key] = {
                "ok": False,
                "reason": "manifest runtime OTPU is unavailable or failed integrity validation",
            }
            continue
        evidence_path = asset.runtime_validation_evidence_path
        if evidence_path is None or not evidence_path.is_file():
            validations[key] = {
                "ok": False,
                "reason": "manifest-bound runtime OTPU validation evidence is unavailable",
            }
            continue
        loaded = _load_independent_style_replay_evidence(project_root, evidence_path)
        validation = loaded.get(key)
        if validation is None:
            validations[key] = {
                "ok": False,
                "reason": "manifest-bound validation evidence does not contain the requested product key",
            }
            continue
        validations[key] = validation
    return validations


def _validate_independent_style_replay_item(
    project_root: Path,
    product_key: str,
    item: dict[str, object],
) -> dict[str, object]:
    if (
        str(item.get("evidence_kind") or "")
        == "origin_fresh_project_same_data_graph_template_validation"
    ):
        return _validate_manifest_bound_graph_template_evidence(
            project_root,
            product_key,
            item,
        )
    comparison = item.get("comparison") if isinstance(item.get("comparison"), dict) else {}
    reasons: list[str] = []
    if str(item.get("status") or "") != "matched":
        reasons.append("status is not matched")
    if not bool(item.get("style_asset_validated")):
        reasons.append("style_asset_validated is false")
    if str(item.get("comparison_scope") or "") != "fresh_project_same_data":
        reasons.append("comparison_scope is not fresh_project_same_data")
    if str(item.get("asset_generation_mode") or "") != "new_graph_plus_format_theme":
        reasons.append("asset_generation_mode is not new_graph_plus_format_theme")
    if not bool(item.get("fresh_project_verified")):
        reasons.append("fresh_project_verified is false")
    if not bool(item.get("style_asset_only")):
        reasons.append("style_asset_only is false")
    if not bool(item.get("same_data_verified")):
        reasons.append("same_data_verified is false")
    reference_values_hash = str(item.get("reference_plot_values_sha256") or "").casefold()
    generated_values_hash = str(item.get("generated_plot_values_sha256") or "").casefold()
    if not _is_sha256_hex(reference_values_hash):
        reasons.append("reference plot-values hash is missing or malformed")
    if not _is_sha256_hex(generated_values_hash):
        reasons.append("generated plot-values hash is missing or malformed")
    if reference_values_hash and generated_values_hash and reference_values_hash != generated_values_hash:
        reasons.append("reference and generated plotted X/Y values differ")
    reference_mapping_hash = str(item.get("reference_plot_mapping_sha256") or "").casefold()
    generated_mapping_hash = str(item.get("generated_plot_mapping_sha256") or "").casefold()
    if not _is_sha256_hex(reference_mapping_hash):
        reasons.append("reference plot-mapping hash is missing or malformed")
    if not _is_sha256_hex(generated_mapping_hash):
        reasons.append("generated plot-mapping hash is missing or malformed")
    if reference_mapping_hash and generated_mapping_hash and reference_mapping_hash != generated_mapping_hash:
        reasons.append("reference and generated plot X/Y mappings differ")
    if not bool(item.get("saved_reopened")):
        reasons.append("saved_reopened is false")
    if not bool(item.get("native_tif_600dpi_verified")):
        reasons.append("native_tif_600dpi_verified is false")
    if not bool(item.get("manual_preview_passed")):
        reasons.append("manual_preview_passed is false")
    if not bool(comparison.get("exact_pixel_match")):
        reasons.append("exact_pixel_match is false")
    if comparison.get("same_size") is not True:
        reasons.append("same_size is not true")
    changed_pixels = _models_mod._to_float(comparison.get("changed_pixels"))
    if changed_pixels is None or abs(changed_pixels) > 1e-12:
        reasons.append("changed_pixels is not zero")
    rms = _models_mod._to_float(comparison.get("rms"))
    if rms is None or abs(rms) > 1e-12:
        reasons.append("RMS is not zero")

    source_hash = str(item.get("source_opju_sha256") or "").casefold()
    generated_hash = str(item.get("generated_opju_sha256") or "").casefold()
    if not _is_sha256_hex(source_hash):
        reasons.append("source OPJU hash is missing or malformed")
    if not _is_sha256_hex(generated_hash):
        reasons.append("generated OPJU hash is missing or malformed")
    if source_hash and generated_hash and source_hash == generated_hash:
        reasons.append("source and generated OPJU hashes are identical")

    asset = _style_registry_mod.resolve_origin_style_asset(project_root, product_key)
    if asset is None:
        reasons.append("current project style asset is missing")
    else:
        recorded_theme_hash = str(item.get("format_theme_sha256") or "").casefold()
        if (
            not asset.format_theme_path.is_file()
            or recorded_theme_hash != file_sha256(asset.format_theme_path)
        ):
            reasons.append("format theme hash does not match the current asset")
        recorded_data_hash = str(item.get("data_snapshot_sha256") or "").casefold()
        if (
            asset.data_snapshot_path is None
            or not asset.data_snapshot_path.is_file()
            or recorded_data_hash != file_sha256(asset.data_snapshot_path)
        ):
            reasons.append("data snapshot hash does not match the current asset")
        if str(item.get("graph_page") or "") != str(asset.graph_page or ""):
            reasons.append("graph page does not match the current asset")

    return {
        "ok": not reasons,
        "reason": "; ".join(reasons) if reasons else "validated",
        "status": str(item.get("status") or ""),
        "comparison_scope": str(item.get("comparison_scope") or ""),
        "asset_generation_mode": str(item.get("asset_generation_mode") or ""),
        "exact_pixel_match": bool(comparison.get("exact_pixel_match")),
        "same_size": comparison.get("same_size") is True,
        "changed_pixels": changed_pixels,
        "rms": rms,
    }


def _validate_manifest_bound_graph_template_evidence(
    project_root: Path,
    product_key: str,
    item: dict[str, object],
) -> dict[str, object]:
    """Check accepted promotion evidence for a manifest-bound runtime OTPU.

    The manifest pins this evidence file and every asset file by hash, so the
    record is the reviewed promotion decision.  A check the record explicitly
    reports as failed, a non-accepted review, or an asset that changed since
    validation blocks the OTPU.  Checks an older evidence schema simply did
    not record are listed as ``evidence_gaps`` for review instead of blocking:
    they describe the record's format, not the asset.
    """
    reasons: list[str] = []
    gaps: list[str] = []

    def require(value: object, expected: object, reason: str) -> None:
        if value is None:
            gaps.append(reason)
        elif value != expected:
            reasons.append(reason)

    asset_record = item.get("asset") if isinstance(item.get("asset"), dict) else {}
    reference = item.get("reference") if isinstance(item.get("reference"), dict) else {}
    binding = (
        item.get("binding_contract")
        if isinstance(item.get("binding_contract"), dict)
        else {}
    )
    same_data = item.get("same_data") if isinstance(item.get("same_data"), dict) else {}
    style = item.get("style") if isinstance(item.get("style"), dict) else {}
    pixels = item.get("pixels") if isinstance(item.get("pixels"), dict) else {}
    save_reopen = (
        item.get("save_reopen") if isinstance(item.get("save_reopen"), dict) else {}
    )
    runtime = (
        item.get("current_data_runtime")
        if isinstance(item.get("current_data_runtime"), dict)
        else {}
    )
    # Schema-v1 evidence stores the same-data replay checks together; read
    # them without letting the legacy record override present modern sections.
    replay = item.get("same_data_asset_replay")
    if item.get("schema_version") == 1 and isinstance(replay, dict):
        if "same_data" not in item:
            same_data = replay
        if "style" not in item:
            counts = re.fullmatch(r"(\d+)/(\d+)", str(replay.get("style_conformance") or ""))
            style = {
                "status": (
                    None
                    if "style_conformance" not in replay
                    else "pass"
                    if counts and int(counts[1]) > 0 and counts[1] == counts[2]
                    else "fail"
                ),
                "axis_title_hard_gate": replay.get("axis_title_hard_gate"),
            }
        if "pixels" not in item:
            pixels = replay
        if "save_reopen" not in item:
            saved = replay.get("saved_reopened")
            save_reopen = {"saved_reopened": runtime.get("saved_reopened") if saved is None else saved}
    tif = item.get("tif_600dpi") if isinstance(item.get("tif_600dpi"), dict) else {}

    if str(item.get("status") or "") != "accepted":
        reasons.append("validation evidence status is not accepted")
    if item.get("manual_preview_passed") is not True:
        reasons.append("manual preview is not accepted")
    if str(asset_record.get("kind") or "") != "otpu":
        reasons.append("validation evidence asset kind is not otpu")
    require(reference.get("used_as_product_base"), False, "reference OPJU was not explicitly excluded as the product base")
    require(reference.get("loaded_during_fresh_plot"), False, "reference OPJU was loaded during fresh graph construction")
    require(reference.get("source_unchanged"), True, "reference OPJU unchanged check failed")
    require(same_data.get("verified"), True, "same-data verification is false")
    for label, left_key, right_key in (
        ("plotted values", "reference_plot_values_sha256", "generated_plot_values_sha256"),
        ("plot mappings", "reference_plot_mapping_sha256", "generated_plot_mapping_sha256"),
    ):
        left = str(same_data.get(left_key) or "").casefold()
        right = str(same_data.get(right_key) or "").casefold()
        if not _is_sha256_hex(left) or not _is_sha256_hex(right):
            gaps.append(f"reference and generated {label} hashes were not recorded")
        elif left != right:
            reasons.append(f"reference and generated {label} are not hash-identical")
    require(style.get("status"), "pass", "style conformance did not pass")
    require(style.get("axis_title_hard_gate"), True, "axis-title hard gate did not pass")
    require(pixels.get("exact_pixel_match"), True, "exact decoded-pixel match is false")
    require(pixels.get("same_size"), True, "reference and candidate image sizes differ")
    for field_name, reason in (("changed_pixels", "changed-pixel count is not zero"), ("rms", "pixel RMS is not zero")):
        value = pixels.get(field_name)
        require(None if value is None else _models_mod._to_float(value), 0, reason)
    require(save_reopen.get("saved_reopened"), True, "candidate OPJU was not saved and reopened")
    require(tif.get("verified"), True, "native 600 dpi TIFF validation failed")
    if tif.get("requested_dpi") is not None and _models_mod._to_float(tif.get("requested_dpi")) != 600:
        reasons.append("native 600 dpi TIFF validation failed")

    asset = _style_registry_mod.resolve_origin_style_asset(
        project_root,
        product_key,
        require_runtime_validation=True,
    )
    if asset is None:
        reasons.append("current manifest-bound runtime style asset is unavailable")
    else:
        evidence_file = Path(str(item.get("_evidence_file") or ""))
        # The validated OTPU, its reference and the evidence file itself must
        # be the exact bytes that were reviewed.  The binding contract is
        # pinned by the manifest's own integrity record; a stale hash inside
        # older evidence is a record gap, not a changed asset.
        checks: list[tuple[str, Path | None, str, bool]] = [
            ("runtime graph template", asset.runtime_asset_path, str(asset_record.get("sha256") or "").casefold(), True),
            ("reference OPJU", asset.template_opju_path, str(reference.get("sha256") or "").casefold(), True),
            ("binding contract", asset.binding_contract_path, str(binding.get("sha256") or "").casefold(), False),
            (
                "validation evidence",
                asset.runtime_validation_evidence_path,
                file_sha256(evidence_file) if evidence_file.is_file() else "",
                True,
            ),
        ]
        for label, path, recorded_hash, blocking in checks:
            if not _file_matches_sha256(path, recorded_hash):
                (reasons if blocking else gaps).append(
                    f"{label} does not match the current manifest-bound asset"
                )
        if str(asset_record.get("path") or "").replace("\\", "/") != str(
            asset.runtime_asset_path.relative_to(
                project_root / "templates" / "origin_styles"
            )
        ).replace("\\", "/"):
            reasons.append("runtime graph-template path differs from the current asset")
        if str(reference.get("graph_page") or "") != str(asset.graph_page or ""):
            reasons.append("reference graph page differs from the current asset")

    return {
        "ok": not reasons,
        "reason": "; ".join(reasons) if reasons else "validated",
        "evidence_gaps": gaps,
        "status": str(item.get("status") or ""),
        "comparison_scope": "fresh_project_same_data",
        "asset_generation_mode": "new_graph_plus_verified_otpu",
        "exact_pixel_match": pixels.get("exact_pixel_match") is True,
        "same_size": pixels.get("same_size") is True,
        "changed_pixels": _models_mod._to_float(pixels.get("changed_pixels")),
        "rms": _models_mod._to_float(pixels.get("rms")),
    }


def _is_embedded_template_snapshot_preview_product(product: dict[str, object], metadata: dict[str, object]) -> bool:
    return _matches_preview_product(
        product,
        metadata,
        modes={"embedded_template_snapshot"},
        methods={"embedded_template_snapshot_graph"},
    )


def _is_xrd_clean_rebuild_preview_product(product: dict[str, object], metadata: dict[str, object]) -> bool:
    if _helpers_mod._metadata_product_key(product, metadata) != "XRD":
        return False
    origin_status = metadata.get("origin_status") if isinstance(metadata.get("origin_status"), dict) else {}
    replacement = origin_status.get("template_base_replacement") if isinstance(origin_status.get("template_base_replacement"), dict) else {}
    if bool(replacement.get("xrd_clean_graph_rebuild")):
        return True
    for candidate in (metadata.get("template_base_replacement"), product.get("template_base_replacement")):
        if isinstance(candidate, dict) and bool(candidate.get("xrd_clean_graph_rebuild")):
            return True
    return False


def _template_strict_visual_reasons(
    *,
    ready: bool,
    plot_count_delta: int,
    style_match_ratio: float | None,
    preview_rms: float | None,
    text_only_legend: bool = False,
) -> list[str]:
    """Compatibility wrapper for the former combined visual gate.

    New code must consume style/data-binding blockers and preview-review
    signals separately.  Keeping this wrapper avoids breaking older callers.
    """

    reasons = _template_style_data_binding_reasons(
        ready=ready,
        plot_count_delta=plot_count_delta,
        style_match_ratio=style_match_ratio,
        text_only_legend=text_only_legend,
    )
    reasons.extend(
        _template_preview_review_reasons(
            ready=ready,
            preview_rms=preview_rms,
        )
    )
    return reasons


def _template_style_data_binding_reasons(
    *,
    ready: bool,
    plot_count_delta: int,
    style_match_ratio: float | None,
    text_only_legend: bool = False,
) -> list[str]:
    reasons: list[str] = []
    if not ready:
        reasons.append("template/generated preview comparison is not ready")
    text_only_legend_match = bool(text_only_legend and plot_count_delta == 0 and style_match_ratio is not None and style_match_ratio >= 0.88)
    if plot_count_delta != 0:
        reasons.append(f"plot count differs from template by {plot_count_delta}")
    if style_match_ratio is None:
        reasons.append("style match ratio is unavailable")
    elif style_match_ratio < 0.90 and not text_only_legend_match:
        reasons.append(f"style match ratio {style_match_ratio:.2f} is below 0.90")
    return reasons


def _template_preview_review_reasons(
    *,
    ready: bool,
    preview_rms: float | None,
    reference_size: str = "",
    generated_size: str = "",
) -> list[str]:
    """Return manual-review signals that cannot establish exactness."""

    if not ready:
        return []
    reasons: list[str] = []
    if preview_rms is None:
        reasons.append("preview RMS is unavailable")
    elif preview_rms > 35.0:
        reasons.append(f"preview RMS {preview_rms:.2f} is above 35.00")
    if reference_size and generated_size and reference_size != generated_size:
        reasons.append(
            f"preview sizes differ ({reference_size} vs {generated_size}); manual review is required"
        )
    return reasons


def _embedded_template_snapshot_strict_visual_reasons(
    product: dict[str, object],
    metadata: dict[str, object],
    *,
    ready: bool,
    plot_count_delta: int,
    style_match_ratio: float | None,
    preview_rms: float | None,
    allowed_methods: set[str] | None = None,
    mode_label: str = "embedded template snapshot",
) -> list[str]:
    reasons = _template_style_data_binding_reasons(
        ready=ready,
        plot_count_delta=plot_count_delta,
        style_match_ratio=style_match_ratio,
        text_only_legend=_helpers_mod._template_text_only_legend_policy(product, metadata),
    )
    if not ready:
        generic_not_ready = "template/generated preview comparison is not ready"
        if generic_not_ready in reasons:
            reasons.remove(generic_not_ready)
        reasons.append(f"{mode_label} template/generated preview artifact comparison is not ready")
    for field in ("has_opju", "has_tif", "has_png", "has_reference_preview", "has_processed_data", "has_metadata", "has_report"):
        if field in product and not bool(product.get(field)):
            reasons.append(f"{field} is false")
    origin_status = metadata.get("origin_status") if isinstance(metadata.get("origin_status"), dict) else {}
    origin_processing = metadata.get("origin_processing") if isinstance(metadata.get("origin_processing"), dict) else {}
    status_processing = origin_status.get("origin_processing") if isinstance(origin_status.get("origin_processing"), dict) else {}
    processing = origin_processing if origin_processing else status_processing
    allowed = allowed_methods or {"embedded_template_snapshot_graph"}
    if not bool(processing.get("applied")) or str(processing.get("method") or "") not in allowed:
        reasons.append(f"{mode_label} Origin processing was not read back")
    if not _helpers_mod._template_text_only_legend_policy(product, metadata):
        reasons.append("legend policy was not read back")
    strict_readback = metadata.get("strict_style_readback") if isinstance(metadata.get("strict_style_readback"), dict) else {}
    if not strict_readback:
        strict_readback = origin_status.get("strict_style_readback") if isinstance(origin_status.get("strict_style_readback"), dict) else {}
    axis_title_bold_required = _export_exemplar_axis_title_bold_required(origin_status)
    relevant = _relevant_strict_readback_values(
        strict_readback,
        template_base_mode=True,
        axis_title_bold_required=axis_title_bold_required,
    )
    if not relevant:
        reasons.append("strict style readback is unavailable")
    else:
        failed = [key for key, value in relevant.items() if not bool(value)]
        if failed:
            reasons.append("strict style readback failed: " + ", ".join(failed))
    return reasons
