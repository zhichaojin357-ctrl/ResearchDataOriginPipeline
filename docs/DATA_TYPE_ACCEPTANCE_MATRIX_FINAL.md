# Data-Type Acceptance Matrix Final

Date: 2026-06-04

Scope: final planning matrix for MEGA convergence. This matrix does not assert that visual acceptance has been completed.

| Data type / workflow | Needs Origin? | Needs real data? | Needs visual acceptance? | Automatic scientific conclusions forbidden? | Recommended first small batch |
|---|---|---|---|---|---|
| HPLC/LC exported data | No for preflight; yes for final Origin figures if requested | Yes for actual processing; no for schema review | Yes for final chromatogram/plot acceptance | Yes, product identity and quantification claims require manual support | Read-only registry/method/schema review |
| HPLC/LC OpenLab raw data | No; the maintained workflow is raw data to Excel only | Yes | Yes for workbook sheet/layout verification; no scientific plot is produced | Yes, vendor peaks are not chemical identities and no conversion/selectivity/yield is inferred | One result set, then the requested acquisition-date range |
| BET | Yes for OPJU/TIF regeneration; no for checklist | Existing data only with explicit approval | Yes | Yes, surface-area interpretation and pore model claims are not generated automatically | BET visual acceptance checklist from OPJU exemplar notes |
| Raman | Yes for OPJU warning fix | Existing data only with explicit approval | Yes | Yes, phase/defect/chemical-state claims are not generated automatically | Warning delta review |
| EIS | Yes for final OPJU/TIF | Existing data only with explicit approval | Yes | Yes, equivalent-circuit and charge-transfer claims are not generated automatically | Plot contract review |
| XRD | Yes for final OPJU/TIF | Existing data only with explicit approval | Yes | Local Jade/PDF phase matching is allowed with card IDs, matched peaks, alternatives, and confidence; planes, purity, quantitative fractions, crystallinity, and mechanism claims require additional evidence | Exemplar evidence-gap review |
| XPS | Yes for OPJU/TIF/PDF/PNG validation | Existing fitted/real data only with explicit approval | Yes | Yes, valence, electronic transfer, S-scheme, and heterojunction claims are not generated automatically | Origin/visual blocker planning |
| Mott-Schottky | Yes for final OPJU/TIF | Existing data only with explicit approval | Yes | Yes, CB/VB and carrier-density claims are not generated automatically | Plot/axis contract review |
| UV-vis DRS / Tauc | Yes for final OPJU/TIF | Existing data only with explicit approval | Yes | Yes, bandgap/CB/VB interpretation is not generated automatically | Tauc boundary and plot contract review |
| PL | Yes for final OPJU/TIF | Existing data only with explicit approval | Yes | Yes, recombination mechanism claims are not generated automatically | Plot-only contract review |
| Photocurrent | Yes for final OPJU/TIF | Existing data only with explicit approval | Yes | Yes, carrier separation claims are not generated automatically | Microamp plot contract review |
| FTIR | Yes for final OPJU/TIF | Existing data only with explicit approval | Yes | Yes, functional-group assignment claims are not generated automatically | Plot contract review |

## Global Acceptance Rule

An output is not manuscript-ready until:

1. the data source is approved for the specific goal;
2. the processing path uses formal project entry points;
3. generated artifacts are reviewed under an explicit artifact/Origin goal;
4. visual acceptance is recorded;
5. scientific claims remain manual or explicitly evidence-backed.

## Current MEGA Boundary

This MEGA goal completed policy/documentation convergence and targeted tests. It did not complete any data-type visual acceptance.
