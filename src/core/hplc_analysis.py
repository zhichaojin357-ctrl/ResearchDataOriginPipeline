from __future__ import annotations

import json
import math
from collections import defaultdict
from copy import deepcopy
from datetime import date, datetime
from pathlib import Path
from typing import Any

import numpy as np

from src.core.hplc.peak_matching import (
    _calibrate_area,
    _classify_injection_quality,
    match_target_peaks,
    _select_vendor_target,
    _signal_columns_by_injection,
    _vendor_result_available,
)
from src.core.hplc.repeats import (
    _assign_repeat_groups,
    _choose_by_trend,
    _combine_final_result,
    _data_group_text,
    _mark_low_scale_repeat_outliers,
    _repeat_hard_boundary_compatible,
    _UnionFind,
    _unique_text,
)
from src.core.hplc.report_rows import (
    _log_entry,
    MAIN_RESULT_COLUMNS,
    _manual_review,
    _parameter_rows,
    PEAK_DETAIL_COLUMNS,
    TARGET_ORDER,
)
from src.core.hplc.sample_names import (
    _batch_condition_key,
    classify_light_source,
    _condition_key,
    detect_batch_marker,
    extract_reaction_time_h,
    _folder_condition_key,
    has_explicit_rerun_word,
    is_pre_reaction_sample,
    is_wash_sample,
    normalize_hplc_name,
    _parse_acquisition_date,
    parse_folder_date,
    _repeat_condition_key,
    _sequence_condition_key,
)


ANALYSIS_CONFIG_RELATIVE_PATH = Path("config") / "hplc_openlab_analysis.yaml"


def load_hplc_analysis_config(project_root: Path) -> dict[str, Any]:
    """Load and minimally validate the centralized OpenLab analysis policy."""
    path = project_root / ANALYSIS_CONFIG_RELATIVE_PATH
    if not path.is_file():
        raise FileNotFoundError(f"HPLC analysis configuration is missing: {path}")
    loaded = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise TypeError("HPLC analysis configuration must be a JSON/YAML mapping")
    for key in (
        "analysis_version",
        "peak_selection",
        "date_rules",
        "targets",
        "repeat_rules",
        "quality_thresholds",
    ):
        if key not in loaded:
            raise ValueError(f"HPLC analysis configuration is missing required key: {key}")
    if tuple(loaded["targets"].keys()) != TARGET_ORDER:
        raise ValueError(f"HPLC target order must be exactly {TARGET_ORDER}")
    peak_selection = loaded["peak_selection"]
    if peak_selection.get("primary_source") != "vendor_rx_only":
        raise ValueError("HPLC primary peak source must be vendor_rx_only")
    if peak_selection.get("missing_result_action") != "require_vendor_reprocess":
        raise ValueError("Missing HPLC vendor results must require vendor reprocessing")
    return loaded


def _resolve_hplc_injection_identity(
    injection: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, Any]:
    """Derive names, batch marker, date and eligibility flags for one injection."""
    batch_folder = str(injection.get("batch_folder") or "")
    experiment_date = parse_folder_date(batch_folder, config)
    sample_name = str(injection.get("sample_name") or "")
    sequence_name = str(injection.get("sequence_name") or injection.get("result_set_folder") or "")
    result_name = str(injection.get("result_name") or injection.get("result_set_folder") or "")
    marker, marker_ambiguous, marker_values = detect_batch_marker(
        sample_name,
        batch_folder,
        sequence_name,
        result_name,
    )
    combined_identity = " ".join(
        (sample_name, sequence_name, result_name, batch_folder)
    )
    wash = is_wash_sample(combined_identity, config)
    explicit_pre_reaction = is_pre_reaction_sample(sample_name, config)
    reaction_time_h = extract_reaction_time_h(
        sample_name,
        pre_reaction=explicit_pre_reaction,
    )
    pre_reaction = explicit_pre_reaction or reaction_time_h == 0.0
    if pre_reaction:
        reaction_time_h = 0.0
    light_source = classify_light_source(
        experiment_date,
        config,
        folder_name=batch_folder,
    )
    screening_date = date.fromisoformat(config["date_rules"]["light_screening_date"])
    exclude_before_screening = bool(
        config["date_rules"].get("exclude_before_light_screening_date", True)
    )
    is_before_screening = experiment_date < screening_date and exclude_before_screening
    is_light_boundary_uncertain = light_source == "光源日期边界待确认"
    analysis_eligible = not wash and not is_before_screening and not is_light_boundary_uncertain
    return {
        "batch_folder": batch_folder,
        "experiment_date": experiment_date,
        "sample_name": sample_name,
        "sequence_name": sequence_name,
        "result_name": result_name,
        "marker": marker,
        "marker_ambiguous": marker_ambiguous,
        "marker_values": marker_values,
        "wash": wash,
        "reaction_time_h": reaction_time_h,
        "pre_reaction": pre_reaction,
        "light_source": light_source,
        "is_before_screening": is_before_screening,
        "is_light_boundary_uncertain": is_light_boundary_uncertain,
        "analysis_eligible": analysis_eligible,
    }


def _evaluate_hplc_injection_peaks(
    injection: dict[str, Any],
    injection_vendor_peaks: list[dict[str, Any]],
    signal_column: Any,
    analysis_eligible: bool,
    config: dict[str, Any],
) -> dict[str, Any]:
    """Classify chromatogram quality and match vendor target peaks."""
    quality, quality_reasons, metrics, quantifiable = _classify_injection_quality(
        injection,
        signal_column,
        config,
    )
    raw_signal_quantifiable = quantifiable
    vendor_available = _vendor_result_available(
        injection,
        injection_vendor_peaks,
        config,
    )
    method_name = str(injection.get("acquisition_method") or injection.get("processing_method") or "")
    vendor_targets = match_target_peaks(
        injection_vendor_peaks if vendor_available else [],
        config,
        missing_can_be_zero=vendor_available,
        method_name=method_name,
    )
    if analysis_eligible and not vendor_available:
        quantifiable = False
        if quality == "正常":
            quality = "待人工复核"
        quality_reasons.append(
            "缺少可用原厂积分结果；必须使用 --vendor-reprocess 调用原厂 Processing Server"
        )
    targets: dict[str, dict[str, Any]] = {}
    for target_key in TARGET_ORDER:
        vendor_target = vendor_targets[target_key]
        target = _select_vendor_target(
            vendor_target,
            vendor_available=vendor_available,
            vendor_result_origin=str(
                injection.get("vendor_result_origin") or "stored_rx"
            ),
        )
        targets[target_key] = target
    if any(item["ambiguous"] for item in targets.values()) and quality == "正常":
        quality = "待人工复核"
        quality_reasons.append("至少一个目标峰存在近距离多候选歧义")
    return {
        "quality": quality,
        "quality_reasons": quality_reasons,
        "metrics": metrics,
        "quantifiable": quantifiable,
        "raw_signal_quantifiable": raw_signal_quantifiable,
        "vendor_available": vendor_available,
        "method_name": method_name,
        "targets": targets,
    }


def _build_hplc_injection_record(
    injection: dict[str, Any],
    injection_id: str,
    identity: dict[str, Any],
    peaks: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, Any]:
    experiment_date = identity["experiment_date"]
    sample_name = identity["sample_name"]
    sequence_name = identity["sequence_name"]
    result_name = identity["result_name"]
    batch_folder = identity["batch_folder"]
    vendor_available = peaks["vendor_available"]
    return {
        "injection_id": injection_id,
        "result_set_id": str(injection.get("result_set_id") or ""),
        "experiment_date": experiment_date,
        "acquisition_date": _parse_acquisition_date(str(injection["acquisition_local"])),
        "acquisition_local": str(injection["acquisition_local"]),
        "sample_name": sample_name,
        "normalized_sample_name": normalize_hplc_name(
            sample_name,
            strip_rerun_suffix=False,
        ),
        "sample_identity_base": normalize_hplc_name(
            sample_name,
            strip_rerun_suffix=False,
        ),
        "sample_has_explicit_rerun_word": has_explicit_rerun_word(sample_name, config),
        "sequence_name": sequence_name,
        "normalized_sequence_name": normalize_hplc_name(sequence_name),
        "result_name": result_name,
        "normalized_result_name": normalize_hplc_name(result_name),
        "batch_folder": batch_folder,
        "folder_condition_key": _folder_condition_key(batch_folder),
        "sequence_condition_key": _sequence_condition_key(sequence_name, result_name),
        "batch_condition_key": _batch_condition_key(
            batch_folder, sequence_name, result_name
        ),
        "result_set_folder": str(injection.get("result_set_folder") or ""),
        "batch_marker": identity["marker"],
        "batch_marker_ambiguous": identity["marker_ambiguous"],
        "batch_marker_values": identity["marker_values"],
        "experiment_batch": f"{experiment_date:%Y%m%d}-{identity['marker']}",
        "light_source": identity["light_source"],
        "reaction_time_h": identity["reaction_time_h"],
        "condition_key": _condition_key(sample_name),
        "repeat_condition_key": _repeat_condition_key(sample_name),
        "is_wash": identity["wash"],
        "is_pre_reaction": identity["pre_reaction"],
        "is_before_screening": identity["is_before_screening"],
        "is_light_boundary_uncertain": identity["is_light_boundary_uncertain"],
        "quality": peaks["quality"],
        "quality_reasons": peaks["quality_reasons"],
        "quality_metrics": peaks["metrics"],
        "raw_signal_quantifiable": peaks["raw_signal_quantifiable"],
        "quantifiable": peaks["quantifiable"],
        "targets": peaks["targets"],
        "vendor_result_available": vendor_available,
        "primary_peak_source": "vendor_rx" if vendor_available else "vendor_unavailable",
        "sequence_order": injection.get("sequence_order"),
        "method_name": peaks["method_name"],
        "raw_file": str(injection.get("raw_file") or ""),
        "source_relative": str(injection.get("source_relative") or ""),
        "openlab_processing_state": str(injection.get("openlab_processing_state") or ""),
        "openlab_processing_warning": str(injection.get("openlab_processing_warning") or ""),
    }


def _hplc_excluded_row(record: dict[str, Any], reason: str, details: str) -> dict[str, Any]:
    return {
        "experiment_date": record["experiment_date"].isoformat(),
        "sample_name": record["sample_name"],
        "injection_id": record["injection_id"],
        "reason": reason,
        "details": details,
        "acquisition_time": record["acquisition_local"],
        "sequence_name": record["sequence_name"],
        "result_name": record["result_name"],
        "batch_folder": record["batch_folder"],
        "raw_file": record["raw_file"],
        "source_relative": record["source_relative"],
    }


def _log_hplc_exclusions(
    record: dict[str, Any],
    config: dict[str, Any],
    generated_at: str,
    processing_log: list[dict[str, Any]],
    excluded_data: list[dict[str, Any]],
    manual_review: list[dict[str, Any]],
) -> None:
    """Record wash, pre-screening and light-boundary exclusions and the screening label."""
    experiment_date = record["experiment_date"]
    sample_name = record["sample_name"]
    batch_folder = record["batch_folder"]
    if record["is_wash"]:
        excluded_data.append(
            _hplc_excluded_row(
                record,
                "冲柱或清洗柱子数据",
                "样品名命中集中配置的冲柱词；不进入主结果或定量",
            )
        )
        processing_log.append(
            _log_entry(
                generated_at,
                experiment_date=experiment_date.isoformat(),
                sample_name=sample_name,
                raw_files=record["raw_file"],
                operation_type="冲柱数据排除",
                basis="名称上下文命中冲柱/洗柱词表",
                before_status="已解码进样",
                after_result="排除出主分析",
                discarded_data=record["injection_id"],
                details="原始信号仍保留在审计数据集；不执行目标峰定量",
            )
        )
    if record["is_before_screening"]:
        screening_date_text = str(config["date_rules"]["light_screening_date"])
        excluded_data.append(
            _hplc_excluded_row(
                record,
                "光源筛选前数据暂不处理",
                f"日期文件夹早于配置的 {screening_date_text} 光源筛选边界",
            )
        )
        processing_log.append(
            _log_entry(
                generated_at,
                experiment_date=experiment_date.isoformat(),
                sample_name=sample_name,
                raw_files=record["raw_file"],
                operation_type="光源筛选前数据暂不处理",
                basis=f"实验日期 {experiment_date.isoformat()} 早于光源筛选日期",
                before_status="已解码进样",
                after_result="不进入本次主分析",
                discarded_data=record["injection_id"],
            )
        )
    if record["is_light_boundary_uncertain"]:
        excluded_data.append(
            _hplc_excluded_row(
                record,
                "光源日期边界待确认",
                "日期为 2026-07-17，但日期文件夹未明确出现“光源选择”或“光源筛选”",
            )
        )
        manual_review.append(
            _manual_review(
                experiment_date=experiment_date.isoformat(),
                sample_name=sample_name,
                injection_ids=record["injection_id"],
                issue_type="光源日期边界待确认",
                reason="2026-07-17 文件夹未明确标注光源选择/光源筛选",
                recommended_action="确认该记录是否属于光源筛选；确认前不进入主结果",
            )
        )
    if record["light_source"] == config["date_rules"]["screening_label"]:
        processing_log.append(
            _log_entry(
                generated_at,
                experiment_date=experiment_date.isoformat(),
                sample_name=sample_name,
                raw_files=record["raw_file"],
                operation_type="光源筛选分类",
                basis=f"日期文件夹“{batch_folder}”同时满足 2026-07-17 和明确光源选择/筛选文字",
                before_status="普通日期进样候选",
                after_result="独立标记为光源筛选",
                used_data=record["injection_id"],
            )
        )


def _log_hplc_batch_marker(
    record: dict[str, Any],
    generated_at: str,
    processing_log: list[dict[str, Any]],
    manual_review: list[dict[str, Any]],
) -> None:
    """Record explicit batch marker detection and ambiguity."""
    experiment_date = record["experiment_date"]
    sample_name = record["sample_name"]
    marker = record["batch_marker"]
    marker_values = record["batch_marker_values"]
    if marker != "默认批次":
        processing_log.append(
            _log_entry(
                generated_at,
                experiment_date=experiment_date.isoformat(),
                sample_name=sample_name,
                raw_files=record["raw_file"],
                operation_type="显式批次识别",
                basis=f"名称中识别到：{', '.join(marker_values) or marker}",
                before_status="未分批",
                after_result=marker,
                used_data=record["injection_id"],
            )
        )
    if record["batch_marker_ambiguous"]:
        manual_review.append(
            _manual_review(
                experiment_date=experiment_date.isoformat(),
                sample_name=sample_name,
                injection_ids=record["injection_id"],
                issue_type="批次关系待确认",
                reason=f"同一名称上下文含多个显式批次：{', '.join(marker_values)}",
                recommended_action="确认该进样实际属于哪一实验批次后，通过集中配置中的人工覆盖重新运行",
            )
        )


def _log_hplc_quality_review(
    record: dict[str, Any],
    analysis_eligible: bool,
    generated_at: str,
    processing_log: list[dict[str, Any]],
    manual_review: list[dict[str, Any]],
) -> None:
    """Record missing vendor results, unquantifiable signals and quality review items."""
    experiment_date = record["experiment_date"]
    sample_name = record["sample_name"]
    quality = record["quality"]
    quality_reasons = record["quality_reasons"]
    vendor_available = record["vendor_result_available"]
    if analysis_eligible and not record["vendor_result_available"]:
        processing_log.append(
            _log_entry(
                generated_at,
                experiment_date=experiment_date.isoformat(),
                sample_name=sample_name,
                raw_files=record["raw_file"],
                operation_type="原厂积分结果缺失",
                basis=f"OpenLab状态={record['openlab_processing_state']}；未发现可用原厂 .rx 峰表",
                before_status="原始.dx信号已解码但未作项目自研积分",
                after_result="禁止自动定量，等待原厂 Processing Server 重处理",
                discarded_data=record["injection_id"],
                details="运行 hplc-openlab-export --vendor-reprocess 后再生成正式结果",
            )
        )
        manual_review.append(
            _manual_review(
                experiment_date=experiment_date.isoformat(),
                sample_name=sample_name,
                injection_ids=record["injection_id"],
                issue_type="原厂积分结果缺失",
                reason=f"OpenLab状态={record['openlab_processing_state']}；自研积分已删除且不再回退",
                recommended_action="使用 --vendor-reprocess 调用项目内置 Agilent Processing Server 和完整 PMX",
            )
        )
    if analysis_eligible and not record["raw_signal_quantifiable"]:
        manual_review.append(
            _manual_review(
                experiment_date=experiment_date.isoformat(),
                sample_name=sample_name,
                injection_ids=record["injection_id"],
                issue_type="原始色谱不可定量",
                reason="；".join(quality_reasons) or "缺少可用原始信号",
                recommended_action="检查.dx文件完整性和原始色谱；不得把数据缺失静默记为零峰",
            )
        )
        processing_log.append(
            _log_entry(
                generated_at,
                experiment_date=experiment_date.isoformat(),
                sample_name=sample_name,
                raw_files=record["raw_file"],
                operation_type="原始信号完整性检查",
                basis="；".join(quality_reasons),
                before_status="信号解码完成",
                after_result="保留审计记录但禁止自动定量",
                discarded_data=record["injection_id"],
            )
        )
    elif analysis_eligible and vendor_available and quality != "正常":
        manual_review.append(
            _manual_review(
                experiment_date=experiment_date.isoformat(),
                sample_name=sample_name,
                injection_ids=record["injection_id"],
                issue_type="色谱质量或原厂积分待复核",
                reason="；".join(quality_reasons),
                recommended_action="核对原始色谱、目标峰峰形、积分边界及同组重复进样；确认前不自动采用",
            )
        )
        processing_log.append(
            _log_entry(
                generated_at,
                experiment_date=experiment_date.isoformat(),
                sample_name=sample_name,
                raw_files=record["raw_file"],
                operation_type="色谱质量判断",
                basis="；".join(quality_reasons),
                before_status="原厂积分结果已读取",
                after_result=quality,
                used_data=record["injection_id"] if quality == "待人工复核" else "",
                discarded_data=record["injection_id"] if quality == "异常" else "",
            )
        )


def _log_hplc_target_ambiguities(
    record: dict[str, Any],
    generated_at: str,
    processing_log: list[dict[str, Any]],
    manual_review: list[dict[str, Any]],
) -> None:
    """Record ambiguous target peak matches."""
    experiment_date = record["experiment_date"]
    sample_name = record["sample_name"]
    for target in record["targets"].values():
        if target["ambiguous"]:
            manual_review.append(
                _manual_review(
                    experiment_date=experiment_date.isoformat(),
                    sample_name=sample_name,
                    injection_ids=record["injection_id"],
                    issue_type="目标峰匹配存在歧义",
                    reason=f"{target['display_name']}窗口内候选峰序号：{target['candidate_peak_ordinals']}",
                    recommended_action="在原色谱中核对峰形、积分边界和同批相邻时间点",
                )
            )
            processing_log.append(
                _log_entry(
                    generated_at,
                    experiment_date=experiment_date.isoformat(),
                    sample_name=sample_name,
                    raw_files=record["raw_file"],
                    operation_type="峰匹配歧义",
                    basis=f"{target['display_name']}候选峰序号：{target['candidate_peak_ordinals']}",
                    before_status="RT窗口内存在多个近距离候选",
                    after_result="待人工复核",
                    used_data=record["injection_id"],
                )
            )


def _analyze_hplc_injections(
    dataset: dict[str, Any],
    config: dict[str, Any],
    generated_at: str,
) -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
]:
    vendor_peaks_by_injection: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for peak in dataset.get("peaks", []):
        vendor_peaks_by_injection[str(peak.get("injection_id") or "")].append(peak)
    signal_by_injection = _signal_columns_by_injection(dataset)
    records: list[dict[str, Any]] = []
    processing_log: list[dict[str, Any]] = []
    excluded_data: list[dict[str, Any]] = []
    manual_review: list[dict[str, Any]] = []

    for injection in dataset.get("injections", []):
        injection_id = str(injection["injection_id"])
        identity = _resolve_hplc_injection_identity(injection, config)
        analysis_eligible = identity["analysis_eligible"]
        peaks = _evaluate_hplc_injection_peaks(
            injection,
            vendor_peaks_by_injection.get(injection_id, []),
            signal_by_injection.get(injection_id),
            analysis_eligible,
            config,
        )
        record = _build_hplc_injection_record(injection, injection_id, identity, peaks, config)
        records.append(record)
        _log_hplc_exclusions(record, config, generated_at, processing_log, excluded_data, manual_review)
        _log_hplc_batch_marker(record, generated_at, processing_log, manual_review)
        _log_hplc_quality_review(record, analysis_eligible, generated_at, processing_log, manual_review)
        _log_hplc_target_ambiguities(record, generated_at, processing_log, manual_review)

    return records, processing_log, excluded_data, manual_review


def _build_hplc_repeat_containers(
    records: list[dict[str, Any]],
    config: dict[str, Any],
    manual_review: list[dict[str, Any]],
) -> tuple[
    dict[str, dict[str, Any]],
    dict[str, list[dict[str, Any]]],
    dict[str, list[str]],
    dict[str, list[str]],
    set[str],
]:
    group_by_injection, evidence_by_group, _, uncertain = _assign_repeat_groups(records, config)
    records_by_id = {item["injection_id"]: item for item in records}
    uncertain_edges = [
        item
        for item in uncertain
        if item["left"] not in group_by_injection and item["right"] not in group_by_injection
    ]
    uncertain_group_by_injection: dict[str, str] = {}
    uncertain_evidence_by_group: dict[str, list[str]] = {}
    uncertain_injection_ids = {
        injection_id
        for item in uncertain_edges
        for injection_id in (item["left"], item["right"])
    }
    if uncertain_injection_ids:
        uncertain_union = _UnionFind(
            uncertain_injection_ids,
            {
                injection_id: records_by_id[injection_id]["acquisition_date"]
                for injection_id in uncertain_injection_ids
            },
        )
        maximum_gap = int(config["repeat_rules"]["maximum_automatic_day_gap"])
        for item in uncertain_edges:
            uncertain_union.union_within_span(item["left"], item["right"], maximum_gap)
        uncertain_components = [
            sorted(members, key=lambda injection_id: records_by_id[injection_id]["acquisition_local"])
            for members in uncertain_union.members.values()
            if len(members) > 1
        ]
        uncertain_components.sort(
            key=lambda members: records_by_id[members[0]]["acquisition_local"]
        )
        for index, members in enumerate(uncertain_components, start=1):
            group_id = f"UG{index:03d}"
            for injection_id in members:
                uncertain_group_by_injection[injection_id] = group_id
            uncertain_evidence_by_group[group_id] = list(
                dict.fromkeys(
                    item["reason"]
                    for item in uncertain_edges
                    if item["left"] in members and item["right"] in members
                )
            )
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        if (
            record["is_wash"]
            or record["is_before_screening"]
            or record["is_light_boundary_uncertain"]
        ):
            continue
        group_id = group_by_injection.get(record["injection_id"], "")
        uncertain_group_id = uncertain_group_by_injection.get(record["injection_id"], "")
        if group_id:
            container_id = group_id
        elif uncertain_group_id:
            container_id = f"UNCERTAIN:{uncertain_group_id}"
        else:
            container_id = f"SINGLE:{record['injection_id']}"
        groups[container_id].append(record)
    uncertain_ids: set[str] = set()
    for item in uncertain:
        uncertain_ids.update((item["left"], item["right"]))
        left = records_by_id[item["left"]]
        manual_review.append(
            _manual_review(
                experiment_date=left["experiment_date"].isoformat(),
                sample_name=left["sample_name"],
                injection_ids=f"{item['left']}; {item['right']}",
                issue_type="重打关系待确认",
                reason=item["reason"],
                recommended_action="核对序列设置和实验记录；确认后在 manual_overrides.repeat_group_by_injection 中指定或清除分组",
            )
        )

    for container_id, members in groups.items():
        if container_id.startswith("RG"):
            _mark_low_scale_repeat_outliers(members, config)

    return records_by_id, groups, evidence_by_group, uncertain_evidence_by_group, uncertain_ids


def _resolve_hplc_group_results(
    groups: dict[str, list[dict[str, Any]]],
    records: list[dict[str, Any]],
    config: dict[str, Any],
    generated_at: str,
    evidence_by_group: dict[str, list[str]],
    uncertain_evidence_by_group: dict[str, list[str]],
    uncertain_ids: set[str],
    processing_log: list[dict[str, Any]],
    excluded_data: list[dict[str, Any]],
    manual_review: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    final_rows: list[dict[str, Any]] = []
    rerun_details: list[dict[str, Any]] = []
    final_use_overrides = config.get("manual_overrides", {}).get("final_use_by_injection", {}) or {}
    for container_id, members in sorted(
        groups.items(), key=lambda item: min(member["acquisition_local"] for member in item[1])
    ):
        members.sort(key=lambda item: item["acquisition_local"])
        is_uncertain_group = container_id.startswith("UNCERTAIN:")
        group_id = (
            container_id.split(":", 1)[1]
            if is_uncertain_group
            else ""
            if container_id.startswith("SINGLE:")
            else container_id
        )
        evidence = (
            uncertain_evidence_by_group.get(group_id, [])
            if is_uncertain_group
            else evidence_by_group.get(group_id, [])
        )
        forced_true = [item for item in members if final_use_overrides.get(item["injection_id"]) is True]
        forced_false = [item for item in members if final_use_overrides.get(item["injection_id"]) is False]
        process_note = ""
        if forced_true or forced_false:
            used = forced_true or [item for item in members if item not in forced_false]
            discarded = [item for item in members if item not in used]
            process_method = "人工覆盖"
            process_note = "依据集中配置 manual_overrides.final_use_by_injection 重新计算"
        elif is_uncertain_group:
            used = []
            discarded = []
            process_method = "重打关系待确认"
            process_note = "候选记录合并显示为一行，但不平均、不择优且不自动定量"
        elif group_id:
            normal = [item for item in members if item["quality"] == "正常" and item["quantifiable"]]
            non_normal = [item for item in members if item not in normal]
            if normal:
                if len(normal) > 1:
                    trend_choice, trend_detail = _choose_by_trend(normal, records, config)
                    if trend_choice is not None:
                        used = [trend_choice]
                        discarded = [item for item in members if item is not trend_choice]
                        process_method = "趋势择优"
                        process_note = trend_detail
                    else:
                        used = normal
                        discarded = non_normal
                        if any("第二天" in item for item in evidence):
                            process_method = "第二天重打平均"
                        elif any("序列连续运行" in item or "结果名" in item or "序列名" in item for item in evidence):
                            process_method = "重复序列平均"
                        elif any("同一序列内" in item for item in evidence):
                            process_method = "同序列重复平均"
                        else:
                            process_method = "当天重打平均"
                        process_note = "三个目标峰面积及对应RT分别先平均，再代入各自标曲"
                else:
                    used = normal
                    discarded = non_normal
                    process_method = "舍弃异常重打" if discarded else "单次正常"
                    process_note = "优先采用唯一色谱质量正常且原厂积分可用的进样"
            else:
                used = []
                discarded = []
                process_method = "待人工复核"
                process_note = "重打组中没有可自动采用的正常、可定量进样；保留全部原始记录"
                manual_review.append(
                    _manual_review(
                        experiment_date=members[0]["experiment_date"].isoformat(),
                        sample_name=members[0]["sample_name"],
                        injection_ids="; ".join(item["injection_id"] for item in members),
                        issue_type="重打组全部异常或不可定量",
                        reason=_unique_text(reason for item in members for reason in item["quality_reasons"]),
                        recommended_action="检查原始色谱、原厂积分边界及重打关系后人工指定最终采用数据",
                    )
                )
        else:
            member = members[0]
            used = [member] if member["quality"] == "正常" and member["quantifiable"] else []
            discarded = []
            if member["injection_id"] in uncertain_ids:
                process_method = "重打关系待确认"
                process_note = "当前不与其他候选合并；本行保留独立原始结果"
            elif used:
                process_method = "正常未检出" if all(
                    member["targets"][key]["match_status"] == "正常未检出" for key in TARGET_ORDER
                ) else "单次正常"
                process_note = "单次正常进样"
            else:
                process_method = "待人工复核"
                process_note = "唯一进样异常或缺少可用原始信号/原厂积分，不自动定量"

        final_row = _combine_final_result(
            members,
            used,
            discarded,
            group_id=group_id,
            process_method=process_method,
            process_note=process_note,
            config=config,
        )
        final_rows.append(final_row)
        if group_id:
            processing_log.append(
                _log_entry(
                    generated_at,
                    experiment_date=final_row["experiment_date"],
                    sample_name=final_row["sample_name"],
                    group_id=group_id,
                    raw_files=final_row["raw_file"],
                    operation_type=process_method,
                    basis="；".join(evidence) or "人工覆盖",
                    before_status=f"{len(members)} 个重打/重复候选",
                    after_result=process_method,
                    used_data=_data_group_text(used),
                    discarded_data=_data_group_text(discarded),
                    details=process_note,
                )
            )
            for member in members:
                rerun_details.append(
                    {
                        "rerun_group_id": group_id,
                        "experiment_date": final_row["experiment_date"],
                        "sample_name": member["sample_name"],
                        "normalized_sample_name": member["normalized_sample_name"],
                        "injection_id": member["injection_id"],
                        "sequence_name": member["sequence_name"],
                        "result_name": member["result_name"],
                        "acquisition_time": member["acquisition_local"],
                        "evidence": "；".join(evidence),
                        "data_quality": member["quality"],
                        "participates_in_average": member in used and len(used) > 1,
                        "final_use": member in used,
                        "discard_reason": "；".join(member["quality_reasons"]) if member in discarded else "",
                        "raw_file": member["raw_file"],
                        "source_relative": member["source_relative"],
                    }
                )
                if member in discarded:
                    excluded_data.append(
                        {
                            "experiment_date": final_row["experiment_date"],
                            "sample_name": member["sample_name"],
                            "injection_id": member["injection_id"],
                            "reason": "异常重打未采用" if process_method != "趋势择优" else "趋势择优未采用",
                            "details": "；".join(member["quality_reasons"]) or process_note,
                            "acquisition_time": member["acquisition_local"],
                            "sequence_name": member["sequence_name"],
                            "result_name": member["result_name"],
                            "batch_folder": member["batch_folder"],
                            "raw_file": member["raw_file"],
                            "source_relative": member["source_relative"],
                        }
                    )

    return final_rows, rerun_details


def _collect_hplc_c0_areas(
    final_rows: list[dict[str, Any]],
    records_by_id: dict[str, dict[str, Any]],
    manual_review: list[dict[str, Any]],
) -> tuple[dict[str, list[tuple[float, str]]], set[str]]:
    c0_candidate_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in final_rows:
        if not row["is_pre_reaction"] or not row["used_injection_ids"]:
            continue
        c0_candidate_rows[row["experiment_batch_key"]].append(row)
    c0_areas: dict[str, list[tuple[float, str]]] = defaultdict(list)
    ambiguous_c0_keys: set[str] = set()
    for batch_key, candidate_rows in c0_candidate_rows.items():
        if len(candidate_rows) > 1:
            ambiguous_c0_keys.add(batch_key)
            candidate_ids = list(
                dict.fromkeys(
                    injection_id
                    for candidate_row in candidate_rows
                    for injection_id in candidate_row["used_injection_ids"]
                )
            )
            manual_review.append(
                _manual_review(
                    experiment_date=candidate_rows[0]["experiment_date"],
                    sample_name=_unique_text(item["sample_name"] for item in candidate_rows),
                    injection_ids="; ".join(candidate_ids),
                    issue_type="C₀来源关系待确认",
                    reason="同一批次条件内存在多个尚未确认为同一重打组的0 h/反应前最终样品",
                    recommended_action="确认这些反应前样品是否为重复进样；确认前不平均且不向反应样品分配C₀",
                )
            )
            continue
        for injection_id in candidate_rows[0]["used_injection_ids"]:
            source_record = records_by_id[injection_id]
            area = source_record["targets"]["thioanisole"]["area"]
            if area is not None:
                c0_areas[batch_key].append((float(area), injection_id))
    return c0_areas, ambiguous_c0_keys


def _assign_hplc_row_c0(
    row: dict[str, Any],
    c0_areas: dict[str, list[tuple[float, str]]],
    config: dict[str, Any],
    generated_at: str,
    processing_log: list[dict[str, Any]],
) -> None:
    c0_candidates = c0_areas.get(row["experiment_batch_key"], [])
    if c0_candidates:
        mean_c0_area = float(np.mean([area for area, _ in c0_candidates]))
        c0_calibration = _calibrate_area(
            mean_c0_area,
            config["targets"]["thioanisole"],
            float(config["reaction"]["total_dilution_factor"]),
        )
        row["c0_mM"] = c0_calibration["reaction_concentration_mM"]
        row["c0_source_injection_ids"] = list(
            dict.fromkeys(injection_id for _, injection_id in c0_candidates)
        )
        processing_log.append(
            _log_entry(
                generated_at,
                experiment_date=row["experiment_date"],
                sample_name=row["sample_name"],
                group_id=row["rerun_group_id"],
                raw_files=row["raw_file"],
                operation_type="同批次C₀匹配",
                basis=(
                    "实验日期、显式批次、光源及解析后的实验条件键完全一致；"
                    "反应前/0 h 正常进样先平均茴香硫醚峰面积再代入标曲"
                ),
                before_status=f"C₀候选峰面积数={len(c0_candidates)}",
                after_result=f"C₀={row['c0_mM']:.8g} mM",
                used_data="; ".join(row["c0_source_injection_ids"]),
            )
        )


def _apply_hplc_row_conversion_metrics(
    row: dict[str, Any],
    sulfoxide: Any,
    sulfone: Any,
    substrate: Any,
    config: dict[str, Any],
    generated_at: str,
    processing_log: list[dict[str, Any]],
    manual_review: list[dict[str, Any]],
) -> None:
    c0 = float(row["c0_mM"])
    row["conversion_fraction"] = (c0 - float(substrate)) / c0
    if row["sulfoxide_selectivity_fraction"] is not None:
        row["sulfoxide_yield_fraction"] = (
            row["conversion_fraction"]
            * float(row["sulfoxide_selectivity_fraction"])
        )
    elif float(sulfoxide) == 0.0:
        row["sulfoxide_yield_fraction"] = 0.0
    row["material_recovery_fraction"] = (
        float(substrate) + float(sulfoxide) + float(sulfone)
    ) / c0
    low = float(config["quality_thresholds"]["recovery_review_low_fraction"])
    high = float(config["quality_thresholds"]["recovery_review_high_fraction"])
    anomaly_messages: list[str] = []
    if row["conversion_fraction"] < 0:
        anomaly_messages.append("负转化率")
    if row["sulfoxide_yield_fraction"] > 1:
        anomaly_messages.append("茴香亚砜产率超过100%")
    if row["material_recovery_fraction"] < low or row["material_recovery_fraction"] > high:
        anomaly_messages.append("物料回收率超出集中配置的复核范围")
    if anomaly_messages:
        manual_review.append(
            _manual_review(
                experiment_date=row["experiment_date"],
                sample_name=row["sample_name"],
                injection_ids="; ".join(row["member_injection_ids"]),
                issue_type="定量结果异常",
                reason="；".join(anomaly_messages),
                recommended_action="核对C₀批次、重打分组、峰匹配、稀释和原厂积分；保留当前未截断计算值",
            )
        )
        processing_log.append(
            _log_entry(
                generated_at,
                experiment_date=row["experiment_date"],
                sample_name=row["sample_name"],
                group_id=row["rerun_group_id"],
                raw_files=row["raw_file"],
                operation_type="定量结果异常复核",
                basis="；".join(anomaly_messages),
                before_status="按未截断公式完成计算",
                after_result="保留真实计算值并进入待人工复核",
                used_data=row["used_data_group"],
                details=(
                    f"conversion={row['conversion_fraction']}; "
                    f"yield={row['sulfoxide_yield_fraction']}; "
                    f"recovery={row['material_recovery_fraction']}"
                ),
            )
        )


def _flag_hplc_row_missing_c0(
    row: dict[str, Any],
    ambiguous_c0_keys: set[str],
    generated_at: str,
    processing_log: list[dict[str, Any]],
    manual_review: list[dict[str, Any]],
) -> None:
    if "缺少同批次C₀" not in row["process_method"]:
        row["process_method"] += "；缺少同批次C₀"
    row["process_note"] += "；未从其他日期/批次/光源借用C₀"
    manual_review.append(
        _manual_review(
            experiment_date=row["experiment_date"],
            sample_name=row["sample_name"],
            injection_ids="; ".join(row["member_injection_ids"]),
            issue_type="缺少同批次C₀",
            reason=(
                "同批次C₀候选关系尚未确认"
                if row["experiment_batch_key"] in ambiguous_c0_keys
                else "本实验批次没有可用的0 h或SM反应前茴香硫醚定量结果"
            ),
            recommended_action="补充或确认同批次反应前样品；不得借用其他批次C₀",
        )
    )
    processing_log.append(
        _log_entry(
            generated_at,
            experiment_date=row["experiment_date"],
            sample_name=row["sample_name"],
            group_id=row["rerun_group_id"],
            raw_files=row["raw_file"],
            operation_type="缺少同批次C₀",
            basis=(
                "同日期、同显式批次、同光源及同实验条件键内"
                "没有唯一可用的0 h/反应前来源"
            ),
            before_status="目标峰定量完成",
            after_result="转化率、产率和回收率留空；不跨批次借用C₀",
            used_data=row["used_data_group"],
        )
    )


def _log_hplc_row_below_intercept(
    row: dict[str, Any],
    generated_at: str,
    processing_log: list[dict[str, Any]],
) -> None:
    for key in TARGET_ORDER:
        if row["targets"][key]["below_intercept"]:
            processing_log.append(
                _log_entry(
                    generated_at,
                    experiment_date=row["experiment_date"],
                    sample_name=row["sample_name"],
                    group_id=row["rerun_group_id"],
                    raw_files=row["raw_file"],
                    operation_type="峰面积低于标曲截距",
                    basis=f"{row['targets'][key]['display_name']} 平均峰面积低于标曲截距",
                    before_status=f"原始上机液浓度={row['targets'][key]['raw_injection_concentration_mM']}",
                    after_result="最终定量浓度显示为0",
                    used_data=row["used_data_group"],
                    details="内部保留未经截断的负浓度候选值",
                )
            )


def _apply_hplc_c0_and_reaction_metrics(
    final_rows: list[dict[str, Any]],
    records_by_id: dict[str, dict[str, Any]],
    config: dict[str, Any],
    generated_at: str,
    processing_log: list[dict[str, Any]],
    manual_review: list[dict[str, Any]],
) -> None:
    c0_areas, ambiguous_c0_keys = _collect_hplc_c0_areas(
        final_rows, records_by_id, manual_review
    )
    for row in final_rows:
        _assign_hplc_row_c0(row, c0_areas, config, generated_at, processing_log)
        sulfoxide = row["targets"]["sulfoxide"]["reaction_concentration_mM"]
        sulfone = row["targets"]["sulfone"]["reaction_concentration_mM"]
        substrate = row["targets"]["thioanisole"]["reaction_concentration_mM"]
        if sulfoxide is not None and sulfone is not None and sulfoxide + sulfone > 0:
            row["sulfoxide_selectivity_fraction"] = sulfoxide / (sulfoxide + sulfone)
        if row["c0_mM"] is not None and row["c0_mM"] > 0 and all(
            value is not None for value in (sulfoxide, sulfone, substrate)
        ):
            _apply_hplc_row_conversion_metrics(
                row,
                sulfoxide,
                sulfone,
                substrate,
                config,
                generated_at,
                processing_log,
                manual_review,
            )
        elif row["used_injection_ids"]:
            _flag_hplc_row_missing_c0(
                row, ambiguous_c0_keys, generated_at, processing_log, manual_review
            )
        _log_hplc_row_below_intercept(row, generated_at, processing_log)


def _build_hplc_peak_details_and_summary(
    final_rows: list[dict[str, Any]],
    records: list[dict[str, Any]],
    evidence_by_group: dict[str, list[str]],
    manual_review: list[dict[str, Any]],
    processing_log: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, int], dict[str, str]]:
    final_rows.sort(
        key=lambda item: (
            item["experiment_date"],
            item["experiment_batch"],
            float(item["reaction_time_h"]) if item["reaction_time_h"] is not None else math.inf,
            item["sample_name"],
            item["actual_acquisition_time"],
        )
    )
    for index, row in enumerate(final_rows, start=1):
        row["sequence_number"] = index
    peak_details: list[dict[str, Any]] = []
    for detail_index, row in enumerate(final_rows, start=1):
        detail: dict[str, Any] = {
            "sequence_number": detail_index,
            "experiment_date": row["experiment_date"],
            "sample_name": row["sample_name"],
            "data_quality": row["data_quality"],
            "participates_in_final": bool(row["used_injection_ids"]),
            "process_method": row["process_method"],
            "actual_acquisition_time": row["actual_acquisition_time"],
            "acquisition_method": row["acquisition_method"],
            "sequence_name": row["sequence_name"],
            "result_name": row["result_name"],
            "raw_file": row["raw_file"],
        }
        for key in TARGET_ORDER:
            target = row["targets"][key]
            unique_peak_ordinals = list(
                dict.fromkeys(target["selected_peak_ordinals"])
            )
            peak_ordinal: int | str | None
            if len(unique_peak_ordinals) == 1:
                peak_ordinal = unique_peak_ordinals[0]
            elif unique_peak_ordinals:
                peak_ordinal = "; ".join(str(value) for value in unique_peak_ordinals)
            else:
                peak_ordinal = None
            detail[f"{key}_peak_ordinal"] = peak_ordinal
            detail[f"{key}_retention_time_min"] = target["retention_time_min"]
            detail[f"{key}_area"] = target["area"]
        peak_details.append(detail)

    summary = {
        "input_injection_count": len(records),
        "vendor_primary_injection_count": sum(
            item["primary_peak_source"] == "vendor_rx" for item in records
        ),
        "vendor_result_unavailable_injection_count": sum(
            item["primary_peak_source"] == "vendor_unavailable" for item in records
        ),
        "openlab_no_method_injection_count": sum(
            item["openlab_processing_state"].casefold() == "nomethodprovided" for item in records
        ),
        "wash_excluded_count": sum(item["is_wash"] for item in records),
        "repeat_group_count": len(evidence_by_group),
        "final_sample_row_count": len(final_rows),
        "final_quantified_row_count": sum(
            bool(item["used_injection_ids"])
            and all(item["targets"][key]["area"] is not None for key in TARGET_ORDER)
            for item in final_rows
        ),
        "missing_c0_row_count": sum(
            bool(item["used_injection_ids"]) and item["c0_mM"] is None for item in final_rows
        ),
        "manual_review_item_count": len(manual_review),
        "processing_log_count": len(processing_log),
    }
    field_mapping = {
        "色谱曲线数据": "raw_sheets[].columns[].time / signal",
        "正式峰面积/出峰时间": "仅来自OpenLab .rx原厂积分；缺失时必须运行 --vendor-reprocess",
        "厂商峰表": "peaks[]（OpenLab存量 .rx 或 Processing Server 完整PMX重处理结果）",
        "样品名称": "injections[].sample_name",
        "序列名称": "injections[].sequence_name（结果集 .acaml SampleContexts/Setup）",
        "OpenLab结果名称": "injections[].result_name（结果集 .acaml SampleContexts/MeasData）",
        "数据文件名": "injections[].raw_file",
        "原始文件路径": "injections[].source_relative（相对于原始数据根）",
        "所属日期文件夹": "injections[].batch_folder",
        "采集时间": "injections[].acquisition_local",
        "采集方法": "injections[].acquisition_method；Excel不重复列处理方法",
        "进样顺序": "injections[].sequence_order",
        "其他批次/重复证据": "result_set_id/result_set_folder、归一化名称、实际采集日期、序列样品列表、原始文件名",
    }
    return peak_details, summary, field_mapping


def analyze_hplc_openlab_dataset(
    dataset: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, Any]:
    """Build a traceable analysis product solely from the existing decoded dataset."""
    generated_at = datetime.now().astimezone().isoformat(timespec="seconds")
    records, processing_log, excluded_data, manual_review = _analyze_hplc_injections(
        dataset, config, generated_at
    )
    records_by_id, groups, evidence_by_group, uncertain_evidence_by_group, uncertain_ids = (
        _build_hplc_repeat_containers(records, config, manual_review)
    )
    final_rows, rerun_details = _resolve_hplc_group_results(
        groups,
        records,
        config,
        generated_at,
        evidence_by_group,
        uncertain_evidence_by_group,
        uncertain_ids,
        processing_log,
        excluded_data,
        manual_review,
    )
    _apply_hplc_c0_and_reaction_metrics(
        final_rows,
        records_by_id,
        config,
        generated_at,
        processing_log,
        manual_review,
    )
    peak_details, summary, field_mapping = _build_hplc_peak_details_and_summary(
        final_rows,
        records,
        evidence_by_group,
        manual_review,
        processing_log,
    )
    return {
        "schema_version": "1.0",
        "analysis_version": config["analysis_version"],
        "generated_at": generated_at,
        "manual_check_required": True,
        "field_mapping": field_mapping,
        "summary": summary,
        "sample_results": final_rows,
        "peak_details": peak_details,
        "processing_log": processing_log,
        "excluded_data": excluded_data,
        "rerun_group_details": rerun_details,
        "manual_review": manual_review,
        "parameters": _parameter_rows(config, generated_at),
        "injection_analysis": [
            {
                **record,
                "experiment_date": record["experiment_date"].isoformat(),
                "acquisition_date": record["acquisition_date"].isoformat(),
            }
            for record in records
        ],
        "main_result_columns": list(MAIN_RESULT_COLUMNS),
        "peak_detail_columns": list(PEAK_DETAIL_COLUMNS),
        "manual_override_contract": {
            "repeat_group_by_injection": "在集中配置中把 injection_id 映射到人工组名；空值表示移出自动组",
            "final_use_by_injection": "在集中配置中把 injection_id 映射为 true/false；重新运行后按人工选择重算",
        },
    }


def attach_hplc_analysis(
    dataset: dict[str, Any],
    project_root: Path,
    *,
    copy_dataset: bool = True,
) -> dict[str, Any]:
    """Attach analysis, copying by default; owned pipeline datasets may opt out."""
    config = load_hplc_analysis_config(project_root)
    updated = deepcopy(dataset) if copy_dataset else dataset
    updated["analysis"] = analyze_hplc_openlab_dataset(updated, config)
    updated["analysis_config"] = {
        key: value for key, value in config.items() if key != "manual_overrides"
    }
    scientific_boundary = updated.setdefault("scientific_boundary", {})
    scientific_boundary.update(
        {
            "manual_check_required": True,
            "peak_source": (
                "Agilent OpenLab .rx vendor results only; missing or failed results require "
                "project-bundled Processing Server complete-PMX reprocessing; no native fallback"
            ),
            "target_identity_basis": "user-supplied nominal RT windows and tolerances",
            "quantification_basis": "user-supplied calibration equations and 100x dilution factor",
            "plots_created": False,
            "forbidden_outputs": [
                "unvalidated chemical identities outside the three user-mapped RT windows",
                "automatic mechanistic interpretation",
                "unreviewed final conversion, selectivity, yield, or recovery claims",
            ],
        }
    )
    return updated
