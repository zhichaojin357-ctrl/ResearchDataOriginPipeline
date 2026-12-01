"""Per-product policies applied to an adaptive OTH+JSON graph before it is saved.

Each step is the code that used to sit inline in
``export_oth_json._apply_saved_theme_policies_and_legend``; the order of the
Origin calls inside each step is unchanged. Every step returns its policy
records plus a failure payload (``None`` on success), so the caller stops at
the first failed step exactly as before.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from src.core.template_format import axis_ranges
from src.core.template_format import conformance as _conformance_mod
from src.core.template_format import legends_styles
from src.core.template_format import objects_io
from src.core.template_format import otpu_workbook
from src.core.template_format import spectroscopy_policies
from src.core.template_format import xps_policies
from src.core.template_format import xrd_policies
from src.core.template_product_common import ProductContext
from src.origin.operations import quote_labtalk
from src.origin.user_style import ResolvedPlotStyle


Policy = dict[str, object]
Failure = dict[str, object] | None


def _plan_failure(plan: object, message: str, **extra: object) -> dict[str, object]:
    return {"ok": False, "message": message, "template_format_plan": plan.to_dict(), **extra}


def _apply_data_axis_range_with_failure(
    operations: object,
    graph_name: str,
    product: ProductContext,
    plan: object,
    *,
    failure_message: str,
    reference_style_snapshot: dict[str, object] | None = None,
    reference_data_snapshot: dict[str, object] | None = None,
) -> tuple[dict[str, object], dict[str, object] | None]:
    policy = axis_ranges._apply_embedded_snapshot_data_axis_range(
        operations,
        graph_name,
        product,
        reference_style_snapshot=reference_style_snapshot,
        reference_data_snapshot=reference_data_snapshot,
    )
    if not policy.get("applied"):
        return policy, _plan_failure(plan, failure_message, axis_range_policy=policy)
    return policy, None


@dataclass(frozen=True)
class PolicyContext:
    operations: object
    product: ProductContext
    style: ResolvedPlotStyle
    plan: object
    graph_name: str
    rows: list[list[object]]
    plot_pairs: list[tuple[int, int]]
    saved_style_snapshot: dict[str, object] | None
    saved_data_snapshot: dict[str, object] | None

    def failure(self, message: str, **extra: object) -> dict[str, object]:
        return _plan_failure(self.plan, message, **extra)

    def data_axis_range(
        self,
        failure_message: str,
        *,
        with_style_reference: bool = True,
        with_data_reference: bool = False,
    ) -> tuple[Policy, Failure]:
        return _apply_data_axis_range_with_failure(
            self.operations,
            self.graph_name,
            self.product,
            self.plan,
            failure_message=failure_message,
            reference_style_snapshot=self.saved_style_snapshot if with_style_reference else None,
            reference_data_snapshot=self.saved_data_snapshot if with_data_reference else None,
        )


# --- steps before the legend -------------------------------------------------


def apply_adaptive_xrd_axis_and_titles(ctx: PolicyContext) -> tuple[Policy, Failure]:
    data_axis_policy, failure = ctx.data_axis_range("Adaptive XRD current-data axis range restoration failed.")
    if failure is not None:
        return data_axis_policy, failure
    axis_title_result = xrd_policies._position_adaptive_xrd_axis_titles(
        ctx.operations,
        ctx.graph_name,
        ctx.product.x_label,
        ctx.product.y_label,
        ctx.saved_style_snapshot,
        ctx.style,
    )
    if not axis_title_result.get("applied"):
        return data_axis_policy, ctx.failure(
            "Adaptive XRD current axis-title restoration failed.",
            axis_title_policy=axis_title_result,
        )
    data_axis_policy["axis_title_policy"] = axis_title_result
    return data_axis_policy, None


def apply_mott_data_axis_range(
    ctx: PolicyContext,
) -> tuple[Policy, dict[str, object] | None, Failure]:
    """Fit the Mott-Schottky axes to the current data.

    Runs after the reviewed style snapshot and before the guides and legend
    placement, which are positioned against the final axes. Returns the axis
    policy and the style snapshot the guides should be laid out against.
    """
    saved_style_snapshot = ctx.saved_style_snapshot
    data_axis_policy, failure = ctx.data_axis_range("Adaptive Mott-Schottky current-data axis range failed.")
    if failure is not None:
        return data_axis_policy, saved_style_snapshot, failure
    guide_snapshot = saved_style_snapshot
    if data_axis_policy.get("range_changed") and isinstance(saved_style_snapshot, dict):
        layout = dict(saved_style_snapshot.get("layout_values") or {})
        for axis in ("x", "y"):
            layout[f"layer.{axis}.from"] = data_axis_policy[f"{axis}_min"]
            layout[f"layer.{axis}.to"] = data_axis_policy[f"{axis}_max"]
        guide_snapshot = {**saved_style_snapshot, "layout_values": layout}
    return data_axis_policy, guide_snapshot, None


def apply_mott_candidate_guides(
    ctx: PolicyContext,
    guide_snapshot: dict[str, object] | None,
) -> tuple[Policy, Failure]:
    policy = legends_styles._mott_guides_or_omission(
        legends_styles._apply_mott_schottky_candidate_guides(
            ctx.operations,
            ctx.graph_name,
            ctx.product,
            guide_snapshot,
            series_count=len(ctx.plot_pairs),
        )
    )
    if policy.get("applied") or policy.get("guides_omitted"):
        return policy, None
    return policy, ctx.failure(
        "Adaptive Mott-Schottky candidate guide construction failed.",
        mott_schottky_candidate_guides=policy,
    )


# --- per-product legend / annotation policies ---------------------------------
#
# Each takes the current data-axis policy and returns
# (data_axis_policy, legend_policy, failure).

LegendStep = tuple[Policy, Policy, Failure]


def _legend_failure(ctx: PolicyContext, data_axis_policy: Policy, legend_policy: Policy, message: str) -> LegendStep:
    if legend_policy.get("applied"):
        return data_axis_policy, legend_policy, None
    return data_axis_policy, legend_policy, ctx.failure(message, legend_policy=legend_policy)


def _xps_in_situ_legend(ctx: PolicyContext, data_axis_policy: Policy) -> LegendStep:
    legend_policy = xps_policies._apply_adaptive_xps_in_situ_text_policy(
        ctx.operations, ctx.graph_name, ctx.product, ctx.style, ctx.saved_style_snapshot, ctx.saved_data_snapshot,
    )
    return _legend_failure(
        ctx, data_axis_policy, legend_policy, "Adaptive XPS in-situ current annotation/legend policy failed.",
    )


def _xps_non_in_situ_legend(ctx: PolicyContext, data_axis_policy: Policy) -> LegendStep:
    data_axis_policy = axis_ranges._apply_xps_non_in_situ_data_axis_range(
        ctx.operations,
        ctx.graph_name,
        ctx.product,
        reference_style_snapshot=ctx.saved_style_snapshot,
        reference_data_snapshot=ctx.saved_data_snapshot,
    )
    if not data_axis_policy.get("applied"):
        return data_axis_policy, {}, ctx.failure(
            "Adaptive XPS non-in-situ current-data axis range failed.",
            axis_range_policy=data_axis_policy,
        )
    legend_policy = xps_policies._apply_adaptive_xps_non_in_situ_text_policy(
        ctx.operations, ctx.graph_name, ctx.product, ctx.style, ctx.saved_style_snapshot, ctx.saved_data_snapshot,
    )
    if legend_policy.get("applied"):
        # After the range is final: the title is centred under the current axis.
        shown = xps_policies._show_xps_non_in_situ_x_tick_labels(ctx.operations, ctx.graph_name)
        legend_policy = {**legend_policy, "applied": bool(shown["applied"]), "x_tick_labels": shown}
    return _legend_failure(
        ctx, data_axis_policy, legend_policy, "Adaptive XPS non-in-situ current annotation/legend policy failed.",
    )


def _eis_legend(ctx: PolicyContext, data_axis_policy: Policy) -> LegendStep:
    data_axis_policy, failure = ctx.data_axis_range(
        "Adaptive EIS current-data axis range failed.", with_data_reference=True,
    )
    if failure is not None:
        return data_axis_policy, {}, failure
    legend_anchor_policy = objects_io._apply_saved_template_legend_anchor(
        ctx.operations, ctx.graph_name, ctx.saved_style_snapshot,
    )
    if not legend_anchor_policy.get("applied"):
        return data_axis_policy, {}, ctx.failure(
            "Adaptive EIS reviewed legend anchor restoration failed.",
            legend_anchor_policy=legend_anchor_policy,
        )
    current_entries = [str(value).strip() for value in ctx.product.legend_entries if str(value).strip()]
    legend_policy = legends_styles._update_eis_native_legend(
        ctx.operations,
        ctx.graph_name,
        ctx.product,
        ctx.saved_style_snapshot,
        ctx.style,
        visible_plot_indices=tuple(range(1, len(ctx.plot_pairs) + 1)),
        legend_entries=current_entries,
        force_current_visibility=True,
    )
    if not legend_policy.get("applied"):
        return data_axis_policy, legend_policy, ctx.failure(
            "Adaptive EIS current native legend/visibility policy failed.",
            legend_policy=legend_policy,
        )
    legend_policy["anchor_policy"] = legend_anchor_policy
    return data_axis_policy, legend_policy, None


def _epr_legend(ctx: PolicyContext, data_axis_policy: Policy) -> LegendStep:
    data_axis_policy = axis_ranges._apply_adaptive_epr_data_axis_range(
        ctx.operations, ctx.graph_name, ctx.product, reference_style_snapshot=ctx.saved_style_snapshot, style=ctx.style,
    )
    if not data_axis_policy.get("applied"):
        return data_axis_policy, {}, ctx.failure(
            "Adaptive EPR current-data axis range failed.",
            axis_range_policy=data_axis_policy,
        )
    legend_policy = axis_ranges._apply_adaptive_epr_direct_labels(
        ctx.operations, ctx.graph_name, ctx.product, ctx.saved_style_snapshot, ctx.rows, ctx.plot_pairs, data_axis_policy,
    )
    if legend_policy.get("applied"):
        # The reviewed page positions only suit the reference stack offsets;
        # lift each label just above its own trace, as the fixed route does.
        placement = otpu_workbook._place_verified_epr_labels_over_traces(ctx.operations, ctx.graph_name, ctx.product)
        legend_policy = {**legend_policy, "placement": placement}
        if not placement.get("applied"):
            legend_policy = {**legend_policy, "applied": False, "reason": "epr_labels_could_not_be_placed_over_traces"}
        elif placement.get("y_axis_raised"):
            data_axis_policy = {**data_axis_policy, "range_changed": True, "y_max": placement.get("y_max")}
    return _legend_failure(ctx, data_axis_policy, legend_policy, "Adaptive EPR native direct-label policy failed.")


def _ftir_legend(ctx: PolicyContext, data_axis_policy: Policy) -> LegendStep:
    # The FTIR text policy reports its own status; it has never gated the export.
    legend_policy = spectroscopy_policies._apply_adaptive_ftir_oth_json_text_policy(
        ctx.operations, ctx.graph_name, ctx.product, ctx.style, ctx.saved_style_snapshot,
    )
    return data_axis_policy, legend_policy, None


def _bet_legend(ctx: PolicyContext, data_axis_policy: Policy) -> LegendStep:
    data_axis_policy, failure = ctx.data_axis_range(
        "Adaptive BET current-data axis range application failed.", with_data_reference=True,
    )
    if failure is not None:
        return data_axis_policy, {}, failure
    legend_policy = spectroscopy_policies._apply_adaptive_bet_oth_json_text_policy(
        ctx.operations,
        ctx.graph_name,
        ctx.product,
        ctx.style,
        ctx.saved_style_snapshot,
        axis_range_changed=bool(data_axis_policy.get("range_changed")),
    )
    return _legend_failure(ctx, data_axis_policy, legend_policy, "Adaptive BET final axis-title/legend policy failed.")


def _photocurrent_legend(ctx: PolicyContext, data_axis_policy: Policy) -> LegendStep:
    data_axis_policy, failure = ctx.data_axis_range(
        "Adaptive photocurrent current-data axis range application failed.", with_data_reference=True,
    )
    if failure is not None:
        return data_axis_policy, {}, failure
    legend_policy = spectroscopy_policies._apply_adaptive_photocurrent_oth_json_text_policy(
        ctx.operations, ctx.graph_name, ctx.product, ctx.style, ctx.saved_style_snapshot,
    )
    return _legend_failure(
        ctx, data_axis_policy, legend_policy, "Adaptive photocurrent final axis-title/legend policy failed.",
    )


def _pl_legend(ctx: PolicyContext, data_axis_policy: Policy) -> LegendStep:
    data_axis_policy, failure = ctx.data_axis_range(
        "Adaptive PL current-data axis range application failed.", with_data_reference=True,
    )
    if failure is not None:
        return data_axis_policy, {}, failure
    legend_policy = spectroscopy_policies._update_verified_pl_legend(
        ctx.operations, ctx.graph_name, ctx.product.legend_entries,
    )
    return _legend_failure(ctx, data_axis_policy, legend_policy, "Adaptive PL current-sample legend replacement failed.")


def _xrd_legend(ctx: PolicyContext, data_axis_policy: Policy) -> LegendStep:
    legend_policy = xrd_policies._apply_xrd_standard_card_legend_and_label(
        ctx.operations,
        ctx.graph_name,
        ctx.product,
        legends_styles._plain_text_legend_entries(ctx.product),
        ctx.style,
        apply_reference_plot_style=False,
        snapshot=ctx.saved_style_snapshot,
    )
    return _legend_failure(ctx, data_axis_policy, legend_policy, "Adaptive XRD standard-card legend/label policy failed.")


# Products whose adaptive OTH+JSON route finalizes its own legend. Others use
# the dynamic legend (adaptive cardinality, UV-vis) or the cached rich-text
# policies.
def _raman_legend(ctx: PolicyContext, data_axis_policy: Policy) -> LegendStep:
    """Fit Y to the stacked spectra (written at import), then a native legend for every spectrum."""
    try:
        _headers, raw_rows = objects_io._read_processed_csv(ctx.product.processed_data)
    except (OSError, ValueError) as exc:
        return data_axis_policy, {}, ctx.failure(f"Adaptive Raman processed CSV could not be read: {exc}")
    layout = spectroscopy_policies._raman_adaptive_stack_layout(raw_rows, ctx.plot_pairs)
    if not layout.get("applied"):
        return data_axis_policy, {}, ctx.failure("Adaptive Raman stacked axis range failed.", raman_stack_layout=layout)
    y_from, y_to = layout["y_range"]
    ranged = ctx.operations.set_axis_range(ctx.graph_name, y_min=y_from, y_max=y_to)
    centered = ctx.operations.run_labtalk(
        f'win -a "{quote_labtalk(ctx.graph_name)}"; yl.y=(layer.y.from+layer.y.to)/2; yl.attach=1;'
    )
    if not (getattr(ranged, "ok", False) and getattr(centered, "ok", False)):
        return data_axis_policy, {}, ctx.failure("Adaptive Raman stacked axis range failed.", raman_stack_layout=layout)
    data_axis_policy = {
        "applied": True,
        "method": "raman_stacked_bands_current_data",
        "range_changed": True,
        "y_min": y_from,
        "y_max": y_to,
        "raman_stack_layout": layout,
    }
    legend_policy = legends_styles._apply_adaptive_dynamic_legend_policy(
        ctx.operations, ctx.graph_name, ctx.product, ctx.style, ctx.saved_style_snapshot or {},
    )
    return _legend_failure(ctx, data_axis_policy, legend_policy, "Adaptive Raman native legend policy failed.")


ADAPTIVE_LEGEND_POLICIES: dict[str, Callable[[PolicyContext, Policy], LegendStep]] = {
    "XPS_in_situ": _xps_in_situ_legend,
    "XPS_non_in_situ": _xps_non_in_situ_legend,
    "EIS": _eis_legend,
    "EPR": _epr_legend,
    "FTIR": _ftir_legend,
    "BET": _bet_legend,
    "photocurrent": _photocurrent_legend,
    "PL": _pl_legend,
    "Raman": _raman_legend,
    "XRD": _xrd_legend,
}


# --- steps after the legend ---------------------------------------------------


def apply_uvvis_axis_titles_and_guides(ctx: PolicyContext) -> tuple[Policy, Policy, Policy, Failure]:
    """Return (data_axis_policy, axis_title_policy, tauc_guide_policy, failure)."""
    product = ctx.product
    guide_policy: Policy = {"applied": False, "reason": "not_required_for_product"}
    axis_title_policy: Policy = {"applied": False, "reason": "not_required_for_product"}
    data_axis_policy, failure = ctx.data_axis_range(
        f"Adaptive {product.product_key} current-data axis range application failed.",
        with_style_reference=False,
    )
    if failure is not None:
        return data_axis_policy, axis_title_policy, guide_policy, failure
    axis_title_policy = spectroscopy_policies._apply_uvvis_current_axis_titles(
        ctx.operations, ctx.graph_name, product.x_label, product.y_label,
    )
    if not axis_title_policy.get("applied"):
        return data_axis_policy, axis_title_policy, guide_policy, ctx.failure(
            f"Adaptive {product.product_key} current scientific axis titles failed.",
            axis_title_policy=axis_title_policy,
        )
    if product.product_key == "Tauc":
        guide_policy = spectroscopy_policies._remove_tauc_reference_candidate_guides(ctx.operations, ctx.graph_name)
        if not guide_policy.get("applied"):
            return data_axis_policy, axis_title_policy, guide_policy, ctx.failure(
                "Adaptive Tauc old guide cleanup failed.",
                tauc_guide_policy=guide_policy,
            )
    return data_axis_policy, axis_title_policy, guide_policy, None


# --- conformance reference after save/reopen ----------------------------------


def adaptive_conformance_reference(
    product_key: str,
    *,
    selected_oth_json: bool,
    adaptive_eis: bool,
    reference_style_snapshot: dict[str, object],
    saved_data_snapshot: dict[str, object] | None,
    plot_count: int,
    product_style: dict[str, object],
    data_range_changed: bool,
) -> dict[str, object]:
    """Pick the style reference the reopened adaptive graph is compared against.

    Data-driven products compare only the fields their current data cannot
    move; the rest compare against the reviewed reference unchanged.
    """
    if adaptive_eis:
        return _conformance_mod._adaptive_eis_conformance_reference(
            reference_style_snapshot, saved_data_snapshot, plot_count, product_style,
        )
    if selected_oth_json and product_key == "EPR":
        return _conformance_mod._adaptive_epr_conformance_reference(
            reference_style_snapshot, saved_data_snapshot, plot_count, product_style,
        )
    if selected_oth_json and product_key == "Raman":
        return _conformance_mod._adaptive_raman_conformance_reference(
            reference_style_snapshot, saved_data_snapshot, plot_count, product_style,
        )
    if selected_oth_json and product_key == "XRD":
        return xrd_policies._adaptive_xrd_standard_card_conformance_reference(
            reference_style_snapshot, plot_count, product_style,
        )
    if selected_oth_json and product_key == "PL":
        return _conformance_mod._adaptive_pl_conformance_reference(reference_style_snapshot, product_style)
    if selected_oth_json and product_key in {"UV-vis DRS", "Tauc"}:
        return _conformance_mod._verified_otpu_conformance_reference(
            product_key,
            _conformance_mod._adaptive_uvvis_conformance_reference(
                product_key, reference_style_snapshot, saved_data_snapshot, plot_count,
            ),
            product_style,
        )
    if product_key in {"BET", "photocurrent", "UV-vis DRS", "Tauc", "XPS_non_in_situ"}:
        return _conformance_mod._verified_otpu_conformance_reference(
            product_key, reference_style_snapshot, product_style,
        )
    if product_key == "Mott-Schottky":
        reference = _conformance_mod._copy_conformance_fields(
            reference_style_snapshot,
            product_style,
            numeric_fields=(
                _conformance_mod._DATA_DEPENDENT_LAYOUT_FIELDS
                if data_range_changed
                else ("legend.x", "legend.y")
            ),
        )
        # Every current curve is shown, including the reference's hidden
        # slots.  The points are unconnected (connect=0 in the binding
        # contract), so the plot line colour is never drawn and not compared.
        visibility = reference.get("plot_visibility")
        if isinstance(visibility, list) and visibility:
            reference = {**reference, "plot_visibility": [1.0] * len(visibility)}
        if "plot_line_colors" in product_style:
            reference = {**reference, "plot_line_colors": product_style["plot_line_colors"]}
        return reference
    return reference_style_snapshot
