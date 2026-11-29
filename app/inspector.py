"""Report Inspector: a parsed report page by page, next to what the pipeline kept.

Run with `make inspector`. Left: the PDF page, every kept element highlighted in its type's
colour; click anything on the page to select it. Right: the elements of that page; selecting
a row selects it too. The Tables and Figures tabs list the whole report and jump to a page.
"""

from pathlib import Path

import streamlit as st
from streamlit_image_coordinates import streamlit_image_coordinates

from esg import viewer
from esg.ingestion.manifest import load_manifest

SCALE = 1.6  # 115 dpi: sharp enough to read, light enough to redraw on every click
LABELS = {
    "title": "Title",
    "section_header": "Heading",
    "text": "Text",
    "list_item": "List item",
    "table": "Table",
    "caption": "Caption",
    "footnote": "Footnote",
    "figure_text": "Text in figure",
    "picture_text": "Text on photo",
    "figure": "Figure",
}
LEGEND = (
    "🟨 text · 🟦 headings · 🟩 tables · 🟧 captions and footnotes · "
    "🟪 figures and text on photos · 🟥 selected"
)

st.set_page_config(page_title="Report Inspector", layout="wide")


@st.cache_data
def pdf_paths() -> dict[str, str]:
    return {report.doc_id: str(report.pdf_path()) for report in load_manifest()}


@st.cache_data
def report_items(doc_id: str) -> list[dict]:
    """Clean elements plus data figures, all with `type`, `element_id`, `text` and `boxes`."""
    elements, figures = viewer.read_clean(doc_id)
    as_items = [
        {
            **f,
            "type": "figure",
            "element_id": f["figure_id"],
            "section_path": [],
            "text": f["class"],
        }
        for f in figures
    ]
    return elements + as_items


@st.cache_data
def page_image(pdf_path: str, page_no: int):
    return viewer.render_page(Path(pdf_path), page_no, SCALE)


@st.cache_data
def n_pages(pdf_path: str) -> int:
    return viewer.page_count(Path(pdf_path))


def go_to(page_no: int, element_id: str | None = None) -> None:
    st.session_state.page = page_no
    st.session_state.focus = element_id


def boxes_on(item: dict, page_no: int) -> list[list[float]]:
    return [b["bbox"] for b in item.get("boxes", []) if b["page"] == page_no]


def selected_rows(key: str) -> list[int]:
    try:
        return list(st.session_state[key]["selection"]["rows"])
    except (KeyError, TypeError):
        return []


st.title("Report Inspector")
docs = viewer.available_docs()
if not docs:
    st.info("No parsed report yet: run `make pipeline` first.")
    st.stop()

with st.sidebar:
    doc_id = st.selectbox("Report", docs, on_change=go_to, args=(1,))
    pdf_path = pdf_paths().get(doc_id)
    if not pdf_path or not Path(pdf_path).exists():
        st.error(f"PDF of {doc_id} not found: run `make pipeline`.")
        st.stop()
    items = report_items(doc_id)
    total = n_pages(pdf_path)
    page = st.number_input("Page", min_value=1, max_value=total, step=1, key="page")
    order = list(LABELS)
    kinds = sorted(
        {item["type"] for item in items},
        key=lambda k: order.index(k) if k in order else len(order),
    )
    shown = st.multiselect(
        "Show",
        kinds,
        default=[k for k in kinds if k in ("table", "figure")],
        format_func=lambda k: LABELS.get(k, k),
    )
    st.caption(LEGEND)
    st.caption(
        "Text, headings and the rest are kept for search and Q&A; add them here to inspect "
        "them. Click on the page to select what is under the pointer."
    )

elements = [item for item in items if item["type"] != "figure"]
cols = st.columns(4)
cols[0].metric("Pages", total)
cols[1].metric("Elements", len(elements))
cols[2].metric("Tables", sum(e["type"] == "table" for e in elements))
cols[3].metric("Data figures", len(items) - len(elements))

page_tab, tables_tab, figures_tab = st.tabs(["Page", "Tables", "Figures"])

with page_tab:
    visible = [item for item in items if item["type"] in shown and boxes_on(item, page)]
    image = page_image(pdf_path, page)

    # A click on the page or a newly selected row decides the focus, before anything is drawn.
    click_key, rows_key = f"click-{doc_id}-{page}", f"rows-{doc_id}-{page}"
    click = st.session_state.get(click_key)
    if click and click.get("unix_time") != st.session_state.get("last_click"):
        st.session_state.last_click = click["unix_time"]
        x = click["x"] / click["width"] * image.width / SCALE  # display pixels -> PDF points
        y = click["y"] / click["height"] * image.height / SCALE
        hit = viewer.element_at(visible, page, x, y)
        st.session_state.focus = hit["element_id"] if hit else None
    rows_now = selected_rows(rows_key)
    if rows_now != st.session_state.get(f"prev-{rows_key}", []):
        st.session_state[f"prev-{rows_key}"] = rows_now
        if rows_now and rows_now[0] < len(visible):
            st.session_state.focus = visible[rows_now[0]]["element_id"]
    focus = st.session_state.get("focus")
    selected = next((item for item in visible if item["element_id"] == focus), None)

    left, right = st.columns([3, 2])
    with left:
        boxes = [
            viewer.Box(bbox, item["type"], selected=item is selected)
            for item in visible
            for bbox in boxes_on(item, page)
        ]
        streamlit_image_coordinates(
            viewer.draw_highlights(image, boxes, SCALE), key=click_key, width="stretch"
        )
    with right:
        st.subheader(f"Page {page}")
        if selected:
            st.markdown(f"**{LABELS.get(selected['type'], selected['type'])}**")
            if selected["section_path"]:
                st.caption(" › ".join(selected["section_path"]))
            if selected["type"] == "table":
                st.caption(viewer.display_text(selected))
                st.dataframe(viewer.table_rows(selected["cells"]), hide_index=True)
            elif selected["type"] == "figure":
                texts = [e["text"] for e in elements if e.get("figure_id") == focus]
                st.write(f"{selected['class']} · {100 * selected['area_share']:.1f} % of the page")
                st.write(" · ".join(texts) or "(no text inside)")
            else:
                st.write(viewer.display_text(selected))
        else:
            st.caption("Click a highlighted table or figure on the page to see its content.")
        with st.expander(f"Developer view: {len(visible)} shown elements on this page"):
            st.dataframe(
                [
                    {"type": LABELS.get(i["type"], i["type"]), "text": viewer.display_text(i)[:160]}
                    for i in visible
                ],
                on_select="rerun",
                selection_mode="single-row",
                hide_index=True,
                width="stretch",
                key=rows_key,
            )

with tables_tab:
    for i, table in enumerate(e for e in elements if e["type"] == "table"):
        with st.expander(f"Page {table['page']} · {viewer.display_text(table)}"):
            st.dataframe(viewer.table_rows(table["cells"]), hide_index=True)
            st.button(
                "Show on page",
                key=f"table-{i}",
                on_click=go_to,
                args=(table["page"], table["element_id"]),
            )

with figures_tab:
    figures = [item for item in items if item["type"] == "figure"]
    if not figures:
        st.info("No data figures in this report.")
    for i, figure in enumerate(figures):
        texts = [e["text"] for e in elements if e.get("figure_id") == figure["element_id"]]
        with st.expander(f"Page {figure['page']} · {figure['class']} · {len(texts)} texts"):
            st.caption(f"Caption: {figure['caption'] or '(none)'}")
            st.write(" · ".join(texts) or "(no text inside)")
            st.button(
                "Show on page",
                key=f"figure-{i}",
                on_click=go_to,
                args=(figure["page"], figure["element_id"]),
            )
