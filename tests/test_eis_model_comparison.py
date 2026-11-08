import numpy as np
import pytest

from src.cli import build_parser
from src.processors.eis_model_comparison import compare_eis_models, predict_candidate, quality_metrics


def test_component_r_squared_is_not_clipped_or_replaced_by_correlation():
    observed = np.array([1-1j, 2-2j, 3-3j])
    quality = quality_metrics(observed, np.zeros(3, dtype=complex), 1)
    assert quality["r2_real"] == pytest.approx(-6.)
    assert quality["r2_minus_imag"] == pytest.approx(-6.)
    assert quality["relative_complex_rmse_percent"] == pytest.approx(100.)


def test_known_single_relaxation_is_recovered_without_extra_components():
    frequency = np.geomspace(1e5, .001, 40)
    truth = [np.log10(8), np.log10(550), np.log10(1.1), .9]
    z = predict_candidate(truth, frequency, 1, False)
    rows = np.c_[z.real, -z.imag, frequency]
    result = compare_eis_models(rows)
    assert len(result["parameters"]) == 4
    assert result["parameters"]["Rs"] == pytest.approx(8, rel=.01)
    assert result["parameters"]["R1"] == pytest.approx(550, rel=.01)
    assert result["quality_metrics"]["r2_real"] > .99999
    assert result["quality_metrics"]["r2_minus_imag"] > .99999
    assert result["cross_validation_metrics"]["relative_complex_rmse_percent"] < .01
    assert np.array(result["measured_frequency_prediction"])[:, 0] == pytest.approx(frequency)
    assert len(result["model_comparison"]) == 4


def test_two_relaxations_fit_all_signed_points_and_keep_audit_metrics():
    f = np.geomspace(1e5, .01, 50)
    theta = [np.log10(6), -6.2, np.log10(20), 2., .85, np.log10(180000), -2.3, .88]
    z = predict_candidate(theta, f, 2, True)
    assert -z[0].imag < 0  # high-frequency inductive sign must be retained
    rows = np.c_[z.real, -z.imag, f]
    result = compare_eis_models(rows)
    metrics = result["quality_metrics"]
    assert metrics["r2_real"] > .999
    assert metrics["r2_minus_imag"] > .999
    assert metrics["relative_complex_rmse_percent"] <= 5.0001
    assert len(result["measured_frequency_prediction"]) == len(f)
    assert np.array(result["measured_frequency_prediction"])[:, 0] == pytest.approx(f)
    assert not result["peak_frequency_measured"]
    assert result["warnings"]
    assert result["manual_check_required"]


def test_model_search_requires_explicit_cli_opt_in():
    default = build_parser().parse_args(["eis-fit-review", "--metadata", "a.json"])
    requested = build_parser().parse_args(["eis-fit-review", "--metadata", "a.json", "--compare-models"])
    assert not default.compare_models and requested.compare_models
