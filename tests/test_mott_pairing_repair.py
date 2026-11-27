from __future__ import annotations

from pathlib import Path

from src.core.template_builder import runner
from src.core.template_product_common import TargetPairing


def _pairing(tmp_path: Path, *, opju_label: str, opju: Path) -> TargetPairing:
    data_dir = tmp_path / "selected"
    data_dir.mkdir()
    files = []
    for frequency in (1500, 2000, 2500):
        path = data_dir / f"{frequency}.xlsx"
        path.write_bytes(b"x")
        files.append(path)
    return TargetPairing(
        product_key="Mott-Schottky",
        data_type="Mott-Schottky",
        xps_subtype="",
        data_root_label="f_drive_detection",
        data_paths=files,
        opju_root_label=opju_label,
        reference_opju=opju,
        raw={"selected_data_root_label": "f_drive_detection", "selected_data_relative_paths": ["selected/1500.xlsx"]},
    )


def test_reviewed_project_reference_is_not_repaired(tmp_path: Path) -> None:
    pairing = _pairing(tmp_path, opju_label="origin_manual_save", opju=tmp_path / "Mott_Schottky.opju")
    assert runner._mott_pairing_needs_repair(pairing) is False


def test_repair_never_replaces_explicit_existing_data(tmp_path: Path, monkeypatch) -> None:
    pairing = _pairing(tmp_path, opju_label="f_drive_detection", opju=tmp_path / "xrd" / "wrong.opju")
    other = tmp_path / "other"
    other.mkdir()
    adjacent = [other / f"{frequency}.xlsx" for frequency in (1000, 1500, 2000, 2500, 3000, 3500, 4000)]

    def exemplar(current: TargetPairing, _roots: dict) -> TargetPairing:
        return TargetPairing(
            product_key=current.product_key,
            data_type=current.data_type,
            xps_subtype="",
            data_root_label="f_drive_detection",
            data_paths=adjacent,
            opju_root_label="f_drive_detection",
            reference_opju=other / "mott.opju",
            raw={**current.raw, "selected_data_relative_paths": ["other/1000.xlsx"]},
        )

    monkeypatch.setattr(runner, "_select_mott_exemplar_pairing", exemplar)
    repaired = runner._repair_mott_pairings({"Mott-Schottky": pairing}, {})["Mott-Schottky"]
    assert repaired.data_paths == pairing.data_paths
    assert repaired.raw["selected_data_relative_paths"] == ["selected/1500.xlsx"]
    assert repaired.reference_opju == other / "mott.opju"
