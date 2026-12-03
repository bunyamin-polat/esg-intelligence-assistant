"""Stage `entities`: the named entities of each report, each with a one-sentence definition
-> data/processed/entities/.

For every doc_id in params.yaml `active_docs` (or given with `--docs`) the stage reads the clean
output's headings, paragraphs, list items, captions and footnotes, extracts entities with the
LLM chosen in E7 and E8 (configs/ner.yaml), and groups the mentions into entities: one per label
and name, with every page and character span where it occurs. A name written with its
abbreviation ("Responsible Business Alliance (RBA)") becomes one entity with an alias. Each
entity then gets a definition (esg.ner.definitions). It writes:

- `data/processed/entities/<doc_id>.jsonl`: one entity per line
- `data/processed/entities/definitions.json`: the definitions cache, shared by all reports
- `data/processed/entities/<doc_id>.meta.json`, last: fingerprints of the inputs, counts, duration

A report is skipped when its meta records the same clean output, settings, prompts and code.
The LLM runs locally through Ollama; the definitions ask the English Wikipedia's API.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from esg import paths
from esg.extraction.kpi import ollama_running, read_elements
from esg.ner import definitions, extractors, names
from esg.ner.extractors import SCOPE, LLMExtractor, Mention, config
from esg.parsing.clean import OUT_DIR as CLEAN_DIR
from esg.parsing.parse import select_docs, write_atomic

OUT_DIR = paths.PROCESSED / "entities"
CACHE = OUT_DIR / "definitions.json"
ABBREVIATION_GAP = re.compile(r"\s*\(\s*$")


@dataclass
class Entity:
    doc_id: str
    label: str
    name: str
    aliases: list[str] = field(default_factory=list)
    pages: list[int] = field(default_factory=list)
    mentions: list[dict] = field(default_factory=list)  # element_id, page, start, end, text
    description: str = ""
    source: str = ""  # wikipedia · report · none
    url: str = ""
    description_page: int | None = None  # for source report


def in_scope(elements: Sequence[dict]) -> list[dict]:
    return [e for e in elements if e["type"] in SCOPE and e["text"].strip()]


def abbreviations(mentions: Sequence[Mention], text_of: dict[str, str]) -> dict[tuple, str]:
    """(label, abbreviation) -> full name, where the text writes "Full Name (ABBR)"."""
    found: dict[tuple, str] = {}
    by_element: dict[str, list[Mention]] = {}
    for m in mentions:
        by_element.setdefault(m.element_id, []).append(m)
    for element_id, ms in by_element.items():
        text = text_of[element_id]
        for full in ms:
            for short in ms:
                if (
                    short.label == full.label
                    and short.start > full.end
                    and ABBREVIATION_GAP.match(text[full.end : short.start])
                    and text[short.end : short.end + 1] == ")"
                    and len(short.text) < len(full.text)
                ):
                    found.setdefault((short.label, short.text), full.text)
    return found


def group(doc_id: str, mentions: Sequence[Mention], elements: Sequence[dict]) -> list[Entity]:
    """One entity per label and name, an abbreviation folded into its full name, in order of
    first mention."""
    page_of = {e["element_id"]: e["page"] for e in elements}
    text_of = {e["element_id"]: e["text"] for e in elements}
    short = abbreviations(mentions, text_of)
    entities: dict[tuple[str, str], Entity] = {}
    for m in mentions:
        name = short.get((m.label, m.text), m.text)
        entity = entities.setdefault((m.label, name), Entity(doc_id, m.label, name))
        if m.text != name and m.text not in entity.aliases:
            entity.aliases.append(m.text)
        page = page_of[m.element_id]
        entity.mentions.append(asdict(m) | {"page": page})
        if page not in entity.pages:
            entity.pages.append(page)
    for entity in entities.values():
        entity.pages.sort()
    return list(entities.values())


def passages(entity: Entity, text_of: dict[str, str]) -> list[tuple[int, str]]:
    seen, out = set(), []
    for m in entity.mentions:
        if m["element_id"] not in seen:
            seen.add(m["element_id"])
            out.append((m["page"], text_of[m["element_id"]]))
    return out


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs(doc_id: str, clean_dir: Path = CLEAN_DIR) -> dict[str, str]:
    """Fingerprints of everything the entities depend on."""
    settings = config()
    prompts = [
        settings["models"]["llm"]["prompt"],
        settings["definitions"]["choose_prompt"],
        settings["definitions"]["report_prompt"],
    ]
    code = [extractors.__file__, names.__file__, definitions.__file__, __file__]
    return {
        "clean": sha256(clean_dir / f"{doc_id}.jsonl"),
        "settings": hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest(),
        "prompts": hashlib.sha256(
            "".join(sha256(paths.ROOT / "prompts" / p) for p in prompts).encode()
        ).hexdigest(),
        "code": hashlib.sha256("".join(sha256(Path(f)) for f in code).encode()).hexdigest(),
    }


def is_up_to_date(doc_id: str, out_dir: Path, clean_dir: Path = CLEAN_DIR) -> bool:
    meta = out_dir / f"{doc_id}.meta.json"
    if not meta.exists() or not (out_dir / f"{doc_id}.jsonl").exists():
        return False
    return json.loads(meta.read_text(encoding="utf-8"))["inputs"] == inputs(doc_id, clean_dir)


def extract_report(
    doc_id: str,
    cache: dict[str, dict],
    clean_dir: Path = CLEAN_DIR,
    extractor: Any = None,
    definer: Any = None,
) -> tuple[list[Entity], dict[str, Any]]:
    """The entities of one report with their definitions, and the run's metadata."""
    start = time.perf_counter()
    elements = in_scope(read_elements(doc_id, clean_dir))
    extractor = extractor or LLMExtractor()
    result = extractor.extract(doc_id, elements)
    found = group(doc_id, result.mentions, elements)
    seconds_extraction = time.perf_counter() - start
    text_of = {e["element_id"]: e["text"] for e in elements}
    to_define = [
        definitions.Entity(doc_id, e.label, e.name, passages(e, text_of), tuple(e.aliases))
        for e in found
    ]
    definer = definer or definitions.Definer()
    defined = definer.define(to_define, cache)
    for entity, d in zip(found, defined, strict=True):
        entity.description, entity.source, entity.url = d.description, d.source, d.url
        entity.description_page = d.page
    meta = {
        "doc_id": doc_id,
        "inputs": inputs(doc_id, clean_dir),
        "model": extractor.run_config["model"],
        "prompt": extractor.prompt_file,
        "unit": extractor.unit,
        "n_elements": len(elements),
        "n_mentions": len(result.mentions),
        "n_entities": len(found),
        "sources": {s: sum(e.source == s for e in found) for s in ("wikipedia", "report", "none")},
        "stats": dict(result.stats) | dict(getattr(definer, "stats", {})),
        "seconds_extraction": round(seconds_extraction, 1),
        "seconds": round(time.perf_counter() - start, 1),
    }
    return found, meta


def write_outputs(doc_id: str, found: list[Entity], meta: dict, out_dir: Path = OUT_DIR) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    lines = "".join(json.dumps(asdict(e), ensure_ascii=False) + "\n" for e in found)
    write_atomic(out_dir / f"{doc_id}.jsonl", lines)
    write_atomic(out_dir / f"{doc_id}.meta.json", json.dumps(meta, indent=2) + "\n")  # last


def read_entities(doc_id: str, out_dir: Path = OUT_DIR) -> list[dict[str, Any]]:
    path = out_dir / f"{doc_id}.jsonl"
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def main(
    argv: list[str] | None = None, out_dir: Path = OUT_DIR, clean_dir: Path = CLEAN_DIR
) -> int:
    docs = select_docs(argv)
    todo = [d for d in docs if not is_up_to_date(d, out_dir, clean_dir)]
    for doc_id in sorted(set(docs) - set(todo)):
        print(f"{doc_id}: up to date, skipped")
    if todo and not ollama_running():
        print("Ollama is not running: start it with `brew services start ollama`", file=sys.stderr)
        return 1
    cache_path = out_dir / CACHE.name
    cache = definitions.read_cache(cache_path)
    for doc_id in todo:
        try:
            found, meta = extract_report(doc_id, cache, clean_dir)
        finally:
            definitions.write_cache(cache_path, cache)  # keep what was looked up, even on error
        write_outputs(doc_id, found, meta, out_dir)
        print(
            f"{doc_id}: {meta['n_entities']} entities ({meta['n_mentions']} mentions; definitions"
            f" {meta['sources']}) in {meta['seconds']} s -> {out_dir}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
