# Method Card: EIS

## Common File Formats
- `.csv`, `.txt`, `.xlsx`, `.xls`, `.dat`
- Exported impedance tables with frequency and complex impedance columns.

## Automatic Recognition Signals
- Folder/name keywords: `阻抗EIS`, `EIS`, `impedance`, `Nyquist`, `Bode`.
- Header keywords: `frequency`, `freq`, `Hz`, `Re(Z)`, `Zre`, `Im(Z)`, `Zim`, `-Im(Z)`, `|Z|`, `phase`.
- Numeric pattern: frequency sweep plus real/imaginary impedance values.

## Basic Processing Flow
1. Read exported impedance table.
2. Detect frequency, real impedance, imaginary impedance, magnitude, and phase columns.
3. Require explicit impedance units (`ohm/Ω`, `kOhm/kΩ`, `MOhm/MΩ`, or `mOhm/mΩ`) before emitting normalized Ohm columns.
4. Convert frequency and phase only from explicit units (`Hz` families or `rad/s`; `deg` or `rad`). Unknown optional units are omitted and derived where scientifically valid.
5. Convert sign convention for Nyquist plotting only when the column meaning is explicit: preserve signed `-Im(Z)` values; negate signed raw `Im(Z)` values; resolve a bare vendor `Z''`/`Z"` header only when an explicit-unit phase column gives a clear consistency result, otherwise require manual review. Never use an absolute-value shortcut.
6. Retain parsed measured points in source order; do not automatically choose a semicircle branch or fitting interval.
7. Generate Nyquist and Bode-ready data where columns are available. If magnitude or phase is absent or has an unknown unit, derive it from the converted measured impedance components and record that provenance.
8. Mark equivalent-circuit fitting as `status=not_run`, `reason=blocked_by_policy`.
9. Plot in Origin.
10. Save `.opju`, 600 dpi `.tif`, processed CSV, and `metadata.json`.

## Automatic Calculations Allowed
- Nyquist coordinates: `-Im(Z)` versus `Re(Z)`.
- Bode magnitude/phase plotting.
- High-frequency intercept candidate when clearly detectable.
- No automatic equivalent-circuit fitting in the current automated pipeline.
- `draft_fit_eis_randles_cpe` remains an explicit diagnostic API for separately approved manual-review work; the formal default processor does not call it.

### Explicitly requested fit review

`run.py eis-fit-review --metadata <selected-package/metadata/metadata.json>
--output-root <new-output-root> --with-origin` reuses that diagnostic API for
an explicitly requested review. Repeat `--metadata` for independent projects.
It fits all signed measured points, without automatic cleaning or branch selection,
and writes parameter, residual, measured-frequency prediction and full-model tables.
This explicitly requested review delivers an editable OPJU and PNG figures only;
it does not additionally export PDF, SVG or TIFF. Numerical CSV outputs remain.
`MeasuredFit` retains the original viewing range; `ArcModel` displays the complete
depressed arc. Native symbols represent measurements, solid lines represent model
predictions within the measured frequency range, and dashed lines represent model
extrapolation. A missing measured apex and an Rct search-bound hit are recorded as
limitations; extrapolated intercepts are not measured values or final Rct evidence.
Source projects are never edited by this command. `--with-origin` is optional;
without it the command produces numerical review outputs only. Existing ordinary
EIS processing continues to skip fitting by default.
When a reviewed result replaces a selected project, `fit_source_opju` and
`fit_source_graph` may point to the preserved pre-fit project for reproducible
reruns; the measured rows must still agree with the original source exports.

For an explicit request to improve fitting quality, `--compare-models` compares
one/two positive R-CPE relaxation branches, with and without lead inductance.
Log-parameter multistart fits precede constrained optimization of the mean real
and imaginary R-squared. The all-frequency complex relative-RMSE guard is 5% for
this review mode (a declared selection choice, not a universal EIS standard).
Near ties within 1e-6 prefer fewer parameters. The workflow exports both component
R-squared values, relative residual errors, all candidate scores, and an
interleaved five-fold held-out diagnostic; the final fit still uses every point.
This explicit candidate comparison does not assign a physical mechanism or
make an unmeasured right-hand arc reliable.

## Recommended Origin Plot Type
- Nyquist scatter-line plot.
- Bode line plot: `|Z|` and phase versus frequency, often log-scaled.

## Manual Checks Required
- Confirm sign convention for imaginary impedance.
- Confirm frequency, impedance, and phase units plus any log scaling.
- Confirm electrode area and electrolyte conditions.
- Confirm equivalent circuit, fitting quality, and Rct interpretation manually.

## Forbidden Claims
- Do not automatically choose an equivalent circuit.
- Do not use Rct as final mechanism proof.
- Do not infer charge-transfer pathway or heterojunction type.

## Required Metadata Fields
- `dataset_id`, `data_type`, `subtype`, `source_files`, `source_hash`
- `processor_name`, `processing_status`, `plot_type`
- `origin_template_used`, `origin_file`, `figure_tif`, `processed_data`
- `manual_check_required`, `manual_check_items`, `forbidden_claims`
- `warnings`, `parameters`, `key_results`, `confidence_level`
- Extra recommended fields: `frequency_unit`, `impedance_unit`, `imaginary_sign_convention`, `plot_panels`

## Current Automated Pipeline Implementation Status
- Supported in the current automated pipeline.
- Implemented processor: `eis_processor`.
- Formal output contains measured Nyquist/Bode-ready columns only; it does not emit fit columns, fit parameters, or fit sidecars.

## Risk Level
- Medium-high. EIS plots are allowed; circuit fitting and mechanistic interpretation are manual.
