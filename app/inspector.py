"""Report Inspector: a parsed report page by page, next to what the pipeline kept.

Run with `make inspector`. Left: the PDF page with a box around every kept element. Right:
the elements of that page; select one to highlight it. The Tables and Figures tabs list the
tables and data figures of the whole report and jump to their page.
"""

from pathlib import Path

import streamlit as st

from esg import viewer
from esg.ingestion.manifest import load_manifest

SCALE = 1.6  # 115 dpi: sharp enough to read, light enough to redraw on every click

st.set_page_config(page_title="Report Inspector", layout="wide")


@st.cache_data
def pdf_paths() -> dict[str, str]:
    return {report.doc_id: str(report.pdf_path()) for report in load_manifest()}


@st.cache_data
def clean_outputs(doc_id: str) -> tuple[list[dict], list[dict]]:
    return viewer.read_clean(doc_id)


@st.cache_data
def page_image(pdf_path: str, page_no: int):
    return viewer.render_page(Path(pdf_path), page_no, SCALE)


@st.cache_data
def n_pages(pdf_path: str) -> int:
    return viewer.page_count(Path(pdf_path))


def go_to(page_no: int, element_id: str | None = None) -> None:
    st.session_state.page = page_no
    st.session_state.focus = element_id


def boxes_on(element: dict, page_no: int) -> list[list[float]]:
    return [b["bbox"] for b in element.get("boxes", []) if b["page"] == page_no]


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
    elements, figures = clean_outputs(doc_id)
    total = n_pages(pdf_path)
    page = st.number_input("Page", min_value=1, max_value=total, step=1, key="page")
    types = sorted({e["type"] for e in elements}) + ["figure"]
    shown = st.multiselect("Boxes", types, default=types)
    st.caption(
        "Colours: blue headings, grey text, green tables, orange captions and footnotes, "
        "purple figures. Red: the selected element."
    )

cols = st.columns(4)
cols[0].metric("Pages", total)
cols[1].metric("Elements", len(elements))
cols[2].metric("Tables", sum(e["type"] == "table" for e in elements))
cols[3].metric("Data figures", len(figures))

page_tab, tables_tab, figures_tab = st.tabs(["Page", "Tables", "Figures"])

with page_tab:
    on_page = [e for e in elements if boxes_on(e, page)]
    left, right = st.columns([3, 2])
    with right:
        st.subheader(f"Page {page}: {len(on_page)} elements")
        rows = [
            {
                "type": e["type"],
                "section": " › ".join(e["section_path"][-2:]),
                "text": e["text"][:140],
            }
            for e in on_page
        ]
        event = st.dataframe(
            rows,
            on_select="rerun",
            selection_mode="single-row",
            hide_index=True,
            width="stretch",
            key=f"rows-{doc_id}-{page}",
        )
        selected = on_page[event.selection.rows[0]] if event.selection.rows else None
        if selected is None and st.session_state.get("focus"):
            selected = next((e for e in on_page if e["element_id"] == st.session_state.focus), None)
        if selected:
            st.markdown(f"**{selected['type']}** · `{selected['element_id']}` · page {page}")
            st.caption(" › ".join(selected["section_path"]) or "no section")
            if selected["type"] == "table":
                st.dataframe(viewer.table_rows(selected["cells"]), hide_index=True)
                if selected.get("rows_dropped"):
                    st.caption(f"Rows dropped (navigation menu): {selected['rows_dropped']}")
            else:
                st.write(selected["text"])
    with left:
        boxes = [
            viewer.Box(bbox, viewer.TYPE_COLORS.get(e["type"], (0, 0, 0)), highlight=e is selected)
            for e in on_page
            if e["type"] in shown or e is selected
            for bbox in boxes_on(e, page)
        ]
        boxes += [
            viewer.Box(f["bbox"], viewer.TYPE_COLORS["figure"])
            for f in figures
            if f["page"] == page and "figure" in shown
        ]
        st.image(viewer.draw_boxes(page_image(pdf_path, page), boxes, SCALE), width="stretch")

with tables_tab:
    tables = [e for e in elements if e["type"] == "table"]
    for i, table in enumerate(tables):
        title = table.get("title") or " › ".join(table["section_path"][-1:]) or "untitled"
        with st.expander(f"Page {table['page']} · {title} · {table['n_rows']}×{table['n_cols']}"):
            st.dataframe(viewer.table_rows(table["cells"]), hide_index=True)
            st.button(
                "Show on page",
                key=f"table-{i}",
                on_click=go_to,
                args=(table["page"], table["element_id"]),
            )

with figures_tab:
    if not figures:
        st.info("No data figures in this report.")
    for i, figure in enumerate(figures):
        texts = [e["text"] for e in elements if e.get("figure_id") == figure["figure_id"]]
        label = f"Page {figure['page']} · {figure['class']} · {len(texts)} texts"
        with st.expander(label):
            st.caption(
                f"Caption: {figure['caption'] or '(none)'} · "
                f"{100 * figure['area_share']:.1f} % of the page"
            )
            st.write(" · ".join(texts) or "(no text inside)")
            st.button("Show on page", key=f"figure-{i}", on_click=go_to, args=(figure["page"],))
