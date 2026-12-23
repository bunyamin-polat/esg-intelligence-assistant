"""LLM methods of experiment E1. Prompts are files in prompts/, the model is in
configs/models.yaml (Ollama, temperature 0, output constrained to a JSON schema).

- `llm_mapper` (hybrid): the model names the metric each table row reports. Code reads the
  values from the year columns, finds the unit and checks each mapping: the row exists and the
  label the model quotes is that row's label. Numbers never come from the model.
- `llm_writer`: the model writes metric, year and value itself. Code converts the unit and looks
  for the number in the table to cite its cell; a number the table does not hold is ungrounded.

Both see the same tables as the rules: those whose header names years (`tables.layout`). The
model call is the one function `ask`, so tests replace it and run without Ollama.

`ask` serves every LLM role of the project. A model named `openrouter:<id>`, such as
`openrouter:google/gemini-4-hydrogen`, runs through OpenRouter's API (key OPENROUTER_API_KEY in
.env, experiment E12); any other name is a local Ollama model. Every call adds its tokens and,
for OpenRouter, its cost in US dollars to `USAGE`, which the evaluations log to MLflow and the
stages write to their metadata, with the calls' seconds, the slowest call, and the attempts that
timed out or failed and were tried again. A role's `timeout` (seconds per attempt) and `retries`
in configs/models.yaml bound how long a call can wait; a retry and a slow call are printed.
"""

from __future__ import annotations

import os
import re
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from pathlib import Path
from typing import Any, Literal

import httpx
import yaml
from pydantic import BaseModel

from esg import paths
from esg.extraction import pdf_tables
from esg.extraction.checks import method_not_stated
from esg.extraction.pdf_tables import readable
from esg.extraction.records import Observation
from esg.extraction.rules import match_metric
from esg.extraction.schema import Schema
from esg.extraction.tables import (
    Grid,
    Layout,
    group_rows_above,
    header_of,
    labels_agree,
    row_unit,
    sections,
    unit_text,
)
from esg.extraction.values import parse_value

MAPPER, WRITER = "llm_mapper", "llm_writer"
OPENROUTER = "openrouter:"
OPENROUTER_URL = "https://openrouter.ai/api/v1"
USAGE: Counter = Counter()  # calls, tokens, cost, seconds and retries of the calls so far
_USAGE_LOCK = threading.Lock()  # calls may run in threads
TIMEOUT_S = 300  # per attempt, unless the role's config says otherwise
RETRIES = 3
SLOW_CALL_S = 60  # a call that takes longer is printed
BACKOFF_S = 2  # before a second attempt; doubled for each further one
# Errors worth a second attempt (by the OpenAI client's class names): the call timed out, the
# connection dropped, the provider was busy or failed. Any other error is raised at once.
RETRYABLE = ("APITimeoutError", "APIConnectionError", "RateLimitError", "InternalServerError")
# API models cannot switch thinking off (OpenRouter: "reasoning is mandatory"); at effort "low"
# most think little, but the answer's token bound has to leave them room for it
REASONING_HEADROOM = 4096
NO_SAMPLING = ("openai/", "anthropic/")  # API models that take no temperature or seed
MODELS = paths.ROOT / "configs" / "models.yaml"
PROMPTS = paths.ROOT / "prompts"
Boundary = Literal["ghg_protocol", "company_specific"]


def models() -> dict[str, Any]:
    return yaml.safe_load(MODELS.read_text(encoding="utf-8"))


def resolve(model: str) -> str:
    """A role's model: `llm` stands for the model configs/models.yaml names once for every role."""
    return str(models()["llm"]) if model == "llm" else model


def model_config(role: str = "kpi_mapper") -> dict[str, Any]:
    """A role's settings with its model resolved, so a fingerprint hashes the model itself."""
    config = models()[role]
    return config | {"model": resolve(config["model"])} if "model" in config else config


def servers() -> dict[str, dict[str, Any]]:
    """The OpenAI-compatible servers of your own (configs/models.yaml `servers`)."""
    return models().get("servers") or {}


def provider(model: str) -> tuple[str, str]:
    """Where a model runs and its id there: ("openrouter", id), a server's name and the id, or
    ("ollama", name) for `ollama:<name>` and for a name with no provider ("qwen3.8:27b")."""
    name, sep, rest = model.partition(":")
    if sep and (name in ("openrouter", "ollama") or name in servers()):
        return name, rest
    return "ollama", model


@cache
def output_models(metric_keys: tuple[str, ...]) -> tuple[type[BaseModel], type[BaseModel]]:
    """Pydantic models of the two answers; `metric` may only be one of the schema's keys."""
    Metric = Literal[metric_keys]  # type: ignore[valid-type]

    class RowMapping(BaseModel):
        row: int
        label: str
        metric: Metric
        unit: str
        boundary: Boundary
        combined_with: list[Metric] = []

    class TableRows(BaseModel):
        rows: list[RowMapping]

    class WrittenValue(BaseModel):
        label: str
        metric: Metric
        fiscal_year: int
        value: float
        unit: str
        boundary: Boundary

    class TableValues(BaseModel):
        values: list[WrittenValue]

    return TableRows, TableValues


def metric_lines(schema: Schema) -> str:
    return "\n".join(
        f"- {m.key}: {m.name}. {m.definition} Typical labels: {'; '.join(m.labels)}."
        for m in schema.metrics.values()
    )


def table_text(grid: Grid) -> str:
    """Rows as "row N: cK: text | ...", a spanning cell once, empty cells left out."""
    lines = []
    for row in grid.rows:
        seen, parts = set(), []
        for col in range(grid.n_cols):
            cell = grid.cell(row, col)
            if cell is None or id(cell) in seen or not cell["text"].strip():
                continue
            seen.add(id(cell))
            parts.append(f"c{col}: {cell['text'].strip()}")
        if parts:
            lines.append(f"row {row}: " + " | ".join(parts))
    return "\n".join(lines)


def pdf_of(doc_id: str) -> Path | None:
    """The report's PDF from the manifest; None for a report the catalogue does not hold. A
    catalogued report whose PDF is not on disk fails here: without it, a garbled table is not
    rebuilt from the PDF's words (E4) and its values are lost without a word (T172)."""
    from esg.ingestion.manifest import load_reports

    report = next((r for r in load_reports() if r.doc_id == doc_id), None)
    if report is None:
        return None
    if not report.pdf_path().exists():
        raise FileNotFoundError(f"{doc_id}: its PDF is not on disk ({report.pdf_path()})")
    return report.pdf_path()


def prompt_file(method: str, config: dict[str, Any], prompt: str | None = None) -> str:
    """The prompt file for `method`: `prompt` if given, else the one configs/models.yaml names."""
    return prompt or config["prompts"][method]


def build_prompt(prompt: str, schema: Schema, doc_id: str, table: dict, grid: Grid) -> str:
    text = (PROMPTS / prompt).read_text(encoding="utf-8")
    fills = {
        "metrics": metric_lines(schema),
        "report": doc_id,
        "page": str(table["page"]),
        "section": " › ".join(table.get("section_path") or []) or "-",
        "table": table_text(grid),
    }
    for key, value in fills.items():
        text = text.replace("{{" + key + "}}", value)
    return text


def is_local(model: str) -> bool:
    """Whether a model runs on this machine through Ollama (needs Ollama running)."""
    return provider(model)[0] == "ollama"


def secret(name: str) -> str | None:
    """An environment variable, else its line in the project's .env file (never committed)."""
    if name in os.environ:
        return os.environ[name]
    env = paths.ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() == name:
                return value.strip().strip('"').strip("'")
    return None


def note_provider(response: httpx.Response) -> None:
    """Count which provider answered an OpenRouter call, as `usage_provider_<name>`: the reply's
    `provider` field, which LangChain drops. Runs that differ can then be traced to providers."""
    if response.status_code != 200 or not response.request.url.path.endswith("/completions"):
        return
    try:
        response.read()
        provider = response.json().get("provider")
    except Exception:  # the count must never break a call
        return
    if provider:
        add_usage(**{"provider_" + re.sub(r"[^A-Za-z0-9_.-]", "_", str(provider)): 1})


@cache
def openrouter_http() -> httpx.Client:
    """One HTTP client for every OpenRouter call: its connections are reused across calls, and
    it notes the provider of each reply."""
    return httpx.Client(event_hooks={"response": [note_provider]})


def routing(config: dict[str, Any]) -> dict[str, Any]:
    """Which OpenRouter providers may serve a call: those that support the parameters asked for
    (the JSON schema); if the config names them, those at its `quantizations`; and if it names
    `providers`, only those, in that order, with no fallback to others (E21: the same table
    mapped by different providers gave different answers, T131)."""
    out: dict[str, Any] = {"require_parameters": True}
    if config.get("quantizations"):
        out["quantizations"] = config["quantizations"]
    if config.get("providers"):
        out |= {"order": list(config["providers"]), "allow_fallbacks": False}
    return out


def next_provider(config: dict[str, Any]) -> dict[str, Any]:
    """The config with its first pinned provider moved last, so a call asked again goes to the
    next one; unchanged when it pins none or one."""
    pinned = list(config.get("providers") or [])
    return config | {"providers": pinned[1:] + pinned[:1]} if len(pinned) > 1 else config


def chat_model(config: dict[str, Any]) -> Any:
    """The LangChain chat model a config names: OpenRouter, a server of your own, or Ollama
    (`provider`). `num_predict` bounds the answer's tokens: a model caught repeating itself inside
    a JSON string stops there, and the cut answer fails to parse instead of running for ever."""
    model = resolve(config["model"])
    where, model_id = provider(model)
    if where not in ("openrouter", "ollama"):
        from langchain_openai import ChatOpenAI  # imported here: only API runs need it

        server = servers()[where]
        key = secret(server["key"]) if server.get("key") else None
        return ChatOpenAI(
            model=model_id,
            base_url=server["base_url"],
            api_key=key or "none",  # a local server may take no key
            temperature=config["temperature"],
            seed=config.get("seed"),
            max_tokens=config.get("num_predict"),
            timeout=config.get("timeout", TIMEOUT_S),
            max_retries=0,  # `ask` retries, so each attempt is seen
        )
    if where == "openrouter":
        from langchain_openai import ChatOpenAI  # imported here: only API runs need it

        key = secret("OPENROUTER_API_KEY")
        if not key:
            raise RuntimeError("OPENROUTER_API_KEY is not set: add it to .env")
        # GPT's and Claude's endpoints take no temperature or seed while they reason, and their
        # reasoning cannot be switched off: asked for either, no provider takes the call
        fixed = not model_id.startswith(NO_SAMPLING)
        return ChatOpenAI(
            model=model_id,
            base_url=OPENROUTER_URL,
            api_key=key,
            temperature=config["temperature"] if fixed else None,
            seed=config.get("seed") if fixed else None,
            max_tokens=config["num_predict"] + REASONING_HEADROOM
            if config.get("num_predict")
            else None,
            timeout=config.get("timeout", TIMEOUT_S),
            max_retries=0,  # `ask` retries, so each attempt is seen
            http_client=openrouter_http(),
            # little or no thinking: the tasks are extraction and short answers; `usage` makes
            # OpenRouter report each call's cost
            extra_body={
                "reasoning": {"effort": config.get("reasoning_effort", "low")},
                "usage": {"include": True},
                "provider": routing(config),
            },
        )
    from langchain_ollama import ChatOllama  # imported here: only the LLM runs need it

    return ChatOllama(
        model=model_id,
        temperature=config["temperature"],
        num_ctx=config["num_ctx"],
        reasoning=config.get("reasoning"),
        seed=config.get("seed"),
        num_predict=config.get("num_predict"),
    )


def record_usage(message: Any) -> None:
    """Add a reply's token counts, and OpenRouter's cost of it, to `USAGE`."""
    with _USAGE_LOCK:
        _record_usage(message)


def _record_usage(message: Any) -> None:
    USAGE["calls"] += 1
    if message is not None and hasattr(message, "prompt_tokens"):  # an API usage record
        details = getattr(message, "completion_tokens_details", None)
        USAGE["input_tokens"] += message.prompt_tokens or 0
        cached = getattr(message, "prompt_tokens_details", None)
        USAGE["cached_input_tokens"] += getattr(cached, "cached_tokens", 0) or 0
        USAGE["output_tokens"] += message.completion_tokens or 0
        longest = max(USAGE["max_output_tokens"], message.completion_tokens or 0)
        USAGE["max_output_tokens"] = longest  # what a role's `num_predict` must stay above
        USAGE["reasoning_tokens"] += getattr(details, "reasoning_tokens", 0) or 0
        USAGE["cost_usd"] += float(getattr(message, "cost", 0.0) or 0.0)
        return
    usage = getattr(message, "usage_metadata", None) or {}
    USAGE["input_tokens"] += usage.get("input_tokens", 0)
    # read from the provider's prompt cache (a prefix sent before), billed at a lower price
    USAGE["cached_input_tokens"] += (usage.get("input_token_details") or {}).get("cache_read") or 0
    USAGE["output_tokens"] += usage.get("output_tokens", 0)
    USAGE["max_output_tokens"] = max(USAGE["max_output_tokens"], usage.get("output_tokens", 0))
    USAGE["reasoning_tokens"] += (usage.get("output_token_details") or {}).get("reasoning", 0)
    token_usage = (getattr(message, "response_metadata", None) or {}).get("token_usage") or {}
    USAGE["cost_usd"] += float(token_usage.get("cost") or 0.0)


def record_time(seconds: float, retried: str | None = None) -> None:
    """Add an attempt's seconds to `USAGE`; `retried` names the error of an attempt tried again."""
    with _USAGE_LOCK:
        USAGE["seconds"] += round(seconds, 1)
        USAGE["max_seconds"] = max(USAGE["max_seconds"], round(seconds, 1))
        if retried:
            USAGE["retries"] += 1
            USAGE["timeouts"] += retried == "APITimeoutError"


def add_usage(**counts: float) -> None:
    """Add counts to `USAGE` from a call that is not a chat reply, such as an embedding."""
    with _USAGE_LOCK:
        for key, value in counts.items():
            USAGE[key] += value


def usage_metrics() -> dict[str, float]:
    with _USAGE_LOCK:
        return {f"usage_{k}": float(v) for k, v in USAGE.items()}


def structured(config: dict[str, Any], output: type[BaseModel], method: str) -> Any:
    return chat_model(config).with_structured_output(output, method=method, include_raw=True)


def ask(prompt: str, output: type[BaseModel], config: dict[str, Any]) -> BaseModel | None:
    """The model's answer parsed into `output`, or None when it does not parse."""
    # "json_schema" constrains the answer to the schema; "function_calling" asks for a tool call
    # instead, for a model whose providers do not take a JSON schema
    method = config.get("structured_method", "json_schema")
    chain = structured(config, output, method)
    attempts = int(config.get("retries", RETRIES)) + 1
    reasked = False  # an answer that does not parse is asked once more
    for attempt in range(1, attempts + 1):
        start = time.perf_counter()
        try:
            reply = chain.invoke(prompt)
        except Exception as e:
            seconds = time.perf_counter() - start
            if type(e).__name__ in RETRYABLE and attempt < attempts:
                record_time(seconds, retried=type(e).__name__)
                why = f"attempt {attempt} failed after {seconds:.0f} s ({type(e).__name__})"
                print(
                    f"llm: {config.get('model')}: {why}; trying again", file=sys.stderr, flush=True
                )
                time.sleep(BACKOFF_S * 2 ** (attempt - 1))
                continue
            record_time(seconds)
            if unparsed(e):
                if not reasked and attempt < attempts:
                    reasked = reask(config, "cut at its bound or off its schema")
                    config = next_provider(config)
                    chain = structured(config, output, method)
                    continue
                return None
            raise
        seconds = time.perf_counter() - start
        record_time(seconds)
        if seconds > SLOW_CALL_S:
            slow = f"llm: {config.get('model')}: a call took {seconds:.0f} s"
            print(slow, file=sys.stderr, flush=True)
        record_usage(reply.get("raw"))
        if reply.get("parsed") is None and not reasked and attempt < attempts:
            reasked = reask(config, "that did not parse")
            config = next_provider(config)
            chain = structured(config, output, method)
            continue
        return reply.get("parsed")
    raise AssertionError("unreachable: the last attempt returns or raises")


def reask(config: dict[str, Any], why: str) -> bool:
    """Note that an answer is asked again: one that ran on to its token bound or ignored its
    schema is usually the model looping on one provider; asked again, the call often goes to
    another (T124: 3 of about 250 KPI answers), or to the next pinned one (`next_provider`)."""
    add_usage(reasked=1)
    print(f"llm: {config.get('model')}: an answer {why}; asking once more", file=sys.stderr)
    return True


def call_settings(stage: str) -> dict[str, Any]:
    """How a build stage calls the model (params.yaml `llm_calls`): `parallel` calls at once and
    `timeout_s` per attempt. They decide how fast a stage runs, not what it writes, so they live
    outside the configs the stages fingerprint."""
    if not paths.PARAMS.is_file():
        return {}
    params = yaml.safe_load(paths.PARAMS.read_text(encoding="utf-8")) or {}
    return dict((params.get("llm_calls") or {}).get(stage) or {})


def parallel_calls(stage: str) -> int:
    """How many model calls a stage runs at once: `ESG_LLM_PARALLEL_CALLS` (any stage, for
    experiments such as E20), else the stage's `parallel` in params.yaml, else 1."""
    value = os.environ.get("ESG_LLM_PARALLEL_CALLS") or call_settings(stage).get("parallel")
    return max(1, int(value or 1))


def with_call_settings(config: dict[str, Any], stage: str) -> dict[str, Any]:
    """A role's config with the stage's timeout, unless the role sets its own."""
    timeout = call_settings(stage).get("timeout_s")
    return config if timeout is None or "timeout" in config else config | {"timeout": timeout}


def in_parallel[T, R](fn: Callable[[T], R], items: Iterable[T], workers: int = 1) -> list[R]:
    """`fn` over `items`, the results in the items' order; up to `workers` run at once in
    threads. The first error is raised."""
    items = list(items)
    if workers <= 1 or len(items) <= 1:
        return [fn(x) for x in items]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(fn, items))


def unparsed(e: Exception) -> bool:
    """Whether an error is an answer that cannot be parsed, which counts as no answer: an API
    answer cut at its token bound, or one that ignores the schema (some providers return
    Markdown), like a local one. Its call is recorded."""
    if type(e).__name__ == "LengthFinishReasonError":
        record_usage(e.completion.usage)  # type: ignore[attr-defined]
        return True
    if type(e).__name__ in ("ValidationError", "JSONDecodeError", "OutputParserException"):
        record_usage(None)
        return True
    return False


def checked_rows(
    answer: Any, grid: Grid, lay: Layout, schema: Schema, stats: Counter, one_row: bool
) -> list[Any]:
    """The mappings that pass the checks: the row exists below the header and is no header
    itself, a header above it says which year each column holds (`tables.sections`), and the
    model quotes its label. With `one_row`, a table reports each metric once per boundary: of
    several rows with values mapped to it, the one whose label or group row is a schema label of
    the metric wins, else the first row."""
    found = sections(grid, lay)
    headers = {header for header, _ in found}
    passed = []
    for mapping in answer.rows:
        if mapping.row not in grid.rows or mapping.row <= lay.header_row:
            stats["rejected_no_row"] += 1
        elif mapping.row in headers or header_of(found, mapping.row) is None:
            stats["rejected_unread_section"] += 1
        elif not labels_agree(mapping.label, grid.text(mapping.row, 0)):
            stats["rejected_label"] += 1
        elif mapping.metric in OF_ELECTRICITY and share_of_all_energy(
            grid, header_of(found, mapping.row), mapping.row
        ):
            stats["rejected_share_of_all_energy"] += 1
        elif mapping.metric in OF_ALL_ENERGY and electricity_only(grid.text(mapping.row, 0)):
            stats["rejected_electricity_only"] += 1
        else:
            passed.append(mapping)
    if not one_row:
        return passed
    # A group row ("Category 1: ...") holds no values; it must not win over the row below it.
    passed = [
        m for m in passed
        if any(parse_value(grid.text(m.row, c)) for c in header_of(found, m.row).years)
    ]  # fmt: skip
    index = schema.label_index()

    def named(mapping: Any) -> bool:
        """Its label, or the group row it sits under, is a schema label of its metric: the
        "GHGP-aligned" row under "Total scope 3", not the one under "Category 1" (E21)."""
        labels = [grid.text(mapping.row, 0), *group_rows_above(grid, lay, mapping.row)[:1]]
        return any(match_metric(label, index) == mapping.metric for label in labels)

    best: dict[tuple[str, str], Any] = {}
    for mapping in sorted(passed, key=lambda m: m.row):
        key = (mapping.metric, mapping.boundary)
        if key not in best or (named(mapping) and not named(best[key])):  # a named row wins
            best[key] = mapping
    stats["rejected_duplicate"] += len(passed) - len(best)
    return sorted(best.values(), key=lambda m: m.row)


def as_set(
    cell: dict[str, Any] | None, table: dict[str, Any], pdf_path: Path | None, stats: Counter
) -> dict[str, Any] | None:
    """The cell with its text as the PDF sets it, where that splits its characters otherwise: a
    parser can glue a footnote mark drawn smaller and raised to its number ("3.31¹" read as
    "3.311"); the PDF keeps it apart ("3.31 1"). Only the splitting may change, never a
    character, so a box that also catches a neighbour's text changes nothing."""
    if cell is None or pdf_path is None or not cell.get("bbox") or table.get("source"):
        return cell  # a table rebuilt from the PDF's words already reads them so
    written = pdf_tables.cell_text(pdf_path, table["page"], cell["bbox"])
    if written == cell["text"] or written.replace(" ", "") != cell["text"].replace(" ", ""):
        return cell
    stats["cells_read_from_pdf"] += 1
    return cell | {"text": written}


def apply_rows(
    doc_id: str,
    table: dict,
    grid: Grid,
    lay: Layout,
    answer: Any,
    schema: Schema,
    stats: Counter,
    one_row: bool = True,
    pdf_path: Path | None = None,
) -> list[Observation]:
    """Observations from the rows the model mapped, values read from the year columns. With the
    PDF, a value cell is read from its characters (`as_set`). A total row left unmapped that adds
    up the table's Scope 1 and Scope 2 is read too (`scope_total`)."""
    out = []
    found = sections(grid, lay)
    mapped = set()
    for mapping in checked_rows(answer, grid, lay, schema, stats, one_row):
        mapped.add(mapping.row)
        row_lay = header_of(found, mapping.row)  # the header of the row's section
        label = grid.text(mapping.row, 0)
        dimension = schema.dimensions[schema.metrics[mapping.metric].dimension]
        unit_cell = unit_text(grid, row_lay, mapping.row)
        groups = group_rows_above(grid, row_lay, mapping.row)
        stated = not method_not_stated(mapping.metric, [label, *groups])
        unstated = () if stated else ("method_not_stated",)
        for col, year in row_lay.years.items():
            cell = as_set(grid.cell(mapping.row, col), table, pdf_path, stats)
            parsed = parse_value(cell["text"]) if cell else None
            if parsed is None:
                # digits but no single value (merged cells, "1.4M"): counted, so it is not silent
                if cell and any(ch.isdigit() for ch in cell["text"]):
                    stats["cells_not_read"] += 1
                continue
            unit = row_unit(dimension, parsed.percent, unit_cell, label, groups, mapping.unit)
            out.append(
                Observation.at_cell(
                    schema,
                    table,
                    cell,
                    row=mapping.row,
                    col=col,
                    doc_id=doc_id,
                    metric=mapping.metric,
                    fiscal_year=year,
                    value=parsed.value,
                    unit=unit,
                    label=label,
                    method=MAPPER,
                    footnote=parsed.footnote,
                    qualifier=parsed.qualifier,
                    boundary=mapping.boundary,
                    combined_with=tuple(mapping.combined_with),
                    flags=unstated,
                )
            )
    out += scope_total(doc_id, table, grid, found, out, mapped, schema, stats, pdf_path)
    return out


OF_ELECTRICITY = ("renewable_electricity_share",)  # its definition: electricity, not all energy
OF_ALL_ENERGY = ("energy_consumption",)  # its definition: fuels, electricity and heat
ELECTRIC = re.compile(r"electric", re.IGNORECASE)
ENERGY_USED = re.compile(  # "Energy consumption", "Total energy used", "Consumed energy"
    r"\benergy\b.*\b(consum|use)|\b(consum|use)\w*\b.*\benergy\b", re.IGNORECASE
)


def share_of_all_energy(grid: Grid, lay: Layout, row: int) -> bool:
    """Whether a share whose row and group rows do not say electricity sits in a table that
    reports all the energy used (a row of energy consumed, not electricity): then it is the
    renewable share of all energy, fuels and heat included, which the electricity metric is not
    (Nestle's "Energy consumed that is renewable energy (%)" beside "Energy consumption
    (gigajoules)"). A table whose consumption is electricity passes (Equinix's "% Renewable
    Energy" beside "Electricity Consumption")."""
    if any(ELECTRIC.search(t) for t in (grid.text(row, 0), *group_rows_above(grid, lay, row))):
        return False
    return any(
        r != row and ENERGY_USED.search(grid.text(r, 0)) and not ELECTRIC.search(grid.text(r, 0))
        for r in grid.rows
    )


ENERGY = re.compile(r"\benergy\b", re.IGNORECASE)


def electricity_only(label: str) -> bool:
    """Whether a row names electricity and not energy: a part of the energy used, not the total
    of fuels, electricity and heat (Equinix's "Electricity Consumption", T124)."""
    return bool(ELECTRIC.search(label)) and not ENERGY.search(label)


TOTAL = re.compile(r"\btotal\b", re.IGNORECASE)
SUM_TOLERANCE = 0.005  # a reported total may round each part


def scope_total(
    doc_id: str,
    table: dict,
    grid: Grid,
    found: list,
    read: list[Observation],
    mapped: set[int],
    schema: Schema,
    stats: Counter,
    pdf_path: Path | None = None,
) -> list[Observation]:
    """The table's Scope 1 + 2 (market-based) total, from a row the model left unmapped whose
    label says total and whose values are, year by year, the sum of the Scope 1 and Scope 2
    market-based values read from the same table: Micron's "Total GHG". The sum proves what the
    label does not say. Every year with all three values must add up, and at least two must."""
    parts: dict[str, dict[int, float]] = {"scope1": {}, "scope2_market": {}}
    for o in read:
        if o.metric == "scope1_2_market" and o.boundary == "ghg_protocol":
            return []  # the model mapped the total itself
        if o.metric in parts and o.boundary == "ghg_protocol" and o.value_std is not None:
            parts[o.metric].setdefault(o.fiscal_year, o.value_std)
    years = set(parts["scope1"]) & set(parts["scope2_market"])
    if len(years) < 2:
        return []
    dimension = schema.dimensions[schema.metrics["scope1_2_market"].dimension]
    for row in grid.rows:
        label = grid.text(row, 0)
        row_lay = header_of(found, row)
        if row in mapped or row_lay is None or row <= row_lay.header_row or not TOTAL.search(label):
            continue
        unit_cell = unit_text(grid, row_lay, row)
        groups = group_rows_above(grid, row_lay, row)
        found_here, agree = [], 0
        for col, year in row_lay.years.items():
            cell = as_set(grid.cell(row, col), table, pdf_path, stats)
            parsed = parse_value(cell["text"]) if cell else None
            if parsed is None or year not in years:
                continue
            unit = row_unit(dimension, parsed.percent, unit_cell, label, groups)
            value_std = schema.to_standard(parsed.value, unit, "scope1_2_market") if unit else None
            expected = parts["scope1"][year] + parts["scope2_market"][year]
            if value_std is None or abs(value_std - expected) > SUM_TOLERANCE * max(expected, 1):
                break  # one year that does not add up: not their total
            agree += 1
            found_here.append(
                Observation.at_cell(
                    schema,
                    table,
                    cell,
                    row=row,
                    col=col,
                    doc_id=doc_id,
                    metric="scope1_2_market",
                    fiscal_year=year,
                    value=parsed.value,
                    unit=unit,
                    label=label,
                    method=MAPPER,
                    footnote=parsed.footnote,
                    qualifier=parsed.qualifier,
                )  # fmt: skip
            )
        else:
            if agree >= 2:
                stats["total_by_sum"] += agree
                return found_here
    return []


def locate(grid: Grid, lay: Layout, label: str, year: int, value: float) -> tuple[int, int] | None:
    """The cell holding `value`: in the year's column of a row with that label, else anywhere."""
    year_cols = [col for col, y in lay.years.items() if y == year]
    rows = [r for r in grid.rows if labels_agree(label, grid.text(r, 0))]
    candidates = [(r, c) for r in rows for c in year_cols]
    candidates += [(r, c) for r in grid.rows for c in range(grid.n_cols)]
    for row, col in candidates:
        parsed = parse_value(grid.text(row, col))
        if parsed is not None and parsed.value == value:
            return row, col
    return None


def apply_values(
    doc_id: str,
    table: dict,
    grid: Grid,
    lay: Layout,
    answer: Any,
    schema: Schema,
    stats: Counter,
    one_row: bool = True,  # the mapper's rule; a writer's values are not rows
    pdf_path: Path | None = None,  # the mapper's; a writer's values are its own
) -> list[Observation]:
    """Observations from the values the model wrote; each cited at the cell that holds it."""
    out = []
    for written in answer.values:
        dimension = schema.dimensions[schema.metrics[written.metric].dimension]
        unit = written.unit if dimension.factor(written.unit) is not None else None
        where = locate(grid, lay, written.label, written.fiscal_year, written.value)
        if where is None:
            stats["value_not_in_table"] += 1
        row, col = where or (-1, -1)
        out.append(
            Observation.at_cell(
                schema,
                table,
                grid.cell(row, col) if where else None,
                row=row,
                col=col,
                doc_id=doc_id,
                metric=written.metric,
                fiscal_year=written.fiscal_year,
                value=written.value,
                unit=unit,
                label=written.label,
                method=WRITER,
                boundary=written.boundary,
            )
        )
    return out


def majority(answers: Sequence[Any], output: type[BaseModel]) -> Any:
    """One answer from several to the same table: the row mappings (row, metric, boundary) that
    more than half of them give, each as the first answer gave it. With one answer, that answer;
    None when no answer parsed."""
    if len(answers) == 1:
        return answers[0]
    parsed = [a for a in answers if a is not None]
    if not parsed:
        return None

    def key(m: Any) -> tuple:
        return (m.row, m.metric, m.boundary)

    counts = Counter(key(m) for a in parsed for m in {key(m): m for m in a.rows}.values())
    kept: dict[tuple, Any] = {}
    for a in parsed:
        for m in a.rows:
            if counts[key(m)] * 2 > len(answers) and key(m) not in kept:
                kept[key(m)] = m
    return output(rows=list(kept.values()))


def extract(
    method: str,
    doc_id: str,
    elements: list[dict[str, Any]],
    schema: Schema,
    stats: Counter[str] | None = None,
    pages: Collection[int] | None = None,
    *,
    prompt: str | None = None,
    one_row: bool | None = None,
    pdf_fallback: bool | None = None,
    model: str | None = None,
    overrides: dict[str, Any] | None = None,
) -> list[Observation]:
    """Ask the model about every table with a year header (only on `pages`, if given). With
    `pdf_fallback`, a table that names no years is first rebuilt from the PDF's words (E4).
    `prompt`, `one_row`, `pdf_fallback`, `model` and the role settings in `overrides` (such as
    `providers`, `reasoning_effort`, `votes`) override configs/models.yaml, for experiments
    (E2-E4, E21)."""
    stats = Counter() if stats is None else stats
    config = with_call_settings(model_config(), "kpi") | (overrides or {})
    if model is not None:
        config["model"] = model
    prompt = prompt_file(method, config, prompt)
    one_row = config.get("one_row_per_metric", True) if one_row is None else one_row
    if pdf_fallback is None:
        pdf_fallback = config.get("pdf_fallback", False)
    pdf_path = pdf_of(doc_id) if pdf_fallback else None
    rows_model, values_model = output_models(tuple(schema.metrics))
    output, apply = (rows_model, apply_rows) if method == MAPPER else (values_model, apply_values)
    jobs = []
    for table in elements:
        if table["type"] != "table" or (pages is not None and table["page"] not in pages):
            continue
        found = readable(table, pdf_path)
        if found is None:
            stats["tables_without_years"] += 1
            continue
        table, grid, lay = found
        if table.get("source") == "pdf_words":
            stats["tables_rebuilt_from_pdf"] += 1
        jobs.append((table, grid, lay, build_prompt(prompt, schema, doc_id, table, grid)))
    votes = int(config.get("votes", 1)) if method == MAPPER else 1
    start = time.perf_counter()
    asked = [job for job in jobs for _ in range(votes)]
    replies = in_parallel(lambda job: ask(job[3], output, config), asked, parallel_calls("kpi"))
    answers = [majority(replies[i : i + votes], output) for i in range(0, len(replies), votes)]
    stats["llm_calls"] += len(asked)
    stats["llm_seconds"] += round(time.perf_counter() - start, 1)  # the calls' wall time
    out = []
    for (table, grid, lay, _), answer in zip(jobs, answers, strict=True):
        if answer is None:
            stats["invalid_output"] += 1
            continue
        out.extend(apply(doc_id, table, grid, lay, answer, schema, stats, one_row, pdf_path))
    return out
