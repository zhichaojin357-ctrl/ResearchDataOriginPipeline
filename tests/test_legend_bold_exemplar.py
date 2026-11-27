from __future__ import annotations

from src.core.template_builder.helpers import _legend_bold_matches_exemplar

BET_EXEMPLAR = "\n".join(
    [
        r"\l(1)\b( %(1))",
        r"\l(2)\b( %(2))",
        r"\l(3) %(3)",
        r"\l(4) %(4)",
        r"\l(5) %(5)",
        r"\l(6) %(6)",
    ]
)
ALL_BOLD_PRODUCT = "\n".join(rf"\l({n})\b( Sample {n})" for n in range(1, 7))


def test_unresolved_exemplar_links_do_not_decide_boldness() -> None:
    # The reviewed BET legend: rows 1-2 bold in the legend text, rows 3-6
    # take their (bold) markup from column labels the snapshot did not read.
    exemplar = {"legend.text$": BET_EXEMPLAR}
    product = {"legend.text$": BET_EXEMPLAR, "legend.linked_text$": ALL_BOLD_PRODUCT}
    assert _legend_bold_matches_exemplar({}, exemplar, {}, product)


def test_plain_product_still_fails_against_a_bold_exemplar() -> None:
    exemplar = {"legend.text$": BET_EXEMPLAR}
    plain = "\n".join(rf"\l({n}) Sample {n}" for n in range(1, 7))
    assert not _legend_bold_matches_exemplar({}, exemplar, {}, {"legend.text$": plain, "legend.linked_text$": plain})


def test_explicitly_plain_exemplar_requires_a_plain_product() -> None:
    exemplar = {"legend.text$": r"\l(1) BOBC" + "\n" + r"\l(2) CWO"}
    assert _legend_bold_matches_exemplar({}, exemplar, {}, {"legend.text$": r"\l(1) A" + "\n" + r"\l(2) B"})
    assert not _legend_bold_matches_exemplar({}, exemplar, {}, {"legend.text$": ALL_BOLD_PRODUCT})


def test_fully_bold_exemplar_matches_linked_bold_product() -> None:
    exemplar = {"legend.text$": r"\l(1)\b( BOBC)" + "\n" + r"\l(2)\b( CWO)"}
    product = {"legend.text$": r"\l(1) %(1)" + "\n" + r"\l(2) %(2)", "legend.linked_text$": ALL_BOLD_PRODUCT}
    assert _legend_bold_matches_exemplar({}, exemplar, {}, product)
