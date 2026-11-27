from __future__ import annotations

from pathlib import Path

import pytest

from src.core.table_reader import read_table_with_metadata
from src.processors.eis import read_eis_measurements

Z60W_EXPORT = "\n".join(
    [
        '"Z60W Data File: Version 1.1"',
        '""',
        '""',
        '""',
        '""',
        '""',
        '""',
        '""',
        "0,2,0,1,0.01,100000",
        "3 ",
        '"  Freq (Hz)    Ampl     Bias   Time(Sec)   Z\'(a)    Z\'\'(b)    GD   Err   Range"',
        "100000,0,0,0,4.88030717026104,-1.03945681244908,0,0,0",
        "79433,0,0,0,4.95800523620262,-1.1064876645215,0,0,0",
        "63096,0,0,0,5.07488100763157,-1.19287147102308,0,0,0",
    ]
)


def test_z60w_banner_carries_the_scribner_ohm_contract(tmp_path: Path) -> None:
    source = tmp_path / "B3-Z.txt"
    source.write_text(Z60W_EXPORT, encoding="utf-8-sig")

    table = read_table_with_metadata(source)
    assert table.source_format == "scribner_zplotw_impedance"
    assert table.format_metadata["banner"] == "Z60W Data File"

    measurement = read_eis_measurements(source)
    first = measurement.points[0]
    assert first.frequency_hz == 100000.0
    assert first.z_real_ohm == pytest.approx(4.88030717026104)
    # Z''(b) is the raw imaginary part; -Z'' is its negation, not its absolute value.
    assert first.minus_z_imag_ohm == pytest.approx(1.03945681244908)


def test_bare_z_headers_without_scribner_banner_still_require_units(tmp_path: Path) -> None:
    source = tmp_path / "unlabelled.txt"
    source.write_text(Z60W_EXPORT.replace("Z60W Data File", "Some Data File"), encoding="utf-8-sig")

    assert read_table_with_metadata(source).source_format is None
    with pytest.raises(ValueError, match="unit must be explicit"):
        read_eis_measurements(source)
