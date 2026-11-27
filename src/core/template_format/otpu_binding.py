from __future__ import annotations

from pathlib import Path
from src.core.template_inputs import current_template_inputs
from src.core.template_numeric import _paired_numeric_row_bounds
from src.core.template_product_common import ProductContext
from src.core.template_format.bindings.common import (
    _strict_adaptive_source_validation,
    _binding_failure,
    _schema_matches,
    _bi4f_title_failure,
    _validate_exact_paired_headers_and_rows,
    _build_paired_xy_ranges,
    _load_verified_contract,
    _sorted_contract_plots,
    _validate_layer1_sequential_plots,
    _validated_unique_legend_entries,
    _check_unpaired_xy_rows,
    _parse_single_sheet_plot_references,
)
from src.core.template_format.bindings.xps import (
    _prepare_verified_xps_in_situ_otpu_binding,
    _prepare_verified_xps_non_in_situ_otpu_binding,
)
from src.core.template_format.bindings.bet import (
    _prepare_verified_bet_otpu_binding,
)
from src.core.template_format.bindings.eis import (
    _prepare_verified_eis_otpu_binding,
)
from src.core.template_format.bindings.epr import (
    _prepare_verified_epr_otpu_binding,
)
from src.core.template_format.bindings.pl import (
    _prepare_verified_pl_otpu_binding,
)
from src.core.template_format.bindings.raman import (
    _prepare_verified_raman_otpu_binding,
)
from src.core.template_format.bindings.mott import (
    _prepare_verified_mott_otpu_binding,
)
from src.core.template_format.bindings.photocurrent import (
    _prepare_verified_photocurrent_otpu_binding,
)
from src.core.template_format.bindings.ftir import (
    _prepare_verified_ftir_otpu_binding,
)
from src.core.template_format.bindings.uvvis import (
    _prepare_verified_uvvis_otpu_binding,
)


def _prepare_verified_otpu_binding(
    product: ProductContext,
    headers: list[str],
    rows: list[list[object]],
    *,
    contract_path: str | Path | None = None,
) -> dict[str, object]:
    cache = current_template_inputs()
    cache_key = (id(product), str(contract_path or ""))
    if cache is not None and cache_key in cache.bindings:
        return cache.bindings[cache_key]
    preparers = {
        "BET": _prepare_verified_bet_otpu_binding,
        "EIS": _prepare_verified_eis_otpu_binding,
        "EPR": _prepare_verified_epr_otpu_binding,
        "Raman": _prepare_verified_raman_otpu_binding,
        "PL": _prepare_verified_pl_otpu_binding,
        "photocurrent": _prepare_verified_photocurrent_otpu_binding,
        "FTIR": _prepare_verified_ftir_otpu_binding,
        "Mott-Schottky": _prepare_verified_mott_otpu_binding,
        "UV-vis DRS": _prepare_verified_uvvis_otpu_binding,
        "Tauc": _prepare_verified_uvvis_otpu_binding,
        "XPS_in_situ": _prepare_verified_xps_in_situ_otpu_binding,
        "XPS_non_in_situ": _prepare_verified_xps_non_in_situ_otpu_binding,
    }
    prepare = preparers.get(product.product_key)
    if prepare is None:
        return {
            "ok": False,
            "message": (
                f"Verified OTPU runtime dispatch is not implemented for {product.product_key}."
            ),
        }
    result = prepare(
        product,
        headers,
        rows,
        contract_path=contract_path,
    )
    if cache is not None:
        cache.bindings[cache_key] = result
    return result
