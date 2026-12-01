from __future__ import annotations

from src.origin.type_mimic.common import TypeMimicSpec


SPEC = TypeMimicSpec(
    product_key="XPS_non_in_situ",
    output_slug="XPS_non_in_situ_BOBC_BC_exemplar",
    forbidden_claims_avoided=(
        "no valence assignment",
        "no electron-transfer conclusion",
        "no S-scheme mechanism conclusion",
    ),
    reference_policy_notes=(
        "Non-in-situ XPS must use a non-in-situ exemplar only.",
        "Saved Origin format assets are copied before Origin opens them.",
        "Panel grouping information is metadata for review, not a valence or mechanism conclusion.",
    ),
)
