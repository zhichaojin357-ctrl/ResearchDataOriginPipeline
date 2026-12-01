from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest

from src.core import output_sanitizer
from src.core.output_sanitizer import (
    render_output_path,
    scrub_output_text,
)


@pytest.mark.parametrize(
    "source",
    ["/home/researcher/data/sample.csv", "/home/researcher name/data/sample.csv", r"C:\Users\researcher\data\sample.csv", r"\\lab\data\sample.csv"],
)
def test_external_paths_are_sanitized_for_each_path_flavour(source: str, tmp_path: Path) -> None:
    assert render_output_path(source, project_root=tmp_path) == "external/sample.csv"
    assert scrub_output_text(f"failed to read {source}") == "failed to read external/sample.csv"


@pytest.mark.parametrize("path_type", [PurePosixPath, PureWindowsPath])
@pytest.mark.parametrize("source", ["/home/researcher/data/sample.csv", "C:/Data/sample.csv", "//lab/data/sample.csv"])
def test_foreign_absolute_paths_do_not_depend_on_host_path_flavour(path_type, source: str, monkeypatch) -> None:
    monkeypatch.setattr(output_sanitizer, "Path", path_type)
    assert render_output_path(source) == "external/sample.csv"


def test_posix_report_paths_keep_known_roots_relative(tmp_path: Path) -> None:
    project = tmp_path / "project"
    output = tmp_path / "output"
    payload = {
        "source": str(project / "input" / "sample.csv"),
        "files": [str(output / "result.csv"), {"error": "failed to read /home/researcher/sample.csv"}],
    }
    def scrub(value: str) -> str:
        return scrub_output_text(value, project_root=project, output_root=output)

    assert scrub(payload["source"]) == "input/sample.csv"
    assert scrub(payload["files"][0]) == "result.csv"
    assert scrub(payload["files"][1]["error"]) == "failed to read external/sample.csv"
    assert render_output_path(output / "result.csv", project_root=project, output_root=output) == "output/result.csv"


@pytest.mark.parametrize("value", ["mA/cm^2", "1/cm", "input/raw_data/sample.csv", "https://example.com/data/sample.csv"])
def test_relative_paths_units_and_web_links_remain_unchanged(value: str) -> None:
    assert scrub_output_text(value) == value


@pytest.mark.parametrize(
    "markup",
    [
        r"\b(BiOBr\-(0.5)Cl\-(0.5))",
        r"\l(1) \b(BOBC)",
        r"cm\+(2)",
        r"\c3(red) \p120(big)",
        r"\f:Times New Roman(Z')",
    ],
)
def test_origin_rich_text_markup_keeps_its_backslashes(markup: str) -> None:
    assert scrub_output_text(markup) == markup


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (r"saved \b(BC) to C:\Users\researcher\b(2)\sample.opju", r"saved \b(BC) to external/sample.opju"),
        (r"relative metadata\XPS\plan.json", "relative metadata/XPS/plan.json"),
        (r"\\lab\share\b(x)\sample.csv", "external/sample.csv"),
    ],
)
def test_path_backslashes_are_still_normalised_and_scrubbed(text: str, expected: str) -> None:
    assert scrub_output_text(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (r"saved to D:\b(1)\data.txt", "saved to external/data.txt"),
        (r"read D:\data\b(1).txt", "read external/b(1).txt"),
        (r"C:\f(2)\x.csv done", "external/x.csv done"),
    ],
)
def test_drive_paths_whose_folders_look_like_rich_text_are_scrubbed_whole(text: str, expected: str) -> None:
    assert scrub_output_text(text) == expected
