# Scripts

Operational helper scripts are kept here. Formal processing entrypoints remain `run.py` and `src/cli.py`; scripts are only supporting tools for Origin integration, validation, or format verification.

Organize scripts by function first and data type second. Use `scripts/data_types/<data_type>/` only for scripts that are strongly bound to one instrument, one data type, or one raw format.

## Contents

- `data_types/`
- `origin/`
- `validation/`

Current classified helpers:

- `origin/origin_plot_from_template.ps1`: project-local Origin helper used by the formal Origin adapter; imports data by writing neutral workbook cells so OPJU outputs do not inherit source-file paths.
- `origin/native_legend.c`: Origin C helper for linked native legend selection and custom formatting.
- `origin/native_legend_layout.c`: Origin C helper for non-overlapping native legend placement.
- `validation/verify_jeol_epr_decode_against_exports.py`: JEOL EPR decode verification helper kept for traceability.
- `data_types/electrochem/build_chi_workbooks.mjs`: Node/artifact-tool workbook builder for the CHI660E electrochemistry workflow.
- `data_types/hplc_lc/build_openlab_workbook.mjs`: Node/artifact-tool six-sheet Excel workbook builder and renderer for Agilent OpenLab exports.
- `data_types/hplc_lc/plot_hplc_calibration_origin.ps1`: HPLC/LC calibration-curve Origin script using the fixed completed OPJU template.
- `data_types/hplc_lc/validate_agilent_dx_decoder.py`: controlled decoder oracle regression against `rainbow-api`.
- `data_types/hplc_lc/verify_openlab_vendor_reprocessing.py`: JSON-only validation helper for OpenLab Processing Server reprocessing.
- `data_types/hplc_lc/openlab_vendor_bridge/`: bundled OpenLab Processing Server C# bridge (`OpenLabVendorBridge.cs`) and archive/hash helper (`runtime_bundle.py`).
- `data_types/xrd/plot_xrd_no_card_overlay_origin.py`: XRD no-card overlay Origin helper for a reviewed multi-curve CSV and reference OPJU style.

Do not add root-level script entrypoints. Put new helpers under the functional folder that owns them and keep formal data processing in `run.py`/`src/cli.py`.
