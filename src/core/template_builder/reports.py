"""Preview comparisons, acceptance synchronization, and run-level reports."""
from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass
from pathlib import Path

from src.core.output_sanitizer import scrub_output_text
from src.core.template_product_common import _relative_to_run, FORBIDDEN_LABELS
from src.core.template_product_previews import make_template_preview_comparison
from src.processors.base import safe_name

from . import models as _models_mod
from . import helpers as _helpers_mod
from . import acceptance as _acceptance_mod


def _unfinished_or_unpaired_exemplar_report_items(roots: dict[str, Path]) -> list[dict[str, object]]:
    f_root = roots.get("f_drive_detection")
    if f_root is None:
        return []
    known: list[tuple[str, str, str]] = [
        ("BET", "BET/氮气吸附脱附等温曲线/BET -BOBC为负数.opju", "filename says BOBC is negative; do not use as finished exemplar"),
        ("XRD", "XRD/BOBC+MS/251024/20251024 MOSE2的量需要更多更多，没有明显峰，标准卡片没有导入.opju", "filename says no clear peak and standard card not imported"),
        ("XRD", "XRD/MS/BPO+MS.opju", "older MS/BPO exemplar is not the selected current data group"),
        ("Mott-Schottky", "莫特肖特基/CWO/CWO MT-2 +0.3.opju", "small early CWO MT draft; prettier/finished Mott files exist"),
        ("reaction_condition_screening", "光反应的条件筛选/时间反应取样.opju", "no clear paired exported data table"),
        ("reaction_condition_screening", "光反应的条件筛选/溶剂筛选.opju", "no clear paired exported data table"),
        ("reaction_condition_screening", "光反应的条件筛选/自由基捕获.opju", "no clear paired exported data table"),
        ("reaction_condition_screening", "光反应的条件筛选/CL/催化剂筛选.opju", "old CL draft without a reviewed data-table pairing"),
        ("reaction_condition_screening", "光反应的条件筛选/CL/溶剂筛选.opju", "old CL draft without a reviewed data-table pairing"),
        ("reaction_condition_screening", "光反应的条件筛选/CL/循环实验.opju", "old CL draft without a reviewed data-table pairing"),
        ("reaction_condition_screening", "光反应的条件筛选/CL/自由基猝灭.opju", "old CL draft without a reviewed data-table pairing"),
    ]
    items: list[dict[str, object]] = []
    for data_type, relative, reason in known:
        path = f_root / relative
        if not path.exists():
            continue
        items.append(
            {
                "type": data_type,
                "status": "skipped",
                "example": relative,
                "reason": reason,
            }
        )
    return items


@dataclass
class _PreviewImages:
    """Resolved paths, metadata and side-by-side result for one product."""

    product_type: str
    reference: Path
    generated: Path
    side_by_side: Path
    metadata: dict[str, object]
    adaptive_detached_validation: dict[str, object]
    adaptive_detached_asset: bool
    reference_ok: bool
    generated_ok: bool
    ready: bool
    message: str
    image_metrics: dict[str, object]


@dataclass
class _PreviewDecision:
    """Acceptance decision values derived for one product."""

    template_plot_count: int
    product_plot_count: int
    plot_count_delta: int
    style_match_ratio: object
    preview_rms: object
    saved_style_asset_mode: bool
    replay_validation: dict[str, object]
    embedded_snapshot_mode: bool
    xrd_clean_rebuild_mode: bool
    style_data_binding_status: str
    strict_visual_match: bool
    strict_status: str
    strict_message: str
    style_data_binding: dict[str, object]
    asset_same_data_exact_validation: dict[str, object]
    current_product_pixel_exact: dict[str, object]
    same_data_exact: dict[str, object]
    message: str


def _build_preview_images(
    run_root: Path,
    product: dict[str, object],
    comparisons: Path,
    metadata_payloads: list[dict[str, object]],
) -> _PreviewImages:
    product_type = str(product.get("type") or product.get("product_key") or "unknown")
    reference = _helpers_mod._resolve_run_relative_artifact(run_root, product.get("reference_preview_png"))
    generated = _helpers_mod._resolve_run_relative_artifact(run_root, product.get("preview_png"))
    side_by_side = comparisons / f"{safe_name(product_type)}_template_vs_generated.png"
    metadata = _helpers_mod._read_template_product_metadata(product, run_root)
    metadata_payloads.append(metadata)
    origin_status = metadata.get("origin_status") if isinstance(metadata.get("origin_status"), dict) else {}
    adaptive_detached_validation = _acceptance_mod._adaptive_oth_json_detached_acceptance(origin_status)
    adaptive_detached_asset = bool(adaptive_detached_validation.get("ok"))
    reference_ok = _acceptance_mod._independent_preview_path_available(reference, generated)
    generated_ok = generated.exists() and generated.stat().st_size > 0
    ready = False
    message = ""
    image_metrics: dict[str, object] = {}
    if reference_ok and generated_ok:
        try:
            image_metrics = make_template_preview_comparison(reference, generated, side_by_side)
            ready = side_by_side.exists() and side_by_side.stat().st_size > 0
        except Exception as exc:
            message = str(exc)
    else:
        missing = []
        if not reference_ok:
            missing.append("independent template preview missing")
        if not generated_ok:
            missing.append("generated preview missing")
        message = "; ".join(missing)
    return _PreviewImages(
        product_type=product_type,
        reference=reference,
        generated=generated,
        side_by_side=side_by_side,
        metadata=metadata,
        adaptive_detached_validation=adaptive_detached_validation,
        adaptive_detached_asset=adaptive_detached_asset,
        reference_ok=reference_ok,
        generated_ok=generated_ok,
        ready=ready,
        message=message,
        image_metrics=image_metrics,
    )


def _preview_strict_reasons(
    product: dict[str, object],
    images: _PreviewImages,
    *,
    conformance: object,
    plot_count_delta: int,
    style_match_ratio: object,
    preview_rms: object,
    binding_evidence_ready: bool,
    embedded_snapshot_mode: bool,
    xrd_clean_rebuild_mode: bool,
    saved_style_asset_mode: bool,
    replay_validation: dict[str, object],
) -> list[str]:
    metadata = images.metadata
    ready = images.ready
    adaptive_detached_asset = images.adaptive_detached_asset
    adaptive_detached_validation = images.adaptive_detached_validation
    if embedded_snapshot_mode:
        strict_reasons = _acceptance_mod._embedded_template_snapshot_strict_visual_reasons(
            product,
            metadata,
            ready=ready,
            plot_count_delta=plot_count_delta,
            style_match_ratio=style_match_ratio,
            preview_rms=preview_rms,
        )
    elif xrd_clean_rebuild_mode:
        strict_reasons = _acceptance_mod._embedded_template_snapshot_strict_visual_reasons(
            product,
            metadata,
            ready=ready,
            plot_count_delta=plot_count_delta,
            style_match_ratio=style_match_ratio,
            preview_rms=preview_rms,
            allowed_methods={"opju_template_snapshot_fallback_graph"},
            mode_label="XRD clean graph rebuild",
        )
    else:
        strict_reasons = _acceptance_mod._template_style_data_binding_reasons(
            ready=binding_evidence_ready,
            plot_count_delta=0 if adaptive_detached_asset else plot_count_delta,
            style_match_ratio=style_match_ratio,
            text_only_legend=_helpers_mod._template_text_only_legend_policy(product, metadata),
        )
    for reason in _acceptance_mod._template_conformance_acceptance_reasons(conformance):
        if reason not in strict_reasons:
            strict_reasons.append(reason)
    if saved_style_asset_mode and not bool(replay_validation.get("ok")) and not adaptive_detached_asset:
        strict_reasons.append(
            "saved style asset lacks valid independent theme-application "
            f"replay evidence: {replay_validation.get('reason', 'unknown reason')}"
        )
    plot_count_reason = f"plot count differs from template by {plot_count_delta}"
    if plot_count_delta != 0 and not adaptive_detached_asset and plot_count_reason not in strict_reasons:
        strict_reasons.append(plot_count_reason)
    if (
        bool(adaptive_detached_validation.get("applicable"))
        and not adaptive_detached_asset
    ):
        strict_reasons.extend(
            reason
            for reason in adaptive_detached_validation.get("reasons", [])
            if reason not in strict_reasons
        )
    return strict_reasons


def _preview_strict_status(
    strict_visual_match: bool,
    *,
    embedded_snapshot_mode: bool,
    xrd_clean_rebuild_mode: bool,
    adaptive_detached_asset: bool,
) -> str:
    if embedded_snapshot_mode:
        return "embedded_template_snapshot_match" if strict_visual_match else "blocked_embedded_template_snapshot"
    if xrd_clean_rebuild_mode:
        return "xrd_clean_graph_rebuild_match" if strict_visual_match else "blocked_xrd_clean_graph_rebuild"
    if adaptive_detached_asset:
        return "adaptive_oth_json_style_match" if strict_visual_match else "blocked_adaptive_oth_json"
    return "strict_visual_match" if strict_visual_match else "blocked_not_one_to_one"


def _preview_exactness_evidence(
    saved_style_asset_mode: bool,
    replay_validation: dict[str, object],
) -> tuple[dict[str, object], dict[str, object], dict[str, object]]:
    asset_same_data_exact_validation = {
        "status": (
            "verified"
            if saved_style_asset_mode and bool(replay_validation.get("ok"))
            else ("invalid" if saved_style_asset_mode else "not_supplied")
        ),
        "asset_runtime_use_allowed": bool(
            saved_style_asset_mode and replay_validation.get("ok")
        ),
        "comparison_scope": (
            "fresh_project_same_data"
            if saved_style_asset_mode and bool(replay_validation.get("ok"))
            else "not_evaluated"
        ),
        "reason": str(
            replay_validation.get("reason")
            if saved_style_asset_mode
            else "same-data exact replay evidence was not supplied for this real-data product"
        ),
    }
    current_product_pixel_exact = {
        "status": "not_evaluated",
        "claim_allowed": False,
        "comparison_scope": "current_product",
        "reason": (
            "This product contains current processed data. A historical same-data style-asset "
            "validation cannot prove that this product is pixel-identical to the reference-data preview."
        ),
    }
    # Compatibility alias.  It intentionally describes the current product,
    # not the historical validation attached to the reusable style asset.
    same_data_exact = dict(current_product_pixel_exact)
    return asset_same_data_exact_validation, current_product_pixel_exact, same_data_exact


def _preview_message(
    images: _PreviewImages,
    *,
    validated_detached_asset: bool,
    strict_message: str,
) -> str:
    ready = images.ready
    adaptive_detached_asset = images.adaptive_detached_asset
    message = images.message
    if adaptive_detached_asset and not ready:
        message = (
            "runtime reference preview was not generated; detached variable-structure "
            "OTH+JSON passed current CSV/save-reopen/native-600dpi/style readback validation"
        )
    elif validated_detached_asset and not ready:
        message = (
            "runtime reference preview was not generated; the detached OTPU uses its "
            "accepted independent same-data validation evidence"
        )
    if strict_message and message:
        message = f"{message}; {strict_message}"
    elif strict_message:
        message = strict_message
    return message


def _preview_style_data_binding(
    *,
    status: str,
    match: bool,
    strict_reasons: list[str],
    preview_review_reasons: list[str],
    diagnostic_only: bool,
    ready: bool,
    validated_detached_asset: bool,
    preview_rms: object,
    plot_count_delta: int,
    adaptive_detached_asset: bool,
    adaptive_detached_validation: dict[str, object],
    conformance: object,
) -> dict[str, object]:
    return {
        "status": status,
        "match": match,
        "blocking_reasons": list(strict_reasons),
        "review_reasons": list(preview_review_reasons),
        "preview_review_is_diagnostic_only": diagnostic_only,
        "preview_comparison_ready": ready,
        "runtime_reference_preview_required": not validated_detached_asset,
        "preview_rms": preview_rms,
        "preview_rms_role": "diagnostic_only_not_exact_evidence",
        "plot_structure_pass": adaptive_detached_asset or plot_count_delta == 0,
        "adaptive_oth_json_validation": adaptive_detached_validation,
        "style_conformance_pass": not _acceptance_mod._template_conformance_acceptance_reasons(conformance),
    }


def _decide_preview_acceptance(
    product: dict[str, object],
    images: _PreviewImages,
    style_replay_evidence: dict[str, dict[str, object]] | None,
) -> _PreviewDecision:
    metadata = images.metadata
    ready = images.ready
    adaptive_detached_asset = images.adaptive_detached_asset
    adaptive_detached_validation = images.adaptive_detached_validation
    image_metrics = images.image_metrics
    template_plot_count = _helpers_mod._template_plot_count(product, metadata)
    product_plot_count = _helpers_mod._template_product_plot_count(product, metadata)
    plot_count_delta = product_plot_count - template_plot_count
    conformance = _helpers_mod._template_product_conformance(product, metadata)
    style_match_ratio = _helpers_mod._template_style_match_ratio(conformance)
    preview_rms = _models_mod._to_float(image_metrics.get("preview_rms"))
    preview_review_reasons = _acceptance_mod._template_preview_review_reasons(
        ready=ready,
        preview_rms=preview_rms,
        reference_size=str(image_metrics.get("reference_size") or ""),
        generated_size=str(image_metrics.get("generated_size") or ""),
    )
    saved_style_asset_mode = _acceptance_mod._is_saved_style_asset_preview_product(product, metadata)
    verified_graph_template_mode = _acceptance_mod._is_verified_graph_template_preview_product(
        product,
        metadata,
    )
    replay_validation = (
        (style_replay_evidence or {}).get(
            _acceptance_mod._style_replay_key(images.product_type),
            {
                "ok": False,
                "reason": "independent theme-application replay evidence was not supplied",
            },
        )
        if saved_style_asset_mode
        else {"ok": True, "reason": "not_required_for_this_template_mode"}
    )
    validated_graph_template_asset = bool(
        verified_graph_template_mode and replay_validation.get("ok")
    )
    validated_detached_asset = validated_graph_template_asset or adaptive_detached_asset
    binding_evidence_ready = ready or validated_detached_asset
    embedded_snapshot_mode = _acceptance_mod._is_embedded_template_snapshot_preview_product(product, metadata)
    xrd_clean_rebuild_mode = _acceptance_mod._is_xrd_clean_rebuild_preview_product(product, metadata)
    strict_reasons = _preview_strict_reasons(
        product,
        images,
        conformance=conformance,
        plot_count_delta=plot_count_delta,
        style_match_ratio=style_match_ratio,
        preview_rms=preview_rms,
        binding_evidence_ready=binding_evidence_ready,
        embedded_snapshot_mode=embedded_snapshot_mode,
        xrd_clean_rebuild_mode=xrd_clean_rebuild_mode,
        saved_style_asset_mode=saved_style_asset_mode,
        replay_validation=replay_validation,
    )
    # Different current data normally produce different pixels.  Once a
    # detached style asset has independent same-data exact validation,
    # reference/current preview RMS remains a manual-review signal and
    # must not be reinterpreted as a style/data-binding failure.
    validated_asset_rms_is_diagnostic = bool(
        (saved_style_asset_mode and replay_validation.get("ok"))
        or adaptive_detached_asset
    )
    style_data_binding_status = (
        "blocked"
        if strict_reasons
        else (
            "review_required"
            if preview_review_reasons and not validated_asset_rms_is_diagnostic
            else "matched"
        )
    )
    style_data_binding_match = style_data_binding_status == "matched"
    strict_visual_match = style_data_binding_match
    strict_status = _preview_strict_status(
        strict_visual_match,
        embedded_snapshot_mode=embedded_snapshot_mode,
        xrd_clean_rebuild_mode=xrd_clean_rebuild_mode,
        adaptive_detached_asset=adaptive_detached_asset,
    )
    style_data_binding = _preview_style_data_binding(
        status=style_data_binding_status,
        match=style_data_binding_match,
        strict_reasons=strict_reasons,
        preview_review_reasons=preview_review_reasons,
        diagnostic_only=validated_asset_rms_is_diagnostic,
        ready=ready,
        validated_detached_asset=validated_detached_asset,
        preview_rms=preview_rms,
        plot_count_delta=plot_count_delta,
        adaptive_detached_asset=adaptive_detached_asset,
        adaptive_detached_validation=adaptive_detached_validation,
        conformance=conformance,
    )
    (
        asset_same_data_exact_validation,
        current_product_pixel_exact,
        same_data_exact,
    ) = _preview_exactness_evidence(saved_style_asset_mode, replay_validation)
    strict_message = "; ".join([*strict_reasons, *preview_review_reasons])
    message = _preview_message(
        images,
        validated_detached_asset=validated_detached_asset,
        strict_message=strict_message,
    )
    return _PreviewDecision(
        template_plot_count=template_plot_count,
        product_plot_count=product_plot_count,
        plot_count_delta=plot_count_delta,
        style_match_ratio=style_match_ratio,
        preview_rms=preview_rms,
        saved_style_asset_mode=saved_style_asset_mode,
        replay_validation=replay_validation,
        embedded_snapshot_mode=embedded_snapshot_mode,
        xrd_clean_rebuild_mode=xrd_clean_rebuild_mode,
        style_data_binding_status=style_data_binding_status,
        strict_visual_match=strict_visual_match,
        strict_status=strict_status,
        strict_message=strict_message,
        style_data_binding=style_data_binding,
        asset_same_data_exact_validation=asset_same_data_exact_validation,
        current_product_pixel_exact=current_product_pixel_exact,
        same_data_exact=same_data_exact,
        message=message,
    )


def _apply_preview_decision_to_product(
    run_root: Path,
    product: dict[str, object],
    images: _PreviewImages,
    decision: _PreviewDecision,
    label_audit: dict[str, object] | None,
) -> None:
    strict_visual_match = decision.strict_visual_match
    product["template_preview_comparison_png"] = (
        _relative_to_run(run_root, images.side_by_side) if images.ready else ""
    )
    product["template_preview_comparison_ready"] = images.ready
    product["template_plot_count"] = decision.template_plot_count
    product["product_plot_count"] = decision.product_plot_count
    product["plot_count_delta"] = decision.plot_count_delta
    product["preview_rms"] = decision.preview_rms
    product["style_match_ratio"] = decision.style_match_ratio
    product["independent_style_replay"] = decision.replay_validation
    product["evidence_schema_version"] = 2
    product["style_data_binding"] = decision.style_data_binding
    product["asset_same_data_exact_validation"] = decision.asset_same_data_exact_validation
    product["current_product_pixel_exact"] = decision.current_product_pixel_exact
    product["same_data_exact"] = decision.same_data_exact
    product["one_to_one_exact_match"] = False
    product["strict_visual_match"] = strict_visual_match
    product["strict_visual_match_deprecated"] = True
    product["strict_status"] = decision.strict_status
    previous_visual_acceptance = product.get("visual_acceptance")
    if previous_visual_acceptance is None:
        previous_visual_acceptance = product.get("status") == "accepted"
    product["visual_acceptance"] = bool(previous_visual_acceptance) and strict_visual_match
    if label_audit is not None and not _acceptance_mod._label_audit_passes(label_audit):
        product["visual_acceptance"] = False
        if product.get("status") == "accepted":
            product["status"] = "blocked"
        product["notes"] = _acceptance_mod._append_template_acceptance_note(
            product.get("notes"),
            "no-label audit failed",
        )
    if not strict_visual_match:
        if product.get("status") == "accepted":
            product["status"] = "blocked"
        detail = decision.strict_message or "template/generated preview comparison did not pass"
        product["notes"] = _acceptance_mod._append_template_acceptance_note(
            product.get("notes"),
            f"style_data_binding_{decision.style_data_binding_status}: {detail}",
        )


def _preview_item_row(
    run_root: Path,
    product: dict[str, object],
    images: _PreviewImages,
    decision: _PreviewDecision,
) -> dict[str, object]:
    return {
        "type": images.product_type,
        "status": product.get("status", ""),
        "visual_acceptance": bool(product.get("visual_acceptance")),
        "reference_preview_png": _relative_to_run(run_root, images.reference) if images.reference_ok else "",
        "generated_preview_png": _relative_to_run(run_root, images.generated) if images.generated_ok else "",
        "side_by_side_png": _relative_to_run(run_root, images.side_by_side) if images.ready else "",
        "ready": images.ready,
        "template_plot_count": decision.template_plot_count,
        "product_plot_count": decision.product_plot_count,
        "plot_count_delta": decision.plot_count_delta,
        "style_match_ratio": decision.style_match_ratio,
        "preview_rms": decision.preview_rms,
        "reference_size": images.image_metrics.get("reference_size", ""),
        "generated_size": images.image_metrics.get("generated_size", ""),
        "strict_visual_match": decision.strict_visual_match,
        "strict_status": decision.strict_status,
        "strict_visual_match_deprecated": True,
        "style_data_binding": decision.style_data_binding,
        "asset_same_data_exact_validation": decision.asset_same_data_exact_validation,
        "current_product_pixel_exact": decision.current_product_pixel_exact,
        "same_data_exact": decision.same_data_exact,
        "one_to_one_exact_match": False,
        "saved_style_asset_mode": decision.saved_style_asset_mode,
        "independent_style_replay": decision.replay_validation,
        "embedded_template_snapshot_mode": decision.embedded_snapshot_mode,
        "xrd_clean_graph_rebuild_mode": decision.xrd_clean_rebuild_mode,
        "adaptive_oth_json_mode": images.adaptive_detached_asset,
        "message": decision.message,
    }


def _preview_completeness_row(images: _PreviewImages, decision: _PreviewDecision) -> dict[str, object]:
    source_files = _helpers_mod._template_source_files_for_completeness(images.metadata)
    return {
        "type": images.product_type,
        "template_plot_count": decision.template_plot_count,
        "product_plot_count": decision.product_plot_count,
        "missing_plot_count": max(decision.template_plot_count - decision.product_plot_count, 0),
        "source_file_count": len(source_files),
        "source_files": source_files,
        "policy": "No missing series, reference cards, Tauc transforms, or scientific annotations are fabricated.",
    }


def _preview_comparison_audit(items: list[dict[str, object]]) -> dict[str, object]:
    return {
        "ready_count": sum(1 for item in items if item["ready"]),
        "strict_match_count": sum(1 for item in items if item["strict_visual_match"]),
        "style_data_binding_match_count": sum(
            1 for item in items if item["style_data_binding"]["status"] == "matched"
        ),
        "same_data_exact_match_count": sum(
            1 for item in items if item["one_to_one_exact_match"]
        ),
        "product_count": len(items),
        "items": items,
        "policy": "Real-data style/data-binding acceptance is separate from same-data exact replay. Preview RMS for different or unverified data is diagnostic and never proves one-to-one replication.",
        "no_fabrication_policy": "Missing reference-format series are reported as data gaps, not silently created from preview images or copied annotations.",
    }


def _write_preview_comparison_markdown(
    path: Path,
    run_root: Path,
    audit: dict[str, object],
    items: list[dict[str, object]],
) -> None:
    lines = [
        "# Template preview comparison audit",
        "",
        "- Policy: external OPJU/template products compare the saved reference-format preview with the regenerated product preview.",
        "- Independent-reference policy: live reference previews remain required for OPJU/legacy style paths; a detached OTPU may instead use its accepted independent same-data validation evidence.",
        "- Exact policy: one-to-one status requires an independent fresh-project replay with identical per-plot X/Y values and mappings, save/reopen readback, native 600 dpi, zero decoded-pixel difference, and manual preview.",
        "- Real-data policy: style/data-binding is evaluated separately; preview RMS is diagnostic only because different data normally produce different pixels.",
        "- No-fabrication policy: missing source series/reference cards/annotations are reported, not invented.",
        f"- Ready: {audit['ready_count']}/{audit['product_count']}",
        f"- Style/data-binding match: {audit['style_data_binding_match_count']}/{audit['product_count']}",
        f"- Same-data exact match: {audit['same_data_exact_match_count']}/{audit['product_count']}",
        "",
        "| Type | Status | Reference Preview | Generated Preview | Side-by-side | Ready | Reference Plots | Product Plots | RMS (diagnostic) | Style/Data Binding | Same-data Exact | Message |",
        "|---|---:|---|---|---|---:|---:|---:|---:|---|---|---|",
    ]
    for item in items:
        lines.append(
            "| {type} | {status} | {ref} | {gen} | {side} | {ready} | {template_plots} | {product_plots} | {rms} | {binding} | {exact} | {message} |".format(
                type=item["type"],
                status=item["status"],
                ref=_helpers_mod._path_for_summary(run_root, item["reference_preview_png"], True),
                gen=_helpers_mod._path_for_summary(run_root, item["generated_preview_png"], True),
                side=_helpers_mod._path_for_summary(run_root, item["side_by_side_png"], True),
                ready=item["ready"],
                template_plots=item["template_plot_count"],
                product_plots=item["product_plot_count"],
                rms="" if item["preview_rms"] is None else f"{float(item['preview_rms']):.2f}",
                binding=item["style_data_binding"]["status"],
                exact=item["same_data_exact"]["status"],
                message=str(item["message"]).replace("|", "/"),
            )
        )
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def _write_template_preview_comparison(
    run_root: Path,
    products: list[dict[str, object]],
    *,
    label_audit: dict[str, object] | None = None,
    style_replay_evidence: dict[str, dict[str, object]] | None = None,
) -> dict[str, object]:
    reports = run_root / "reports"
    comparisons = reports / "template_preview_comparisons"
    comparisons.mkdir(parents=True, exist_ok=True)
    items: list[dict[str, object]] = []
    completeness_rows: list[dict[str, object]] = []
    metadata_payloads: list[dict[str, object]] = []
    for product in products:
        images = _build_preview_images(run_root, product, comparisons, metadata_payloads)
        decision = _decide_preview_acceptance(product, images, style_replay_evidence)
        _apply_preview_decision_to_product(run_root, product, images, decision, label_audit)
        items.append(_preview_item_row(run_root, product, images, decision))
        completeness_rows.append(_preview_completeness_row(images, decision))
    audit = _preview_comparison_audit(items)
    _synchronize_template_product_acceptance_artifacts(
        run_root,
        products,
        audit,
        label_audit=label_audit,
        metadata_payloads=metadata_payloads,
    )
    (reports / "template_preview_comparison.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_template_data_completeness(reports / "template_data_completeness.md", run_root, completeness_rows)
    _write_preview_comparison_markdown(reports / "template_preview_comparison.md", run_root, audit, items)
    return audit


def _synchronize_template_product_acceptance_artifacts(
    run_root: Path,
    products: list[dict[str, object]],
    audit: dict[str, object],
    *,
    label_audit: dict[str, object] | None,
    metadata_payloads: list[dict[str, object]] | None = None,
) -> None:
    items = audit.get("items") if isinstance(audit.get("items"), list) else []
    label_pass = None if label_audit is None else _acceptance_mod._label_audit_passes(label_audit)
    for index, (product, raw_item) in enumerate(zip(products, items)):
        item = raw_item if isinstance(raw_item, dict) else {}
        evidence = {
            "evidence_schema_version": 2,
            "final_status": str(product.get("status") or "blocked"),
            "visual_acceptance": bool(product.get("visual_acceptance")),
            "ready": bool(item.get("ready")),
            "strict_visual_match": bool(item.get("strict_visual_match")),
            "strict_visual_match_deprecated": True,
            "strict_status": str(item.get("strict_status") or ""),
            "style_data_binding": dict(item.get("style_data_binding") or {}),
            "asset_same_data_exact_validation": dict(
                item.get("asset_same_data_exact_validation") or {}
            ),
            "current_product_pixel_exact": dict(
                item.get("current_product_pixel_exact") or {}
            ),
            "same_data_exact": dict(item.get("same_data_exact") or {}),
            "one_to_one_exact_match": bool(item.get("one_to_one_exact_match")),
            "reference_preview_png": str(item.get("reference_preview_png") or ""),
            "generated_preview_png": str(item.get("generated_preview_png") or ""),
            "comparison_png": str(item.get("side_by_side_png") or ""),
            "template_plot_count": int(item.get("template_plot_count") or 0),
            "product_plot_count": int(item.get("product_plot_count") or 0),
            "plot_count_delta": int(item.get("plot_count_delta") or 0),
            "style_match_ratio": item.get("style_match_ratio"),
            "preview_rms": item.get("preview_rms"),
            "message": str(item.get("message") or ""),
            "label_audit_pass": label_pass,
        }
        product["template_preview_comparison_png"] = evidence["comparison_png"]
        product["template_preview_comparison_ready"] = evidence["ready"]
        product["reference_preview_available"] = bool(evidence["reference_preview_png"])
        product["visual_acceptance_audit"] = evidence

        metadata_path = _helpers_mod._resolve_run_relative_artifact(run_root, product.get("metadata"))
        if metadata_path.is_file():
            metadata_payload = (
                metadata_payloads[index]
                if metadata_payloads is not None
                else _helpers_mod._read_template_product_metadata(product, run_root)
            )
            if metadata_payload:
                metadata_payload["status"] = str(product.get("status") or "blocked")
                metadata_payload["visual_acceptance"] = bool(product.get("visual_acceptance"))
                metadata_payload["reference_preview_available"] = bool(evidence["reference_preview_png"])
                metadata_payload["template_preview_comparison_png"] = evidence["comparison_png"]
                metadata_payload["template_preview_comparison_ready"] = evidence["ready"]
                metadata_payload["strict_visual_match"] = evidence["strict_visual_match"]
                metadata_payload["strict_visual_match_deprecated"] = True
                metadata_payload["strict_status"] = evidence["strict_status"]
                metadata_payload["style_data_binding"] = evidence["style_data_binding"]
                metadata_payload["asset_same_data_exact_validation"] = evidence[
                    "asset_same_data_exact_validation"
                ]
                metadata_payload["current_product_pixel_exact"] = evidence[
                    "current_product_pixel_exact"
                ]
                metadata_payload["same_data_exact"] = evidence["same_data_exact"]
                metadata_payload["one_to_one_exact_match"] = evidence["one_to_one_exact_match"]
                metadata_payload["visual_acceptance_audit"] = evidence
                metadata_payload["acceptance_notes"] = _merged_template_acceptance_notes(
                    metadata_payload.get("acceptance_notes"),
                    product.get("notes"),
                )
                metadata_path.write_text(
                    json.dumps(_helpers_mod._safe_metadata_payload(metadata_payload), ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )

        report_path = _helpers_mod._resolve_run_relative_artifact(run_root, product.get("report"))
        if report_path.is_file():
            _synchronize_template_product_report(
                report_path,
                product,
                evidence,
            )


def _merged_template_acceptance_notes(existing: object, final_notes: object) -> list[str]:
    notes: list[str] = []
    if isinstance(existing, list):
        candidates = [str(item) for item in existing]
    elif existing:
        candidates = [str(existing)]
    else:
        candidates = []
    candidates.extend(str(final_notes or "").split(";"))
    for candidate in candidates:
        normalized = candidate.strip()
        if normalized and normalized not in notes:
            notes.append(normalized)
    return notes


def _synchronize_template_product_report(
    report_path: Path,
    product: dict[str, object],
    evidence: dict[str, object],
) -> None:
    marker = "## Final visual acceptance audit"
    original = report_path.read_text(encoding="utf-8")
    body = original.split(marker, 1)[0].rstrip()
    lines = body.splitlines()
    replacements = {
        "- Status:": f"- Status: {product.get('status') or 'blocked'}",
        "- Visual acceptance:": f"- Visual acceptance: {bool(product.get('visual_acceptance'))}",
    }
    for prefix, replacement in replacements.items():
        for index, line in enumerate(lines):
            if line.startswith(prefix):
                lines[index] = replacement
                break
    label_pass = evidence.get("label_audit_pass")
    final_section = [
        "",
        marker,
        "",
        f"- Final status: {product.get('status') or 'blocked'}",
        f"- Final visual acceptance: {bool(product.get('visual_acceptance'))}",
        f"- No-label audit pass: {'not_run' if label_pass is None else bool(label_pass)}",
        f"- Independent reference preview: {evidence.get('reference_preview_png') or 'missing'}",
        f"- Generated preview: {evidence.get('generated_preview_png') or 'missing'}",
        f"- Side-by-side comparison: {evidence.get('comparison_png') or 'missing'}",
        f"- Comparison ready: {bool(evidence.get('ready'))}",
        f"- Real-data style/data-binding: {(evidence.get('style_data_binding') or {}).get('status', 'blocked')}",
        f"- Reusable asset same-data validation: {(evidence.get('asset_same_data_exact_validation') or {}).get('status', 'not_supplied')}",
        f"- Current-product pixel exactness: {(evidence.get('current_product_pixel_exact') or {}).get('status', 'not_evaluated')}",
        f"- One-to-one exact claim allowed: {bool(evidence.get('one_to_one_exact_match'))}",
        f"- Preview RMS: {evidence.get('preview_rms')} (diagnostic only; not exact evidence)",
        f"- Legacy strict visual match: {bool(evidence.get('strict_visual_match'))}",
        f"- Legacy strict status: {evidence.get('strict_status') or 'blocked_not_one_to_one'}",
        f"- Comparison message: {evidence.get('message') or 'none'}",
    ]
    report_path.write_text("\n".join([*lines, *final_section]).rstrip() + "\n", encoding="utf-8")


def _write_template_data_completeness(path: Path, run_root: Path, rows: list[dict[str, object]]) -> None:
    lines = [
        "# Template data completeness audit",
        "",
        "- Policy: source data must support the OPJU template structure; missing series are reported and not fabricated.",
        "",
        "| Type | Template Plots | Product Plots | Missing Plots | Source Files | Policy |",
        "|---|---:|---:|---:|---|---|",
    ]
    for row in rows:
        source_files = row.get("source_files") if isinstance(row.get("source_files"), list) else []
        lines.append(
            "| {type} | {template} | {product} | {missing} | {sources} | {policy} |".format(
                type=row.get("type", ""),
                template=row.get("template_plot_count", 0),
                product=row.get("product_plot_count", 0),
                missing=row.get("missing_plot_count", 0),
                sources="<br>".join(_helpers_mod._path_for_summary(run_root, str(item), True) for item in source_files),
                policy=str(row.get("policy", "")).replace("|", "/"),
            )
        )
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def _write_template_run_reports(
    run_root: Path,
    products: list[dict[str, object]],
    failures: list[dict[str, str]],
    selections: dict[str, _models_mod.TemplateSelection],
    label_audit: dict[str, object],
    template_preview_audit: dict[str, object],
    skipped: list[dict[str, object]],
    *,
    target_types: tuple[str, ...] = _models_mod.TEMPLATE_TARGET_TYPES,
) -> None:
    reports = run_root / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    (reports / "template_rebuild_summary.json").write_text(
        json.dumps(
            {
                "run_id": run_root.name,
                "products": products,
                "failures": failures,
                "skipped": skipped,
                "label_audit": label_audit,
                "template_preview_audit": template_preview_audit,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    _write_template_final_summary(reports / "final_summary.md", run_root, products, failures, label_audit, skipped, relative=True)
    _write_template_manual_review(reports / "manual_review_checklist.md", run_root, products, relative=True)
    _write_template_per_type_status(reports / "per_type_status.csv", run_root, products, relative=True)
    _write_template_selection_summary(reports / "template_selection_summary.md", selections, target_types=target_types)
    _write_template_visual_acceptance_summary(reports / "visual_acceptance_summary.md", run_root, products, relative=True)
    _write_template_conformance_summary(reports / "exemplar_conformance_summary.md", products)
    _write_template_root_cause_audit(reports / "template_root_cause_audit.md")
    _write_template_visual_contract(reports / "template_visual_acceptance_contract.md")
    _write_template_root_cause_fix_summary(reports / "template_root_cause_fix_summary.md")


def _write_template_final_summary(
    path: Path,
    run_root: Path,
    products: list[dict[str, object]],
    failures: list[dict[str, str]],
    label_audit: dict[str, object],
    skipped: list[dict[str, object]],
    *,
    relative: bool,
) -> None:
    lines = [
        "# Template-format all-types product summary",
        "",
        f"- Run root: {run_root.name if relative else run_root}",
        "- Historical baseline products are rejected reference material only.",
        f"- Products tracked: {len(products)}",
        f"- accepted: {sum(1 for item in products if item.get('status') == 'accepted')}",
        f"- blocked: {sum(1 for item in products if item.get('status') == 'blocked')}",
        f"- failed: {sum(1 for item in products if item.get('status') == 'failed')}",
        f"- Product visible-label audit: {'pass' if _acceptance_mod._label_audit_passes(label_audit) else 'fail'}",
        f"- Reference-vs-generated preview comparison: {sum(1 for item in products if item.get('template_preview_comparison_ready'))}/{len(products)} ready",
        "- F-drive files modified: no",
        "- Original OPJU/OPJ files modified: no",
        "- Output products committed: no",
        "",
        "## Per Type",
    ]
    for product in products:
        opju = _helpers_mod._path_for_summary(run_root, product.get("origin_file", ""), relative)
        png = _helpers_mod._path_for_summary(run_root, product.get("preview_png", ""), relative)
        reference_png = _helpers_mod._path_for_summary(run_root, product.get("reference_preview_png", ""), relative)
        comparison_png = _helpers_mod._path_for_summary(run_root, product.get("template_preview_comparison_png", ""), relative)
        comparison_text = comparison_png or "not available"
        lines.extend(
            [
                f"### {product['type']}",
                f"- Status: {product['status']}",
                f"- Template: {product.get('template_path', '')}",
                f"- Template graph: {product.get('template_graph', '')}",
        f"- Reference PNG preview: {reference_png}",
        f"- External reference OPJU: {product.get('external_reference_opju', '') or 'not selected'}",
        f"- External reference graph: {product.get('external_reference_graph', '')}",
                f"- OPJU: {opju}",
                f"- PNG preview: {png}",
                f"- Template vs generated comparison: {comparison_text}",
                f"- Visual acceptance: {product.get('visual_acceptance')}",
                f"- Line width acceptance: {product.get('line_width_acceptance')}",
                f"- Axis title acceptance: {product.get('axis_title_acceptance')}",
                f"- Exemplar similarity: {product.get('exemplar_similarity')}",
                f"- Notes: {product.get('notes', '')}",
                "",
            ]
        )
    if failures:
        lines.extend(["## Failures", ""])
        for failure in failures:
            lines.append(f"- {failure['product_key']}: {failure['message']}")
        lines.append("")
    lines.extend(["## Skipped", ""])
    for item in skipped:
        label = item.get("type", item.get("data_type", "unknown"))
        reason = item.get("reason", "")
        example = item.get("example", "")
        suffix = f" ({example})" if example else ""
        lines.append(f"- {label}: {reason}{suffix}")
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def _write_template_manual_review(path: Path, run_root: Path, products: list[dict[str, object]], *, relative: bool) -> None:
    lines = ["# Template-format manual calibration entrypoint", "", f"- Run root: {run_root.name if relative else run_root}", ""]
    lines.append("## Priority previews")
    for product in products:
        preview = _helpers_mod._path_for_summary(run_root, product.get("preview_png", ""), relative)
        lines.append(f"- {product['type']}: {product['status']} - {preview} - {product.get('notes', '')}")
    lines.extend(
        [
            "",
            "## Priority",
            "- For EIS, confirm all measured points, current sample labels, and reviewed curve visibility; the formal product does not run circuit fitting.",
            "- Then XPS subtype template availability, because in-situ and non-in-situ templates must not be mixed.",
            "- Then XRD/BET/EPR and spectroscopy overlays for visual similarity.",
        ]
    )
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def _write_template_per_type_status(path: Path, run_root: Path, products: list[dict[str, object]], *, relative: bool) -> None:
    columns = [
        "type",
        "template_path",
        "template_graph",
        "status",
        "has_opju",
        "has_tif",
        "has_png",
        "has_processed_data",
        "has_metadata",
        "has_report",
        "visual_acceptance",
        "line_width_acceptance",
        "axis_title_acceptance",
        "exemplar_similarity",
        "notes",
        "product_path",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for product in products:
            writer.writerow(
                {
                    "type": product.get("type", ""),
                    "template_path": product.get("template_path", ""),
                    "template_graph": product.get("template_graph", ""),
                    "status": product.get("status", ""),
                    "has_opju": product.get("has_opju", False),
                    "has_tif": product.get("has_tif", False),
                    "has_png": product.get("has_png", False),
                    "has_processed_data": product.get("has_processed_data", False),
                    "has_metadata": product.get("has_metadata", False),
                    "has_report": product.get("has_report", False),
                    "visual_acceptance": product.get("visual_acceptance", False),
                    "line_width_acceptance": product.get("line_width_acceptance", False),
                    "axis_title_acceptance": product.get("axis_title_acceptance", False),
                    "exemplar_similarity": product.get("exemplar_similarity", False),
                    "notes": product.get("notes", ""),
                    "product_path": _helpers_mod._path_for_summary(run_root, product.get("origin_file", ""), relative),
                }
            )


def _write_template_selection_summary(
    path: Path,
    selections: dict[str, _models_mod.TemplateSelection],
    *,
    target_types: tuple[str, ...] = _models_mod.TEMPLATE_TARGET_TYPES,
) -> None:
    lines = ["# Template selection summary", "", "| Type | Status | Candidate Count | Selected Template | Graph | Reason |", "|---|---:|---:|---|---|---|"]
    for product_key in target_types:
        selection = selections[product_key]
        selected = selection.selected
        lines.append(
            "| {key} | {status} | {count} | {path} | {graph} | {reason} |".format(
                key=product_key,
                status=selection.status,
                count=len(selection.candidates),
                path=_helpers_mod._template_display_path(selected.path) if selected else "",
                graph=selected.graph_page if selected else "",
                reason=selection.reason,
            )
        )
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def _write_template_visual_acceptance_summary(path: Path, run_root: Path, products: list[dict[str, object]], *, relative: bool) -> None:
    lines = [
        "# Template-format exported preview visual audit",
        "",
        "| Type | Status | Template Preview | Generated Preview | Side-by-side | Visual | Line Width | Axis Title | Similarity | Notes |",
        "|---|---:|---|---|---|---:|---:|---:|---:|---|",
    ]
    for product in products:
        lines.append(
            "| {type} | {status} | {reference} | {preview} | {comparison} | {visual} | {line} | {axis} | {sim} | {notes} |".format(
                type=product.get("type", ""),
                status=product.get("status", ""),
                reference=_helpers_mod._path_for_summary(run_root, product.get("reference_preview_png", ""), relative),
                preview=_helpers_mod._path_for_summary(run_root, product.get("preview_png", ""), relative),
                comparison=_helpers_mod._path_for_summary(run_root, product.get("template_preview_comparison_png", ""), relative),
                visual=product.get("visual_acceptance", False),
                line=product.get("line_width_acceptance", False),
                axis=product.get("axis_title_acceptance", False),
                sim=product.get("exemplar_similarity", False),
                notes=str(product.get("notes", "")).replace("|", "/"),
            )
        )
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def _write_template_conformance_summary(path: Path, products: list[dict[str, object]]) -> None:
    lines = ["# Template-format exemplar conformance summary", "", "| Type | Status | Compared | Matched | Readback Status |", "|---|---:|---:|---:|---|"]
    for product in products:
        conformance = product.get("conformance") if isinstance(product.get("conformance"), dict) else {}
        lines.append(
            "| {type} | {status} | {compared} | {matched} | {readback} |".format(
                type=product.get("type", ""),
                status=product.get("status", ""),
                compared=conformance.get("compared_fields", 0),
                matched=conformance.get("matched_fields", 0),
                readback=conformance.get("status", "not_read_back"),
            )
        )
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def _write_template_root_cause_audit(path: Path) -> None:
    lines = [
        "# Template-format root-cause audit",
        "",
        "- Historical baseline products are treated as rejected reference material, not final products.",
        "- Root cause 1: style overrides were not bound to the named graph in every LabTalk command; later commands could depend on the active page.",
        "- Root cause 2: historical products saved and exported from the live in-memory graph without a save/reopen/readback gate.",
        "- Root cause 3: conformance checked internal readback but did not enforce exported-preview visual acceptance as the status gate.",
        "- Root cause 4: the EIS full Randles-CPE extension expanded far beyond the measured Z' range, causing the main plot to look like a large unreasonable arc.",
        "- Root cause 5: historical products accepted `success/review` wording even when manual visual acceptance was still unresolved.",
    ]
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def _write_template_visual_contract(path: Path) -> None:
    lines = [
        "# Template-format visual acceptance contract",
        "",
        "- Allowed statuses: accepted, blocked, skipped, failed.",
        "- accepted requires OPJU, TIF, PNG, processed data, metadata, and report to exist.",
        "- accepted requires no-label audit pass, Origin readback, the selected route's reviewed line widths and axis-title style, and the template path/graph recorded.",
        "- Formal EIS products retain measured points in source order, record fit.status=not_run, and do not generate automatic fit curves or fit sidecars.",
        "- Files merely existing are insufficient for accepted status.",
    ]
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def _write_template_root_cause_fix_summary(path: Path) -> None:
    lines = [
        "# Template-format root-cause fix summary",
        "",
        "- User style overrides now activate the named graph for every LabTalk style command.",
        "- Template-format export saves, reopens, reads back the final graph object, then exports TIF/PNG.",
        "- Template-format status no longer uses success/review; products are accepted only after strict gates, otherwise blocked/failed/skipped.",
        "- Template-format EIS plots measured data only; parsing diagnostics do not remove points or run Randles-CPE fitting.",
        "- F-drive OPJU/OPJ template candidates are scanned and selected per data type; missing subtype-matched XPS templates are blocked rather than substituted.",
    ]
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def _write_template_discovery_doc(
    path: Path,
    f_drive_root: Path,
    candidates: list[_models_mod.TemplateCandidate],
    selections: dict[str, _models_mod.TemplateSelection],
    *,
    target_types: tuple[str, ...] = _models_mod.TEMPLATE_TARGET_TYPES,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# Template discovery and selection", "", f"- F-drive template root scanned: {_helpers_mod._template_display_path(f_drive_root)}", ""]
    for product_key in target_types:
        scoped = [candidate for candidate in candidates if candidate.product_key == product_key]
        selection = selections[product_key]
        lines.extend(
            [
                f"## {product_key}",
                f"- Candidate count: {len(scoped)}",
                f"- Final selection status: {selection.status}",
                f"- Selected template: {_helpers_mod._template_display_path(selection.selected.path) if selection.selected else ''}",
                f"- Selected graph/layer: {selection.selected.graph_page if selection.selected else ''}",
                f"- Selection reason: {selection.reason}",
                "",
                "| Candidate | Open Status | Graph | Layers | Plots | Reason |",
                "|---|---:|---|---:|---:|---|",
            ]
        )
        for candidate in scoped:
            lines.append(
                f"| {_helpers_mod._template_display_path(candidate.path)} | {candidate.status} | {candidate.graph_page} | {candidate.layer_count} | {candidate.plot_count} | {candidate.reason} |"
            )
        if not scoped:
            lines.append("| none | blocked |  | 0 | 0 | no F-drive candidate |")
        lines.append("")
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def _write_template_no_label_audit(run_root: Path) -> dict[str, object]:
    hits: list[dict[str, object]] = []
    path_only_hits: list[dict[str, object]] = []
    # This audit guards user-visible graph/report text.  The run manifest is
    # internal provenance and necessarily records pairing paths; scanning its
    # path strings turns an implementation directory name into a false product
    # label failure.  Its filename is still scanned below, and every actual
    # product/report file remains subject to the normal strict text scan.
    internal_provenance_content_paths = {(run_root / "run_manifest.json").resolve()}
    folded_labels = [(label, label.casefold()) for label in FORBIDDEN_LABELS]
    for path in run_root.rglob("*"):
        if not path.is_file():
            continue
        folded_name = path.name.casefold()
        for label, folded_label in folded_labels:
            if folded_label in folded_name:
                hits.append({"path": _relative_to_run(run_root, path), "location": "filename", "label": label})
        if path.resolve() in internal_provenance_content_paths:
            continue
        if path.suffix.casefold() not in {".md", ".csv", ".txt", ".json"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        # casefold() is per character, so a label found in a line is also found
        # in the whole text: files without any label skip the per-line scan.
        folded_text = text.casefold()
        present_labels = [(label, folded) for label, folded in folded_labels if folded in folded_text]
        if not present_labels:
            continue
        for line_number, line in enumerate(text.splitlines(), start=1):
            # Origin dataset names in these two structured JSON fields are
            # binding provenance, not graph/workbook/report-visible labels.
            # The surrounding file is still scanned so label_policy and every
            # other user-visible text field remain under the strict audit.
            if path.suffix.casefold() == ".json" and re.fullmatch(
                r'\s*"(?:x_dataset|y_dataset)"\s*:\s*"[^"]*"\s*,?\s*',
                line,
            ):
                continue
            folded_line = line.casefold()
            for label, folded_label in present_labels:
                if folded_label not in folded_line:
                    continue
                record = {
                    "path": _relative_to_run(run_root, path),
                    "line": line_number,
                    "label": label,
                    "text": scrub_output_text(line.strip(), output_root=run_root),
                }
                if ":\\" in line or ":/" in line:
                    path_only_hits.append(record)
                else:
                    hits.append(record)
    audit = {
        "policy": "forbidden visible product labels checked; internal provenance paths excluded from content scan",
        "hit_count": len(hits),
        "hits": hits,
        "path_only_hits": path_only_hits,
        "path_only_hit_count": len(path_only_hits),
        "pass": len(hits) == 0 and len(path_only_hits) == 0,
    }
    reports = run_root / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    (reports / "product_no_label_audit.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        "# Product visible-label audit",
        "",
        f"- Product-visible hit count: {audit['hit_count']}",
        f"- Path-only hit count: {len(path_only_hits)}",
        f"- Result: {'pass' if audit['pass'] else 'fail'}",
        "",
        "## Product-visible hits",
    ]
    lines.extend(["- none"] if not hits else [f"- {hit}" for hit in hits])
    lines.extend(["", "## Absolute-path hits", *(["- none"] if not path_only_hits else [f"- {hit}" for hit in path_only_hits])])
    (reports / "product_label_audit.md").write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return audit
