# Project Index

CHI660E mixed electrochemistry: `run.py chi-electrochem --help` calls
`src/core/chi_electrochem.py` and shared Origin operations through
`src/origin/chi_mott.py`. See the explicit raw-impedance batch section in
`docs/method_cards/mott_schottky.md`. MT uses Cs, retains all raw frequencies
and plots available 2000–5000 Hz without fitting. An existing package can be
redrawn with `--replot --with-eis --force`, reusing the established Graph4
PowerShell helper for all MT groups and each measured EIS record.

## Entrypoints

- Explicit EIS fit review: `run.py eis-fit-review --help` uses
  `src/core/eis_fit_review.py`, the maintained Randles-CPE diagnostic fit, and
  `src/origin/eis_fit_review.py`. It preserves all measurements and separates
  measured-domain fits from labeled full-arc extrapolation in native Origin pages.
  Explicit `--compare-models` uses `src/processors/eis_model_comparison.py` for
  one/two relaxation candidate comparison, component R-squared, a declared
  relative-error guard, and held-out diagnostics; it is not the default EIS mode.

- `run.py`: thin launcher for the CLI.
- `src/cli.py`: formal command parser and command dispatch.

## Core Runtime

- `src/core/process.py`: queue and input processing orchestration.
- `src/core/triage.py`: classification, parser probes, and processing decisions.
- `src/core/auto_queue.py`: dry-run AUTO_PROCESS queue builder.
- `src/core/reviewed_queue.py`: user-reviewed queue template and dry-run planner.
- `src/core/origin_batch.py`: manifest-backed Origin batch dry-run/execution planner.
- `src/core/template_format_executor.py`: all-types template-format product command; a thin compatibility facade over `src/core/template_format/`:
  - `dispatch.py` (route selection and command entry), `export_base.py` / `export_otpu.py` / `export_oth_json.py` (the fixed-OTPU and adaptive OTH+JSON export engines; the adaptive per-product axis, guide, legend and conformance-reference steps are in `oth_json_product_policies.py`);
  - `otpu_binding.py` (dispatcher; per-type preparers and shared contract checks in `bindings/`) / `otpu_workbook.py` (verified binding contracts, workbook population, post-plot styling), `conformance.py` (style conformance references);
  - `axis_ranges.py`, `legends_styles.py`, `spectroscopy_policies.py`, `xps_policies.py`, `xrd_policies.py`, `objects_io.py`, `constants.py`.
- `src/core/template_product_builder.py`: template-backed product generation and comparison reports; a thin facade over `src/core/template_builder/` (`runner.py` main loop, `discovery.py`, `plans.py`, `tables*.py` per instrument family, `origin_export.py`, `acceptance.py`, `reports.py`, `models.py`, `helpers.py`).
- `src/core/origin_style_assets.py`: style harvest and replay verification; byte-identical reference-OPJU self-replays are explicitly separated from independent asset validation, and external source OPJU access is confined to these workflows. A thin facade over `src/core/style_assets/` (`replay.py`, `replay_helpers.py`, `data_snapshot.py`, `export.py`, `models.py`).
- Tests patch the defining submodule, not the facade; a patch on a facade name does not reach the code that runs.
- `src/core/template_product_common.py`: shared OPJU-backed product data structures and table helpers.
- `src/core/remaining_template_products.py`: remaining non-XPS/XRD template-product helpers with manual-review boundaries.
- `src/core/xps_heterojunction.py`: maintained stacked XPS product workflow with candidate-only peak labels and transactional Origin artifacts.
- `src/core/xrd_overlay.py`: XRD overlay workflow.
- `src/core/xrd_no_card_overlay.py`: no-card XRD overlay workflow.
- `src/core/xrd_analysis.py`: direct single-file, data-only XRD processing and Jade candidate-match orchestration.
- `src/core/xrd_jade.py`: memory-mapped Jade J7 XID/SID/RID reader, candidate peak matching, and bounded Top-K full-library screening.
- `src/core/epr_jeol.py`: verified JEOL `cAcqu` decoder, data-only XLSX/metadata export, hash validation, and package transaction.
- `src/core/epr_overlay.py`: verified EPR condition overlays, explicit output-root routing, package transaction, and optional Origin export.
- `src/core/staged_publish.py`: the staged commit/rollback transaction shared by the JEOL EPR and EPR overlay packages.
- `src/core/hplc_openlab.py`: Agilent OpenLab `.rslt/.dx/.rx` raw-data decode and verified Excel export workflow (orchestration, extraction and the package commit); `src/core/hplc_analysis.py`: injection analysis pipeline. Their helpers live in `src/core/hplc/` (`sample_names.py`, `peak_matching.py`, `repeats.py`, `report_rows.py`, `openlab_xml.py`, `openlab_workbook.py`, `openlab_publish.py`).
- `src/core/origin_governance.py`: Origin plotting governance and journal-ready report generation.
- `src/core/readiness.py`: project readiness checks.
- `src/core/validate.py`: configuration, dependency, output, safety, and Origin contract validation.

## Data Processing

- UV-vis DRS: `template-format-products --only-type "UV-vis DRS" --asset-only`
  processes explicitly paired spectra; `--with-origin` adds the adaptive
  reference-style OPJU/TIF/PNG product. See `examples/ll_drs_pairing.json` and
  `docs/method_cards/uvvis_drs.md` for the Hitachi U-3900 multi-sample workflow.
  `--uvvis-bundle` with the two-type alias combines the DRS/Tauc pages in one
  OPJU; `src/core/uvvis_bundle.py` fits explicitly configured current-data
  intervals and preserves the two complete datasets during project append.

- `run.py gc-calibration`: explicit selected GC standard worksheet, data-only by default; `--with-origin` writes one OPJU containing one graph per analyte.
- `src/core/gc_calibration.py`: horizontal exported GC standard blocks, shared regression candidates, provenance and isolated Origin export.

- `src/processors/`: supported data processors and shared table readers.
- `src/adapters/`: optional package adapters used only when reliable and available.
- `config/processor_registry.yaml`: supported and scan-only data-type registry.
- `config/plot_style.yaml`: Origin plotting style contract.
- `config/default.yaml`: default paths and runtime configuration.

## Origin

- `src/origin/adapter.py`: Origin job construction and plot policy integration.
- `src/origin/operations.py`: Origin process ownership and sessions (`connect_origin`, `shared_origin_session`, `run_origin_jobs`, `ExternalOriginLaunch`, `run_origin_helper_process`) and the `OriginOperations` class, whose COM operations live in `src/origin/ops_mixins/` (`project_io.py`, `plotting.py`, `styling.py`, `graph_objects.py`, `common.py`); native legend placement is in `src/origin/legend_layout.py`.
- `src/origin/style_registry.py`: schema v1/v2 style-manifest loading, project-local asset resolution, and SHA-256 integrity validation.
- `scripts/origin/origin_plot_from_template.ps1`: project-local helper used by formal Origin automation.

## Documentation Kept In Runtime

- `docs/CODEBASE_AUDIT_2026-07-31.md`
- `docs/REAL_DATA_INTAKE_GUIDE.md`
- `docs/REAL_DATA_COMPATIBILITY_MATRIX.md`
- `docs/DATA_TYPE_ACCEPTANCE_MATRIX_FINAL.md`
- `docs/HPLC_LC_ACCEPTANCE_CRITERIA.md`
- `docs/ORIGIN_STYLE_ASSETS.md`
- `docs/TEMPLATE_FORMAT_PRODUCTS.md`
- `docs/TEMPLATE_VISUAL_ACCEPTANCE_CONTRACT.md`
- `docs/USER_PLOT_STYLE_OVERRIDE_GUIDE.md`
- `docs/method_cards/`
- `docs/data_format_notes/`
- `docs/reuse_audit/`
- `docs/indexes/scripts_index.md`

## Script Set

- `scripts/reports/regenerate_manual_review_filtered.py`
- `scripts/origin/origin_plot_from_template.ps1`
- `scripts/data_types/hplc_lc/plot_hplc_calibration_origin.ps1` (fixed-data calibration regression/rebuild helper, not a generic HPLC entrypoint)
- `scripts/data_types/hplc_lc/build_openlab_workbook.mjs`
- `scripts/data_types/hplc_lc/openlab_vendor_bridge/` (project bridge source plus the controlled runtime-bundle builder/verifier)
- `scripts/data_types/hplc_lc/verify_openlab_vendor_reprocessing.py` (JSON-only original-algorithm feasibility/equivalence check; no Excel or plot)
- `scripts/data_types/xrd/plot_xrd_no_card_overlay_origin.py`
- `scripts/validation/verify_jeol_epr_decode_against_exports.py`

Scripts are helpers or explicitly scoped regression tools only. New generic production behavior belongs in `src` and must be reachable from `run.py`.
