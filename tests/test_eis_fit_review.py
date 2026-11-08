from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
import pytest

from src.cli import build_parser
from src.core.eis_fit_review import fit_review_record, run_eis_fit_review
from src.processors.eis import EisFitResult, randles_cpe_impedance


def _record(freq, parameters=(8., 550., 4e-4, .9)):
    z = randles_cpe_impedance(freq, *parameters)
    return {"id": "T01", "plot_label": "Sample", "source": "sample.csv",
            "rows_ohm": [[float(v.real), float(-v.imag), float(f)] for f, v in zip(freq, z)]}


def test_real_fit_recovers_known_arc_and_preserves_source_order():
    freq = np.geomspace(1e5, .001, 85)
    rec = _record(freq)
    original = [row[:] for row in rec["rows_ohm"]]
    result = fit_review_record(rec)
    assert result["parameters"]["Rs"] == pytest.approx(8, rel=.01)
    assert result["parameters"]["Rct"] == pytest.approx(550, rel=.01)
    assert result["parameters"]["n"] == pytest.approx(.9, abs=.005)
    assert result["peak_frequency_measured"]
    assert result["relative_complex_rmse_percent"] < .1
    assert rec["rows_ohm"] == original == result["measured_rows_ohm"]
    domain = np.array(result["in_range_curve"])
    assert domain[0, 0] == freq.max() and domain[-1, 0] == freq.min()


def test_unmeasured_apex_and_bounded_rct_are_explicit(monkeypatch):
    # An ideal RC model is a circle with center Rs+Rct/2 and radius Rct/2.
    rec = _record(np.geomspace(1e5, 10, 20))
    arr = np.array(rec["rows_ohm"])
    ceiling = max(10 * max(float(np.ptp(arr[:, 0])), 1), 4 * max(float(np.max(abs(arr[:, :2]))), 1))
    monkeypatch.setattr("src.core.eis_fit_review.draft_fit_eis_randles_cpe",
                        lambda *a, **k: EisFitResult("test", [], {"Rs": 8., "Rct": ceiling, "Q": 1., "n": 1.}))
    result = fit_review_record(rec)
    assert result["rct_at_search_bound"] and not result["peak_frequency_measured"]
    assert len(result["warnings"]) == 2
    curve = np.array(result["full_model_curve"])
    assert np.allclose((curve[:, 1] - (8 + ceiling/2))**2 + curve[:, 2]**2, (ceiling/2)**2)
    assert curve[-1, 1] == pytest.approx(8 + ceiling, rel=1e-5)


@pytest.mark.parametrize("bad_value", [0., -1., float("nan")])
def test_invalid_frequency_fails_instead_of_deleting_points(bad_value):
    rec = _record(np.geomspace(1e4, .01, 20))
    rec["rows_ohm"][8][2] = bad_value
    with pytest.raises(ValueError, match="no silent deletion"):
        fit_review_record(rec)


def test_data_only_workflow_and_stale_metadata_guard(tmp_path: Path):
    project = tmp_path / "repo"
    project.mkdir()
    package = tmp_path / "input_package"
    (package / "metadata").mkdir(parents=True)
    rec = _record(np.geomspace(1e5, .001, 25))
    source = package / "sample.csv"
    with source.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Zreal (ohm)", "-Im(Z) (ohm)", "Frequency (Hz)"])
        writer.writerows(rec["rows_ohm"])
    rec["source"] = str(source)
    opju = package / "fake.opju"
    opju.write_bytes(b"not opened by a data-only test")
    meta = package / "metadata/metadata.json"
    data = {"records": [rec], "fit_source_opju": str(opju),
            "artifacts": {"opju": str(package / "already_updated.opju"), "graph": "Graph1"}}
    meta.write_text(json.dumps(data), encoding="utf-8")
    result = run_eis_fit_review(project, [meta], tmp_path / "output")
    package_result = result["packages"][0]
    assert package_result["origin_status"] == "not_requested"
    assert len(package_result["records"][0]["measured_frequency_prediction"]) == 25
    assert not list((tmp_path / "output").rglob("*.opju"))
    rec["rows_ohm"][0][1] *= -1
    meta.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="Metadata does not reproduce"):
        run_eis_fit_review(project, [meta], tmp_path / "second_output")


def test_fit_review_requires_explicit_command():
    args = build_parser().parse_args(["eis-fit-review", "--metadata", "a.json", "--metadata", "b.json"])
    assert args.metadata == [Path("a.json"), Path("b.json")]
    assert not args.with_origin and not args.force
