"""Stage `kpi`: extract the environmental KPIs of each report -> data/processed/kpi/.

For every report the pipeline builds (or given with `--docs`) the stage reads the clean
tables, runs the method chosen by experiments E1-E4 (configs/models.yaml: the hybrid LLM mapper,
D59), checks the values (`esg.extraction.checks`) and writes two files:

- `<doc_id>.jsonl`: one observation per line, with its value, unit, standard value, year,
  boundary, source page, table, row, column and cell box, and the checks' flags
- `<doc_id>.meta.json`: fingerprints of the inputs, the model settings, counts and duration

A report whose tables write decimals with a comma ("1.234,5") gets no values and a `note` in its
meta that says why (`values.number_format`): the cells are read as US reports write numbers.

A report is skipped when its meta records the same clean output, schema, prompt, mapper
settings and extraction code. The model runs through OpenRouter by default (configs/models.yaml);
with a local model, Ollama has to be running. Up to `llm_calls.kpi.parallel` tables (params.yaml)
are asked at once.
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from typing import Any

import httpx

from esg import llm, paths
from esg.extraction import (
    charts,
    checks,
    counts,
    mapper,
    pdf_tables,
    records,
    rules,
    tables,
    values,
)
from esg.extraction import schema as kpi_schema
from esg.extraction.schema import load_schema
from esg.parsing.clean import OUT_DIR as CLEAN_DIR
from esg.parsing.parse import select_docs, write_atomic
from esg.stages import code_fingerprint, each_document, only_run

OUT_DIR = paths.KPI


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# The code that turns a clean report into KPI values: a change to it redoes the reports.
CODE = [mapper, tables, pdf_tables, values, checks, kpi_schema, records, rules, counts, charts]


def inputs(doc_id: str, clean_dir: Path = CLEAN_DIR) -> dict[str, str]:
    """Fingerprints of everything the result depends on: the clean report, the schema, the
    prompt, the mapper's own settings in configs/models.yaml (not the other roles') and the
    code. The call settings in params.yaml (calls at once, timeout) change only the speed."""
    config = llm.model_config()
    return {
        "clean": sha256(clean_dir / f"{doc_id}.jsonl"),
        "schema": sha256(paths.KPI_SCHEMA),
        "prompt": sha256(llm.PROMPTS / mapper.prompt_file(mapper.MAPPER, config)),
        "settings": hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest(),
        "code": code_fingerprint(*CODE, sys.modules[__name__]),
    }


def is_up_to_date(doc_id: str, out_dir: Path, clean_dir: Path = CLEAN_DIR) -> bool:
    meta = out_dir / f"{doc_id}.meta.json"
    if not meta.exists() or not (out_dir / f"{doc_id}.jsonl").exists():
        return False
    return json.loads(meta.read_text(encoding="utf-8"))["inputs"] == inputs(doc_id, clean_dir)


def ollama_running(host: str = "http://127.0.0.1:11434") -> bool:
    try:
        return httpx.get(f"{host}/api/version", timeout=3).status_code == 200
    except httpx.HTTPError:
        return False


def read_elements(doc_id: str, clean_dir: Path = CLEAN_DIR) -> list[dict[str, Any]]:
    with (clean_dir / f"{doc_id}.jsonl").open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def table_cells(elements: list[dict[str, Any]]) -> list[str]:
    return [c["text"] for e in elements if e.get("type") == "table" for c in e.get("cells", [])]


def format_note(found: values.NumberFormat) -> str:
    shown = ", ".join(f'"{text}"' for text in dict.fromkeys(found.decimal_comma[:5]))
    return (
        f"No KPIs read: {len(found.decimal_comma)} table cells write decimals with a comma"
        f" ({shown}), and the app reads numbers as US reports write them (1,234.5)"
    )


def extract_report(doc_id: str, clean_dir: Path = CLEAN_DIR) -> tuple[list[dict], dict]:
    """The checked observations of one report as records, and the run's metadata."""
    schema = load_schema()
    stats: Counter[str] = Counter()
    start = time.perf_counter()
    llm.USAGE.clear()
    elements = read_elements(doc_id, clean_dir)
    written = values.number_format(table_cells(elements))
    found = (
        mapper.extract(mapper.MAPPER, doc_id, elements, schema, stats) if written.readable else []
    )
    stats["not_a_share"] = sum(checks.not_a_share(obs, schema) for obs in found)
    checked = checks.check(found, schema)
    config = llm.model_config()
    meta = {
        "doc_id": doc_id,
        "inputs": inputs(doc_id, clean_dir),
        "method": mapper.MAPPER,
        "model": config["model"],
        "prompt": mapper.prompt_file(mapper.MAPPER, config),
        "n_observations": len(checked),
        "flags": dict(Counter(f for obs in checked for f in obs.flags)),
        "stats": dict(stats),
        "seconds": round(time.perf_counter() - start, 1),
        "usage": llm.usage_metrics(),
        "number_format": {
            "comma_grouped": written.comma_grouped,
            "decimal_comma": len(written.decimal_comma),
            "readable": written.readable,
        },
    }
    if not written.readable:
        meta["note"] = format_note(written)
    return [asdict(obs) for obs in checked], meta


def write_outputs(doc_id: str, records: list[dict], meta: dict, out_dir: Path = OUT_DIR) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    lines = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records)
    write_atomic(out_dir / f"{doc_id}.jsonl", lines)
    write_atomic(out_dir / f"{doc_id}.meta.json", json.dumps(meta, indent=2) + "\n")  # last


def main(
    argv: list[str] | None = None, out_dir: Path = OUT_DIR, clean_dir: Path = CLEAN_DIR
) -> int:
    docs = select_docs(argv)
    todo = [doc_id for doc_id in docs if not is_up_to_date(doc_id, out_dir, clean_dir)]
    for doc_id in sorted(set(docs) - set(todo)):
        print(f"{doc_id}: up to date, skipped")
    if todo and llm.is_local(llm.model_config()["model"]) and not ollama_running():
        print("Ollama is not running: start it with `brew services start ollama`", file=sys.stderr)
        return 1

    def work(doc_id: str) -> None:
        records, meta = extract_report(doc_id, clean_dir)
        write_outputs(doc_id, records, meta, out_dir)
        print(
            f"{doc_id}: {meta['n_observations']} observations in {meta['seconds']} s,"
            f" flags {meta['flags'] or 'none'} -> {out_dir}"
        )
        if meta.get("note"):
            print(f"{doc_id}: {meta['note']}")
        if meta["stats"].get("cells_not_read"):
            print(
                f"{doc_id}: {meta['stats']['cells_not_read']} cells of mapped rows hold digits"
                " but no single value, so they were skipped"
            )

    with only_run("kpi"):
        return each_document(todo, work)


if __name__ == "__main__":
    sys.exit(main())
