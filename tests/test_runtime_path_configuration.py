from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from src.core.project import default_output_root, load_project_config
from src.core.runtime_paths import create_run_output_layout
from src.core.runtime_paths import resolve_origin_helper, resolve_origin_reference_pattern, resolve_output_root
from src.core.xps_heterojunction import discover_default_xps_sample_files
from src.origin.adapter import build_origin_plot_job


def test_default_output_root_is_workspace_sibling_output_folder(tmp_path: Path):
    project = tmp_path / "ResearchDataOriginPipeline"
    project.mkdir()

    assert resolve_output_root(project) == default_output_root(project)


def test_create_run_output_layout_defaults_to_workspace_sibling_output_folder(tmp_path: Path):
    project = tmp_path / "ResearchDataOriginPipeline"
    project.mkdir()

    layout = create_run_output_layout(
        project,
        scope="default output",
        command="process",
        mode="no_origin",
        timestamp="20260611_160000",
        no_origin=True,
        dry_run=False,
    )

    assert layout.root == default_output_root(project) / "runs" / "20260611_160000_default_output"
    assert layout.reports.is_dir()
    assert not (project / "output").exists()
    manifest = json.loads(layout.manifest.read_text(encoding="utf-8"))
    assert manifest["output_root"] == "output/20260611_160000_default_output"


def test_output_root_resolution_priority_uses_explicit_then_local_then_env(tmp_path: Path, monkeypatch):
    config = tmp_path / "config"
    config.mkdir()
    local_root = tmp_path.parent / f"{tmp_path.name}_local_output"
    env_root = tmp_path.parent / f"{tmp_path.name}_env_output"
    explicit_root = tmp_path.parent / f"{tmp_path.name}_explicit_output"
    (config / "default.yaml").write_text("paths:\n  output_root: output/default-root\n", encoding="utf-8")
    (config / "local.yaml").write_text(f"paths:\n  output_root: {local_root}\n", encoding="utf-8")
    monkeypatch.setenv("RESEARCH_PIPELINE_OUTPUT_ROOT", str(env_root))

    assert resolve_output_root(tmp_path, explicit=explicit_root) == explicit_root
    assert resolve_output_root(tmp_path) == local_root

    (config / "local.yaml").unlink()
    assert resolve_output_root(tmp_path) == env_root


def test_project_output_root_is_allowed(tmp_path: Path):
    project = tmp_path / "ResearchDataOriginPipeline"
    project.mkdir()

    assert resolve_output_root(project, explicit=Path("output")) == (project / "output").resolve()


def test_local_config_project_output_root_is_allowed(tmp_path: Path):
    project = tmp_path / "ResearchDataOriginPipeline"
    config = project / "config"
    config.mkdir(parents=True)
    (config / "local.yaml").write_text("paths:\n  output_root: output\n", encoding="utf-8")

    assert resolve_output_root(project) == (project / "output").resolve()


def test_project_internal_non_output_root_is_rejected(tmp_path: Path):
    project = tmp_path / "ResearchDataOriginPipeline"
    project.mkdir()

    with pytest.raises(ValueError, match="inside project tree"):
        resolve_output_root(project, explicit=Path("input/raw_data"))


def test_create_run_output_layout_uses_configured_external_output_root(tmp_path: Path):
    config = tmp_path / "config"
    config.mkdir()
    external_root = tmp_path.parent / f"{tmp_path.name}_external_output"
    (config / "default.yaml").write_text(f"paths:\n  output_root: {external_root}\n", encoding="utf-8")

    layout = create_run_output_layout(
        tmp_path,
        scope="external exemplar",
        command="process",
        mode="no_origin",
        timestamp="20260604_120000",
        no_origin=True,
        dry_run=False,
    )

    assert layout.root == external_root / "runs" / "20260604_120000_external_exemplar"
    assert layout.reports.is_dir()
    assert not (tmp_path / "output").exists()
    manifest = json.loads(layout.manifest.read_text(encoding="utf-8"))
    assert manifest["output_root"] == "output/20260604_120000_external_exemplar"
    assert not Path(manifest["output_root"]).is_absolute()


def test_create_run_output_layout_resolves_relative_output_base_from_project_root(tmp_path: Path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    unrelated_cwd = tmp_path / "cwd"
    unrelated_cwd.mkdir()
    monkeypatch.chdir(unrelated_cwd)

    layout = create_run_output_layout(
        project,
        scope="relative base",
        command="process",
        mode="no_origin",
        timestamp="20260711_150000",
        output_base=Path("output/runs"),
    )

    assert layout.root == project / "output" / "runs" / "20260711_150000_relative_base"
    assert layout.manifest.is_file()


def test_origin_helper_script_can_be_configured(tmp_path: Path):
    helper = tmp_path / "tools" / "origin_plot_from_template.ps1"
    helper.parent.mkdir()
    helper.write_text("# helper\n", encoding="utf-8")
    config = tmp_path / "config"
    config.mkdir()
    (config / "plot_style.yaml").write_text(
        "\n".join(
            [
                "line_width: 3",
                "axis_line_width: 3",
                "origin_template:",
                f'  helper_script: "{helper}"',
                '  default_graph_page: "Graph4"',
            ]
        ),
        encoding="utf-8",
    )
    data = tmp_path / "processed.csv"
    data.write_text("x,y\n0,1\n", encoding="utf-8")

    job = build_origin_plot_job(tmp_path, "configured_helper", data, "x", "y", "XRD")

    assert job.helper_script == helper


def test_default_origin_reference_pattern_uses_project_local_xrd_asset(tmp_path: Path):
    project = tmp_path / "ResearchDataOriginPipeline"
    project.mkdir()

    assert resolve_origin_reference_pattern(project) == "templates/origin_styles/reference_opju/XRD.opju"


def test_local_config_overlays_default_and_origin_paths(tmp_path: Path):
    config = tmp_path / "config"
    config.mkdir()
    (config / "default.yaml").write_text("paths:\n  workspace_root: workspace_data/default\n", encoding="utf-8")
    (config / "local.yaml").write_text(
        "paths:\n  workspace_root: workspace_data/local\norigin_template:\n  helper_script: tools/helper.ps1\n  reference_search_pattern: refs/*.opju\n",
        encoding="utf-8",
    )

    loaded = load_project_config(tmp_path, Path("config/default.yaml"))

    assert loaded["paths"]["workspace_root"] == "workspace_data/local"
    assert resolve_origin_helper(tmp_path) == tmp_path / "tools" / "helper.ps1"
    assert resolve_origin_reference_pattern(tmp_path) == "refs/*.opju"


def test_project_config_uses_full_yaml_parsing_for_quoted_hash_and_numbers(tmp_path: Path):
    config = tmp_path / "config"
    config.mkdir()
    (config / "default.yaml").write_text(
        'paths:\n  raw_data: "input/#batch-1"\ntriage:\n  min_confidence: 0.8\n',
        encoding="utf-8",
    )

    loaded = load_project_config(tmp_path, Path("config/default.yaml"))

    assert loaded["paths"]["raw_data"] == "input/#batch-1"
    assert loaded["triage"]["min_confidence"] == 0.8


def test_project_config_rejects_non_mapping_yaml_root(tmp_path: Path):
    config = tmp_path / "config"
    config.mkdir()
    (config / "default.yaml").write_text("- paths\n- output\n", encoding="utf-8")

    with pytest.raises(ValueError, match="must be a YAML mapping"):
        load_project_config(tmp_path, Path("config/default.yaml"))


def test_project_config_rejects_invalid_yaml_instead_of_silently_using_strings(tmp_path: Path):
    config = tmp_path / "config"
    config.mkdir()
    (config / "default.yaml").write_text("triage:\n  min_confidence: [0.8\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid project YAML"):
        load_project_config(tmp_path, None)


def test_config_snapshot_reuses_reads_only_during_one_command(tmp_path: Path):
    from src.core.project import project_config_scope
    from src.core.runtime_paths import resolve_workspace_root

    config = tmp_path / "config"
    config.mkdir()
    path = config / "default.yaml"
    path.write_text("paths:\n  workspace_root: first\n", encoding="utf-8")
    with project_config_scope():
        assert resolve_workspace_root(tmp_path) == tmp_path / "first"
        path.write_text("paths:\n  workspace_root: second\n", encoding="utf-8")
        assert resolve_workspace_root(tmp_path) == tmp_path / "first"
    assert resolve_workspace_root(tmp_path) == tmp_path / "second"
    with patch("src.core.runtime_paths.load_project_config", side_effect=AssertionError("explicit path must short circuit config")):
        assert resolve_workspace_root(tmp_path, tmp_path / "explicit") == tmp_path / "explicit"


def test_xps_default_discovery_reads_configured_sample_dirs(tmp_path: Path):
    bobc_dir = tmp_path / "xps" / "bobc"
    cwo_dir = tmp_path / "xps" / "cwo"
    bc_dir = tmp_path / "xps" / "bc"
    for directory in (bobc_dir, cwo_dir, bc_dir):
        directory.mkdir(parents=True)
        _write_minimal_xlsx(directory / "fit.xlsx")
    config = tmp_path / "config"
    config.mkdir()
    (config / "default.yaml").write_text(
        "\n".join(
            [
                "xps_heterojunction:",
                f"  bobc_input_dir: {bobc_dir}",
                f"  cwo_input_dir: {cwo_dir}",
                f"  bc_input_dir: {bc_dir}",
            ]
        ),
        encoding="utf-8",
    )

    sample_files, notes = discover_default_xps_sample_files(tmp_path)

    assert {sample: [path.name for path in paths] for sample, paths in sample_files.items()} == {
        "BOBC": ["fit.xlsx"],
        "CWO": ["fit.xlsx"],
        "BC": ["fit.xlsx"],
    }
    assert notes == []


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _write_minimal_xlsx(path: Path) -> None:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Binding Energy", "Intensity"])
    sheet.append([1, 2])
    workbook.save(path)
