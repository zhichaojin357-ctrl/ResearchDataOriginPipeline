# ResearchDataOriginPipeline

Scientific characterization data pipeline for scanning, triage, processing, OriginPro plotting, `.opju` saving, 600 dpi `.tif` export, metadata, and reports.

Formal entrypoints are `run.py` and `src/cli.py`; `python run.py <command> --help` lists every option. Helper scripts under `scripts/` are not replacement processing paths.

## Current Rules

- Raw data is read-only.
- Default output root is the configured sibling folder `../输出`; override it with `config/local.yaml`, `RESEARCH_PIPELINE_OUTPUT_ROOT` (or the compatibility name `RESEARCHDATAORIGINPIPELINE_OUTPUT_ROOT`), or `--output-root`.
- Every successful Origin job must save `.opju`, `.tif`, and a preview image.
- Output labels and Origin-facing workbook metadata must not contain Codex names, full local paths, or comments copied from source files.
- SEM, TEM, NMR, MS, and kinetics/reference folders are scan-only; there is no PPT or kinetics processor.
- Files that triage cannot classify safely are marked `AMBIGUOUS`, listed in `ambiguous_files.md`, and never processed.
- High-risk scientific claims are never generated: no automatic mechanism, valence, radical identity, charge-transfer direction, or XRD phase identity. Fits, peaks, and card matches are candidates only.

## Main Commands

Data processing (no Origin):

```powershell
python run.py process --source <file> --only-type <registry-type> --no-origin
python run.py scan --input <data-root>
python run.py triage --input <data-root> --explain --force-refresh
python run.py process --input <data-root> --from-queue <processing_queue.json> --no-origin
python run.py xrd-analyze --source <exported-xrd-table> --database-dir <jade-xid-sid-rid-dir> --card-query <formula-or-name> --output-root <external-output-root>
python run.py jeol-epr-decode --out <external-output-root> <raw-epr-folder>
python run.py hplc-openlab-export --input <any-folder | one.rslt | one.dx> [--since <YYYY-MM-DD>] --output-root <external-output-root> --node-exe <node.exe> --builder-workdir <dir-with-node_modules>
python run.py chi-electrochem --input-dir <chi-folder> --output-root <external-output-root> --workbook-node <node.exe> --node-modules <dir-with-node_modules>
python run.py gc-calibration --source <workbook> --sheet <sheet> --selection-note <why-these-points> --output-root <external-output-root>
```

`process --source` handles one known data type directly (repeat `--source` for several files of the same type) without scanning a directory. `scan`/`triage`/`--from-queue` are for unknown or mixed folders.

Origin products (add `--with-origin`; without it these commands only prepare data or a dry run):

```powershell
python run.py template-format-products --pairing <pairing-plan.json> --asset-only --with-origin [--user-style <style.yaml>]
python run.py xps-heterojunction-stacked --bobc <files> --cwo <files> --bc <files> --with-origin
python run.py xrd-overlay --bicu-source <f> --bobc-source <f> --cwo-source <f> --cwo-card <card> --with-origin
python run.py xrd-no-card-overlay --input-dir <xrd-folder> --with-origin
python run.py epr-overlay --reference-dir <verified-epr-xlsx-dir> --output-root <external-output-root> --with-origin
python run.py eis-fit-review --metadata <eis-metadata.json> --with-origin [--compare-models]
python run.py chi-electrochem --input-dir <chi-folder> --workbook-node <node.exe> --node-modules <dir-with-node_modules> --with-origin
python run.py chi-electrochem --input-dir <chi-folder> --output-root <external-output-root> --package-name <name> --replot --force [--with-eis]
python run.py gc-calibration --source <workbook> --sheet <sheet> --selection-note <note> --with-origin
```

Style assets and maintenance:

```powershell
python run.py export-origin-style-assets --template-plan <template-plan.json> --with-origin
python run.py origin-style-asset-replay --template-plan <template-plan.json> --output-dir <run-dir> --with-origin
python run.py origin-test
python run.py deps-audit
python run.py validate
```

`--asset-only` builds products from `templates/origin_styles` alone, without reading external OPJU files. `xrd-analyze` needs an instrument-exported table (TXT/CSV/XY/XLSX), not vendor `.raw`.

## Documentation

- Another Windows computer: [docs/ANOTHER_COMPUTER.md](docs/ANOTHER_COMPUTER.md)
- Current status: `docs/CURRENT_STATUS.md`
- Command/module map: `docs/PROJECT_INDEX.md`
- Real data intake: `docs/REAL_DATA_INTAKE_GUIDE.md`
- Compatibility matrix: `docs/REAL_DATA_COMPATIBILITY_MATRIX.md`
- Origin/template requirements: `docs/TEMPLATE_FORMAT_PRODUCTS.md`, `docs/ORIGIN_STYLE_ASSETS.md`
- User plot-style overrides: `docs/USER_PLOT_STYLE_OVERRIDE_GUIDE.md`
- HPLC/LC: `docs/HPLC_LC_ACCEPTANCE_CRITERIA.md`
- Optimization log (2026-11-27 onward): `docs/OPTIMIZATION_20261127.md`
- Method cards: `docs/method_cards/`
