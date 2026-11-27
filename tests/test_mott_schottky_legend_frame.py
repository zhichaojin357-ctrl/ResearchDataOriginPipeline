from __future__ import annotations

from src.core.template_builder.acceptance import _saved_style_asset_exemplar_readback
from src.core.template_builder.helpers import (
    _legend_frame_effectively_invisible,
    _legend_frame_matches_exemplar,
)

LEGEND_FRAME_FIELDS = (
    "legend.background",
    "legend.border",
    "legend.frame",
    "legend.fill",
    "legend.fillColor",
    "legend.borderColor",
    "legend.lineWidth",
)


def _mott_exemplar_legend_numeric() -> dict[str, object]:
    return {
        "legend.background": 1.0,
        "legend.border": 0.0,
        "legend.frame": 0.0,
        "legend.fill": 0.0,
        "legend.fillColor": -4.0,
        "legend.borderColor": 18.0,
        "legend.lineWidth": 0.83,
    }


def _frameless_product_legend_numeric() -> dict[str, object]:
    return {
        "legend.background": 0.0,
        "legend.border": 0.0,
        "legend.frame": 0.0,
        "legend.fill": 0.0,
        "legend.fillColor": -4.0,
        "legend.borderColor": 4294967292.0,
        "legend.lineWidth": 0.0,
    }


def test_white_border_transparent_line_box_matches_frameless_product() -> None:
    exemplar = _mott_exemplar_legend_numeric()
    product = _frameless_product_legend_numeric()

    assert _legend_frame_effectively_invisible(exemplar) is True
    assert _legend_frame_effectively_invisible(product) is True
    assert _legend_frame_matches_exemplar(exemplar, product, LEGEND_FRAME_FIELDS) is True

    acceptance = _saved_style_asset_exemplar_readback(
        {"audit_numeric_values": exemplar},
        {"audit_numeric_values": product},
    )
    assert acceptance["legend_frame_matches_exemplar"] is True

    blocked_acceptance = _saved_style_asset_exemplar_readback(
        {"audit_numeric_values": dict(exemplar, **{"legend.borderColor": 1.0})},
        {"audit_numeric_values": product},
    )
    assert blocked_acceptance["legend_frame_matches_exemplar"] is False


def test_visible_border_fill_or_shadow_in_exemplar_still_blocks_mismatch() -> None:
    product = _frameless_product_legend_numeric()

    visible_black_border = dict(_mott_exemplar_legend_numeric(), **{"legend.borderColor": 1.0})
    assert _legend_frame_effectively_invisible(visible_black_border) is False
    assert _legend_frame_matches_exemplar(visible_black_border, product, LEGEND_FRAME_FIELDS) is False

    shadow_box = dict(_mott_exemplar_legend_numeric(), **{"legend.background": 2.0})
    assert _legend_frame_effectively_invisible(shadow_box) is False
    assert _legend_frame_matches_exemplar(shadow_box, product, LEGEND_FRAME_FIELDS) is False

    opaque_fill = dict(_mott_exemplar_legend_numeric(), **{"legend.fillColor": 1.0})
    assert _legend_frame_effectively_invisible(opaque_fill) is False
    assert _legend_frame_matches_exemplar(opaque_fill, product, LEGEND_FRAME_FIELDS) is False

    bare_background_flag = {"legend.background": 1.0}
    assert _legend_frame_effectively_invisible(bare_background_flag) is False
    assert _legend_frame_matches_exemplar(bare_background_flag, product, LEGEND_FRAME_FIELDS) is False


def test_product_with_visible_frame_still_fails_against_white_border_exemplar() -> None:
    exemplar = _mott_exemplar_legend_numeric()
    framed_product = dict(
        _frameless_product_legend_numeric(),
        **{
            "legend.background": 1.0,
            "legend.borderColor": 1.0,
            "legend.lineWidth": 1.0,
        },
    )
    assert _legend_frame_effectively_invisible(framed_product) is False
    assert _legend_frame_matches_exemplar(exemplar, framed_product, LEGEND_FRAME_FIELDS) is False
