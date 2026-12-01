from __future__ import annotations

from src.origin.type_mimic.common import TypeMimicSpec


SPEC = TypeMimicSpec(
    product_key="FTIR",
    output_slug="FTIR_BOBC_CWO_exemplar_draft",
    forbidden_claims_avoided=(
        "no functional-group assignment",
        "no bond or mechanism conclusion",
    ),
    reference_policy_notes=(
        "Saved Origin format asset is used only for FTIR axis/style traits.",
        "Peak and valley labels are not generated.",
    ),
)
