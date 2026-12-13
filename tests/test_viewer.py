import json
from pathlib import Path

from PIL import Image

from esg import viewer


def test_render_page_matches_the_page_size_at_the_given_scale(make_pdf) -> None:
    pdf = make_pdf("r.pdf", ["first page", "second page"])
    assert viewer.page_count(pdf) == 2
    image = viewer.render_page(pdf, 2, scale=2.0)
    width, height = image.size  # fpdf2's default A4 page is 595.3 x 841.9 pt
    assert abs(width - 2 * 595.3) <= 2 and abs(height - 2 * 841.9) <= 2


def test_draw_highlights_tints_the_box_and_marks_the_selection_in_red() -> None:
    white = Image.new("RGB", (200, 100), "white")
    tinted = viewer.draw_highlights(white, [viewer.Box([20, 20, 60, 40], "table")], scale=1.0)
    red, green, blue = tinted.getpixel((40, 30))
    assert green > red and green > blue and min(red, blue) > 150  # light, translucent green
    assert tinted.getpixel((150, 80)) == (255, 255, 255)
    marked = viewer.draw_highlights(white, [viewer.Box([20, 20, 60, 40], "table", True)], 1.0)
    red, green, blue = marked.getpixel((17, 30))  # the frame, 3 pt outside the box
    assert red > 150 and green < 120 and blue < 120
    assert white.getpixel((40, 30)) == (255, 255, 255)  # the input image is left unchanged


def test_element_at_picks_the_smallest_box_under_the_point() -> None:
    figure = {"element_id": "fig", "boxes": [{"page": 3, "bbox": [40, 100, 500, 400]}]}
    label = {"element_id": "txt", "boxes": [{"page": 3, "bbox": [60, 380, 90, 390]}]}
    assert viewer.element_at([figure, label], 3, 70, 385)["element_id"] == "txt"
    assert viewer.element_at([figure, label], 3, 300, 200)["element_id"] == "fig"
    assert viewer.element_at([figure, label], 3, 700, 500) is None
    assert viewer.element_at([figure, label], 2, 70, 385) is None  # other page


def test_display_text_drops_markdown_marks() -> None:
    table = {"type": "table", "text": "| a |", "title": None, "section_path": ["Climate"]}
    assert viewer.display_text(table | {"n_rows": 18, "n_cols": 5}) == "Table: Climate (18 × 5)"
    assert viewer.display_text({"type": "section_header", "text": "## Water"}) == "Water"
    assert viewer.display_text({"type": "list_item", "text": "- Solar"}) == "Solar"
    assert viewer.display_text({"type": "list_item", "text": "2. Wind"}) == "Wind"
    assert viewer.display_text({"type": "text", "text": "12,952 t"}) == "12,952 t"


def test_table_rows_fill_spanning_cells_and_skip_dropped_rows() -> None:
    cells = [  # row 0 was dropped by the clean stage, so it has no cells
        {"row": 1, "col": 0, "col_span": 2, "text": "GHG Emissions (MT CO2e)"},
        {"row": 2, "col": 0, "text": "Scope 1"},
        {"row": 2, "col": 1, "text": "12,952 1"},
    ]
    assert viewer.table_rows(cells) == [
        ["GHG Emissions (MT CO2e)", "GHG Emissions (MT CO2e)"],
        ["Scope 1", "12,952 1"],
    ]


def test_reads_the_clean_outputs(tmp_path: Path) -> None:
    (tmp_path / "a.jsonl").write_text(json.dumps({"type": "text"}) + "\n", encoding="utf-8")
    (tmp_path / "a.figures.jsonl").write_text("", encoding="utf-8")
    (tmp_path / "b.jsonl").write_text("", encoding="utf-8")
    assert viewer.available_docs(tmp_path) == ["a", "b"]
    assert viewer.read_clean("a", tmp_path) == ([{"type": "text"}], [])
    assert viewer.read_clean("b", tmp_path) == ([], [])  # no figures file


def test_pages_are_rendered_one_at_a_time_across_threads(make_pdf) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from esg.pdf_lock import PDFIUM

    pdf = make_pdf("t.pdf", ["a page"])
    held = []
    real = viewer.pdfium.PdfDocument

    def opened(path):
        held.append(PDFIUM.locked())  # pdfium is not thread-safe: every call holds the lock
        return real(path)

    viewer.pdfium.PdfDocument = opened  # type: ignore[assignment]
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            sizes = list(pool.map(lambda _: viewer.render_page(pdf, 1, 1.0).size, range(16)))
    finally:
        viewer.pdfium.PdfDocument = real
    assert len(set(sizes)) == 1 and len(held) == 16 and all(held)
