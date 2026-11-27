from __future__ import annotations

import math
from copy import deepcopy
from typing import Any, Iterable

import numpy as np

from src.core.hplc.report_rows import TARGET_ORDER


def _signal_columns_by_injection(dataset: dict[str, Any]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for raw_sheet in dataset.get("raw_sheets", []):
        for column in raw_sheet.get("columns", []):
            injection_id = str(column.get("injection_id") or "")
            if injection_id and injection_id not in result:
                result[injection_id] = column
    return result


def _quality_metrics(column: dict[str, Any] | None, config: dict[str, Any]) -> dict[str, float | None]:
    if not column:
        return {
            "point_count": 0,
            "baseline_noise_mau": None,
            "baseline_drift_mau": None,
            "maximum_signal_jump_mau": None,
        }
    time = np.asarray(column.get("time") or [], dtype=float)
    signal = np.asarray(column.get("signal") or [], dtype=float)
    thresholds = config["quality_thresholds"]
    start_window = thresholds["baseline_start_window_min"]
    end_window = thresholds["baseline_end_window_min"]
    start = signal[(time >= float(start_window[0])) & (time <= float(start_window[1]))]
    end = signal[(time >= float(end_window[0])) & (time <= float(end_window[1]))]
    if len(end) < 4 and len(time):
        tail_exclusion = float(thresholds["baseline_tail_exclusion_min"])
        tail_width = float(thresholds["baseline_tail_window_width_min"])
        tail_end = float(time[-1]) - tail_exclusion
        tail_start = max(float(time[0]), tail_end - tail_width)
        end = signal[(time >= tail_start) & (time <= tail_end)]
    noise = float(np.std(np.diff(start)) / math.sqrt(2.0)) if len(start) >= 4 else None
    drift = float(abs(np.median(end) - np.median(start))) if len(start) and len(end) else None
    jump = float(np.max(np.abs(np.diff(signal)))) if len(signal) >= 2 else None
    return {
        "point_count": int(len(signal)),
        "baseline_noise_mau": noise,
        "baseline_drift_mau": drift,
        "maximum_signal_jump_mau": jump,
    }


def _classify_injection_quality(
    injection: dict[str, Any],
    signal_column: dict[str, Any] | None,
    config: dict[str, Any],
) -> tuple[str, list[str], dict[str, float | None], bool]:
    reasons: list[str] = []
    review: list[str] = []
    quantifiable = signal_column is not None
    if str(injection.get("decode_status") or "") != "OK":
        reasons.append("原始信号解码状态不是 OK")
        quantifiable = False
    if not injection.get("time_monotonic", False) or not injection.get("signal_finite", False):
        reasons.append("色谱时间轴或信号完整性检查失败")
        quantifiable = False

    combined_name = " ".join(
        str(injection.get(key) or "")
        for key in ("sample_name", "sequence_name", "result_name", "result_set_folder")
    )
    if any(term in combined_name for term in config["name_rules"]["explicit_anomaly_terms"]):
        reasons.append("名称中含用户明确标注的异常标记")

    metrics = _quality_metrics(signal_column, config)
    thresholds = config["quality_thresholds"]
    if int(metrics["point_count"] or 0) < int(thresholds["minimum_signal_points"]):
        reasons.append("色谱信号点数不足")
        quantifiable = False
    metric_rules = (
        ("baseline_noise_mau", "baseline_noise_review_mau", "baseline_noise_abnormal_mau", "基线噪声"),
        ("baseline_drift_mau", "baseline_drift_review_mau", "baseline_drift_abnormal_mau", "基线漂移"),
        ("maximum_signal_jump_mau", "signal_jump_review_mau", "signal_jump_abnormal_mau", "信号突跳"),
    )
    for metric_key, review_key, abnormal_key, label in metric_rules:
        value = metrics[metric_key]
        if value is None:
            review.append(f"{label}无法评估")
        elif float(value) >= float(thresholds[abnormal_key]):
            reasons.append(f"{label}明显异常（{value:.6g}）")
        elif float(value) >= float(thresholds[review_key]):
            review.append(f"{label}接近人工复核阈值（{value:.6g}）")
    if reasons:
        return "异常", reasons + review, metrics, quantifiable
    if review:
        return "待人工复核", review, metrics, quantifiable
    return "正常", [], metrics, quantifiable


def match_target_peaks(
    peaks: Iterable[dict[str, Any]],
    config: dict[str, Any],
    *,
    missing_can_be_zero: bool,
    method_name: str = "",
) -> dict[str, dict[str, Any]]:
    """Match only the three user-specified RT windows to vendor peak rows."""
    peak_rows = [item for item in peaks if item.get("retention_time_min") is not None]
    result: dict[str, dict[str, Any]] = {}
    ambiguity_margin = float(config["quality_thresholds"]["ambiguous_rt_distance_margin_min"])
    for target_key in TARGET_ORDER:
        target = dict(config["targets"][target_key])
        rt_mapping_source = "default_target_window"
        for override in config.get("method_target_overrides", []):
            method_fragment = str(override.get("acquisition_method_contains") or "").strip()
            if not method_fragment or method_fragment.casefold() not in method_name.casefold():
                continue
            target_override = (override.get("targets") or {}).get(target_key)
            if isinstance(target_override, dict):
                target.update(target_override)
                rt_mapping_source = str(override.get("source") or "method_target_override")
        nominal = float(target["nominal_rt_min"])
        tolerance = float(target["rt_tolerance_min"])
        candidates = [
            item
            for item in peak_rows
            if abs(float(item["retention_time_min"]) - nominal) <= tolerance + 1e-12
        ]
        candidates.sort(
            key=lambda item: (
                abs(float(item["retention_time_min"]) - nominal),
                int(item.get("peak_ordinal") or 0),
            )
        )
        if not candidates:
            status = "正常未检出" if missing_can_be_zero else "数据异常导致无法定量"
            result[target_key] = {
                "target_key": target_key,
                "display_name": target["display_name"],
                "nominal_rt_min": nominal,
                "retention_time_min": None,
                "rt_deviation_min": None,
                "area": 0.0 if missing_can_be_zero else None,
                "match_status": status,
                "candidate_count": 0,
                "candidate_peak_ordinals": [],
                "candidate_retention_times_min": [],
                "ambiguous": False,
                "selected_peak_ordinal": None,
                "begin_time_min": None,
                "end_time_min": None,
                "height": None,
                "baseline_start": None,
                "baseline_end": None,
                "baseline_model": None,
                "rt_mapping_source": rt_mapping_source,
            }
            continue
        selected = candidates[0]
        ambiguous = (
            len(candidates) > 1
            and abs(
                abs(float(candidates[1]["retention_time_min"]) - nominal)
                - abs(float(selected["retention_time_min"]) - nominal)
            )
            <= ambiguity_margin
        )
        status = "目标峰匹配存在歧义" if ambiguous else (
            "多候选峰-按最近RT" if len(candidates) > 1 else "RT窗口匹配"
        )
        selected_rt = float(selected["retention_time_min"])
        result[target_key] = {
            "target_key": target_key,
            "display_name": target["display_name"],
            "nominal_rt_min": nominal,
            "retention_time_min": selected_rt,
            "rt_deviation_min": selected_rt - nominal,
            "area": float(selected["area"]) if selected.get("area") is not None else None,
            "match_status": status,
            "candidate_count": len(candidates),
            "candidate_peak_ordinals": [int(item.get("peak_ordinal") or 0) for item in candidates],
            "candidate_retention_times_min": [
                float(item["retention_time_min"]) for item in candidates
            ],
            "ambiguous": ambiguous,
            "selected_peak_ordinal": int(selected.get("peak_ordinal") or 0),
            "begin_time_min": selected.get("begin_time_min"),
            "end_time_min": selected.get("end_time_min"),
            "height": selected.get("height"),
            "baseline_start": selected.get("baseline_start"),
            "baseline_end": selected.get("baseline_end"),
            "baseline_model": selected.get("baseline_model"),
            "rt_mapping_source": rt_mapping_source,
        }
    return result


def _vendor_result_available(
    injection: dict[str, Any],
    vendor_peaks: list[dict[str, Any]],
    config: dict[str, Any],
) -> bool:
    """Return whether the paired .rx contains a usable vendor processing result."""
    state = str(injection.get("openlab_processing_state") or "").casefold()
    if state in {
        "nomethodprovided",
        "missing_rx",
        "missing_result",
        "vendor_result_unreadable",
    }:
        return False
    if vendor_peaks:
        return True
    success_states = {
        str(value).casefold()
        for value in config["peak_selection"].get("vendor_success_states", [])
    }
    return bool(state and state in success_states)


def _select_vendor_target(
    vendor_target: dict[str, Any],
    *,
    vendor_available: bool,
    vendor_result_origin: str = "stored_rx",
) -> dict[str, Any]:
    """Select only an Agilent-produced target; never synthesize a native fallback."""
    vendor_detected = vendor_target.get("retention_time_min") is not None
    selected = deepcopy(vendor_target)
    if vendor_available:
        reprocessed = vendor_result_origin == "agilent_processing_server_reprocessed_rx"
        selected.update(
            {
                "peak_source": "vendor_rx",
                "vendor_result_origin": vendor_result_origin,
                "integrator_name": (
                    "Agilent OpenLab Processing Server (complete PMX reprocessing)"
                    if reprocessed
                    else "Agilent OpenLab stored processing result"
                ),
                "integrator_version": (
                    "locally executed vendor Processing Server"
                    if reprocessed
                    else "paired .rx"
                ),
                "manual_check_required": True,
            }
        )
    else:
        selected.update(
            {
                "peak_source": "vendor_result_unavailable",
                "vendor_result_origin": None,
                "integrator_name": None,
                "integrator_version": None,
                "manual_check_required": True,
            }
        )
    selected.update(
        {
            "primary_peak_source": "vendor_rx" if vendor_available else "vendor_unavailable",
            "vendor_result_available": vendor_available,
            "vendor_detected": vendor_detected,
            "vendor_area": vendor_target.get("area") if vendor_detected else None,
            "vendor_retention_time_min": (
                vendor_target.get("retention_time_min") if vendor_detected else None
            ),
        }
    )
    return selected


def _calibrate_area(area: float | None, target: dict[str, Any], dilution: float) -> dict[str, Any]:
    if area is None:
        return {
            "raw_injection_concentration_mM": None,
            "injection_concentration_mM": None,
            "reaction_concentration_mM": None,
            "below_intercept": False,
        }
    raw = (float(area) - float(target["calibration_intercept"])) / float(target["calibration_slope"])
    final = max(0.0, raw)
    return {
        "raw_injection_concentration_mM": raw,
        "injection_concentration_mM": final,
        "reaction_concentration_mM": final * dilution,
        "below_intercept": raw < 0.0,
    }
