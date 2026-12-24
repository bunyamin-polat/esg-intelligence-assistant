"""Stage `summarize`: a summary of each report on a fixed template -> data/processed/summaries/.

For every doc_id in params.yaml `active_docs` (or given with `--docs`) the model reads the
clean output's pages and writes, per topic of configs/summary.yaml, bullets on the current
state and on the targets, each citing its pages, and lists the report's targets (goal, level,
base and target year, status, progress, pages). Two methods, compared in E11:

- `map_reduce`: notes per batch of pages (map), then one call per topic writes its bullets from
  the notes (reduce); a target stated on several pages is merged by code;
- `whole`: one call reads the whole report and writes the summary.

An answer that does not parse is asked again, a little above temperature 0, up to twice with
new seeds (T186): a call that runs on to its token bound writing nothing but spaces inside its
JSON loops the same way every time at temperature 0, and ends normally when asked again just
above it.

Code checks what the model wrote. A cited page must be one the model read (one cited by a note
in map_reduce); a bullet left citing no page is dropped. Every number of a bullet or target must
appear on a page it cites; those that do not are listed in its `unverified` (`check`). The
header, the KPIs and the standards of the summary come from SQLite in the app, not from here.
It writes:

- `data/processed/summaries/<doc_id>.json`: the topics' bullets and the targets
- `data/processed/summaries/<doc_id>.meta.json`, last: fingerprints of the inputs, method,
  model, counts, tokens and cost, duration

A report is skipped when its meta records the same clean output, settings, prompts and code.
When only the number check changed, it runs again on the stored summary, without the model.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, create_model

from esg import paths
from esg.extraction import llm
from esg.extraction.kpi import ollama_running, read_elements
from esg.ingestion.manifest import load_reports
from esg.ner.extractors import company_name
from esg.parsing.clean import OUT_DIR as CLEAN_DIR
from esg.parsing.parse import select_docs, write_atomic
from esg.stages import code_fingerprint, each_document, only_run
from esg.summarization import check
from esg.summarization.check import TARGET_TEXT, numbers, unverified

OUT_DIR = paths.PROCESSED / "summaries"
CONFIG = paths.ROOT / "configs" / "summary.yaml"
PROMPTS = paths.ROOT / "prompts"
READ = ("section_header", "text", "list_item", "table", "caption", "footnote")  # not figure text
STATUS = ("achieved", "on_track", "not_met", "new", "not_stated")
PAGE_REF = re.compile(r"\s*[(\[]\s*(?:p\.|pp\.|page)\s*\d+(?:\s*[,;–-]\s*(?:p\.\s*)?\d+)*\s*[)\]]")

Ask = Callable[[str, type[BaseModel], dict[str, Any]], Any]
# T186: on nvidia_fy2021_csr, 4 of 12 page batches ran on to their token bound writing only spaces,
# on both pinned providers; asked again at 0.3, all four answered in 800-1,900 tokens. Only a
# failed call is asked warmer, so the answers that parse are those temperature 0 gives. A warmer
# call can loop too (1 of 3 in a whole run), so a second one draws with another seed.
RETRY_TEMPERATURE = 0.3
RETRY_SEEDS = (43, 44)


def config() -> dict[str, Any]:
    """configs/summary.yaml with its model resolved (`llm`: configs/models.yaml's model)."""
    settings = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    settings["model"] = settings["model"] | {"name": llm.resolve(settings["model"]["name"])}
    return settings


# --- Reading ----------------------------------------------------------------------------------


def page_texts(elements: Sequence[dict]) -> dict[int, str]:
    """The text of each page in reading order, from the elements a summary reads."""
    pages: dict[int, list[str]] = {}
    for e in elements:
        if e["type"] in READ and e["text"].strip():
            pages.setdefault(e["page"], []).append(e["text"].strip())
    return {page: "\n".join(texts) for page, texts in sorted(pages.items())}


def batches(pages: dict[int, str], words: int) -> list[list[int]]:
    """Consecutive pages, as many as fit in `words`; a longer page is a batch of its own."""
    out: list[list[int]] = []
    current: list[int] = []
    n = 0
    for page, text in pages.items():
        size = len(text.split())
        if current and n + size > words:
            out.append(current)
            current, n = [], 0
        current.append(page)
        n += size
    if current:
        out.append(current)
    return out


def render(pages: dict[int, str], numbers: Iterable[int]) -> str:
    return "\n\n".join(f"[p. {page}]\n{pages[page]}" for page in numbers)


def report_label(doc_id: str) -> str:
    """The report's title and period for the prompt, such as "FY25 Sustainability Report,
    fiscal year 2025: 2024-01-29 to 2025-01-26"; an upload outside the manifest is "the report"."""
    for r in load_reports():
        if r.doc_id == doc_id:
            return (
                f"{r.report_title}, fiscal year {r.coverage_fiscal_year}:"
                f" {r.period_start.isoformat()} to {r.period_end.isoformat()}"
            )
    return "the report"


def fill(prompt_file: str, **fills: Any) -> str:
    text = (PROMPTS / prompt_file).read_text(encoding="utf-8")
    for key, value in fills.items():
        text = text.replace("{{" + key + "}}", str(value))
    return text


def topic_list(topics: dict[str, dict]) -> str:
    return "\n".join(f"- {key}: {t['title']} ({t['covers']})" for key, t in topics.items())


# --- Output schemas ---------------------------------------------------------------------------


def target_model(topics: tuple[str, ...]) -> type[BaseModel]:
    return create_model(
        "Target",
        topic=(Literal[topics], ...),  # type: ignore[valid-type]
        goal=(str, ...),
        target_value=(str, ...),
        base_year=(str, ...),
        target_year=(str, ...),
        status=(Literal[STATUS], ...),  # type: ignore[valid-type]
        progress=(str, ...),
        pages=(list[int], ...),
    )


def bullet_model() -> type[BaseModel]:
    return create_model("Bullet", text=(str, ...), pages=(list[int], ...))


def map_model(topics: tuple[str, ...]) -> type[BaseModel]:
    note = create_model(
        "Note",
        topic=(Literal[topics], ...),  # type: ignore[valid-type]
        text=(str, ...),
        page=(int, ...),
    )
    return create_model("Notes", notes=(list[note], ...), targets=(list[target_model(topics)], ...))


def reduce_model() -> type[BaseModel]:
    bullet = bullet_model()
    return create_model("Section", state=(list[bullet], ...), targets=(list[bullet], ...))


def whole_model(topics: tuple[str, ...]) -> type[BaseModel]:
    bullet = bullet_model()
    section = create_model(
        "TopicSection",
        topic=(Literal[topics], ...),  # type: ignore[valid-type]
        state=(list[bullet], ...),
        targets=(list[bullet], ...),
    )
    return create_model(
        "Summary", sections=(list[section], ...), targets=(list[target_model(topics)], ...)
    )


# --- Checks -----------------------------------------------------------------------------------


def plain(text: str) -> str:
    """The text in one line, without the page references a model writes into it, "(p. 29)"."""
    return " ".join(PAGE_REF.sub("", text).split())


def cited(
    pages: Sequence[int], allowed: set[int], stats: Counter, what: str = "bullet"
) -> list[int]:
    """The cited pages that may be cited, sorted; the others are counted and left out."""
    kept = sorted({p for p in pages if p in allowed})
    stats[f"{what}_page_not_read"] += len(set(pages)) - len(kept)
    return kept


def check_bullet(
    bullet: dict, pages: dict[int, str], allowed: set[int], stats: Counter
) -> dict | None:
    """A bullet with its pages and unverified numbers, or None when it cites no page it may."""
    text = plain(bullet["text"])
    kept = cited(bullet["pages"], allowed, stats)
    if not text or not kept:
        stats["bullet_without_page"] += 1
        return None
    missing = unverified(text, "\n".join(pages[p] for p in kept))
    stats["bullet_numbers"] += len(numbers(text))
    stats["bullet_numbers_unverified"] += len(missing)
    return {"text": text, "pages": kept, "unverified": missing}


def check_target(
    target: dict, pages: dict[int, str], allowed: set[int], stats: Counter
) -> dict | None:
    kept = cited(target["pages"], allowed, stats, "target")
    if not kept or not target["goal"].strip():
        stats["target_without_page"] += 1
        return None
    out = {k: plain(str(target[k])) for k in ("topic", *TARGET_TEXT, "status")}
    text = " ".join(out[k] for k in TARGET_TEXT)
    missing = unverified(text, "\n".join(pages[p] for p in kept))
    stats["target_numbers"] += len(numbers(text))
    stats["target_numbers_unverified"] += len(missing)
    return out | {"pages": kept, "unverified": missing}


# --- Merging targets --------------------------------------------------------------------------

STATUS_ORDER = {"achieved": 0, "not_met": 1, "on_track": 2, "new": 3, "not_stated": 4}


def target_key(target: dict) -> tuple:
    """Targets with the same topic, level and deadline are one target stated on several pages;
    one without either is told apart by its goal."""

    def norm(text: str) -> str:
        return re.sub(r"\s+", "", text.casefold())

    key = (target["topic"], norm(target["target_value"]), norm(target["target_year"]))
    return key if key[1] or key[2] else (*key, norm(target["goal"]))


def merge_targets(targets: Sequence[dict], pages: dict[int, str]) -> list[dict]:
    """One target per key, in order of first page: the longest goal and progress, the most
    definite status, every page. A merged target's numbers are checked again, its text against
    all its pages: the numbers of a wording it did not keep are not its own (E31)."""
    merged: dict[tuple, dict] = {}
    for t in targets:
        key = target_key(t)
        if key not in merged:
            merged[key] = dict(t)
            continue
        m = merged[key]
        for field in ("goal", "progress", "base_year"):
            if len(t[field]) > len(m[field]):
                m[field] = t[field]
        if STATUS_ORDER[t["status"]] < STATUS_ORDER[m["status"]]:
            m["status"] = t["status"]
        m["pages"] = sorted(set(m["pages"]) | set(t["pages"]))
        source = "\n".join(pages.get(p, "") for p in m["pages"])
        m["unverified"] = unverified(check.target_text(m), source)
    return sorted(merged.values(), key=lambda t: t["pages"][0])


# --- Summarizing ------------------------------------------------------------------------------


def run_config(settings: dict[str, Any], whole: bool = False) -> dict[str, Any]:
    """The model call's settings. `providers` and `reasoning_effort` pass through only when the
    model names them (E21): without them the API's default thinking (`low`) and routing apply."""
    model = settings["model"]
    config = {
        "model": model["name"],
        "quantizations": model.get("quantizations"),
        "temperature": 0,
        "seed": 42,
        "reasoning": False,
        "num_ctx": model["whole_num_ctx"] if whole else model["num_ctx"],
        "num_predict": model["num_predict"],
    }
    config |= {key: model[key] for key in ("providers", "reasoning_effort") if key in model}
    return llm.with_call_settings(config, "summarize")


def summarize(
    doc_id: str,
    elements: Sequence[dict],
    settings: dict[str, Any] | None = None,
    ask: Ask | None = None,
) -> tuple[dict[str, Any], Counter]:
    """The summary of one report, {"topics": [...], "targets": [...]}, and the run's counts."""
    settings = settings or config()
    stats: Counter = Counter()
    ask = warmer_on_failure(ask or llm.ask, stats)
    pages = page_texts(elements)
    method = settings["method"]
    if method == "whole":
        topics, targets = summarize_whole(doc_id, pages, settings, ask, stats)
    elif method == "map_reduce":
        topics, targets = summarize_map_reduce(doc_id, pages, settings, ask, stats)
    else:
        raise ValueError(f"unknown summary method {method!r}")
    return {"doc_id": doc_id, "method": method, "topics": topics, "targets": targets}, stats


def warmer_on_failure(ask: Ask, stats: Counter) -> Ask:
    """`ask`, with an answer that does not parse asked again at RETRY_TEMPERATURE, once per seed
    of RETRY_SEEDS until one parses."""

    def asking(prompt: str, output: type[BaseModel], config: dict[str, Any]) -> Any:
        answer = ask(prompt, output, config)
        for seed in RETRY_SEEDS:
            if answer is not None:
                break
            stats["asked_warmer"] += 1
            answer = ask(prompt, output, config | {"temperature": RETRY_TEMPERATURE, "seed": seed})
        return answer

    return asking


def common_fills(doc_id: str, settings: dict[str, Any]) -> dict[str, Any]:
    return {
        "company": company_name(doc_id),
        "report": report_label(doc_id),
        "topics": topic_list(settings["topics"]),
        "max_state": settings["max_state"],
        "max_targets": settings["max_targets"],
        "max_notes": settings["max_notes"],
    }


def section(
    topic: str, state: Sequence[dict], targets: Sequence[dict], settings: dict[str, Any]
) -> dict[str, Any]:
    return {
        "topic": topic,
        "title": settings["topics"][topic]["title"],
        "state": list(state)[: settings["max_state"]],
        "targets": list(targets)[: settings["max_targets"]],
    }


def summarize_whole(
    doc_id: str, pages: dict[int, str], settings: dict[str, Any], ask: Ask, stats: Counter
) -> tuple[list[dict], list[dict]]:
    keys = tuple(settings["topics"])
    prompt = fill(
        settings["prompts"]["whole"], **common_fills(doc_id, settings), pages=render(pages, pages)
    )
    answer = ask(prompt, whole_model(keys), run_config(settings, whole=True))
    stats["calls"] += 1
    if answer is None:
        stats["invalid_output"] += 1
        return [], []
    allowed = set(pages)
    by_topic: dict[str, dict] = {}
    for s in answer.sections:
        if s.topic in by_topic:
            stats["topic_repeated"] += 1
            continue
        state = [check_bullet(b.model_dump(), pages, allowed, stats) for b in s.state]
        goals = [check_bullet(b.model_dump(), pages, allowed, stats) for b in s.targets]
        by_topic[s.topic] = section(
            s.topic, [b for b in state if b], [b for b in goals if b], settings
        )
    topics = [by_topic[k] for k in keys if k in by_topic and has_bullets(by_topic[k])]
    targets = [check_target(t.model_dump(), pages, allowed, stats) for t in answer.targets]
    return topics, merge_targets([t for t in targets if t], pages)


def has_bullets(section: dict) -> bool:
    return bool(section["state"] or section["targets"])


def summarize_map_reduce(
    doc_id: str, pages: dict[int, str], settings: dict[str, Any], ask: Ask, stats: Counter
) -> tuple[list[dict], list[dict]]:
    keys = tuple(settings["topics"])
    fills = common_fills(doc_id, settings)
    notes: list[dict] = []
    targets: list[dict] = []
    groups = list(batches(pages, settings["batch_words"]))

    def read(batch: list[int]) -> Any:
        prompt = fill(settings["prompts"]["map"], **fills, pages=render(pages, batch))
        return ask(prompt, map_model(keys), run_config(settings))

    workers = llm.parallel_calls("summarize")
    for batch, answer in zip(groups, llm.in_parallel(read, groups, workers), strict=True):
        stats["calls"] += 1
        if answer is None:
            stats["invalid_output"] += 1
            continue
        for note in answer.notes:
            text = plain(note.text)
            if note.page in batch and text:
                notes.append({"topic": note.topic, "text": text, "page": note.page})
            else:
                stats["note_page_not_read"] += 1
        for t in answer.targets:
            checked = check_target(t.model_dump(), pages, set(batch), stats)
            if checked:
                targets.append(checked)
    stats["notes"] = len(notes)
    targets = merge_targets(targets, pages)
    chosen = []
    for key in keys:
        on_topic = [n for n in notes if n["topic"] == key]
        goals = [t for t in targets if t["topic"] == key]
        if on_topic or goals:
            chosen.append((key, on_topic, goals))

    def write(topic: tuple[str, list[dict], list[dict]]) -> tuple[dict | None, Counter]:
        own: Counter = Counter()  # each topic counts apart; joined below, in topic order
        key, on_topic, goals = topic
        return reduce_topic(doc_id, key, on_topic, goals, pages, settings, ask, own), own

    topics = []
    for s, own in llm.in_parallel(write, chosen, workers):
        stats.update(own)
        if s and has_bullets(s):
            topics.append(s)
    return topics, targets


def reduce_topic(
    doc_id: str,
    key: str,
    notes: Sequence[dict],
    targets: Sequence[dict],
    pages: dict[int, str],
    settings: dict[str, Any],
    ask: Ask,
    stats: Counter,
) -> dict | None:
    """One topic's bullets, written from its notes and targets; a bullet may cite only their
    pages."""
    topic = settings["topics"][key]
    lines = [f"- {n['text']} (p. {n['page']})" for n in notes]
    goals = [
        f"- {t['goal']} · level {t['target_value'] or '-'} · base year {t['base_year'] or '-'}"
        f" · by {t['target_year'] or '-'} · status {t['status']}"
        + (f" · progress: {t['progress']}" if t["progress"] else "")
        + f" (p. {', '.join(map(str, t['pages']))})"
        for t in targets
    ]
    prompt = fill(
        settings["prompts"]["reduce"],
        **common_fills(doc_id, settings),
        title=topic["title"],
        covers=topic["covers"],
        notes="\n".join(lines) or "(none)",
        targets="\n".join(goals) or "(none)",
    )
    answer = ask(prompt, reduce_model(), run_config(settings))
    stats["calls"] += 1
    if answer is None:
        stats["invalid_output"] += 1
        return None
    allowed = {n["page"] for n in notes} | {p for t in targets for p in t["pages"]}
    state = [check_bullet(b.model_dump(), pages, allowed, stats) for b in answer.state]
    goals_out = [check_bullet(b.model_dump(), pages, allowed, stats) for b in answer.targets]
    return section(key, [b for b in state if b], [b for b in goals_out if b], settings)


# --- Stage ------------------------------------------------------------------------------------


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs(doc_id: str, clean_dir: Path = CLEAN_DIR) -> dict[str, str]:
    """Fingerprints of everything the model's summary depends on. The number check has its
    own (`check.fingerprint`)."""
    settings = config()
    prompts = [PROMPTS / name for name in settings["prompts"].values()]
    return {
        "clean": sha256(clean_dir / f"{doc_id}.jsonl"),
        "settings": hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest(),
        "prompts": hashlib.sha256("".join(sha256(p) for p in prompts).encode()).hexdigest(),
        "code": code_fingerprint(sys.modules[__name__]),
    }


def is_up_to_date(doc_id: str, out_dir: Path, clean_dir: Path = CLEAN_DIR) -> bool:
    meta = out_dir / f"{doc_id}.meta.json"
    if not meta.exists() or not (out_dir / f"{doc_id}.json").exists():
        return False
    return json.loads(meta.read_text(encoding="utf-8"))["inputs"] == inputs(doc_id, clean_dir)


def is_checked(doc_id: str, out_dir: Path) -> bool:
    """Whether the stored summary's numbers were checked by the current check."""
    meta = out_dir / f"{doc_id}.meta.json"
    return json.loads(meta.read_text(encoding="utf-8")).get("check") == check.fingerprint()


def recheck_report(doc_id: str, out_dir: Path = OUT_DIR, clean_dir: Path = CLEAN_DIR) -> dict:
    """Run the number check again on a stored summary and rewrite it; returns the new meta."""
    summary = read_summary(doc_id, out_dir)
    meta = json.loads((out_dir / f"{doc_id}.meta.json").read_text(encoding="utf-8"))
    if summary is None:
        raise FileNotFoundError(f"{doc_id}: no summary to check")
    summary, stats = check.recheck(summary, page_texts(read_elements(doc_id, clean_dir)))
    meta["stats"] = meta.get("stats", {}) | dict(stats)
    meta["check"] = check.fingerprint()
    write_outputs(doc_id, summary, meta, out_dir)
    return meta


def summarize_report(
    doc_id: str, clean_dir: Path = CLEAN_DIR, settings: dict[str, Any] | None = None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The summary of one report, and the run's metadata."""
    settings = settings or config()
    start = time.perf_counter()
    llm.USAGE.clear()
    summary, stats = summarize(doc_id, read_elements(doc_id, clean_dir), settings)
    meta = {
        "doc_id": doc_id,
        "inputs": inputs(doc_id, clean_dir),
        "check": check.fingerprint(),
        "method": settings["method"],
        "model": settings["model"]["name"],
        "n_topics": len(summary["topics"]),
        "n_bullets": sum(len(s["state"]) + len(s["targets"]) for s in summary["topics"]),
        "n_targets": len(summary["targets"]),
        "stats": dict(stats),
        "usage": llm.usage_metrics(),
        "seconds": round(time.perf_counter() - start, 1),
    }
    return summary, meta


def write_outputs(doc_id: str, summary: dict, meta: dict, out_dir: Path = OUT_DIR) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    write_atomic(out_dir / f"{doc_id}.json", json.dumps(summary, indent=1, ensure_ascii=False))
    write_atomic(out_dir / f"{doc_id}.meta.json", json.dumps(meta, indent=2) + "\n")  # last


def read_summary(doc_id: str, out_dir: Path = OUT_DIR) -> dict[str, Any] | None:
    path = out_dir / f"{doc_id}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def main(
    argv: list[str] | None = None, out_dir: Path = OUT_DIR, clean_dir: Path = CLEAN_DIR
) -> int:
    docs = select_docs(argv)
    todo = [d for d in docs if not is_up_to_date(d, out_dir, clean_dir)]
    to_check = [d for d in docs if d not in todo and not is_checked(d, out_dir)]
    for doc_id in sorted(set(docs) - set(todo) - set(to_check)):
        print(f"{doc_id}: up to date, skipped")
    if todo and llm.is_local(config()["model"]["name"]) and not ollama_running():
        print("Ollama is not running: start it with `brew services start ollama`", file=sys.stderr)
        return 1

    def work(doc_id: str) -> None:
        if doc_id in to_check:
            stats = recheck_report(doc_id, out_dir, clean_dir)["stats"]
            print(
                f"{doc_id}: numbers checked again, {stats.get('bullet_numbers_unverified', 0)}"
                f" of {stats.get('bullet_numbers', 0)} in bullets not on their pages -> {out_dir}"
            )
            return
        summary, meta = summarize_report(doc_id, clean_dir)
        write_outputs(doc_id, summary, meta, out_dir)
        print(
            f"{doc_id}: {meta['n_bullets']} bullets in {meta['n_topics']} topics,"
            f" {meta['n_targets']} targets in {meta['seconds']} s -> {out_dir}"
        )

    with only_run("summarize"):
        return each_document(todo + to_check, work)


if __name__ == "__main__":
    sys.exit(main())
