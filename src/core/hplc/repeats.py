from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from datetime import date
from difflib import SequenceMatcher
from typing import Any, Iterable

import numpy as np

from src.core.hplc.peak_matching import _calibrate_area
from src.core.hplc.report_rows import TARGET_ORDER
from src.core.hplc.sample_names import (
    classify_light_source,
    has_explicit_rerun_word,
    has_rerun_marker,
)


def _rerun_evidence(
    left: dict[str, Any],
    right: dict[str, Any],
    result_profiles: dict[str, dict[str, Any]],
    config: dict[str, Any],
    *,
    sequence_similarities: dict[tuple[str, str], tuple[float, float]] | None = None,
) -> list[str]:
    same_sample = left["normalized_sample_name"] == right["normalized_sample_name"]
    same_supported_base = left["sample_identity_base"] == right["sample_identity_base"]
    if not same_sample and not same_supported_base:
        return []
    if left["batch_marker"] != right["batch_marker"]:
        return []
    maximum_gap = int(config["repeat_rules"]["maximum_automatic_day_gap"])
    gap = abs((left["acquisition_date"] - right["acquisition_date"]).days)
    if gap > maximum_gap:
        return []
    if left["repeat_condition_key"] != right["repeat_condition_key"]:
        return []
    if left["batch_condition_key"] != right["batch_condition_key"]:
        return []
    evidence: list[str] = []
    if left["result_set_id"] == right["result_set_id"]:
        left_order = left.get("sequence_order")
        right_order = right.get("sequence_order")
        if left_order is not None and right_order is not None:
            order_gap = abs(int(left_order) - int(right_order))
            if order_gap <= int(
                config["repeat_rules"]["adjacent_sequence_order_gap"]
            ):
                evidence.append("同一序列内相同样品连续进样")
            elif (
                order_gap <= int(config["repeat_rules"]["same_sequence_repeat_order_gap"])
                and left["normalized_sequence_name"] == right["normalized_sequence_name"]
            ):
                evidence.append("同一序列内相同样品在重复区段再次进样")
    if left["sample_has_explicit_rerun_word"] or right["sample_has_explicit_rerun_word"]:
        evidence.append("样品名含明确重打文字")
    for normalized_key, raw_key, label in (
        ("normalized_sequence_name", "sequence_name", "序列名重打标记"),
        ("normalized_result_name", "result_name", "OpenLab结果名重打标记"),
    ):
        if left[normalized_key] and left[normalized_key] == right[normalized_key]:
            if left[raw_key] != right[raw_key] and (
                has_rerun_marker(left[raw_key], config) or has_rerun_marker(right[raw_key], config)
            ):
                evidence.append(label)
    if any(
        has_rerun_marker(value, config)
        for value in (
            left.get("raw_file", ""),
            right.get("raw_file", ""),
            left.get("source_relative", ""),
            right.get("source_relative", ""),
        )
    ):
        evidence.append("数据文件名或目录含明确重打标记")

    if left["result_set_id"] != right["result_set_id"]:
        # Keep the pair ordered: SequenceMatcher can resolve matching ties
        # differently when its two input sequences are reversed.
        pair = (left["result_set_id"], right["result_set_id"])
        cached = sequence_similarities.get(pair) if sequence_similarities is not None else None
        if cached is None:
            left_profile = result_profiles.get(pair[0], {})
            right_profile = result_profiles.get(pair[1], {})
            left_samples = set(left_profile.get("samples", []))
            right_samples = set(right_profile.get("samples", []))
            ordered_similarity = SequenceMatcher(
                None,
                left_profile.get("samples", []),
                right_profile.get("samples", []),
                autojunk=False,
            ).ratio()
            union = left_samples | right_samples
            set_similarity = len(left_samples & right_samples) / len(union) if union else 0.0
            if sequence_similarities is not None:
                sequence_similarities[pair] = (ordered_similarity, set_similarity)
        else:
            ordered_similarity, set_similarity = cached
        similarity = max(ordered_similarity, set_similarity)
        same_sequence = bool(
            left["normalized_sequence_name"]
            and left["normalized_sequence_name"] == right["normalized_sequence_name"]
        )
        if same_sequence and similarity >= float(
            config["repeat_rules"]["sequence_sample_similarity_min"]
        ):
            evidence.append("同名序列连续运行且样品列表高度相似")
        elif ordered_similarity >= float(
            config["repeat_rules"]["sequence_sample_identity_min"]
        ):
            evidence.append("连续运行序列的有序样品列表完全或近乎完全一致")
        if any(
            has_rerun_marker(value, config)
            for value in (
                left["sequence_name"],
                right["sequence_name"],
                left["result_name"],
                right["result_name"],
            )
        ):
            evidence.append("结果结构含明确重打标记")
        if any(
            has_explicit_rerun_word(value, config)
            for value in (left["result_set_folder"], right["result_set_folder"])
        ):
            evidence.append("结果目录含明确重打文字")
        if gap == 1 and evidence:
            evidence.append("第二天同名同条件样品重打")
    if not same_sample and not evidence:
        return []
    return list(dict.fromkeys(evidence))


def _result_profiles(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        grouped[record["result_set_id"]].append(record)
    profiles: dict[str, dict[str, Any]] = {}
    for result_set_id, members in grouped.items():
        members.sort(key=lambda item: (item.get("sequence_order") or 10**9, item["acquisition_local"]))
        profiles[result_set_id] = {
            "samples": [item["normalized_sample_name"] for item in members if not item["is_wash"]],
            "first_acquisition": members[0]["acquisition_local"],
            "last_acquisition": members[-1]["acquisition_local"],
        }
    return profiles


def _repeat_hard_boundary_compatible(
    left: dict[str, Any],
    right: dict[str, Any],
    *,
    maximum_days: int,
) -> bool:
    gap = abs((left["acquisition_date"] - right["acquisition_date"]).days)
    return (
        gap <= maximum_days
        and left["batch_marker"] == right["batch_marker"]
        and left["repeat_condition_key"] == right["repeat_condition_key"]
        and left["batch_condition_key"] == right["batch_condition_key"]
    )


class _UnionFind:
    def __init__(self, values: Iterable[str], acquisition_dates: dict[str, date]):
        self.parent = {value: value for value in values}
        self.members = {value: {value} for value in values}
        self.date_spans = {
            value: (acquisition_dates[value], acquisition_dates[value])
            for value in self.members
        }

    def find(self, value: str) -> str:
        parent = self.parent[value]
        if parent != value:
            self.parent[value] = self.find(parent)
        return self.parent[value]

    def union_within_span(self, left: str, right: str, maximum_days: int) -> bool:
        left_root = self.find(left)
        right_root = self.find(right)
        if left_root == right_root:
            return True
        left_start, left_end = self.date_spans[left_root]
        right_start, right_end = self.date_spans[right_root]
        start, end = min(left_start, right_start), max(left_end, right_end)
        if (end - start).days > maximum_days:
            return False
        combined = self.members[left_root] | self.members[right_root]
        self.parent[right_root] = left_root
        self.members[left_root] = combined
        self.members.pop(right_root, None)
        self.date_spans[left_root] = (start, end)
        self.date_spans.pop(right_root)
        return True


def _assign_repeat_groups(
    records: list[dict[str, Any]],
    config: dict[str, Any],
) -> tuple[dict[str, str], dict[str, list[str]], list[dict[str, Any]], list[dict[str, Any]]]:
    groupable = [
        item
        for item in records
        if not item["is_wash"]
        and not item.get("is_before_screening", False)
        and not item.get("is_light_boundary_uncertain", False)
    ]
    by_id = {item["injection_id"]: item for item in groupable}
    union = _UnionFind(
        by_id,
        {item["injection_id"]: item["acquisition_date"] for item in groupable},
    )
    profiles = _result_profiles(records)
    sequence_similarities: dict[tuple[str, str], tuple[float, float]] = {}
    edge_evidence: list[dict[str, Any]] = []
    uncertain: list[dict[str, Any]] = []
    maximum_gap = int(config["repeat_rules"]["maximum_automatic_day_gap"])
    grouped_by_name: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in groupable:
        grouped_by_name[item["sample_identity_base"]].append(item)
    for candidates in grouped_by_name.values():
        candidates.sort(key=lambda item: item["acquisition_local"])
        for left_index, left in enumerate(candidates):
            for right_index in range(left_index + 1, len(candidates)):
                right = candidates[right_index]
                gap = abs((left["acquisition_date"] - right["acquisition_date"]).days)
                if gap > maximum_gap:
                    # ISO acquisition timestamps are sorted above, so later
                    # records cannot re-enter this left record's date window.
                    break
                if not _repeat_hard_boundary_compatible(
                    left,
                    right,
                    maximum_days=maximum_gap,
                ):
                    continue
                evidence = _rerun_evidence(
                    left, right, profiles, config,
                    sequence_similarities=sequence_similarities,
                )
                if evidence and union.union_within_span(
                    left["injection_id"], right["injection_id"], maximum_gap
                ):
                    edge_evidence.append(
                        {
                            "left": left["injection_id"],
                            "right": right["injection_id"],
                            "evidence": evidence,
                        }
                    )
                elif not evidence and left["normalized_sample_name"] == right["normalized_sample_name"]:
                    uncertain.append(
                        {
                            "left": left["injection_id"],
                            "right": right["injection_id"],
                            "reason": "同名同条件且日期接近，但缺少足够的重打结构证据",
                        }
                    )

    override_groups = config.get("manual_overrides", {}).get("repeat_group_by_injection", {}) or {}
    override_members: dict[str, list[str]] = defaultdict(list)
    removed_by_override: set[str] = set()
    for injection_id, group_id in override_groups.items():
        if injection_id not in by_id:
            continue
        if group_id is None or str(group_id).strip() == "":
            removed_by_override.add(injection_id)
        else:
            override_members[str(group_id)].append(injection_id)
    for members in override_members.values():
        for member in members[1:]:
            left = by_id[members[0]]
            right = by_id[member]
            if not _repeat_hard_boundary_compatible(
                left,
                right,
                maximum_days=maximum_gap,
            ):
                raise ValueError(
                    "manual repeat-group override crosses a hard batch/condition/date boundary: "
                    f"{members[0]} vs {member}"
                )
            union.union_within_span(members[0], member, maximum_gap)

    components: list[list[str]] = []
    for members in union.members.values():
        kept = sorted(members - removed_by_override, key=lambda item: by_id[item]["acquisition_local"])
        if len(kept) > 1:
            components.append(kept)
    components.sort(key=lambda members: by_id[members[0]]["acquisition_local"])
    group_by_injection: dict[str, str] = {}
    evidence_by_group: dict[str, list[str]] = {}
    for index, members in enumerate(components, start=1):
        group_id = f"RG{index:03d}"
        for member in members:
            group_by_injection[member] = group_id
        evidence_by_group[group_id] = []
    # Index after manual exclusions, retaining the original edge/evidence order.
    for edge in edge_evidence:
        group_id = group_by_injection.get(edge["left"])
        if group_id is not None and group_by_injection.get(edge["right"]) == group_id:
            evidence_by_group[group_id].extend(edge["evidence"])
    for index, members in enumerate(components, start=1):
        group_id = f"RG{index:03d}"
        evidence = evidence_by_group[group_id]
        member_set = set(members)
        for override_id, override_injections in override_members.items():
            if member_set.intersection(override_injections):
                evidence.append(f"人工覆盖重打组：{override_id}")
        evidence_by_group[group_id] = list(dict.fromkeys(evidence))
    return group_by_injection, evidence_by_group, edge_evidence, uncertain


def _mark_low_scale_repeat_outliers(
    members: list[dict[str, Any]],
    config: dict[str, Any],
) -> None:
    eligible = [item for item in members if item["quality"] == "正常" and item["quantifiable"]]
    totals = {
        item["injection_id"]: sum(
            float(item["targets"][key]["area"] or 0.0) for key in TARGET_ORDER
        )
        for item in eligible
    }
    if len(totals) < 2 or max(totals.values(), default=0.0) <= 0.0:
        return
    reference = max(totals.values())
    total_ratio_threshold = float(config["repeat_rules"]["low_total_area_ratio"])
    component_ratio_threshold = float(config["repeat_rules"]["low_component_area_ratio"])
    minimum_components = int(config["repeat_rules"]["minimum_scaled_components"])
    reference_member = max(eligible, key=lambda item: totals[item["injection_id"]])
    for item in eligible:
        if item is reference_member or totals[item["injection_id"]] / reference >= total_ratio_threshold:
            continue
        scaled_components = 0
        for key in TARGET_ORDER:
            reference_area = reference_member["targets"][key]["area"]
            candidate_area = item["targets"][key]["area"]
            if reference_area is not None and float(reference_area) > 0 and candidate_area is not None:
                if float(candidate_area) / float(reference_area) < component_ratio_threshold:
                    scaled_components += 1
        if scaled_components >= minimum_components:
            item["quality"] = "异常"
            item["quality_reasons"].append("多个目标峰同比例明显偏低，疑似取样量或进样量不足")


def _trend_score(
    member: dict[str, Any],
    previous: dict[str, float],
    following: dict[str, float],
    tolerance: float,
) -> int:
    score = 0
    values = {key: float(member["targets"][key]["area"] or 0.0) for key in TARGET_ORDER}
    substrate = values["thioanisole"]
    if substrate > previous["thioanisole"] * (1.0 + tolerance):
        score += 1
    if substrate < following["thioanisole"] * (1.0 - tolerance):
        score += 1
    sulfone = values["sulfone"]
    if sulfone < previous["sulfone"] * (1.0 - tolerance):
        score += 1
    if sulfone > following["sulfone"] * (1.0 + tolerance):
        score += 1
    sulfoxide = values["sulfoxide"]
    low = min(previous["sulfoxide"], following["sulfoxide"])
    high = max(previous["sulfoxide"], following["sulfoxide"])
    if sulfoxide < low * (1.0 - tolerance) or sulfoxide > high * (1.0 + tolerance):
        score += 1
    return score


def _choose_by_trend(
    members: list[dict[str, Any]],
    all_records: list[dict[str, Any]],
    config: dict[str, Any],
) -> tuple[dict[str, Any] | None, str]:
    if len(members) < 2 or any(item["reaction_time_h"] is None for item in members):
        return None, ""
    representative = members[0]
    time_h = float(representative["reaction_time_h"])
    member_ids = {member["injection_id"] for member in members}
    neighbors = [
        item
        for item in all_records
        if item["injection_id"] not in member_ids
        and item["quality"] == "正常"
        and item["quantifiable"]
        and item["experiment_batch"] == representative["experiment_batch"]
        and item["condition_key"] == representative["condition_key"]
        and item["reaction_time_h"] is not None
    ]
    previous_candidates = [item for item in neighbors if float(item["reaction_time_h"]) < time_h]
    following_candidates = [item for item in neighbors if float(item["reaction_time_h"]) > time_h]
    if not previous_candidates or not following_candidates:
        return None, ""
    previous_time = max(float(item["reaction_time_h"]) for item in previous_candidates)
    following_time = min(float(item["reaction_time_h"]) for item in following_candidates)
    previous_members = [item for item in previous_candidates if float(item["reaction_time_h"]) == previous_time]
    following_members = [item for item in following_candidates if float(item["reaction_time_h"]) == following_time]
    previous = {
        key: float(np.median([float(item["targets"][key]["area"] or 0.0) for item in previous_members]))
        for key in TARGET_ORDER
    }
    following = {
        key: float(np.median([float(item["targets"][key]["area"] or 0.0) for item in following_members]))
        for key in TARGET_ORDER
    }
    tolerance = float(config["repeat_rules"]["trend_relative_tolerance"])
    scores = [(item, _trend_score(item, previous, following, tolerance)) for item in members]
    scores.sort(key=lambda pair: pair[1])
    margin = int(config["repeat_rules"]["trend_score_margin"])
    if len(scores) >= 2 and scores[0][1] == 0 and scores[1][1] - scores[0][1] >= margin:
        chosen = scores[0][0]
        detail = (
            f"相邻时间点 {previous_time:g} h 与 {following_time:g} h 之间，"
            f"{chosen['injection_id']} 的趋势违例分数为 0；其他候选最低为 {scores[1][1]}"
        )
        return chosen, detail
    return None, ""


def _unique_text(values: Iterable[Any]) -> str:
    return "; ".join(dict.fromkeys(str(value) for value in values if value is not None and str(value).strip()))


def _data_group_text(members: Iterable[dict[str, Any]]) -> str:
    return "; ".join(f"{item['injection_id']} ({item['raw_file']})" for item in members)


def _representative_sample_name(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", str(value or "")).strip()
    return re.sub(r"\s+", " ", normalized)


def _combine_final_result(
    members: list[dict[str, Any]],
    used: list[dict[str, Any]],
    discarded: list[dict[str, Any]],
    *,
    group_id: str,
    process_method: str,
    process_note: str,
    config: dict[str, Any],
) -> dict[str, Any]:
    representative = min(members, key=lambda item: item["acquisition_local"])
    targets: dict[str, dict[str, Any]] = {}
    dilution = float(config["reaction"]["total_dilution_factor"])
    for key in TARGET_ORDER:
        target_config = config["targets"][key]
        areas = [item["targets"][key]["area"] for item in used]
        rts = [item["targets"][key]["retention_time_min"] for item in used]
        ordinals = [item["targets"][key].get("selected_peak_ordinal") for item in used]
        numeric_areas = [float(value) for value in areas if value is not None]
        numeric_rts = [float(value) for value in rts if value is not None]
        area = float(np.mean(numeric_areas)) if used and len(numeric_areas) == len(used) else None
        rt = float(np.mean(numeric_rts)) if numeric_rts else None
        calibration = _calibrate_area(area, target_config, dilution)
        statuses = [item["targets"][key]["match_status"] for item in used]
        if not used:
            status = "没有自动采用的数据"
        elif any("歧义" in status for status in statuses):
            status = "目标峰匹配存在歧义"
        elif all(status == "正常未检出" for status in statuses):
            status = "正常未检出"
        elif len(used) > 1:
            status = "重复进样目标峰平均"
        else:
            status = statuses[0]
        targets[key] = {
            "target_key": key,
            "display_name": target_config["display_name"],
            "nominal_rt_min": float(target_config["nominal_rt_min"]),
            "retention_time_min": rt,
            "rt_deviation_min": rt - float(target_config["nominal_rt_min"]) if rt is not None else None,
            "area": area,
            "selected_peak_ordinals": [int(value) for value in ordinals if value is not None],
            "match_status": status,
            "peak_source": " + ".join(
                dict.fromkeys(
                    str(item["targets"][key].get("peak_source") or "vendor_result_unavailable")
                    for item in used
                )
            ) or "vendor_result_unavailable",
            **calibration,
        }

    quality = "正常"
    if not used:
        quality = "待人工复核"
    elif discarded and process_method == "趋势择优":
        quality = "正常（趋势择优）"
    elif discarded:
        quality = "正常（已排除异常重打）"
    elif any(item["quality"] != "正常" for item in used):
        quality = "人工覆盖采用"
    experiment_date = min(item["experiment_date"] for item in members)
    light_source = classify_light_source(
        experiment_date,
        config,
        folder_name=representative["batch_folder"],
    )
    batch_marker = representative["batch_marker"]
    experiment_batch = f"{experiment_date:%Y%m%d}-{batch_marker}"
    provenance_members = used or members
    return {
        "experiment_date": experiment_date.isoformat(),
        "sample_name": _representative_sample_name(representative["sample_name"]),
        "normalized_sample_name": representative["normalized_sample_name"],
        "experiment_batch": experiment_batch,
        "experiment_batch_key": (
            f"{experiment_date.isoformat()}|{batch_marker}|{light_source}|"
            f"{representative['batch_condition_key']}"
        ),
        "batch_marker": batch_marker,
        "reaction_time_h": representative["reaction_time_h"],
        "light_source": light_source,
        "is_pre_reaction": any(item["is_pre_reaction"] for item in members),
        "folder_condition_key": representative["folder_condition_key"],
        "sequence_condition_key": representative["sequence_condition_key"],
        "batch_condition_key": representative["batch_condition_key"],
        "targets": targets,
        "c0_mM": None,
        "c0_source_injection_ids": [],
        "conversion_fraction": None,
        "sulfoxide_selectivity_fraction": None,
        "sulfoxide_yield_fraction": None,
        "material_recovery_fraction": None,
        "data_quality": quality,
        "process_method": process_method,
        "used_data_group": _data_group_text(used),
        "discarded_data_group": _data_group_text(discarded),
        "process_note": process_note,
        "rerun_group_id": group_id,
        "actual_acquisition_time": _unique_text(
            item["acquisition_local"] for item in provenance_members
        ),
        "acquisition_method": _unique_text(item["method_name"] for item in provenance_members),
        "sequence_name": _unique_text(item["sequence_name"] for item in provenance_members),
        "result_name": _unique_text(item["result_name"] for item in provenance_members),
        "batch_folder": _unique_text(item["batch_folder"] for item in provenance_members),
        "raw_file": _unique_text(item["raw_file"] for item in provenance_members),
        "source_relative": _unique_text(item["source_relative"] for item in provenance_members),
        "member_injection_ids": [item["injection_id"] for item in members],
        "used_injection_ids": [item["injection_id"] for item in used],
        "discarded_injection_ids": [item["injection_id"] for item in discarded],
    }
