"""One sentence that says what an entity is, with its source (Phase 5).

For each entity, a fixed sequence of steps, not an agent:

1. **Wikipedia candidates.** The article titled with the entity's name (redirects followed;
   looked up 50 names per request), and, when there is none or it is a disambiguation page, the
   top results of a Wikipedia search for the name with a hint from its label ("Ceres
   organization").
2. **The LLM picks** the article about this very entity, reading the report's passages about
   it, or none: a namesake or a broader topic is none (RE100 redirects to "100% renewable
   energy", which is not the pledge).
3. **Checks by code:** the entity's name occurs in the article's title or first sentence, and the
   page is not a disambiguation page.
4. **The definition** is the article's first sentence, verbatim, with the article's URL.
5. **Otherwise the report:** the LLM writes one sentence from the report's passages, marked
   `source: report`, or none when they do not say what the entity is.

No person checks the definitions. A reader gets the source link, and the checks above are what
stands behind a Wikipedia sentence; the evaluation reports how often each source was used.
Results are cached with the date they were looked up (data/processed/entities/definitions.json,
shared by every report), so a report, an upload included, asks Wikipedia and the model only about
entities no report has named before. The cache is keyed by label and name with case ignored, and
an entity's other names (an abbreviation) point to its record, so "RBA" finds the definition
looked up for "Responsible Business Alliance (RBA)". An entity nothing defined is tried again
after `retry_none_after_days`, in case Wikipedia has an article by then.
"""

from __future__ import annotations

import http.client
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from esg import paths
from esg.ner.extractors import company_name, config

API = "https://en.wikipedia.org/w/api.php"
# A generic client name: no personal or project details go to an outside service.
USER_AGENT = "esg-intelligence-assistant/0.5 (student research project)"
SEARCH_HINT = {  # a word that steers the search toward the right sense of a short name
    "organization": "organization",
    "initiative": "initiative",
    "standard": "standard",
    "certification": "certification",
    "technology": "technology",
}
TITLES_PER_REQUEST = 50


@dataclass(frozen=True)
class Article:
    title: str
    description: str
    sentence: str  # the article's first sentence, as Wikipedia's TextExtracts gives it
    disambiguation: bool

    @property
    def url(self) -> str:
        title = self.title.replace(" ", "_")
        # brackets encoded: a link in Markdown ends at the first ")"
        return "https://en.wikipedia.org/wiki/" + urllib.parse.quote(title, safe="_,:'!/")


@dataclass(frozen=True)
class Definition:
    label: str
    name: str
    description: str  # empty when neither Wikipedia nor the report says what the entity is
    source: str  # wikipedia · report · none
    url: str  # the Wikipedia article, or empty
    doc_id: str  # for source report: the report and page the description comes from
    page: int | None
    looked_up: str  # ISO date


class Wikipedia:
    """The MediaWiki API, one request at a time. It waits as long as a 429 answer asks, and
    retries a dropped connection or a server error a few times with a growing pause."""

    def __init__(
        self,
        min_interval: float = 1.0,
        retries: int = 6,
        fetch: Callable[[str], dict] | None = None,
    ) -> None:
        self.min_interval = min_interval
        self.retries = retries
        self.fetch = fetch or self.http_get
        self.last = 0.0

    def http_get(self, url: str) -> dict:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        for attempt in range(self.retries):
            wait = self.last + self.min_interval - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self.last = time.monotonic()
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    return json.load(response)
            except urllib.error.HTTPError as e:
                if e.code != 429 and e.code < 500:
                    raise
                time.sleep(float(e.headers.get("Retry-After") or 2**attempt) + 1)
            except (urllib.error.URLError, http.client.HTTPException, OSError):
                time.sleep(2**attempt + 1)  # a dropped connection, a timeout, no network
        raise RuntimeError(f"Wikipedia kept refusing the request: {url}")

    def query(self, **params: str) -> dict:
        base = {
            "action": "query",
            "format": "json",
            "formatversion": "2",
            "redirects": "1",
            "prop": "extracts|description|pageprops",
            "exintro": "1",
            "explaintext": "1",
            "exsentences": "1",
            "ppprop": "disambiguation",
        }
        answer = self.fetch(API + "?" + urllib.parse.urlencode(base | params))
        if "error" in answer:
            raise RuntimeError(f"Wikipedia refused the query: {answer['error']}")
        return answer.get("query", {})  # a search without results has no "query" part

    def articles(self, names: Iterable[str]) -> dict[str, Article | None]:
        """The article each name leads to, following Wikipedia's normalization and redirects."""
        names = list(dict.fromkeys(names))
        out: dict[str, Article | None] = {}
        for i in range(0, len(names), TITLES_PER_REQUEST):
            batch = names[i : i + TITLES_PER_REQUEST]
            result = self.query(titles="|".join(batch))
            step = {x["from"]: x["to"] for x in result.get("normalized", [])}
            step |= {x["from"]: x["to"] for x in result.get("redirects", [])}
            pages = {p["title"]: article(p) for p in result.get("pages", [])}
            for name in batch:
                title, seen = name, set()
                while title in step and title not in seen:
                    seen.add(title)
                    title = step[title]
                out[name] = pages.get(title)
        return out

    def search(self, text: str, limit: int) -> list[Article]:
        result = self.query(generator="search", gsrsearch=text, gsrlimit=str(limit))
        pages = sorted(result.get("pages", []), key=lambda p: p.get("index", 0))
        return [a for a in map(article, pages) if a is not None]


def article(page: dict) -> Article | None:
    if page.get("missing") or page.get("invalid") or not page.get("extract"):
        return None
    return Article(
        title=page["title"],
        description=page.get("description", ""),
        sentence=" ".join(page["extract"].split()),
        disambiguation="disambiguation" in page.get("pageprops", {}),
    )


def names_match(names: Sequence[str], found: Article) -> bool:
    """The entity's name, or one of its other names, occurs as a whole word in the title or
    first sentence, case ignored: "RMI" does not match "permit"."""
    text = f"{found.title} {found.sentence}"
    return any(re.search(rf"(?<!\w){re.escape(n)}(?!\w)", text, re.IGNORECASE) for n in names if n)


# --- the model's two steps ---------------------------------------------------------------------
class Choice(BaseModel):
    article: int = Field(description="the number of the article about this entity, or 0")


class Described(BaseModel):
    found: bool
    sentence: str
    page: int = Field(description="the page of the passage the sentence comes from")


def settings() -> dict[str, Any]:
    return config()["definitions"]


def run_config() -> dict[str, Any]:
    s = settings()
    return {"model": s["model"], "temperature": 0, "seed": 42, "reasoning": False,
            "num_ctx": s["num_ctx"], "num_predict": s["num_predict"]}  # fmt: skip


def fill(prompt_file: str, **fills: str) -> str:
    prompt = (paths.ROOT / "prompts" / prompt_file).read_text(encoding="utf-8")
    for key, value in fills.items():
        prompt = prompt.replace("{{" + key + "}}", value)
    return prompt


def passages_text(passages: Sequence[tuple[int, str]], limit: int = 3, chars: int = 700) -> str:
    return "\n\n".join(f"(p. {page}) {text[:chars]}" for page, text in passages[:limit])


@dataclass
class Entity:
    """An entity to define: its label, name, other names (a full name for an abbreviation) and
    the report passages (page, text) that mention it, in reading order."""

    doc_id: str
    label: str
    name: str
    passages: list[tuple[int, str]]
    aliases: tuple[str, ...] = ()


class Definer:
    def __init__(
        self,
        wikipedia: Wikipedia | None = None,
        ask: Callable[[str, type[BaseModel], dict], BaseModel | None] | None = None,
        today: str | None = None,
    ) -> None:
        if ask is None:
            from esg.extraction.llm import ask
        self.wikipedia = wikipedia or Wikipedia()
        self.ask = ask
        self.today = today or date.today().isoformat()
        self.stats: Counter = Counter()  # what happened at each step, for the run's metadata

    def fills(self, entity: Entity) -> dict[str, str]:
        return {
            "company": company_name(entity.doc_id),
            "name": entity.name,
            "label": entity.label,
            "label_description": config()["labels"][entity.label],
            "passages": passages_text(entity.passages),
        }

    def candidates(self, entity: Entity, exact: dict[str, Article | None]) -> list[Article]:
        found = [a for n in (entity.name, *entity.aliases) if (a := exact.get(n)) is not None]
        usable = [a for a in found if not a.disambiguation]
        if not usable:
            query = f"{entity.aliases[0] if entity.aliases else entity.name}"
            query += f" {SEARCH_HINT[entity.label]}" if entity.label in SEARCH_HINT else ""
            usable += self.wikipedia.search(query, settings()["search_results"])
            self.stats["searched"] += 1
        return list({a.title: a for a in usable if not a.disambiguation}.values())

    def from_wikipedia(self, entity: Entity, candidates: Sequence[Article]) -> Article | None:
        if not candidates:
            self.stats["no_article"] += 1
            return None
        listing = "\n".join(
            f"{i}. {a.title} ({a.description}): {a.sentence}" for i, a in enumerate(candidates, 1)
        )
        prompt = fill(settings()["choose_prompt"], **self.fills(entity), articles=listing)
        answer = self.ask(prompt, Choice, run_config())
        if answer is None or not 1 <= answer.article <= len(candidates):
            self.stats["model_chose_none"] += 1
            return None
        chosen = candidates[answer.article - 1]
        if not names_match((entity.name, *entity.aliases), chosen):
            self.stats["refused_by_name_check"] += 1
            return None
        return chosen

    def from_report(self, entity: Entity) -> tuple[str, int | None]:
        """A sentence from the report's passages and the page it comes from, or ("", None)."""
        if not entity.passages:
            return "", None
        prompt = fill(settings()["report_prompt"], **self.fills(entity))
        answer = self.ask(prompt, Described, run_config())
        if answer is None or not answer.found or not answer.sentence.strip():
            return "", None
        pages = [page for page, _ in entity.passages[:3]]
        return answer.sentence.strip(), answer.page if answer.page in pages else pages[0]

    def stale(self, record: dict) -> bool:
        """A record that found no definition and is old enough to try again."""
        days = settings().get("retry_none_after_days")
        if record["source"] != "none" or days is None:
            return False
        age = date.fromisoformat(self.today) - date.fromisoformat(record["looked_up"])
        return age.days >= days

    def record_key(self, entity: Entity, cache: dict[str, dict]) -> str | None:
        """The key of the usable record for the entity's name or one of its other names."""
        for name in (entity.name, *entity.aliases):
            target = target_key(cache, key(entity.label, name))
            if target is not None and not self.stale(cache[target]):
                return target
        return None

    def link(self, entity: Entity, target: str, cache: dict[str, dict]) -> None:
        """Point the entity's other names to its record, where they have none of their own."""
        for name in (entity.name, *entity.aliases):
            k = key(entity.label, name)
            own = target_key(cache, k)
            if k != target and (own is None or self.stale(cache[own])):
                cache[k] = {"alias_of": target}

    def define(self, entities: Sequence[Entity], cache: dict[str, dict]) -> list[Definition]:
        """Definitions for the entities, from the cache where it has them; adds the new ones."""
        todo = {key(e.label, e.name): e for e in entities if self.record_key(e, cache) is None}
        self.stats["cached"] += len(entities) - len(todo)
        names = [n for e in todo.values() for n in (e.name, *e.aliases)]
        exact = self.wikipedia.articles(names) if names else {}
        for main, entity in todo.items():
            chosen = self.from_wikipedia(entity, self.candidates(entity, exact))
            if chosen is not None:
                found = Definition(entity.label, entity.name, chosen.sentence, "wikipedia",
                                   chosen.url, "", None, self.today)  # fmt: skip
            else:
                sentence, page = self.from_report(entity)
                source, doc_id = ("report", entity.doc_id) if sentence else ("none", "")
                found = Definition(entity.label, entity.name, sentence, source, "", doc_id, page,
                                   self.today)  # fmt: skip
            cache[main] = asdict(found)
        out = []
        for e in entities:
            target = self.record_key(e, cache)
            self.link(e, target, cache)
            out.append(replace(Definition(**cache[target]), name=e.name))
        return out


def key(label: str, name: str) -> str:
    return f"{label}\t{name.casefold()}"


def target_key(cache: dict[str, dict], cache_key: str) -> str | None:
    """The key of the record under `cache_key`, following other names' pointers, or None."""
    seen = set()
    while cache_key in cache and "alias_of" in cache[cache_key] and cache_key not in seen:
        seen.add(cache_key)
        cache_key = cache[cache_key]["alias_of"]
    record = cache.get(cache_key)
    return cache_key if record is not None and "alias_of" not in record else None


def read_cache(path: Path) -> dict[str, dict]:
    """The cache, with its keys in the current form (a cache written before case was ignored
    still reads)."""
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {key(*k.split("\t", 1)): v for k, v in raw.items()}


def write_cache(path: Path, cache: dict[str, dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(dict(sorted(cache.items())), indent=1, ensure_ascii=False) + "\n"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
