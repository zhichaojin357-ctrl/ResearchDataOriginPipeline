# Real Data Intake Guide

## Rules

- Do not modify, move, delete, or rename raw source data.
- Do not write outputs into source-data folders or external template folders.
- Start with `scan` and `triage`.
- `AMBIGUOUS` items never enter the processing queue.
- Process only the queue items you have checked (`process --from-queue <queue.json>`).
- Keep scan-only entries scan-only until a tested processor exists.

## Recommended Flow

```powershell
python run.py scan --input <data-root>
python run.py triage --input <data-root> --explain --force-refresh
python run.py process --input <data-root> --from-queue <checked-queue.json> --no-origin
```

Only explicitly approved rows should enter processing. Use `--no-origin` first when validating a new queue.

## Ambiguous Files

`AMBIGUOUS` rows are listed in `reports/ambiguous_files.md` and are not processed. They usually indicate one or more of these conditions:

- parser failure or proprietary/binary source format;
- ambiguous folder/header evidence;
- missing required numeric columns;
- high-risk interpretation;
- duplicate or same-data uncertainty.

To process such a file, export a clean numeric table from the instrument software and rerun `triage`.

## Origin Export

Only run Origin export after processed CSV and metadata are verified. Successful exports must create:

- `.opju`
- 600 dpi `.tif`
- preview image
- metadata and report entries

OPJU-facing workbook names/comments should contain data-file names only, not full paths.
