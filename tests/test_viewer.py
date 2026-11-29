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


def test_draw_boxes_frames_the_box_and_highlights_in_red() -> None:
    white = Image.new("RGB", (200, 100), "white")
    plain = viewer.draw_boxes(white, [viewer.Box([20, 20, 60, 40], (22, 163, 74))], scale=1.0)
    assert plain.getpixel((17, 30)) != (255, 255, 255)  # frame drawn 3 px outside the box
    assert plain.getpixel((150, 80)) == (255, 255, 255)
    marked = viewer.draw_boxes(white, [viewer.Box([20, 20, 60, 40], (0, 0, 0), True)], scale=1.0)
    red, green, blue = marked.getpixel((17, 30))
    assert red > 150 and green < 120 and blue < 120
    assert white.getpixel((17, 30)) == (255, 255, 255)  # the input image is left unchanged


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
