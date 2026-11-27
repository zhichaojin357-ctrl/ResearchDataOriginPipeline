from __future__ import annotations

import json
from typing import Any


TARGET_ORDER = ("sulfoxide", "sulfone", "thioanisole")

MAIN_RESULT_COLUMNS = (
    "序号",
    "实验日期",
    "样品名",
    "实验批次",
    "反应时间（h）",
    "光源",
    "茴香亚砜 RT（min）",
    "茴香亚砜峰面积",
    "茴香亚砜原液浓度（mM）",
    "茴香砜 RT（min）",
    "茴香砜峰面积",
    "茴香砜原液浓度（mM）",
    "茴香硫醚 RT（min）",
    "茴香硫醚峰面积",
    "茴香硫醚原液浓度（mM）",
    "C₀（mM）",
    "转化率（%）",
    "茴香亚砜选择性（%）",
    "茴香亚砜产率（%）",
    "物料回收率（%）",
    "数据质量",
    "处理方式",
    "使用数据组",
    "舍弃数据组",
    "处理说明",
    "重打组ID",
    "实际采集时间",
    "采集方法",
    "序列名称",
    "OpenLab结果名称",
    "日期文件夹",
    "原始文件名",
    "原始文件路径",
)

PEAK_DETAIL_COLUMNS = (
    "序号",
    "实验日期",
    "样品名",
    "茴香亚砜峰序号",
    "茴香亚砜出峰时间(min)",
    "茴香亚砜峰面积",
    "茴香砜峰序号",
    "茴香砜出峰时间(min)",
    "茴香砜峰面积",
    "茴香硫醚峰序号",
    "茴香硫醚出峰时间(min)",
    "茴香硫醚峰面积",
    "数据质量",
    "是否参与最终计算",
    "处理方式",
    "实际采集时间",
    "采集方法",
    "序列名称",
    "OpenLab结果名称",
    "原始文件名",
)


def _log_entry(
    generated_at: str,
    *,
    experiment_date: str,
    sample_name: str,
    group_id: str = "",
    raw_files: str = "",
    operation_type: str,
    basis: str,
    before_status: str,
    after_result: str,
    used_data: str = "",
    discarded_data: str = "",
    details: str = "",
) -> dict[str, Any]:
    return {
        "processed_at": generated_at,
        "experiment_date": experiment_date,
        "sample_name": sample_name,
        "rerun_group_id": group_id,
        "raw_files": raw_files,
        "operation_type": operation_type,
        "basis": basis,
        "before_status": before_status,
        "after_result": after_result,
        "used_data": used_data,
        "discarded_data": discarded_data,
        "details": details,
    }


def _manual_review(
    *,
    experiment_date: str,
    sample_name: str,
    injection_ids: str,
    issue_type: str,
    reason: str,
    recommended_action: str,
) -> dict[str, Any]:
    return {
        "experiment_date": experiment_date,
        "sample_name": sample_name,
        "injection_ids": injection_ids,
        "issue_type": issue_type,
        "reason": reason,
        "recommended_action": recommended_action,
        "status": "待人工复核",
    }


def _parameter_rows(config: dict[str, Any], generated_at: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for key in TARGET_ORDER:
        target = config["targets"][key]
        rows.extend(
            [
                {
                    "category": "目标峰",
                    "parameter": f"{target['display_name']} 标称RT",
                    "value": target["nominal_rt_min"],
                    "unit": "min",
                    "source": "用户提供",
                },
                {
                    "category": "目标峰",
                    "parameter": f"{target['display_name']} RT容差",
                    "value": target["rt_tolerance_min"],
                    "unit": "±min",
                    "source": "用户提供",
                },
                {
                    "category": "标曲",
                    "parameter": f"{target['display_name']} 标曲",
                    "value": f"y={target['calibration_slope']}x+{target['calibration_intercept']}; R²={target['calibration_r_squared']}",
                    "unit": "x=mM, y=峰面积",
                    "source": "用户提供",
                },
            ]
        )
    for override in config.get("method_target_overrides", []):
        method_fragment = str(override.get("acquisition_method_contains") or "")
        for target_key, target_override in (override.get("targets") or {}).items():
            target_name = config["targets"][target_key]["display_name"]
            rows.append(
                {
                    "category": "方法专用目标峰",
                    "parameter": f"{target_name} RT窗口（方法含 {method_fragment}）",
                    "value": (
                        f"{target_override['nominal_rt_min']} ± "
                        f"{target_override['rt_tolerance_min']}"
                    ),
                    "unit": "min",
                    "source": str(override.get("source") or "项目配置"),
                }
            )
    rows.append(
        {
            "category": "稀释",
            "parameter": "总稀释倍数",
            "value": config["reaction"]["total_dilution_factor"],
            "unit": "倍",
            "source": "用户提供的两步10倍稀释",
        }
    )
    date_rules = config["date_rules"]
    rows.extend(
        [
            {"category": "日期/光源", "parameter": "光源筛选日期", "value": date_rules["light_screening_date"], "unit": "", "source": "用户提供"},
            {"category": "日期/光源", "parameter": "306房间灯日期", "value": f"{date_rules['ordinary_306_start']} 至 {date_rules['ordinary_306_end']}", "unit": "", "source": "用户提供"},
            {"category": "日期/光源", "parameter": "301房间灯起始日期", "value": date_rules["ordinary_301_start"], "unit": "", "source": "用户提供"},
            {"category": "批次", "parameter": "批次识别规则", "value": "样品名优先，其次日期文件夹，再次序列/结果名称；显式第N批/batchN为硬边界", "unit": "", "source": "用户规则"},
            {"category": "重打", "parameter": "自动日期间隔", "value": config["repeat_rules"]["maximum_automatic_day_gap"], "unit": "day", "source": "用户规则"},
            {"category": "重打", "parameter": "识别证据", "value": "序列名/结果名/文件名明确重打标记、同序列相邻同名样品、同名序列样品列表、第二天同名同条件且有结构证据；批次硬边界优先", "unit": "", "source": "用户规则"},
        ]
    )
    peak_selection = config["peak_selection"]
    rows.extend(
        [
            {
                "category": "峰来源",
                "parameter": "正式定量峰来源优先级",
                "value": "仅使用OpenLab原厂 .rx；缺失/失败时必须运行原厂重处理，不再自研积分",
                "unit": "",
                "source": f"{peak_selection['primary_source']} -> {peak_selection['missing_result_action']}",
            },
            {
                "category": "原厂积分",
                "parameter": "积分器",
                "value": "Agilent OpenLab stored .rx or Processing Server complete-PMX reprocessing",
                "unit": "",
                "source": "原厂结果或项目内置原厂运行时",
            },
        ]
    )
    for key, value in config["quality_thresholds"].items():
        rows.append(
            {
                "category": "异常阈值",
                "parameter": key,
                "value": json.dumps(value, ensure_ascii=False) if isinstance(value, list) else value,
                "unit": "见参数名",
                "source": "集中配置；依据本批真实信号分布采用保守阈值",
            }
        )
    rows.extend(
        [
            {"category": "计算公式", "parameter": "转化率", "value": "(C₀-C_茴香硫醚)/C₀", "unit": "fraction", "source": "用户确认"},
            {"category": "计算公式", "parameter": "茴香亚砜选择性", "value": "C_茴香亚砜/(C_茴香亚砜+C_茴香砜)", "unit": "fraction", "source": "用户确认"},
            {"category": "计算公式", "parameter": "茴香亚砜产率", "value": "转化率×茴香亚砜选择性", "unit": "fraction", "source": "用户确认"},
            {"category": "计算公式", "parameter": "物料回收率", "value": "(C_茴香硫醚+C_茴香亚砜+C_茴香砜)/C₀", "unit": "fraction", "source": "用户确认"},
            {"category": "程序", "parameter": "分析版本", "value": config["analysis_version"], "unit": "", "source": "项目配置"},
            {"category": "程序", "parameter": "数据处理时间", "value": generated_at, "unit": "", "source": "运行时"},
            {"category": "科学边界", "parameter": "结果状态", "value": "用户提供RT映射和标曲的候选定量；所有转化率/选择性/产率仍需人工复核", "unit": "", "source": "claim policy"},
            {"category": "科学边界", "parameter": "23.5 min未知峰", "value": "可保留在原厂全峰审计数据中，不参与三组分计算", "unit": "", "source": "用户提供"},
        ]
    )
    return rows
