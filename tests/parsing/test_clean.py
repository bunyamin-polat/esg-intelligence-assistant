import pytest
from docling_core.types.doc import (
    BoundingBox,
    ContentLayer,
    CoordOrigin,
    DocItemLabel,
    DoclingDocument,
    PictureClassificationMetaField,
    PictureClassificationPrediction,
    PictureItem,
    PictureMeta,
    ProvenanceItem,
    Size,
    TableCell,
    TableData,
)

from esg.parsing.clean import clean_document, header_band, to_markdown

W, H = 1008.0, 612.0


def prov(page: int, left: float, top: float, right: float, bottom: float) -> ProvenanceItem:
    """A box given in top-left coordinates, stored bottom-left as Docling does for PDFs."""
    bbox = BoundingBox(
        l=left, t=H - top, r=right, b=H - bottom, coord_origin=CoordOrigin.BOTTOMLEFT
    )
    return ProvenanceItem(page_no=page, bbox=bbox, charspan=(0, 1))


def cell(row: int, col: int, text: str, top: float, bottom: float, span: int = 1) -> TableCell:
    left = 40 + 200 * col
    return TableCell(
        text=text,
        start_row_offset_idx=row,
        end_row_offset_idx=row + 1,
        start_col_offset_idx=col,
        end_col_offset_idx=col + span,
        col_span=span,
        bbox=BoundingBox(l=left, t=top, r=left + 160, b=bottom, coord_origin=CoordOrigin.TOPLEFT),
    )


def classify(picture: PictureItem, name: str) -> None:
    prediction = PictureClassificationPrediction(class_name=name, confidence=0.9)
    picture.meta = PictureMeta(
        classification=PictureClassificationMetaField(predictions=[prediction])
    )


def table(doc: DoclingDocument, page: int, cells: list[TableCell], **kwargs) -> None:
    rows = 1 + max(c.start_row_offset_idx for c in cells)
    cols = max(c.end_col_offset_idx for c in cells)
    data = TableData(num_rows=rows, num_cols=cols, table_cells=cells)
    doc.add_table(data=data, prov=prov(page, 35, 24, 974, 170), **kwargs)


def report() -> DoclingDocument:
    """Three pages with the cases found in the pilot report."""
    doc = DoclingDocument(name="r")
    for page in (1, 2, 3):
        doc.add_page(page_no=page, size=Size(width=W, height=H))

    # Page 1: the table of contents, partly detected as an ordinary table.
    table(doc, 1, [cell(0, 0, "Introduction 3", 100, 110)], label=DocItemLabel.DOCUMENT_INDEX)
    table(doc, 1, [cell(0, 0, "10 Responsible Sourcing 18", 120, 130)])

    # Page 2: the navigation menu, a heading, a paragraph, and a table that swallowed the
    # menu (row 0) and the section title (row 1).
    doc.add_text(
        label=DocItemLabel.PAGE_HEADER,
        text="Message From Our CEO",
        prov=prov(2, 400, 26, 470, 44),
        content_layer=ContentLayer.FURNITURE,
    )
    doc.add_heading(text="Societal Impact", prov=prov(2, 40, 60, 300, 75))
    doc.add_text(
        label=DocItemLabel.TEXT, text="Our climate approach.", prov=prov(2, 40, 80, 600, 95)
    )
    table(
        doc,
        2,
        [
            cell(0, 0, "Message From Our CEO", 26, 44),
            cell(0, 1, "Introduction", 26, 44),
            cell(1, 0, "Energy, Efficiency, and Climate", 86, 100, span=2),
            cell(2, 0, "Metric", 110, 119),
            cell(2, 1, "FY25", 110, 119),
            cell(3, 0, "Scope 1", 156, 166),
            cell(3, 1, "12,952 1", 156, 166),
        ],
    )

    # Page 3: a data chart with inner text and a caption, a tiny "table" picture holding a
    # menu fragment, and a signature whose caption names the CEO.
    chart = doc.add_picture(prov=prov(3, 40, 100, 500, 400))
    classify(chart, "bar_chart")
    doc.add_text(label=DocItemLabel.TEXT, text="FY25", prov=prov(3, 60, 380, 90, 390), parent=chart)
    caption = doc.add_text(
        label=DocItemLabel.CAPTION,
        text="Scope 1 emissions by year",
        prov=prov(3, 40, 405, 500, 415),
        parent=chart,
    )
    chart.captions.append(caption.get_ref())

    icon = doc.add_picture(prov=prov(3, 900, 26, 910, 36))
    classify(icon, "table")
    doc.add_text(
        label=DocItemLabel.TEXT, text="and Climate", prov=prov(3, 900, 26, 910, 36), parent=icon
    )

    signature = doc.add_picture(prov=prov(3, 40, 450, 200, 480))
    classify(signature, "signature")
    name = doc.add_text(
        label=DocItemLabel.CAPTION,
        text="Jensen Huang, Founder and CEO, NVIDIA",
        prov=prov(3, 40, 482, 300, 492),
        parent=signature,
    )
    signature.captions.append(name.get_ref())
    return doc


def test_keeps_content_in_reading_order_on_its_original_page() -> None:
    result = clean_document(report(), "r")
    assert [(e["type"], e["page"]) for e in result.elements] == [
        ("section_header", 2),
        ("text", 2),
        ("table", 2),
        ("caption", 3),
        ("figure_text", 3),
        ("caption", 3),
    ]
    text = result.elements[1]
    assert text["bbox"] == [40.0, 80.0, 600.0, 95.0]  # top-left origin
    assert text["page_size"] == [W, H]
    assert text["section_path"] == ["Societal Impact"]


def test_drops_the_menu_swallowed_by_a_table_and_keeps_its_section_title() -> None:
    result = clean_document(report(), "r")
    tbl = next(e for e in result.elements if e["type"] == "table")
    assert tbl["rows_dropped"] == [0]
    assert "Message From Our CEO" not in tbl["text"]
    assert "| Scope 1 | 12,952 1 |" in tbl["text"]  # cell text stays raw; Phase 3 splits notes
    assert tbl["title"] == "Energy, Efficiency, and Climate"
    assert tbl["section_path"] == ["Energy, Efficiency, and Climate"]
    assert {c["row"] for c in tbl["cells"]} == {1, 2, 3}
    assert header_band(report()) == (26.0, 44.0)


def test_long_full_width_first_row_is_not_a_title() -> None:
    doc = DoclingDocument(name="r")
    doc.add_page(page_no=1, size=Size(width=W, height=H))
    merged = "Energy, Efficiency, and Climate Metric FY25 FY24 FY23 Reference Indicator Water (m3)"
    table(doc, 1, [cell(0, 0, merged, 86, 100, span=2), cell(1, 0, "a", 110, 119)])
    tbl = clean_document(doc, "r").elements[0]
    assert tbl["title"] is None
    assert tbl["section_path"] == []


def test_keeps_data_figures_and_every_caption_but_drops_decoration() -> None:
    result = clean_document(report(), "r")
    [figure] = result.figures
    assert (figure["class"], figure["page"], figure["n_texts"]) == ("bar_chart", 3, 1)
    assert figure["caption"] == "Scope 1 emissions by year"
    inner = next(e for e in result.elements if e["type"] == "figure_text")
    assert (inner["text"], inner["figure_id"]) == ("FY25", figure["figure_id"])
    captions = [e["text"] for e in result.elements if e["type"] == "caption"]
    assert "Jensen Huang, Founder and CEO, NVIDIA" in captions  # its picture was dropped
    assert "and Climate" not in [e["text"] for e in result.elements]
    assert result.dropped["page_header_or_footer"] == 1
    assert result.dropped["table_of_contents"] == 2
    assert result.dropped["table_rows_in_navigation_band"] == 1
    assert result.dropped["picture_table"] == 1
    assert result.dropped["picture_signature"] == 1
    assert result.dropped["text_chars_in_dropped_pictures"] == len("and Climate")


def test_keeps_text_set_on_a_large_photo_but_not_on_logos_or_small_pictures() -> None:
    doc = DoclingDocument(name="r")
    doc.add_page(page_no=1, size=Size(width=W, height=H))
    photo = doc.add_picture(prov=prov(1, 40, 100, 600, 400))  # 27 % of the page
    classify(photo, "full_page_image")
    callout = "38% decrease in carbon intensity since 2019"
    doc.add_text(
        label=DocItemLabel.TEXT, text=callout, prov=prov(1, 60, 120, 400, 135), parent=photo
    )
    logo = doc.add_picture(prov=prov(1, 700, 100, 900, 300))  # large, but a logo
    classify(logo, "logo")
    doc.add_text(
        label=DocItemLabel.TEXT, text="NVIDIA", prov=prov(1, 720, 150, 800, 170), parent=logo
    )
    small = doc.add_picture(prov=prov(1, 700, 400, 740, 430))  # 0.2 % of the page
    classify(small, "photograph")
    doc.add_text(
        label=DocItemLabel.TEXT, text="Water", prov=prov(1, 705, 405, 735, 425), parent=small
    )

    result = clean_document(doc, "r")
    [kept] = result.elements
    assert (kept["type"], kept["text"], kept["page"]) == ("picture_text", callout, 1)
    assert (kept["picture_id"], kept["picture_class"]) == (photo.self_ref, "full_page_image")
    assert result.figures == []
    assert result.dropped["picture_full_page_image"] == 1
    assert result.dropped["text_chars_in_dropped_pictures"] == len("NVIDIA") + len("Water")


def test_symbol_font_glyphs_are_removed() -> None:
    bullet, logo = chr(0xF0A7), chr(0xF8FF)  # a Wingdings bullet and the Apple logo
    doc = DoclingDocument(name="r")
    doc.add_page(page_no=1, size=Size(width=W, height=H))
    group = doc.add_list_group()
    for i, text in enumerate(
        [
            f"Assumptions made are appropriate {bullet}",  # the next item's bullet
            "♦ The verification statement",
            f"{bullet} Sales data for FY2025",
        ]
    ):
        doc.add_list_item(text=text, prov=prov(1, 40, 80 + 20 * i, 600, 95 + 20 * i), parent=group)
    doc.add_text(label=DocItemLabel.TEXT, text=logo, prov=prov(1, 40, 160, 60, 175))
    doc.add_text(label=DocItemLabel.TEXT, text=f"the {logo} Watch", prov=prov(1, 40, 180, 600, 195))

    result = clean_document(doc, "r")
    assert [e["text"] for e in result.elements] == [
        "- Assumptions made are appropriate",
        "- The verification statement",
        "- Sales data for FY2025",
        "the Watch",
    ]
    assert result.dropped["empty_text"] == 1  # the lone logo


def test_table_box_shrinks_to_the_rows_it_keeps() -> None:
    result = clean_document(report(), "r")
    tbl = next(e for e in result.elements if e["type"] == "table")
    # Docling's box starts at the menu (top 24 pt); the kept rows start at 86 pt.
    assert tbl["bbox"] == [40.0, 86.0, 400.0, 166.0]
    assert tbl["boxes"][0]["bbox"] == tbl["bbox"]


def test_control_characters_are_removed() -> None:
    doc = DoclingDocument(name="r")
    doc.add_page(page_no=1, size=Size(width=W, height=H))
    doc.add_text(label=DocItemLabel.TEXT, text="Product\x08 Energy", prov=prov(1, 40, 80, 600, 95))
    table(doc, 1, [cell(0, 0, "Sourcing\x08", 110, 119)])
    text, tbl = clean_document(doc, "r").elements
    assert text["text"] == "Product Energy"
    assert tbl["cells"][0]["text"] == "Sourcing"
    assert "\x08" not in tbl["text"]


def test_bullet_glyphs_and_mark_spacing_are_cleaned() -> None:
    doc = DoclingDocument(name="r")
    doc.add_page(page_no=1, size=Size(width=W, height=H))
    doc.add_list_item(
        text="> BrainStorm uses NVIDIA BioNeMo",
        prov=prov(1, 40, 80, 600, 95),
        parent=doc.add_list_group(),
    )
    doc.add_text(
        label=DocItemLabel.TEXT, text="the NVIDIA DRIVE ™ stack", prov=prov(1, 40, 100, 600, 115)
    )
    doc.add_text(
        label=DocItemLabel.FOOTNOTE, text="* Improvement varies", prov=prov(1, 40, 120, 600, 135)
    )
    assert [e["text"] for e in clean_document(doc, "r").elements] == [
        "- BrainStorm uses NVIDIA BioNeMo",
        "the NVIDIA DRIVE™ stack",
        "* Improvement varies",  # a footnote's asterisk is its marker, so it stays
    ]


def test_markdown_marks_each_page() -> None:
    markdown = to_markdown(clean_document(report(), "r").elements)
    assert markdown.index("<!-- page 2 -->") < markdown.index("## Societal Impact")
    assert markdown.index("<!-- page 3 -->") < markdown.index("Scope 1 emissions by year")
    assert "| Metric | FY25 |" in markdown


def test_a_report_without_a_text_layer_is_stopped_with_a_reason() -> None:
    from esg.parsing.clean import NoTextLayer, require_text

    text = [{"type": "text", "text": "x" * 2200}]
    require_text(text * 10, n_pages=10, doc_id="real")  # 2,200 characters a page, as in the corpus
    with pytest.raises(NoTextLayer, match="scanned PDF"):
        require_text([{"type": "text", "text": "Page 1"}], n_pages=40, doc_id="scan")
