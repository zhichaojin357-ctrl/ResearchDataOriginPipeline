"""Explicitly requested EIS model review; never called by default processing."""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path

import numpy as np

from src.core.file_utils import prepare_safe_output_file_targets
from src.core.project import ensure_output_path_separate_from_inputs, ensure_output_path_within_root
from src.processors.eis import EisPoint, draft_fit_eis_randles_cpe, randles_cpe_impedance, read_eis_measurements


def fit_review_record(record: dict, *, curve_points: int = 601, compare_models: bool = False) -> dict:
    """Fit every signed measured point; explicitly distinguish model extrapolation."""
    rows = np.asarray(record["rows_ohm"], dtype=float)
    if rows.ndim != 2 or rows.shape[1] < 3 or len(rows) < 4:
        raise ValueError("EIS review requires at least four real/negative-imaginary/frequency rows")
    if not np.isfinite(rows[:, :3]).all() or np.any(rows[:, 2] <= 0):
        raise ValueError("All EIS impedance values must be finite and all frequencies positive; no silent deletion")
    if compare_models:
        from src.processors.eis_model_comparison import compare_eis_models
        return {"id": record["id"], "label": record.get("display_label") or record["plot_label"],
                "source": record["source"], "measured_rows_ohm": rows.tolist(),
                **compare_eis_models(rows, curve_points=curve_points)}
    points = [EisPoint(i + 1, float(r[2]), float(r[0]), float(r[1])) for i, r in enumerate(rows)]
    fit = draft_fit_eis_randles_cpe(points, fit_points=curve_points)
    if not all(k in fit.parameters for k in ("Rs", "Rct", "Q", "n")):
        raise RuntimeError(f"Equivalent-circuit optimization did not produce parameters: {fit.warning}")
    params = fit.parameters
    rs, rct, q, n = [float(params[k]) for k in ("Rs", "Rct", "Q", "n")]
    if not all(math.isfinite(v) and v > 0 for v in (rs, rct, q, n)) or n > 1:
        raise RuntimeError("Invalid fitted circuit parameters")
    freq = rows[:, 2]
    predicted = randles_cpe_impedance(freq, rs, rct, q, n)
    measured = rows[:, 0] - 1j * rows[:, 1]
    error = np.abs(predicted - measured) / np.maximum(np.abs(measured), 1e-12)
    peak_frequency = (1 / (rct * q)) ** (1 / n) / (2 * np.pi)
    maximum = max(float(np.max(np.abs(rows[:, :2]))), 1.0)
    span = max(float(np.ptp(rows[:, 0])), 1.0)
    rct_ceiling = max(span * 10, maximum * 4)
    at_bound = rct >= .98 * rct_ceiling
    peak_covered = float(freq.min()) <= peak_frequency <= float(freq.max())
    warnings = []
    if not peak_covered:
        warnings.append("圆弧顶点不在实测频率范围；完整圆弧及右截距属于模型外推，Rct仅作候选值。")
    if at_bound:
        warnings.append("Rct达到拟合搜索上限；现有数据不能稳定确定圆弧直径。")
    if fit.warning:
        warnings.append(fit.warning)
    in_freq = np.geomspace(float(freq.max()), float(freq.min()), curve_points)
    full_freq = np.geomspace(max(float(freq.max()), peak_frequency * 1e6),
                            min(float(freq.min()), peak_frequency * 1e-6), curve_points * 2 - 1)

    def curve(frequencies):
        z = randles_cpe_impedance(frequencies, rs, rct, q, n)
        return [[float(f), float(v.real), float(-v.imag)] for f, v in zip(frequencies, z)]

    return {
        "id": record["id"], "label": record.get("display_label") or record["plot_label"],
        "source": record["source"], "measured_rows_ohm": rows.tolist(),
        "fit_metadata": fit.to_metadata(), "parameters": dict(params),
        "parameter_units": {"Rs": "ohm", "Rct": "ohm", "Q": "S*s^n", "n": "dimensionless"},
        "measured_frequency_range_hz": [float(freq.min()), float(freq.max())],
        "peak_frequency_hz": float(peak_frequency), "peak_frequency_measured": bool(peak_covered),
        "rct_search_ceiling_ohm": rct_ceiling, "rct_at_search_bound": bool(at_bound),
        "relative_complex_rmse_percent": float(100 * np.sqrt(np.mean(error**2))),
        "manual_check_required": True, "warnings": warnings,
        "in_range_curve": curve(in_freq), "full_model_curve": curve(full_freq),
        "measured_frequency_prediction": [[float(f), float(z.real), float(-z.imag)]
                                           for f, z in zip(freq, predicted)],
    }


def run_eis_fit_review(project_root: Path, metadata_paths: list[Path], output_root: Path,
                       *, with_origin: bool = False, force: bool = False, compare_models: bool = False) -> dict:
    if len({p.resolve() for p in metadata_paths}) != len(metadata_paths):
        raise ValueError("Duplicate EIS metadata inputs")
    jobs = []
    for meta_path in metadata_paths:
        data = json.loads(meta_path.read_text(encoding="utf-8-sig"))
        source_root = meta_path.parent.parent.resolve()
        source_opju = Path(data.get("fit_source_opju") or data["artifacts"]["opju"])
        if not source_opju.is_absolute():
            source_opju = source_root / source_opju
        if not source_opju.is_file():
            raise FileNotFoundError(source_opju)
        destination = output_root / source_root.name
        ensure_output_path_within_root(project_root, destination, output_root)
        sources = [meta_path, source_opju]
        fits = []
        for record in data["records"]:
            source = Path(record["source"])
            if not source.is_absolute():
                source = source_root / source
            measured = read_eis_measurements(source).points
            expected = np.array([[p.z_real_ohm, p.minus_z_imag_ohm, p.frequency_hz] for p in measured])
            actual = np.asarray(record["rows_ohm"], dtype=float)[:, :3]
            if expected.shape != actual.shape or not np.allclose(expected, actual, rtol=1e-10, atol=1e-10):
                raise ValueError(f"Metadata does not reproduce the original signed EIS measurements: {source}")
            sources.append(source)
            fits.append(fit_review_record(record, compare_models=compare_models))
        ensure_output_path_separate_from_inputs(project_root, destination, sources)
        jobs.append((data, source_opju, destination, fits, meta_path))
    if len({job[2] for job in jobs}) != len(jobs):
        raise ValueError("EIS inputs would collide at the same output package")
    results = []
    for data, source_opju, destination, fits, meta_path in jobs:
        files = [destination / "metadata.json", destination / "拟合参数.csv", destination / "拟合说明.txt"]
        if compare_models:
            files.extend([destination / "拟合质量与R2.csv", destination / "候选模型对比.csv"])
        for fit in fits:
            files.extend(destination / "fit_data" / f"{fit['id']}_{kind}.csv"
                         for kind in ("实测与残差", "实测频段拟合", "完整圆弧模型"))
        if with_origin:
            files.extend([destination / "EIS_fit_review.opju", destination / "source_working_copy.opju"])
            files.extend(destination / f"{graph}.{fmt}" for graph in ("MeasuredFit", "ArcModel")
                         for fmt in ("png",))
        prepare_safe_output_file_targets(files, output_root=output_root, force=force, context="explicit EIS fit review")
        destination.mkdir(parents=True, exist_ok=True)
        for fit in fits:
            folder = destination / "fit_data"
            folder.mkdir(exist_ok=True)
            measured_rows = [[r[2], r[0], r[1], p[1], p[2], p[1] - r[0], p[2] - r[1]]
                             for r, p in zip(fit["measured_rows_ohm"], fit["measured_frequency_prediction"])]
            _csv(folder / f"{fit['id']}_实测与残差.csv",
                 ["frequency_hz", "measured_z_real_ohm", "measured_minus_z_imag_ohm", "fit_z_real_ohm",
                  "fit_minus_z_imag_ohm", "residual_z_real_ohm", "residual_minus_z_imag_ohm"], measured_rows)
            for kind, key in [("实测频段拟合", "in_range_curve"), ("完整圆弧模型", "full_model_curve")]:
                _csv(folder / f"{fit['id']}_{kind}.csv", ["frequency_hz", "z_real_ohm", "minus_z_imag_ohm"], fit[key])
        if compare_models:
            _csv(destination / "拟合参数.csv", ["id", "sample", "model", "parameter_candidate", "value", "unit"],
                 [[fit["id"], fit["label"], fit["model"], parameter, value, fit["parameter_units"][parameter]]
                  for fit in fits for parameter, value in fit["parameters"].items()])
            _csv(destination / "拟合质量与R2.csv",
                 ["id", "sample", "model", "R2_real", "R2_minus_imag", "R2_joint", "relative_complex_RMSE_percent",
                  "CV_R2_real", "CV_R2_minus_imag", "CV_relative_RMSE_percent", "relative_error_guard_percent"],
                 [[fit["id"], fit["label"], fit["model"], *[fit["quality_metrics"][k] for k in
                   ("r2_real", "r2_minus_imag", "r2_joint", "relative_complex_rmse_percent")],
                   *[fit["cross_validation_metrics"][k] for k in ("r2_real", "r2_minus_imag", "relative_complex_rmse_percent")],
                   fit["relative_error_limit_percent"]] for fit in fits])
            _csv(destination / "候选模型对比.csv", ["id", "sample", "candidate", "parameter_count", "R2_real", "R2_minus_imag",
                 "relative_complex_RMSE_percent", "relative_error_guard_met"],
                 [[fit["id"], fit["label"], c["name"], c["parameter_count"],
                   c["metrics"]["r2_real"], c["metrics"]["r2_minus_imag"], c["metrics"]["relative_complex_rmse_percent"],
                   c["relative_error_guard_met"]] for fit in fits for c in fit["model_comparison"]])
        else:
            _csv(destination / "拟合参数.csv",
             ["id", "sample", "Rs_ohm", "Rct_candidate_ohm", "Q_S_s_n", "n", "f_peak_hz",
              "relative_complex_rmse_percent", "Rct_at_search_bound", "peak_frequency_measured"],
             [[f["id"], f["label"], *[f["parameters"][k] for k in ("Rs", "Rct", "Q", "n")],
               f["peak_frequency_hz"], f["relative_complex_rmse_percent"], f["rct_at_search_bound"],
               f["peak_frequency_measured"]] for f in fits])
        result = {"data_type": "EIS", "source_metadata": str(meta_path), "source_opju": str(source_opju),
                  "output_root": str(destination), "model": "candidate comparison (model per record)" if compare_models else "Rs + (Rct || CPE)",
                  "fit_selection": "all measured points, signed -Im(Z), no cleaning, no branch selection",
                  "records": fits, "manual_check_required": True, "origin_status": "not_requested"}
        if with_origin:
            from src.origin.eis_fit_review import render_eis_fit_review
            result["origin"] = render_eis_fit_review(source_opju, data.get("fit_source_graph") or data["artifacts"]["graph"], destination, fits)
            result["origin_status"] = "saved_reopened_visual_pending"
        (destination / "metadata.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        notes = ["模型：" + result["model"] + "，仅用于用户明确要求的拟合审查。",
                 "全部实测点原样保留。圆点/符号是实测，实线是实测频段拟合，虚线是完整圆弧模型外推。",
                 "MeasuredFit图页保留实测坐标范围；ArcModel图页显示完整外推圆弧。",
                 "未测到的右半圆不能视作实测结果；候选Rct不能直接用于机理结论。"]
        if compare_models:
            notes.extend(["选择准则：在全频段相对复阻抗RMSE≤5%的约束下，尽量提高实部与虚部R²的平均值；近似并列时优先参数更少的模型。",
                          "5%是本次可复核的筛选约束，不是适用于所有EIS数据的通用标准。",
                          "五折交错留出诊断另列报告；最终交付拟合使用全部测量点，未用删点提高R²。"])
        for fit in fits:
            notes.append(f"{fit['label']} ({fit['id']}): " + ("；".join(fit["warnings"]) or "需人工核对模型与残差。"))
        (destination / "拟合说明.txt").write_text("\n".join(notes) + "\n", encoding="utf-8-sig")
        results.append(result)
    return {"packages": results}


def _csv(path: Path, header, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)
