"""Split a report's clean elements into chunks for retrieval, in one of three ways (E5):

- element: each paragraph, list item, footnote or table is a chunk, under its section path.
  Elements shorter than MIN_WORDS (chart labels, a number and its caption) join the elements
  after them in the same section on the same page.
- fixed: the report's text in reading order, cut into windows of `size` words that overlap by
  `overlap` words, with no regard for sections or tables. The classic baseline.
- section: the elements of a section together, under its section path, up to `size` words;
  a longer section is split between elements.

Tables are never split: in "element" and "section" a table is a chunk of its own. Every chunk
keeps the pages, element ids and boxes of the elements it holds, so an answer can cite its
source and the app can highlight it. 380 words are about 512 tokens of English text.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

STRATEGIES = ("element", "fixed", "section")
MIN_WORDS = 30
SIZE = 380
OVERLAP = 50

Box = tuple[int, tuple[float, ...]]  # page, [left, top, right, bottom] in PDF points


@dataclass(frozen=True)
class Chunk:
    chunk_id: str  # <doc_id>:<strategy>:<n>
    doc_id: str
    strategy: str
    text: str  # what is indexed and what the LLM reads
    pages: tuple[int, ...]
    element_ids: tuple[str, ...]
    boxes: tuple[Box, ...]


def boxes_of(element: dict[str, Any]) -> list[Box]:
    boxes = element.get("boxes") or [{"page": element["page"], "bbox": element["bbox"]}]
    return [(b["page"], tuple(b["bbox"])) for b in boxes]


def section_of(element: dict[str, Any]) -> str:
    return " › ".join(element.get("section_path") or [])


def n_words(text: str) -> int:
    return len(text.split())


def make_chunk(doc_id: str, strategy: str, n: int, text: str, elements: list[dict]) -> Chunk:
    ids = tuple(dict.fromkeys(e["element_id"] for e in elements))
    boxes = tuple(dict.fromkeys(b for e in elements for b in boxes_of(e)))
    pages = tuple(sorted({page for page, _ in boxes}))
    return Chunk(f"{doc_id}:{strategy}:{n}", doc_id, strategy, text, pages, ids, boxes)


def grouped(groups: Iterable[list[dict]], doc_id: str, strategy: str) -> list[Chunk]:
    """One chunk per group of elements: their section path, then their texts."""
    chunks = []
    for group in groups:
        path = section_of(group[0])
        body = "\n".join(e["text"] for e in group)
        text = f"{path}\n{body}" if path else body
        chunks.append(make_chunk(doc_id, strategy, len(chunks), text, group))
    return chunks


def element_groups(elements: list[dict]) -> Iterable[list[dict]]:
    buffer: list[dict] = []
    for e in elements:
        if buffer and (
            e["type"] == "table"
            or section_of(e) != section_of(buffer[0])
            or e["page"] != buffer[0]["page"]
        ):
            yield buffer
            buffer = []
        if e["type"] == "table":
            yield [e]
            continue
        buffer.append(e)
        if sum(n_words(x["text"]) for x in buffer) >= MIN_WORDS:
            yield buffer
            buffer = []
    if buffer:
        yield buffer


def section_groups(elements: list[dict], size: int) -> Iterable[list[dict]]:
    buffer: list[dict] = []
    for e in elements:
        too_long = sum(n_words(x["text"]) for x in buffer) + n_words(e["text"]) > size
        if buffer and (e["type"] == "table" or section_of(e) != section_of(buffer[0]) or too_long):
            yield buffer
            buffer = []
        if e["type"] == "table":
            yield [e]
        else:
            buffer.append(e)
    if buffer:
        yield buffer


def fixed_chunks(elements: list[dict], doc_id: str, size: int, overlap: int) -> list[Chunk]:
    """Windows over the words of the whole report; headings are plain text here."""
    stream: list[tuple[str, int]] = []  # word, index of its element
    for i, e in enumerate(elements):
        stream.extend((word, i) for word in e["text"].lstrip("#").split())
    chunks = []
    for start in range(0, len(stream), size - overlap):
        window = stream[start : start + size]
        members = [elements[i] for i in dict.fromkeys(i for _, i in window)]
        text = " ".join(word for word, _ in window)
        chunks.append(make_chunk(doc_id, "fixed", len(chunks), text, members))
        if start + size >= len(stream):
            break
    return chunks


def chunk_elements(
    elements: list[dict], strategy: str, size: int = SIZE, overlap: int = OVERLAP
) -> list[Chunk]:
    """The chunks of one report's clean elements (in reading order) for a strategy."""
    if strategy not in STRATEGIES:
        raise ValueError(f"unknown chunking strategy {strategy!r}")
    if not elements:
        return []
    doc_id = elements[0]["doc_id"]
    if strategy == "fixed":
        return fixed_chunks(elements, doc_id, size, overlap)
    content = [e for e in elements if e["type"] != "section_header" and e["text"].strip()]
    if strategy == "element":
        return grouped(element_groups(content), doc_id, strategy)
    return grouped(section_groups(content, size), doc_id, strategy)
