from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


TEMPLATE_FORMAT_SCOPE = "template_format_products"


TEMPLATE_FORMAT_COMMAND = "template-format-products"


FINAL_TEMPLATE_STYLE_OVERRIDE = {
    "font_family": "Arial",
    "line_width_pt": 3.0,
    "axis_title_font_size": 36,
    "font_bold": True,
    "legend_no_frame": True,
}


XRD_STANDARD_CARD_SAMPLE_COLOR_SEQUENCE = (16814848, 33518174, 18128807, 16814848)


XRD_STANDARD_CARD_ADAPTIVE_SAMPLE_COLORS = (16814848, 33518174, 18128807, 23709421)


XRD_STANDARD_CARD_ADAPTIVE_CARD_COLOR = 22106449


XRD_STANDARD_CARD_ADAPTIVE_STICK_COLOR = 11


XRD_STANDARD_CARD_STICK_COLOR_EXPR = "color(181,91,0)"


XRD_STANDARD_CARD_STICK_WIDTH = 1500


XRD_STANDARD_CARD_STICK_WIDTH_PT = 3


VERIFIED_GRAPH_TEMPLATE_PRODUCTS = {
    "BET",
    "EIS",
    "EPR",
    "Raman",
    "PL",
    "photocurrent",
    "FTIR",
    "Mott-Schottky",
    "UV-vis DRS",
    "Tauc",
    "XPS_in_situ",
    "XPS_non_in_situ",
}


VERIFIED_FTIR_SERIES_LABELS = ("BiOBr0.5Cl0.5", "CuWO4", "BiCu-10")


VERIFIED_FTIR_RAW_TO_PLOTTED_OFFSETS = (
    0.6992644978783592,
    0.48749646393210766,
    -0.174144271570014,
)


VERIFIED_FTIR_LAST_CURVE_TRANSLATE_ANNOTATIONS = (
    0.69926449787836,
    0.48749646393211,
    -0.62347949080622,
)


VERIFIED_PHOTOCURRENT_DESTINATION_PAIRS = ((9, 10), (13, 14), (17, 18))


VERIFIED_RAMAN_DESTINATION_PAIRS = ((1, 2), (3, 4), (5, 6))


VERIFIED_MOTT_DESTINATION_PAIRS = ((5, 4), (5, 6), (7, 8), (9, 10), (11, 12))


VERIFIED_XPS_IN_SITU_BOOKS = ("Book2", "Book3", "Book4")


VERIFIED_XPS_IN_SITU_DESTINATION_Y_COLUMNS = (2, 3, 5, 4, 5, 5, 6)


VERIFIED_XPS_IN_SITU_ROLE_SUFFIXES = (
    "_measured",
    "_component_1",
    "_component_1_fill_baseline",
    "_component_2",
    "_component_2_fill_baseline",
    "_background",
    "_envelope",
)


VERIFIED_XPS_NON_IN_SITU_ROLE_SUFFIXES = (
    "_component_1_fill_upper",
    "_component_1_fill_baseline",
    "_component_1_line",
    "_component_2_fill_upper",
    "_component_2_fill_baseline",
    "_component_2_line",
    "_measured",
    "_background",
    "_envelope",
)


VERIFIED_XPS_NON_IN_SITU_DESTINATION_Y_COLUMNS = tuple(range(2, 20))


VERIFIED_XPS_NON_IN_SITU_VERTICAL_OFFSETS = (0.0, 1.35)


VERIFIED_PHOTOCURRENT_X_TITLE = "Time (s)"


VERIFIED_BET_X_TITLE = "Relative Pressure (P/Po)"


VERIFIED_BET_Y_TITLE = "Quantity Adsorbed (cm3/g STP)"


TAUC_REFERENCE_GUIDE_OBJECTS = (
    "Line",
    "Line1",
    "Line2",
    "Line3",
    "Line4",
    "Line5",
    "Arrow",
    "Arrow1",
    "Arrow2",
    "Arrow3",
    "Text",
    "Text1",
)


TAUC_REFERENCE_INTERCEPT_LABELS = ("2.28", "2.94")


BET_ADAPTIVE_Y_TITLE_OBJECT = "RDOPBETYL"


# The reviewed Graph5 Y title starts at 391/78. Adaptive numeric tick labels
# are wider than the reference integer labels, so the stable text replacement
# is shifted left just enough to preserve a visible gap without moving the
# page, layer, axes, or changing any font size.
BET_ADAPTIVE_Y_TITLE_LEFT = 300


BET_ADAPTIVE_Y_TITLE_TOP = 78


@dataclass(frozen=True)
class TemplateFormatExecutorOptions:
    pairing_path: Path
    output_root: Path | None = None
    with_origin: bool = False
    timestamp: str | None = None
    f_drive_template_root: Path | None = None
    xps_reference_template_root: Path | None = None
    xps_non_in_situ_template_root: Path | None = None
    user_style_path: Path | None = None
    asset_only: bool = False
    exemplar_driven: bool = False
    compact_output: bool = False
    only_type: str | None = None
    style_replay_report: Path | None = None
    origin_style_mode: str = "auto"
    uvvis_bundle: bool = False
    # Parallel task-owned Origin processes for product export; 0 chooses
    # automatically from the product count (see auto_origin_workers).
    origin_workers: int = 0


class _OriginLifecycleFailure(RuntimeError):
    def __init__(self, payload: dict[str, object]) -> None:
        self.payload = payload
        details: list[str] = []
        if not bool(payload.get("origin_close_ok")):
            close_message = str(payload.get("origin_close_message") or "").strip()
            details.append(f"Origin close failed{': ' + close_message if close_message else ''}")
        cleanup = payload.get("runtime_cleanup")
        if isinstance(cleanup, dict) and not bool(cleanup.get("ok")):
            cleanup_status = str(cleanup.get("status") or "failed")
            cleanup_error = str(cleanup.get("error") or "").strip()
            details.append(
                f"runtime cleanup {cleanup_status}{': ' + cleanup_error if cleanup_error else ''}"
            )
        super().__init__(
            "Origin lifecycle finalization failed; product acceptance is blocked"
            + (": " + "; ".join(details) if details else "")
        )
