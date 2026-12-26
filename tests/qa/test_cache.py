"""Answers kept for a question asked again (T176)."""

import dataclasses

import pytest

from esg.indexing.chunks import Chunk
from esg.qa import answer as chain
from esg.qa import cache, flow, understand
from esg.qa.answer import Answer
from esg.qa.understand import Understood

NVIDIA = "nvidia_fy2025_sr"
CHUNK = Chunk(f"{NVIDIA}:section:0", NVIDIA, "section", "Scope 1 was 12,952 MT CO2e.", (29,),
              ("#/texts/1",), ())  # fmt: skip
ANSWER = Answer("Scope 1?", "12,952 MT CO2e.", True, 12952.0, "MT CO2e", (CHUNK.chunk_id,),
                (CHUNK.chunk_id,), "ctx", 1.7)  # fmt: skip


TEXT = {"intent": "text", "metrics": [], "companies": [], "years": [],
        "target_topics": [], "target_statuses": []}  # fmt: skip


@pytest.fixture(autouse=True)
def nothing_in_the_database(monkeypatch) -> None:
    """The router finds no value to read, so one report is answered from its passages."""
    monkeypatch.setattr("esg.llm.ask", lambda prompt, output, config: output.model_validate(TEXT))


class Retriever:
    def search(self, question, k):
        return [CHUNK.chunk_id]


def test_an_answer_is_kept_under_its_question_reports_and_fingerprint() -> None:
    cache.keep("What were NVIDIA's Scope 1 emissions?", [NVIDIA], ANSWER, print_="v1")
    again = cache.lookup("what were  NVIDIA's scope 1 emissions?", [NVIDIA], print_="v1")
    assert dataclasses.replace(again, seconds=ANSWER.seconds) == ANSWER
    assert again.seconds < 1  # the lookup's time, not the first answer's
    assert cache.lookup("What were NVIDIA's Scope 2 emissions?", [NVIDIA], print_="v1") is None
    assert cache.lookup("What were NVIDIA's Scope 1 emissions?", [NVIDIA, "amd_fy2025_crr"],
                        print_="v1") is None  # fmt: skip
    assert cache.lookup("What were NVIDIA's Scope 1 emissions?", [NVIDIA], print_="v2") is None


def test_an_answer_whose_output_did_not_parse_is_not_kept() -> None:
    cache.keep("Scope 1?", [NVIDIA], dataclasses.replace(ANSWER, valid=False), print_="v1")
    assert cache.lookup("Scope 1?", [NVIDIA], print_="v1") is None


def test_the_fingerprint_follows_the_index_and_the_database(tmp_path) -> None:
    chunks, db = tmp_path / "chunks", tmp_path / "esg.db"
    chunks.mkdir()
    before = cache.fingerprint([NVIDIA], chunks, db)
    (chunks / f"{NVIDIA}.meta.json").write_text('{"inputs": {"clean": "a"}}')
    indexed = cache.fingerprint([NVIDIA], chunks, db)
    db.write_bytes(b"built")
    assert len({before, indexed, cache.fingerprint([NVIDIA], chunks, db)}) == 3
    assert cache.fingerprint(["amd_fy2025_crr"], chunks, db) != cache.fingerprint(
        [NVIDIA], chunks, db
    )


def test_the_fingerprint_follows_the_number_check_and_the_search(monkeypatch) -> None:
    seen: list[str] = []

    def fingerprint(*modules) -> str:
        seen.extend(m.__name__ for m in modules)
        return "code"

    monkeypatch.setattr("esg.stages.code_fingerprint", fingerprint)
    cache.fingerprint([NVIDIA])
    assert {"esg.qa.verify", "esg.numbers", "esg.summarization.check", "esg.indexing.retrieval",
            "esg.indexing.rerank", "esg.indexing.index", "esg.storage.queries",
            "esg.extraction.schema", "esg.ingestion.manifest"} <= set(seen)  # fmt: skip


def test_the_fingerprint_follows_the_catalogue(tmp_path, monkeypatch) -> None:
    """A report's title and period and a company's name are in the prompt and the answer."""
    before = cache.fingerprint([NVIDIA])
    changed = tmp_path / "manifest.csv"
    changed.write_bytes(cache.paths.MANIFEST.read_bytes() + b"\n")
    monkeypatch.setattr("esg.paths.MANIFEST", changed)
    assert cache.fingerprint([NVIDIA]) != before


def test_an_answer_from_before_a_build_is_not_kept_after_it(monkeypatch) -> None:
    built = ["before"]
    monkeypatch.setattr(cache, "fingerprint", lambda docs: built[-1])
    monkeypatch.setattr(understand, "understand", lambda q, history, d: Understood(q))
    monkeypatch.setattr(chain, "build_context", lambda *args: [CHUNK])
    # a build ends while the model writes
    monkeypatch.setattr(
        chain, "answer_from_context", lambda *a, **k: built.append("after") or ANSWER
    )
    flow.run("Scope 1?", [NVIDIA], [], [CHUNK], Retriever())
    assert cache.lookup("Scope 1?", [NVIDIA], print_="after") is None


def test_a_question_asked_again_is_answered_from_the_cache(monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(understand, "understand", lambda q, history, d: Understood(q))
    monkeypatch.setattr(chain, "build_context", lambda *args: [CHUNK])
    monkeypatch.setattr(chain, "answer_from_context", lambda *a, **k: calls.append(1) or ANSWER)
    first, again = [], []
    flow.run("Scope 1?", [NVIDIA], [], [CHUNK], Retriever(), on_step=first.append)
    _, out = flow.run("Scope 1?", [NVIDIA], [], [CHUNK], Retriever(), on_step=again.append)
    assert first[-1] == "verify" and again == ["understand", "cached"]
    assert calls == [1] and out.answer == ANSWER.answer


def test_the_cache_can_be_switched_off(monkeypatch) -> None:
    monkeypatch.setattr(cache, "wanted", lambda: False)
    monkeypatch.setattr(understand, "understand", lambda q, history, d: Understood(q))
    monkeypatch.setattr(chain, "build_context", lambda *args: [CHUNK])
    monkeypatch.setattr(chain, "answer_from_context", lambda *a, **k: ANSWER)
    for _ in range(2):
        steps: list[str] = []
        flow.run("Scope 1?", [NVIDIA], [], [CHUNK], Retriever(), on_step=steps.append)
        assert steps[-1] == "verify"
