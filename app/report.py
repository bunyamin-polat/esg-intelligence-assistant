"""Report view: a report's summary, KPIs and named entities beside its PDF page.

Run with `make app` (http://localhost:8502). Numbers come from the SQLite database that
`make pipeline` builds (data/db/esg.db), never from an LLM.
- Summary: the same template for every report: the KPIs of its year from the tables, then per
  topic what the report says on the current state and the targets, each bullet with its pages,
  the targets table and the standards it names; pick a cited page to read it.
- KPIs: select a row of the KPI table; the page opens with the KPI's table cell framed in red
  and the page's other KPI cells tinted.
- Entities: grouped like the questions a reader asks (standards and certifications,
  organizations and initiatives, people, places, products); select one, and every occurrence of
  its name on the page is framed.
"""

import os
from pathlib import Path

import streamlit as st
import yaml

from esg import paths, viewer
from esg.ingestion.manifest import load_manifest
from esg.storage.queries import entities, observations, reports_with_kpis, summary

DB = Path(os.environ.get("ESG_DB", paths.DB))
SCALE = 1.6
SUMMARY_TOPICS = {  # the summary template's topics (configs/summary.yaml), key -> title
    key: topic["title"]
    for key, topic in yaml.safe_load(
        (paths.ROOT / "configs" / "summary.yaml").read_text(encoding="utf-8")
    )["topics"].items()
}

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
        "⚠ marks a value to look at in its source: a plausibility check flagged it, or it "
        "covers several metrics."
    )

STATUS = {"achieved": "Achieved", "on_track": "On track", "not_met": "Not met",
          "new": "New", "not_stated": "–"}  # fmt: skip


def pages_text(pages: list[int]) -> str:
    return ("p. " if len(pages) == 1 else "pp. ") + ", ".join(map(str, pages))


def bullet_line(b: dict) -> str:
    line = f"- {b['text']} *({pages_text(b['pages'])})*"
    if b["unverified"]:
        line += f" ⚠ *{', '.join(b['unverified'])} not found on the cited page*"
    return line


summary_tab, kpi_tab, entity_tab = st.tabs(["Summary", "KPIs", "Entities"])
with summary_tab:
    found_summary = summary(DB, doc_id)
    if found_summary is None:
        st.info("No summary for this report yet: run `make pipeline`.")
    else:
        text_col, page_col = st.columns([3, 2])
        with text_col:
            st.subheader(f"{report['company'].title()} · {report['report_title']}")
            st.caption(
                f"Fiscal year {report['coverage_fiscal_year']}: {report['period_start']} to "
                f"{report['period_end']}. As reported by the company."
            )
            glance = [
                r for r in rows
                if r["role"] == "kpi" and r["fiscal_year"] == report["coverage_fiscal_year"]
            ]  # fmt: skip
            if glance:
                st.markdown("**At a glance** (from the report's tables)")
                st.dataframe(
                    [
                        {
                            "Metric": r["metric_name"],
                            "Value": number(r["value"]),
                            "Unit": r["unit"] or "?",
                            "Page": r["page"],
                        }
                        for r in glance
                    ],  # fmt: skip
                    hide_index=True,
                    width="stretch",
                )
            for topic in found_summary["topics"]:
                st.markdown(f"#### {topic['title']}")
                if topic["state"]:
                    st.markdown("**Current state**\n" + "\n".join(map(bullet_line, topic["state"])))
                if topic["targets"]:
                    st.markdown("**Targets**\n" + "\n".join(map(bullet_line, topic["targets"])))
            covered = {t["topic"] for t in found_summary["topics"]}
            missing = [t for t in SUMMARY_TOPICS if t not in covered]
            if missing:
                titles = ", ".join(SUMMARY_TOPICS[t] for t in missing)
                st.caption(f"Not covered by the report: {titles}.")
            if found_summary["targets"]:
                st.markdown("#### Targets")
                st.dataframe(
                    [
                        {
                            "Goal": t["goal"],
                            "Level": t["target_value"],
                            "Base": t["base_year"],
                            "By": t["target_year"],
                            "Status": STATUS[t["status"]],
                            "Progress": t["progress"],
                            "Pages": ", ".join(map(str, t["pages"])),
                        }
                        for t in found_summary["targets"]
                    ],  # fmt: skip
                    hide_index=True,
                    width="stretch",
                )
            standards = [e["name"] for e in entities(DB, doc_id) if e["label"] == "standard"]
            if standards:
                st.markdown("**Standards and certifications named:** " + ", ".join(standards))
            st.caption(
                "Bullets and targets are written by a language model from the report's pages "
                f"({found_summary['model'].removeprefix('openrouter:')}); every number is "
                "checked against the pages a bullet cites, and ⚠ marks one not found there. "
                "Not checked by hand."
            )
        with page_col:
            cited = sorted(
                {p for t in found_summary["topics"] for k in ("state", "targets")
                 for b in t[k] for p in b["pages"]}
                | {p for t in found_summary["targets"] for p in t["pages"]}
            )  # fmt: skip
            pdf_path = pdf_paths().get(doc_id)
            if cited and pdf_path and Path(pdf_path).exists():
                page = st.selectbox("Cited page", cited, key=f"summary-page-{doc_id}")
                st.image(page_image(pdf_path, page), caption=f"Page {page}", width="stretch")
            elif cited:
                st.warning(f"The PDF of {doc_id} is not on disk: run `make pipeline`.")

with kpi_tab:
    shown = [
        r
        for r in rows
        if r["topic"] in chosen_topics
        and r["fiscal_year"] in chosen_years
        and (r["warnings"] or not only_flagged)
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
            value = f"{number(selected['value'])} {selected['unit'] or ''}"
            st.markdown(f"**{value}** · {selected['fiscal_year']}")
            if selected["value_std"] is not None and selected["unit"] != selected["unit_std"]:
                st.caption(f"= {number(selected['value_std'])} {selected['unit_std']}")
            st.markdown(
                f"Source: page {selected['page']}, row “{selected['label']}”, "
                f"cell “{selected['cell_text']}”"
            )
            if selected["footnote"]:
                st.caption(
                    f"The cell carries footnote marker {selected['footnote']}: see the page."
                )
            if selected["role"] == "check":
                st.caption("A check value: read only to validate the KPIs, not compared.")
            if selected["boundary"] != "ghg_protocol":
                st.caption("On the company's own boundary, not the GHG Protocol one.")
            for text in selected["warnings"]:
                st.warning(text, icon="⚠️")
            st.caption(f"As reported in {report['report_title']}.")

    st.dataframe(
        [
            {
                "Metric": r["metric_name"] + (" (check)" if r["role"] == "check" else ""),
                "Year": r["fiscal_year"],
                "Value": number(r["value"]),
                "Unit": r["unit"] or "?",
                "Page": r["page"],
                "Warning": "⚠ " + "; ".join(r["warnings"]) if r["warnings"] else "",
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

GROUPS = {  # entity groups in display order, each with its labels (configs/ner.yaml)
    "Standards and certifications": ("standard",),
    "Organizations and initiatives": ("organization",),
    "People and roles": ("person", "role"),
    "Places": ("location",),
    "Products, materials and technologies": ("product", "material", "technology"),
}
GROUP_OF = {label: group for group, labels in GROUPS.items() for label in labels}

with entity_tab:
    found = entities(DB, doc_id)
    if not found:
        st.info("No entities for this report yet: run `make pipeline`.")
    else:
        order = list(GROUPS)
        found.sort(key=lambda e: (order.index(GROUP_OF[e["label"]]), -e["n_mentions"], e["name"]))
        counts = {g: sum(GROUP_OF[e["label"]] == g for e in found) for g in GROUPS}
        options = ["All"] + [g for g in GROUPS if counts[g]]
        group = st.radio(
            "Group",
            options,
            horizontal=True,
            format_func=lambda g: f"{g} ({len(found) if g == 'All' else counts[g]})",
            key=f"group-{doc_id}",
        )
        listed = [e for e in found if group == "All" or GROUP_OF[e["label"]] == group]
        entity_key = f"entities-{doc_id}-{len(listed)}"
        index = selected_row(entity_key)
        entity = listed[index] if index is not None and index < len(listed) else None
        entity = entity or (listed or [None])[0]
        left, right = st.columns([3, 2])
        with right:
            if entity is not None:
                st.subheader(entity["name"])
                aliases = f" · also “{'”, “'.join(entity['aliases'])}”" if entity["aliases"] else ""
                st.caption(f"{entity['label']}{aliases} · {entity['n_mentions']} mentions")
                if entity["context"]:
                    st.markdown(entity["context"])
                    st.caption("Written by the model from the report's page; not checked by hand.")
                page = st.selectbox("Page", entity["pages"], key=f"entity-page-{entity['id']}")
        with left:
            pdf_path = pdf_paths().get(doc_id)
            if entity is None:
                st.info("No entity matches the filters.")
            elif not pdf_path or not Path(pdf_path).exists():
                st.warning(f"The PDF of {doc_id} is not on disk: run `make pipeline`.")
            else:
                boxes = [
                    viewer.Box(bbox, "text", selected=True)
                    for name in {m["text"] for m in entity["mentions"] if m["page"] == page}
                    for bbox in viewer.find_text(Path(pdf_path), page, name)
                ]
                image = viewer.draw_highlights(page_image(pdf_path, page), boxes, SCALE)
                st.image(image, caption=f"Page {page}", width="stretch")
        st.dataframe(
            [
                {
                    "Entity": e["name"] + (f" ({', '.join(e['aliases'])})" if e["aliases"] else ""),
                    "Group": GROUP_OF[e["label"]],
                    "Label": e["label"],
                    "Context": e["context"],
                    "Pages": ", ".join(map(str, e["pages"])),
                    "Mentions": e["n_mentions"],
                }
                for e in listed
            ],
            on_select="rerun",
            selection_mode="single-row",
            hide_index=True,
            width="stretch",
            key=entity_key,
        )
        st.caption(
            f"{len(listed)} of {len(found)} entities, found by a language model (precision about"
            " 0.8 on a hand-checked sample)."
        )
