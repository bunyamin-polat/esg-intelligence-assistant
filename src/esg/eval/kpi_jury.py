"""Build a held-out KPI evaluation set with a three-model jury (`python -m esg.eval.kpi_jury`).

Three model families distinct from the pipeline's KPI extractor (GPT, Gemini, Claude) each read
the chosen report pages independently of `llm_mapper` (no shared unit rules or mapper prompt):

- `--source image` (default): an image of each page, as a person reads it. Nothing is shared
  with the pipeline: not Docling's table cells either, so a cell Docling dropped or merged still
  reaches the reference (E24 review).
- `--source tables`: Docling's Markdown tables and the page's notes, which the extractor reads
  too (the first E24 sets).

Code verifies every emitted observation:
- its metric is in the KPI schema and its unit converts cleanly to the standard unit;
- its numeric value is printed on the page: in the PDF's own text layer (`image`) or in one of
  Docling's table cells (`tables`); no derived or fabricated numbers.

The social and governance metrics have a prompt and a folder of their own (E33):
`--prompt kpi_jury_social_v1.md --out-dir eval/kpi_social`.

An observation enters the held-out YAML (`eval/kpi/<doc_id>.yaml`) when at least two of the three
jurors agree on `(metric, fiscal_year)` and on the standardized value (`kpi.same`). Full per-juror
votes and dropped items are recorded beside the YAML in `<doc_id>.jury.md`.
"""

from __future__ import annotations

import argparse
import base64
import io
import re
import sys
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from functools import cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel

from esg import llm, viewer
from esg.eval.kpi import GOLD_DIR, same
from esg.eval.summary import JURY, jury_config, short
from esg.extraction import mapper
from esg.extraction.schema import Schema, load_schema
from esg.extraction.values import parse_value

PROMPT = "kpi_jury_v1.md"  # tables
IMAGE_PROMPT = "kpi_jury_v2.md"  # an image of the page
SOCIAL_PROMPT = "kpi_jury_social_v1.md"  # an image, for the social and governance metrics
MAX_SIDE = 1800  # pixels: a page at 144 dpi went past one juror's image limit (30,000 patches)
NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
MAX_NOTES_CHARS = 4000
SUPERSCRIPT_RE = re.compile(r"[¹²³⁴⁵⁶⁷⁸⁹⁰*†‡§¶]+$")

Ask = Callable[[str, type[BaseModel], dict[str, Any]], Any]


@dataclass(frozen=True)
class Candidate:
    """One validated observation proposed by a single juror."""

    juror: str
    metric: str
    fiscal_year: int
    value: float
    unit: str
    value_std: float
    page: int
    label: str
    cell_text: str


@dataclass(frozen=True)
class Consensus:
    """An observation agreed by >= votes jurors, or a rejected/disagreed key for the audit log."""

    metric: str
    fiscal_year: int
    kept: Candidate | None
    votes: int
    by_juror: dict[str, Candidate | None]


@cache
def output_model(metric_keys: tuple[str, ...]) -> type[BaseModel]:
    """Structured output schema for one page of KPI observations; metric must be in the schema."""
    Metric = Literal[metric_keys]  # type: ignore[valid-type]

    class JuryObservation(BaseModel):
        metric: Metric
        fiscal_year: int
        value: float
        unit: str
        label: str
        cell_text: str

    class PageObservations(BaseModel):
        observations: list[JuryObservation]

    return PageObservations


def page_image(pdf_path: Path, page: int) -> str:
    """A 1-based page as a PNG data URL, at most `MAX_SIDE` pixels on its longer side."""
    image = viewer.render_page(pdf_path, page, scale=2.0)
    image.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    image.save(out, format="PNG")
    return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()


def text_layer_numbers(text: str) -> list[float]:
    """Every number of a page's text layer, thousands separators removed."""
    out = []
    for match in NUMBER_RE.findall(text):
        try:
            out.append(float(match.replace(",", "")))
        except ValueError:
            continue
    return out


def page_text(pdf_path: Path, page: int) -> str:
    """The PDF's own text layer of a 1-based page (not Docling's reading of it)."""
    import pypdfium2 as pdfium

    from esg.pdf_lock import PDFIUM

    with PDFIUM:
        pdf = pdfium.PdfDocument(pdf_path)
        try:
            return pdf[page - 1].get_textpage().get_text_range()
        finally:
            pdf.close()


def image_prompt(
    doc_id: str, page: int, image: str, schema: Schema, prompt: str = IMAGE_PROMPT
) -> list[Any]:
    """The jury's message for one page: the instructions and an image of the page."""
    from langchain_core.messages import HumanMessage

    text = llm.fill(prompt, metrics=mapper.metric_lines(schema), report=doc_id, page=page)
    picture = {"type": "image_url", "image_url": {"url": image}}
    return [HumanMessage(content=[{"type": "text", "text": text}, picture])]


def page_tables(elements: Sequence[dict[str, Any]], page: int) -> list[dict[str, Any]]:
    return [e for e in elements if e.get("type") == "table" and e.get("page") == page]


def page_notes(
    elements: Sequence[dict[str, Any]], page: int, max_chars: int = MAX_NOTES_CHARS
) -> str:
    """Non-table text on `page` (headings, footnotes), trimmed to `max_chars`."""
    parts = [
        e["text"].strip()
        for e in elements
        if e.get("page") == page and e.get("type") != "table" and (e.get("text") or "").strip()
    ]
    joined = "\n".join(parts)
    if len(joined) > max_chars:
        return joined[:max_chars].rstrip() + "\n..."
    return joined or "(none)"


def _parse_cell_number(text: str) -> float | None:
    cleaned = text.strip()
    if not cleaned:
        return None
    for variant in (cleaned, SUPERSCRIPT_RE.sub("", cleaned).strip()):
        parsed = parse_value(variant)
        if parsed is not None:
            return parsed.value
    return None


def table_numbers(tables: Sequence[dict[str, Any]]) -> list[float]:
    """Every numeric value printed in a raw table cell or Markdown cell on the page."""
    out: list[float] = []
    for table in tables:
        for cell in table.get("cells") or ():
            val = _parse_cell_number(str(cell.get("text") or ""))
            if val is not None:
                out.append(val)
        for line in (table.get("text") or "").splitlines():
            if "|" not in line:
                continue
            for part in line.split("|"):
                val = _parse_cell_number(part)
                if val is not None:
                    out.append(val)
    return out


def format_tables(tables: Sequence[dict[str, Any]]) -> str:
    blocks = []
    for table in tables:
        section = " › ".join(table.get("section_path") or []) or "-"
        header = f"### {table.get('element_id', 'table')} (section: {section})"
        blocks.append(f"{header}\n{table.get('text', '').strip()}")
    return "\n\n".join(blocks)


def build_prompt(
    doc_id: str,
    page: int,
    tables: Sequence[dict[str, Any]],
    notes: str,
    schema: Schema,
    prompt_name: str = PROMPT,
) -> str:
    return llm.fill(
        prompt_name,
        metrics=mapper.metric_lines(schema),
        report=doc_id,
        page=page,
        tables=format_tables(tables),
        notes=notes,
    )


def validate_reply(
    reply: Any,
    juror: str,
    page: int,
    numbers: Sequence[float],
    schema: Schema,
) -> tuple[list[Candidate], list[str]]:
    """Keep observations that convert under `schema` and appear verbatim in `numbers`."""
    if reply is None:
        return [], [f"{short(juror)} p.{page}: no parsed reply"]
    kept: list[Candidate] = []
    rejected: list[str] = []
    seen: set[tuple[str, int]] = set()
    for item in reply.observations:
        key = (item.metric, int(item.fiscal_year))
        if key in seen:
            rejected.append(f"{short(juror)} p.{page} {key}: duplicate")
            continue
        if item.metric not in schema.metrics:
            rejected.append(f"{short(juror)} p.{page} {key}: unknown metric")
            continue
        value_std = schema.to_standard(float(item.value), item.unit, item.metric)
        if value_std is None:
            rejected.append(
                f"{short(juror)} p.{page} {key}: unrecognized unit {item.unit!r} ({item.value})"
            )
            continue
        if not any(same(float(item.value), n) for n in numbers):
            rejected.append(
                f"{short(juror)} p.{page} {key}: value {item.value:g} not printed in table"
            )
            continue
        seen.add(key)
        kept.append(
            Candidate(
                juror=juror,
                metric=item.metric,
                fiscal_year=int(item.fiscal_year),
                value=float(item.value),
                unit=item.unit.strip(),
                value_std=float(value_std),
                page=page,
                label=item.label.strip(),
                cell_text=item.cell_text.strip(),
            )
        )
    return kept, rejected


def agree(
    listings: dict[str, Sequence[Candidate]],
    jurors: Sequence[str] = JURY,
    min_votes: int = 2,
) -> list[Consensus]:
    """2-of-3 consensus on `(metric, fiscal_year)` and standardized value (`kpi.same`).

    When jurors agree on `(metric, fiscal_year, value_std)`, the kept observation takes the
    formatting (`value`, `unit`, `label`, `page`) of the first agreeing juror in `jurors` order.
    """
    by_key: dict[tuple[str, int], dict[str, Candidate]] = defaultdict(dict)
    for juror in jurors:
        for cand in listings.get(juror, ()):
            by_key[(cand.metric, cand.fiscal_year)].setdefault(juror, cand)

    out: list[Consensus] = []
    for metric, year in sorted(by_key):
        votes_by_juror = by_key[(metric, year)]
        clusters: list[list[Candidate]] = []
        for juror in jurors:
            cand = votes_by_juror.get(juror)
            if cand is None:
                continue
            home = next((c for c in clusters if same(c[0].value_std, cand.value_std)), None)
            if home is None:
                clusters.append([cand])
            else:
                home.append(cand)
        best = max(clusters, key=len) if clusters else []
        kept = best[0] if len(best) >= min_votes else None
        out.append(
            Consensus(
                metric=metric,
                fiscal_year=year,
                kept=kept,
                votes=len(best),
                by_juror={j: votes_by_juror.get(j) for j in jurors},
            )
        )
    return out


def to_gold_dict(
    doc_id: str,
    pages: Sequence[int],
    consensus: Sequence[Consensus],
    split: str = "test",
    jurors: Sequence[str] = JURY,
    min_votes: int = 2,
    today: str | None = None,
    source: str = "tables",
) -> dict[str, Any]:
    """Serialize consensus observations into the `eval/kpi/<doc_id>.yaml` schema."""
    stamp = today or date.today().isoformat()
    names = ", ".join(short(j) for j in jurors)
    kept = sorted(
        (c.kept for c in consensus if c.kept is not None),
        key=lambda o: (o.page, o.metric, o.fiscal_year),
    )
    observations = [
        {
            "metric": o.metric,
            "fiscal_year": o.fiscal_year,
            "value": int(o.value) if o.value.is_integer() else o.value,
            "unit": o.unit,
            "page": o.page,
            "label": o.label,
        }
        for o in kept
    ]
    return {
        "doc_id": doc_id,
        "status": "verified",
        "origin": "jury",
        "verified_by": (
            f"Independent {len(jurors)}-model jury ({min_votes}/{len(jurors)} majority: {names}) "
            + (
                f"reading an image of each page on {stamp}, verified against the numbers of the "
                "PDF's text layer; "
                if source == "image"
                else f"reading raw page tables on {stamp}, verified against printed cell values; "
            )
            + f"see {doc_id}.jury.md."
        ),
        "split": split,
        "pages": sorted(set(pages)),
        "footnotes": {},
        "observations": observations,
    }


def _fmt_cand(cand: Candidate | None) -> str:
    if cand is None:
        return "—"
    val = int(cand.value) if cand.value.is_integer() else cand.value
    return f"{val:g} {cand.unit} (std {cand.value_std:g})"


def audit_markdown(
    doc_id: str,
    pages: Sequence[int],
    consensus: Sequence[Consensus],
    rejected: Sequence[str],
    jurors: Sequence[str] = JURY,
    min_votes: int = 2,
    today: str | None = None,
) -> str:
    """Human-readable audit log (`<doc_id>.jury.md`) with every juror's vote and rejections."""
    stamp = today or date.today().isoformat()
    unanimous = sum(1 for c in consensus if c.kept is not None and c.votes == len(jurors))
    majority = sum(1 for c in consensus if c.kept is not None and c.votes < len(jurors))
    dropped = sum(1 for c in consensus if c.kept is None)
    lines = [
        f"# Independent KPI Jury Audit: `{doc_id}`, {stamp}",
        "",
        f"- Pages: {sorted(set(pages))}",
        f"- Jurors: {', '.join(short(j) for j in jurors)} (rule: {min_votes} of {len(jurors)})",
        f"- Kept: **{unanimous + majority}** ({unanimous} unanimous {len(jurors)}/{len(jurors)}, "
        f"{majority} majority {min_votes}/{len(jurors)}) · Dropped: {dropped}",
        "",
        "| Metric | Year | Decision | " + " | ".join(short(j) for j in jurors) + " |",
        "| --- | ---: | --- | " + " | ".join("---" for _ in jurors) + " |",
    ]
    for c in consensus:
        status = f"kept ({c.votes}/{len(jurors)})" if c.kept is not None else f"dropped ({c.votes})"
        cells = " | ".join(_fmt_cand(c.by_juror.get(j)) for j in jurors)
        lines.append(f"| `{c.metric}` | {c.fiscal_year} | {status} | {cells} |")
    if rejected:
        lines.extend(["", "## Validation Rejections", ""])
        lines.extend(f"- {r}" for r in rejected)
    lines.append("")
    return "\n".join(lines)


YAML_HEADER = """# Held-out KPI reference set for {doc_id} (pages {pages}), built by an independent
# three-model jury (python -m esg.eval.kpi_jury --source {source}) without sharing code or
# prompts with llm_mapper. See {doc_id}.jury.md for full per-juror votes.
"""


def write_outputs(
    doc_id: str,
    gold_dict: dict[str, Any],
    audit_md: str,
    out_dir: Path = GOLD_DIR,
) -> tuple[Path, Path]:
    yaml_path = out_dir / f"{doc_id}.yaml"
    md_path = out_dir / f"{doc_id}.jury.md"
    source = "image" if "image of each page" in gold_dict["verified_by"] else "tables"
    header = YAML_HEADER.format(doc_id=doc_id, pages=gold_dict["pages"], source=source)
    body = yaml.safe_dump(gold_dict, sort_keys=False, allow_unicode=True, width=100)
    yaml_path.write_text(header + body, encoding="utf-8")
    md_path.write_text(audit_md, encoding="utf-8")
    return yaml_path, md_path


def run_jury(
    doc_id: str,
    pages: Sequence[int],
    elements: Sequence[dict[str, Any]],
    schema: Schema,
    *,
    jurors: Sequence[str] = JURY,
    min_votes: int = 2,
    ask_fn: Ask = llm.ask,
    workers: int = 6,
    source: str = "tables",
    pdf_path: Path | None = None,
    image_prompt_file: str = IMAGE_PROMPT,
) -> tuple[list[Consensus], list[str]]:
    """Ask every juror independently about every requested page and take `min_votes` consensus.
    With `source="image"`, jurors see an image of each page of `pdf_path`."""
    model = output_model(tuple(schema.metrics))
    page_data: dict[int, tuple[list[float], Any]] = {}
    for page in sorted(set(pages)):
        if source == "image":
            if pdf_path is None:
                raise ValueError(f"{doc_id}: the PDF is needed to read its pages as images")
            numbers = text_layer_numbers(page_text(pdf_path, page))
            image = page_image(pdf_path, page)
            prompt: Any = image_prompt(doc_id, page, image, schema, image_prompt_file)
            page_data[page] = (numbers, prompt)
            continue
        tables = page_tables(elements, page)
        if not tables:
            raise ValueError(f"{doc_id}: page {page} has no tables")
        numbers = table_numbers(tables)
        prompt = build_prompt(doc_id, page, tables, page_notes(elements, page), schema)
        page_data[page] = (numbers, prompt)

    jobs = [(juror, page, page_data[page][1]) for page in sorted(page_data) for juror in jurors]
    replies = llm.in_parallel(
        lambda job: ask_fn(job[2], model, jury_config(job[0])),
        jobs,
        workers=workers,
    )

    listings: dict[str, list[Candidate]] = defaultdict(list)
    rejected: list[str] = []
    for (juror, page, _), reply in zip(jobs, replies, strict=True):
        cands, errs = validate_reply(reply, juror, page, page_data[page][0], schema)
        listings[juror].extend(cands)
        rejected.extend(errs)

    consensus = agree(listings, jurors=jurors, min_votes=min_votes)
    return consensus, rejected


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build a held-out KPI evaluation set using a 3-model jury."
    )
    parser.add_argument("--doc", required=True, help="report doc_id (e.g. amd_fy2025_crr)")
    parser.add_argument("--pages", nargs="+", type=int, required=True, help="table pages to cover")
    parser.add_argument("--split", choices=["dev", "test"], default="test")
    parser.add_argument("--out-dir", type=Path, default=GOLD_DIR)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument(
        "--source", choices=["image", "tables"], default="image",
        help="what the jurors read: an image of each page, or Docling's tables (the first sets)",
    )  # fmt: skip
    parser.add_argument(
        "--prompt", default=IMAGE_PROMPT,
        help=f"with images: a prompt file in prompts/, such as {SOCIAL_PROMPT} (E33)",
    )  # fmt: skip
    args = parser.parse_args(argv)

    elements, _ = viewer.read_clean(args.doc)
    pdf_path = mapper.pdf_of(args.doc)
    if args.source == "tables" and not elements:
        print(f"{args.doc}: no clean output; run the pipeline first", file=sys.stderr)
        return 1
    if args.source == "image" and pdf_path is None:
        print(f"{args.doc}: the PDF is not on disk", file=sys.stderr)
        return 1

    schema = load_schema()
    llm.USAGE.clear()
    consensus, rejected = run_jury(
        args.doc, args.pages, elements, schema, workers=args.workers,
        source=args.source, pdf_path=pdf_path, image_prompt_file=args.prompt,
    )  # fmt: skip
    gold_dict = to_gold_dict(args.doc, args.pages, consensus, split=args.split, source=args.source)
    audit_md = audit_markdown(args.doc, args.pages, consensus, rejected)
    yaml_path, md_path = write_outputs(args.doc, gold_dict, audit_md, out_dir=args.out_dir)

    cost = llm.usage_metrics().get("usage_cost_usd", 0.0)
    kept = len(gold_dict["observations"])
    unanimous = sum(1 for c in consensus if c.kept is not None and c.votes == len(JURY))
    dropped = sum(1 for c in consensus if c.kept is None)
    print(
        f"{yaml_path}: {kept} observations ({unanimous} unanimous, {kept - unanimous} 2/3, "
        f"{dropped} dropped, {len(rejected)} rejected), audit {md_path.name}, jury ${cost:.3f}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
