from __future__ import annotations

from src.origin.type_mimic.common import TypeMimicSpec


SPEC = TypeMimicSpec(
    product_key="photocurrent",
    output_slug="photocurrent_BOBC_exemplar_draft",
    forbidden_claims_avoided=(
        "no carrier-separation conclusion",
        "no photocatalytic mechanism conclusion",
    ),
    reference_policy_notes=(
        "Saved Origin format asset is used only as a time-current style exemplar.",
        "Light on/off labels are not inferred or copied.",
    ),
)
