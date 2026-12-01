from __future__ import annotations

from src.origin.type_mimic.common import TypeMimicSpec


SPEC = TypeMimicSpec(
    product_key="Raman",
    output_slug="Raman_BOBC_exemplar_draft",
    forbidden_claims_avoided=(
        "no phase assignment",
        "no defect or bond assignment",
    ),
    reference_policy_notes=(
        "Saved Origin format asset is used only for axis and visual style.",
        "Scientific peak labels are not copied into the draft.",
    ),
)
