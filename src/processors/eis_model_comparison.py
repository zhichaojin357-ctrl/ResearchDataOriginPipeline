"""User-requested candidate comparison, with R-squared and an explicit relative-error guard."""
from __future__ import annotations

import math
import numpy as np
from scipy.optimize import least_squares, minimize


MODELS = (("single", 1, False), ("single_L", 1, True),
          ("double", 2, False), ("double_L", 2, True))


def predict_candidate(theta, frequency, branches: int, inductance: bool):
    """Positive series Rs/L and one or two parallel R-CPE relaxation branches.

    f0 parameterization is equivalent to Q=1/(R*(2*pi*f0)**n), but avoids
    fitting quantities with radically different numerical scales directly.
    """
    f = np.asarray(frequency, dtype=float)
    z = np.full(f.shape, 10.**theta[0], dtype=complex)
    offset = 1
    if inductance:
        z += 2j*np.pi*f*10.**theta[1]
        offset = 2
    for i in range(branches):
        r, f0, n = theta[offset+3*i:offset+3*i+3]
        z += 10.**r / (1 + (1j*f/10.**f0)**n)
    return z


def quality_metrics(measured, predicted, parameter_count: int) -> dict:
    measured, predicted = np.asarray(measured), np.asarray(predicted)
    error = predicted-measured
    re_tss = float(np.sum((measured.real-measured.real.mean())**2))
    im_tss = float(np.sum((measured.imag-measured.imag.mean())**2))
    if min(re_tss, im_tss) <= 0:
        raise ValueError("R-squared is undefined for a constant real or imaginary component")
    re_sse, im_sse = float(np.sum(error.real**2)), float(np.sum(error.imag**2))
    r2re, r2im = 1-re_sse/re_tss, 1-im_sse/im_tss
    relative = np.abs(error)/np.maximum(np.abs(measured), 1e-12)
    return {"r2_real": r2re, "r2_minus_imag": r2im,
            "r2_joint": 1-(re_sse+im_sse)/(re_tss+im_tss),
            "r2_component_mean": (r2re+r2im)/2,
            "relative_complex_rmse_percent": float(100*np.sqrt(np.mean(relative**2))),
            "max_relative_complex_error_percent": float(100*np.max(relative)),
            "reduced_relative_chi_square": float(np.sum(relative**2)/max(2*len(measured)-parameter_count, 1)),
            "rmse_real_ohm": math.sqrt(re_sse/len(measured)),
            "rmse_minus_imag_ohm": math.sqrt(im_sse/len(measured))}


def compare_eis_models(rows, *, relative_error_limit_percent: float = 5., curve_points: int = 601) -> dict:
    rows = np.asarray(rows, dtype=float)
    if rows.ndim != 2 or rows.shape[1] < 3 or len(rows) < 12:
        raise ValueError("Model comparison requires at least 12 complete measured points")
    if not np.isfinite(rows[:, :3]).all() or np.any(rows[:, 2] <= 0):
        raise ValueError("All measured points must be finite and positive-frequency; no silent deletion")
    if not 0 < relative_error_limit_percent < 100:
        raise ValueError("Relative-error guard must be explicitly between 0 and 100 percent")
    f, z = rows[:, 2], rows[:, 0]-1j*rows[:, 1]
    modulus = np.maximum(np.abs(z), 1e-12)
    tss = [np.sum((z.real-z.real.mean())**2), np.sum((z.imag-z.imag.mean())**2)]
    if min(tss) <= 0:
        raise ValueError("Both impedance components must vary to optimize component R-squared")
    guard = relative_error_limit_percent / 100
    rs_guess = max(float(z.real.min()), 1e-5)
    rs_upper = max(rs_guess*2, 10.)
    maximum = max(float(modulus.max()), 1.)
    phase_n = float(np.clip(2/np.pi*abs(np.angle(z[np.argmin(f)]))+.08, .3, .99))
    candidates = []
    for name, branches, inductance in MODELS:
        lower = [-8.] + ([-12.] if inductance else []) + [-4., -12., .2]*branches
        upper = [math.log10(rs_upper)] + ([-1.] if inductance else []) + [math.log10(maximum*1e6), 12., 1.]*branches
        lower, upper = np.array(lower), np.array(upper)

        def prediction(theta, frequencies=f):
            return predict_candidate(theta, frequencies, branches, inductance)

        def relative_residual(theta):
            residual = (prediction(theta)-z)/modulus
            return np.r_[residual.real, residual.imag]

        def r2_loss(theta):
            residual = prediction(theta)-z
            return float(np.sum(residual.real**2)/tss[0]+np.sum(residual.imag**2)/tss[1])

        def feasible(theta):
            return float(guard**2 - np.mean(np.abs((prediction(theta)-z)/modulus)**2))

        starts = []
        if branches == 1:
            for factor in (2, 20):
                for n in (.7, .95):
                    starts.append([math.log10(rs_guess)] + ([-6.] if inductance else []) +
                                  [math.log10(maximum*factor), math.log10(f.min()/factor**(1/n)), n])
        else:
            for f1 in (10, 1000, 100000):
                for factor in (2, 1000):
                    starts.append([math.log10(rs_guess)] + ([-6.] if inductance else []) +
                                  [1., math.log10(f1), .85, math.log10(maximum*factor),
                                   math.log10(f.min()/factor**(1/phase_n)), phase_n])
        fitted = []
        for start in starts:
            result = least_squares(relative_residual, np.clip(start, lower+1e-6, upper-1e-6),
                                   bounds=(lower, upper), max_nfev=3000,
                                   ftol=1e-10, xtol=1e-10, gtol=1e-10)
            if result.success and np.isfinite(result.x).all():
                fitted.append(result)
        if not fitted:
            raise RuntimeError(f"No candidate optimization converged: {name}")
        best_relative = min(fitted, key=lambda item: item.cost)
        theta = best_relative.x
        if feasible(theta) >= -1e-10:
            # Maximize the mean of the separately defined real/imaginary R2,
            # subject to a declared all-frequency complex relative-RMSE guard.
            improved = minimize(r2_loss, theta, method="SLSQP", bounds=list(zip(lower, upper)),
                                constraints=[{"type": "ineq", "fun": feasible}],
                                options={"maxiter": 2000, "ftol": 1e-12})
            if improved.success and feasible(improved.x) >= -1e-8 and r2_loss(improved.x) <= r2_loss(theta):
                theta = improved.x
        metrics = quality_metrics(z, prediction(theta), len(theta))
        candidates.append({"name": name, "branches": branches, "inductance": inductance,
                           "theta": theta.tolist(), "parameter_count": len(theta),
                           "relative_error_guard_met": metrics["relative_complex_rmse_percent"] <= relative_error_limit_percent+1e-4,
                           "metrics": metrics, "lower": lower.tolist(), "upper": upper.tolist()})
    eligible = [c for c in candidates if c["relative_error_guard_met"]]
    if eligible:
        highest = max(c["metrics"]["r2_component_mean"] for c in eligible)
        # An improvement below 1e-6 is not used to justify an additional parameter.
        selected = min((c for c in eligible if c["metrics"]["r2_component_mean"] >= highest-1e-6),
                       key=lambda c: c["parameter_count"])
    else:
        selected = min(candidates, key=lambda c: c["metrics"]["relative_complex_rmse_percent"])
    theta = np.array(selected["theta"])
    branches, inductance = selected["branches"], selected["inductance"]
    params, units = {"Rs": float(10**theta[0])}, {"Rs": "ohm"}
    offset = 1
    if inductance:
        params["L"] = float(10**theta[1]); units["L"] = "H"; offset = 2
    knees = []
    for i in range(branches):
        lr, lf, n = theta[offset+3*i:offset+3*i+3]
        resistance, knee = float(10**lr), float(10**lf)
        params.update({f"R{i+1}": resistance, f"Q{i+1}": float(1/(resistance*(2*np.pi*knee)**n)), f"n{i+1}": float(n)})
        units.update({f"R{i+1}": "ohm", f"Q{i+1}": "S*s^n", f"n{i+1}": "dimensionless"})
        knees.append(knee)
    min_knee = min(knees)
    at_resistance_bound = any(theta[offset+3*i] >= selected["upper"][offset+3*i] + math.log10(.98)
                              for i in range(branches))
    peak_covered = bool(float(f.min()) <= min_knee <= float(f.max()))
    warnings = []
    if not peak_covered:
        warnings.append("最低频松弛顶点未落在实测范围；圆弧右侧仍是模型外推，不能把高R²解释为外推可靠。")
    if not selected["relative_error_guard_met"]:
        warnings.append("未达到指定的全频段相对误差约束；结果仅供审查。")
    if at_resistance_bound:
        warnings.append("至少一个松弛电阻达到搜索上限，相关右截距不能稳定确定。")
    # Interleaved five-fold held-out predictions; excluded samples are used only
    # for this diagnostic, while the delivered final fit uses every measurement.
    cv_prediction = np.empty_like(z)
    for fold in range(5):
        held_out = np.arange(len(f)) % 5 == fold
        train = ~held_out
        def residual(t):
            delta = (predict_candidate(t, f[train], branches, inductance)-z[train])/modulus[train]
            return np.r_[delta.real, delta.imag]
        fitted = least_squares(residual, theta, bounds=(selected["lower"], selected["upper"]), max_nfev=2000)
        if not fitted.success:
            raise RuntimeError("Held-out diagnostic optimization did not converge")
        training = z[train]
        training_tss = [np.sum((training.real-training.real.mean())**2), np.sum((training.imag-training.imag.mean())**2)]
        def cv_loss(t):
            delta = predict_candidate(t, f[train], branches, inductance)-training
            return float(np.sum(delta.real**2)/training_tss[0]+np.sum(delta.imag**2)/training_tss[1])
        def cv_guard(t):
            delta = (predict_candidate(t, f[train], branches, inductance)-training)/modulus[train]
            return float(guard**2-np.mean(np.abs(delta)**2))
        cv_theta = fitted.x
        if cv_guard(cv_theta) >= -1e-10:
            refined = minimize(cv_loss, cv_theta, method="SLSQP", bounds=list(zip(selected["lower"], selected["upper"])),
                               constraints=[{"type": "ineq", "fun": cv_guard}], options={"maxiter": 2000, "ftol": 1e-12})
            if refined.success and cv_guard(refined.x) >= -1e-8 and cv_loss(refined.x) <= cv_loss(cv_theta):
                cv_theta = refined.x
        cv_prediction[held_out] = predict_candidate(cv_theta, f[held_out], branches, inductance)

    def curve(frequencies):
        predicted = predict_candidate(theta, frequencies, branches, inductance)
        return [[float(fr), float(value.real), float(-value.imag)] for fr, value in zip(frequencies, predicted)]
    domain = np.geomspace(f.max(), f.min(), curve_points)
    full = np.geomspace(f.max(), min(f.min(), min_knee*1e-6), curve_points*2-1)
    # Inductance is retained within the measured frequency range. The full-arc
    # display starts at measured fmax rather than extrapolating a lead inductance
    # to unrealistically high frequencies and obscuring the relaxation arcs.
    expression = "Rs" + (" + L" if inductance else "") + " + " + " + ".join(f"(R{i+1} || CPE{i+1})" for i in range(branches))
    return {"model": expression, "parameters": params, "parameter_units": units,
            "quality_metrics": selected["metrics"], "cross_validation_metrics": quality_metrics(z, cv_prediction, len(theta)),
            "model_comparison": candidates, "relative_error_limit_percent": relative_error_limit_percent,
            "selection_policy": "maximize mean component R2 subject to all-frequency relative complex RMSE guard; prefer fewer parameters within 1e-6",
            "model_right_intercept_ohm": params["Rs"]+sum(params[f"R{i+1}"] for i in range(branches)),
            "measured_frequency_range_hz": [float(f.min()), float(f.max())],
            "peak_frequency_hz": min_knee, "peak_frequency_measured": peak_covered,
            "branch_characteristic_frequencies_hz": knees, "rct_at_search_bound": bool(at_resistance_bound),
            "relative_complex_rmse_percent": selected["metrics"]["relative_complex_rmse_percent"],
            "manual_check_required": True, "warnings": warnings,
            "fit_metadata": {"method": "log_parameter_multistart_and_relative_error_constrained_R2_optimization",
                             "model": expression, "review_policy": "candidate circuit comparison, not a mechanistic assignment"},
            "in_range_curve": curve(domain), "full_model_curve": curve(full),
            "measured_frequency_prediction": curve(f)}
