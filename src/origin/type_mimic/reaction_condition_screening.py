from __future__ import annotations

from src.origin.type_mimic.common import TypeMimicSpec


SPEC = TypeMimicSpec(
    product_key="reaction_condition_screening",
    output_slug="reaction_condition_screening_draft",
    forbidden_claims_avoided=(
        "no optimum-condition conclusion",
        "no conversion or selectivity calculation from ambiguous data",
    ),
    reference_policy_notes=(
        "Saved Origin format candidates are bar-chart style exemplars only.",
        "If no clear data table is present, this type is skipped.",
    ),
)
