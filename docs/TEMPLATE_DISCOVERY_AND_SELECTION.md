# Template Discovery and Selection

- Project style root scanned: `templates/origin_styles`
- Selection policy: resolve accepted runtime assets from the current manifest.
- Runtime policy: use the accepted detached `.otpu` route for the reviewed fixed
  structure; use a separately accepted `.oth`+JSON route only when the current
  series cardinality requires adaptation.

| Product | Selected Format Asset | Graph | Status | Reason |
|---|---|---|---|---|
| BET | `templates/origin_styles/graph_templates/BET_verified_20260813.otpu` (fixed); `templates/origin_styles/format_themes/BET.oth` + JSON snapshots (adaptive) | Graph5 | accepted | independently validated fixed-OTPU route plus accepted adaptive OTH+JSON route |
| XPS_in_situ | `templates/origin_styles/graph_templates/XPS_in_situ.otpu` (fixed); `templates/origin_styles/format_themes/XPS_in_situ.oth` + JSON snapshots (adaptive) | Bi_4f | accepted | independently validated fixed-OTPU route plus accepted adaptive OTH+JSON route |
| XPS_non_in_situ | `templates/origin_styles/graph_templates/XPS_non_in_situ.otpu` (fixed); `templates/origin_styles/format_themes/XPS_non_in_situ.oth` + JSON snapshots (adaptive) | XPS_Bi_BOBC_vs_c890fa98 | accepted | independently validated fixed-OTPU route plus accepted adaptive OTH+JSON route |
| XRD | `templates/origin_styles/graph_templates/XRD.otpu` (fixed); `templates/origin_styles/format_themes/XRD.oth` + JSON snapshots (adaptive) | Graph4 | accepted | independently validated fixed-OTPU route plus accepted adaptive OTH+JSON route |
| XRD_no_card | `templates/origin_styles/graph_templates/XRD_no_card.otpu` (fixed) | XRD_26_7_2_no_card_final | accepted | independently validated fixed nine-curve OTPU route; no adaptive OTH+JSON route resolves |
| EPR | `templates/origin_styles/graph_templates/EPR.otpu` (fixed); `templates/origin_styles/format_themes/EPR.oth` + JSON snapshots (adaptive) | EPR0601FULL | accepted | independently validated fixed-OTPU route plus accepted adaptive OTH+JSON route |
| EIS | `templates/origin_styles/graph_templates/EIS.otpu` (fixed); `templates/origin_styles/format_themes/EIS.oth` + JSON snapshots (adaptive) | Graph1 | accepted | independently validated fixed-OTPU route plus accepted adaptive OTH+JSON route |
| Raman | `templates/origin_styles/graph_templates/Raman.otpu` (fixed); `templates/origin_styles/format_themes/Raman.oth` + JSON snapshots (adaptive) | Graph2 | accepted | fixed three-series/two-layer exact replay plus separately validated variable-cardinality Origin-native route |
| UV-vis DRS | `templates/origin_styles/graph_templates/UV_vis_DRS.otpu` (fixed); `templates/origin_styles/format_themes/UV_vis_DRS.oth` + JSON snapshots (adaptive) | Graph1 | accepted | fixed reviewed six-plot replay plus separately validated current-data/cardinality Origin-native route |
| Tauc | `templates/origin_styles/graph_templates/Tauc.otpu` (fixed); `templates/origin_styles/format_themes/Tauc.oth` + JSON snapshots (adaptive) | Graph2 | accepted | fixed reviewed three-plot replay plus separately validated current-data/cardinality Origin-native route with reference-specific guides removed when unsupported |
| PL | `templates/origin_styles/graph_templates/PL.otpu` (fixed); `templates/origin_styles/format_themes/PL.oth` + JSON snapshots (adaptive) | EXJF | accepted | independently validated fixed-OTPU route plus accepted adaptive OTH+JSON route |
| photocurrent | `templates/origin_styles/graph_templates/photocurrent.otpu` (fixed); `templates/origin_styles/format_themes/photocurrent.oth` + JSON snapshots (adaptive) | Graph2 | accepted | independently validated fixed-OTPU route plus accepted adaptive OTH+JSON route |
| FTIR | `templates/origin_styles/graph_templates/FTIR.otpu` (fixed); `templates/origin_styles/format_themes/FTIR.oth` + JSON snapshots (adaptive) | Graph3 | accepted | independently validated fixed-OTPU route plus accepted adaptive OTH+JSON route |
| Mott-Schottky | `templates/origin_styles/graph_templates/Mott_Schottky.otpu` (fixed); `templates/origin_styles/format_themes/Mott_Schottky.oth` + JSON snapshots (adaptive) | Graph2 | accepted | independently validated fixed-OTPU route plus accepted adaptive OTH+JSON route |
