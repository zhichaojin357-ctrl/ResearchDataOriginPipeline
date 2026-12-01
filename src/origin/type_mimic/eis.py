from __future__ import annotations

from src.origin.type_mimic.common import TypeMimicSpec


SPEC = TypeMimicSpec(
    product_key="EIS",
    output_slug="EIS_BOBC_exemplar_draft",
    forbidden_claims_avoided=(
        "no equivalent-circuit conclusion",
        "no resistance or mechanism interpretation",
    ),
    reference_policy_notes=(
        "Saved Origin format asset is used only as a visual exemplar.",
        "Nyquist or Bode interpretation is not generated.",
    ),
)
