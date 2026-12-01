# Origin Scripts

Origin helper scripts live here when they support formal Origin automation but are not standalone data processors.

Current scripts:

- `origin_plot_from_template.ps1`: project-local Origin helper resolved by `src/core/runtime_paths.py` and used by the formal Origin adapter. Keep this path stable unless tests and configuration are updated together.
- `native_legend.c`: Origin C helper compiled on demand for linked native legend formatting and selection.
- `native_legend_layout.c`: Origin C helper compiled on demand for non-overlapping native legend placement.
