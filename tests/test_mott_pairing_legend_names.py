from __future__ import annotations

from pathlib import Path

from src.core.template_builder.tables_ftir_xy import _template_mott_pairing_names
from src.core.template_product_common import TargetPairing


def _pairing(paths: list[Path], legend_entries: object) -> TargetPairing:
    return TargetPairing(
        product_key="Mott-Schottky",
        data_type="Mott-Schottky",
        xps_subtype="",
        data_root_label="root",
        data_paths=paths,
        opju_root_label="opju",
        reference_opju=Path("Mott_Schottky.opju"),
        raw={"legend_entries": legend_entries},
    )


def test_pairing_names_follow_their_files_not_their_position(tmp_path: Path) -> None:
    paths = [tmp_path / "2000.xlsx", tmp_path / "1500.xlsx"]
    names = _template_mott_pairing_names(_pairing(paths, ["2000Hz BiOBr0.5Cl0.5", "1500Hz BiOBr0.5Cl0.5"]))

    # Sources are later re-ordered by frequency; each name stays with its file.
    assert names[(tmp_path / "1500.xlsx").resolve()] == "1500Hz BiOBr0.5Cl0.5"
    assert names[(tmp_path / "2000.xlsx").resolve()] == "2000Hz BiOBr0.5Cl0.5"


def test_incomplete_or_missing_pairing_names_fall_back_to_file_names(tmp_path: Path) -> None:
    paths = [tmp_path / "1500.xlsx", tmp_path / "2000.xlsx"]

    assert _template_mott_pairing_names(_pairing(paths, None)) == {}
    assert _template_mott_pairing_names(_pairing(paths, ["only one"])) == {}
    assert _template_mott_pairing_names(_pairing(paths, ["1500Hz", " "])) == {}


def test_more_rows_than_the_reviewed_legend_drop_the_shared_material() -> None:
    from src.core.template_builder.tables_ftir_xy import _compact_shared_material_names

    five = [f"{frequency}Hz BiOBr0.5Cl0.5" for frequency in (1500, 2000, 2500, 3000, 3500)]
    assert _compact_shared_material_names(five) == ["1500Hz", "2000Hz", "2500Hz", "3000Hz", "3500Hz"]
    # Up to the reviewed three rows, names stay whole.
    assert _compact_shared_material_names(five[:3]) == five[:3]
    # Nothing shared, or shortened names that would collide: keep names whole.
    assert _compact_shared_material_names(["A x", "B y", "C z", "D w"]) == ["A x", "B y", "C z", "D w"]
    assert _compact_shared_material_names(["1k S", "1k S2", "2k S", "3k S"]) == ["1k S", "1k S2", "2k S", "3k S"]
