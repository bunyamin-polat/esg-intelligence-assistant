"""Report view: a report's KPIs under its PDF page; select a KPI to see its source cell.

Run with `make app` (http://localhost:8502). Numbers come from the SQLite database that
`make pipeline` builds (data/db/esg.db), never from an LLM. Select a row of the KPI table: the
page opens with the KPI's table cell framed in red and the page's other KPI cells tinted.
"""

import os
from pathlib import Path

import streamlit as st

from esg import paths, viewer
from esg.ingestion.manifest import load_manifest
from esg.storage.queries import FLAG_TEXT, observations, reports_with_kpis

DB = Path(os.environ.get("ESG_DB", paths.DB))
SCALE = 1.6

st.set_page_config(page_title="ESG report view", layout="wide")


@st.cache_data
def pdf_paths() -> dict[str, str]:
    return {report.doc_id: str(report.pdf_path()) for report in load_manifest()}


@st.cache_data
def page_image(pdf_path: str, page_no: int):
    return viewer.render_page(Path(pdf_path), page_no, SCALE)


def number(value: float | None) -> str:
    if value is None:
        return "–"
    return f"{value:,.0f}" if float(value).is_integer() else f"{value:,.3f}".rstrip("0")


def selected_row(key: str) -> int | None:
    try:
        rows = st.session_state[key]["selection"]["rows"]
    except (KeyError, TypeError):
        return None
    return rows[0] if rows else None


st.title("ESG report view")
if not DB.exists():
    st.info("No KPI database yet: run `make pipeline` first.")
    st.stop()
reports = reports_with_kpis(DB)
if not reports:
    st.info("The database has no KPIs yet: run `make pipeline` first.")
    st.stop()

with st.sidebar:
    names = {
        r["doc_id"]: f"{r['company'].title()} · {r['report_title']} (FY{r['coverage_fiscal_year']})"
        for r in reports
    }
    doc_id = st.selectbox("Report", list(names), format_func=names.get)
    report = next(r for r in reports if r["doc_id"] == doc_id)
    st.caption(f"Period {report['period_start']} to {report['period_end']}")
    rows = observations(DB, doc_id)
    topics = sorted({r["topic"] for r in rows})
    chosen_topics = st.multiselect("Topics", topics, default=topics)
    years = sorted({r["fiscal_year"] for r in rows}, reverse=True)
    chosen_years = st.multiselect("Years", years, default=years)
    only_flagged = st.toggle("Only values with a warning")
    show_checks = st.toggle(
        "Show check values",
        help="Values such as the Scope 1 and 2 total, read only to check the KPIs against the "
        "report's own totals",
    )
    st.caption(
        "Values as reported by the company, read from the report's tables. "
        "⚠ marks a value a plausibility check flagged: look at its source."
    )

shown = [
    r
    for r in rows
    if r["topic"] in chosen_topics
    and r["fiscal_year"] in chosen_years
    and (r["flags"] or not only_flagged)
    and (r["role"] == "kpi" or show_checks)
]
key = f"kpis-{doc_id}-{len(shown)}"
index = selected_row(key)
selected = shown[index] if index is not None and index < len(shown) else (shown or [None])[0]

top_left, top_right = st.columns([3, 2])
with top_left:
    pdf_path = pdf_paths().get(doc_id)
    if selected is None:
        st.info("No KPI matches the filters.")
    elif not pdf_path or not Path(pdf_path).exists():
        st.warning(f"The PDF of {doc_id} is not on disk: run `make pipeline`.")
    else:
        page = selected["page"]
        boxes = [
            viewer.Box(r["bbox"], "table", selected=r["id"] == selected["id"])
            for r in rows
            if r["page"] == page and r["bbox"]
        ]
        image = viewer.draw_highlights(page_image(pdf_path, page), boxes, SCALE)
        st.image(image, caption=f"Page {page}", width="stretch")
with top_right:
    if selected is not None:
        st.subheader(selected["metric_name"])
        st.markdown(
            f"**{number(selected['value'])} {selected['unit'] or ''}** · {selected['fiscal_year']}"
        )
        if selected["value_std"] is not None and selected["unit"] != selected["unit_std"]:
            st.caption(f"= {number(selected['value_std'])} {selected['unit_std']}")
        st.markdown(
            f"Source: page {selected['page']}, row “{selected['label']}”, "
            f"cell “{selected['cell_text']}”"
        )
        if selected["footnote"]:
            st.caption(f"The cell carries footnote marker {selected['footnote']}: see the page.")
        if selected["role"] == "check":
            st.caption("A check value: read only to validate the KPIs, not compared.")
        if selected["boundary"] != "ghg_protocol":
            st.caption("On the company's own boundary, not the GHG Protocol one.")
        if selected["combined_with"]:
            st.caption("Reported together with " + ", ".join(selected["combined_with"]) + ".")
        for flag in selected["flags"]:
            st.warning(FLAG_TEXT.get(flag, flag), icon="⚠️")
        st.caption(f"As reported in {report['report_title']}.")

st.dataframe(
    [
        {
            "Metric": r["metric_name"] + (" (check)" if r["role"] == "check" else ""),
            "Year": r["fiscal_year"],
            "Value": number(r["value"]),
            "Unit": r["unit"] or "?",
            "Page": r["page"],
            "Warning": ("⚠ " + "; ".join(FLAG_TEXT.get(f, f) for f in r["flags"]))
            if r["flags"]
            else "",
        }
        for r in shown
    ],
    on_select="rerun",
    selection_mode="single-row",
    hide_index=True,
    width="stretch",
    key=key,
)
st.caption(f"{len(shown)} of {len(rows)} values · select a row to see its source on the page")
