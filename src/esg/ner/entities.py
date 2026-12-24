"""Stage `entities`: the named entities of each report -> data/processed/entities/.

For every doc_id in params.yaml `active_docs` (or given with `--docs`) the stage reads the clean
output's headings, paragraphs, list items, captions and footnotes, extracts entities with the
LLM chosen in E7 and E8 (configs/ner.yaml), and groups the mentions into entities: one per label
and name, with every page and character span where it occurs. A name written with its
abbreviation ("Responsible Business Alliance (RBA)") becomes one entity with an alias. It writes:

- `data/processed/entities/<doc_id>.jsonl`: one entity per line
- `data/processed/entities/<doc_id>.meta.json`, last: fingerprints of the inputs, counts, duration

A report is skipped when its meta records the same clean output, settings, prompt and code.
The LLM runs locally through Ollama.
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
from esg.extraction import llm
from esg.extraction.kpi import ollama_running, read_elements
from esg.ner import extractors, names, spans
from esg.ner.extractors import SCOPE, LLMExtractor, Mention, config
from esg.parsing.clean import OUT_DIR as CLEAN_DIR
from esg.parsing.parse import select_docs, write_atomic
from esg.stages import code_fingerprint, each_document, only_run

OUT_DIR = paths.PROCESSED / "entities"
# The code that turns a clean report into entities, with this module: a change redoes them.
CODE = [extractors, names, spans]
ABBREVIATION_GAP = re.compile(r"\s*\(\s*$")


@dataclass
class Entity:
    doc_id: str
    label: str
    name: str
    aliases: list[str] = field(default_factory=list)
    pages: list[int] = field(default_factory=list)
    mentions: list[dict] = field(default_factory=list)  # element_id, page, start, end, text
    context: str = ""  # what the report says about it, in a few words, written by the model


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


def group(
    doc_id: str,
    mentions: Sequence[Mention],
    elements: Sequence[dict],
    contexts: dict[tuple[str, str], str] | None = None,
) -> list[Entity]:
    """One entity per label and name, an abbreviation folded into its full name, in order of
    first mention, with the context of its name or, failing that, of an alias."""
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
    contexts = contexts or {}
    for entity in entities.values():
        entity.pages.sort()
        names = [entity.name, *entity.aliases]
        entity.context = next((c for n in names if (c := contexts.get((entity.label, n)))), "")
    return list(entities.values())


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs(doc_id: str, clean_dir: Path = CLEAN_DIR) -> dict[str, str]:
    """Fingerprints of everything the entities depend on."""
    settings = config()
    return {
        "clean": sha256(clean_dir / f"{doc_id}.jsonl"),
        "settings": hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest(),
        "prompt": sha256(paths.ROOT / "prompts" / settings["models"]["llm"]["prompt"]),
        "code": code_fingerprint(*CODE, sys.modules[__name__]),
    }


def is_up_to_date(doc_id: str, out_dir: Path, clean_dir: Path = CLEAN_DIR) -> bool:
    meta = out_dir / f"{doc_id}.meta.json"
    if not meta.exists() or not (out_dir / f"{doc_id}.jsonl").exists():
        return False
    return json.loads(meta.read_text(encoding="utf-8"))["inputs"] == inputs(doc_id, clean_dir)


def extract_report(
    doc_id: str, clean_dir: Path = CLEAN_DIR, extractor: Any = None
) -> tuple[list[Entity], dict[str, Any]]:
    """The entities of one report, and the run's metadata."""
    start = time.perf_counter()
    llm.USAGE.clear()
    elements = in_scope(read_elements(doc_id, clean_dir))
    extractor = extractor or LLMExtractor()
    result = extractor.extract(doc_id, elements)
    found = group(doc_id, result.mentions, elements, result.contexts)
    meta = {
        "doc_id": doc_id,
        "inputs": inputs(doc_id, clean_dir),
        "model": extractor.run_config["model"],
        "prompt": extractor.prompt_file,
        "unit": extractor.unit,
        "n_elements": len(elements),
        "n_mentions": len(result.mentions),
        "n_entities": len(found),
        "n_with_context": sum(bool(e.context) for e in found),
        "stats": dict(result.stats),
        "seconds": round(time.perf_counter() - start, 1),
        "usage": llm.usage_metrics(),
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
    if todo and llm.is_local(config()["models"]["llm"]["name"]) and not ollama_running():
        print("Ollama is not running: start it with `brew services start ollama`", file=sys.stderr)
        return 1

    def work(doc_id: str) -> None:
        found, meta = extract_report(doc_id, clean_dir)
        write_outputs(doc_id, found, meta, out_dir)
        print(
            f"{doc_id}: {meta['n_entities']} entities ({meta['n_mentions']} mentions)"
            f" in {meta['seconds']} s -> {out_dir}"
        )

    with only_run("entities"):
        return each_document(todo, work)


if __name__ == "__main__":
    sys.exit(main())
