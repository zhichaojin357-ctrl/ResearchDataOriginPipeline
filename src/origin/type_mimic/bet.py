from __future__ import annotations

from src.origin.type_mimic.common import TypeMimicSpec


SPEC = TypeMimicSpec(
    product_key="BET",
    output_slug="BET_BOBC_exemplar",
    forbidden_claims_avoided=(
        "no pore-structure conclusion",
        "no BET model-validity conclusion",
    ),
    reference_policy_notes=(
        "Saved Origin format asset is used as visual/layout guidance only.",
        "Summary-only BET tables must not be converted into fake single-point isotherms.",
    ),
)
