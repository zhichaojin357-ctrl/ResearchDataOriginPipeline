from types import SimpleNamespace

from src.core.template_format import export_oth_json, objects_io


class _Operations:
    def new_project(self):
        return SimpleNamespace(ok=True)

    def import_csv_to_worksheet(self, path, *, book_name):
        return SimpleNamespace(ok=True, payload={"book_name": book_name})


def test_adaptive_bet_plots_stop_at_each_sample_last_finite_row(tmp_path, monkeypatch):
    # The third sample has two points fewer; its plots must not cover the blank tail rows.
    rows = [
        [0.1, 1.0, 0.1, 2.0],
        [0.2, 1.5, 0.2, 2.5],
        [0.3, 2.0, "", ""],
        [0.4, 2.5, "", ""],
    ]
    headers = ["a_p", "a_q", "b_p", "b_q"]
    monkeypatch.setattr(objects_io, "_processed_csv_plot_pairs", lambda _product, _headers: [(1, 2), (3, 4)])
    product = SimpleNamespace(product_key="BET", processed_data=tmp_path / "bet.csv", slug="bet")

    sources, failure = export_oth_json._prepare_saved_theme_sources(
        _Operations(), product, SimpleNamespace(), headers, rows, selected_oth_json=True,
    )

    assert failure is None
    assert [(s["row_from"], s["row_to"]) for s in sources["origin_plot_sources"]] == [(1, 4), (1, 2)]
