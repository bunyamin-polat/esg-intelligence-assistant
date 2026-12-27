"""The index stage on a hand-made clean report; Ollama is replaced by fake embeddings."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("chromadb")

from esg.indexing import index  # noqa: E402
from esg.indexing import retrieval as retrieval_module  # noqa: E402

DOC = "nvidia_fy2025_sr"  # a real doc_id; its clean output is a hand-made one
VOCAB = ["water", "withdraw", "scope", "emiss", "solar"]


def fake_embed(texts: list[str]) -> list[list[float]]:
    tokens = retrieval_module.tokenize(texts)
    return [[float(t.count(v)) + 0.01 for v in VOCAB] for t in tokens]


@pytest.fixture
def dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    monkeypatch.setattr(retrieval_module, "ollama_embed", lambda model: (fake_embed, fake_embed))
    monkeypatch.setattr(index, "ollama_running", lambda: True)
    monkeypatch.setattr(index, "pdf_of", lambda doc_id: None)  # a hand-made report: no PDF
    clean = tmp_path / "clean"
    clean.mkdir()
    write_clean(clean, ["Water withdrawal rose at our sites.", "Scope 1 emissions fell."])
    return {"clean_dir": clean, "out_dir": tmp_path / "chunks", "index_dir": tmp_path / "index"}


def write_clean(clean: Path, texts: list[str]) -> None:
    elements = [
        {
            "doc_id": DOC,
            "element_id": f"#/texts/{i}",
            "type": "text",
            "page": i + 1,
            "bbox": [10.0, 10.0, 100.0, 20.0],
            "section_path": [f"Section {i}"],
            "text": text,
        }
        for i, text in enumerate(texts)
    ]
    lines = "".join(json.dumps(e) + "\n" for e in elements)
    (clean / f"{DOC}.jsonl").write_text(lines, encoding="utf-8")


def test_writes_chunks_meta_and_embeddings_then_skips(dirs, capsys) -> None:
    assert index.main(["--docs", DOC], **dirs) == 0
    chunks = index.read_chunks(DOC, dirs["out_dir"])
    assert [c.element_ids for c in chunks] == [("#/texts/0",), ("#/texts/1",)]
    meta = json.loads((dirs["out_dir"] / f"{DOC}.meta.json").read_text(encoding="utf-8"))
    assert meta["n_chunks"] == 2 and set(meta["inputs"]) == {"clean", "settings", "code"}
    assert index.store(dirs["index_dir"]).count() == 2

    assert index.main(["--docs", DOC], **dirs) == 0
    assert "up to date" in capsys.readouterr().out


def test_a_changed_report_replaces_its_old_chunks(dirs) -> None:
    index.main(["--docs", DOC], **dirs)
    write_clean(dirs["clean_dir"], ["Only one element now, about solar panels."])
    index.main(["--docs", DOC], **dirs)
    assert len(index.read_chunks(DOC, dirs["out_dir"])) == 1
    assert index.store(dirs["index_dir"]).count() == 1  # no stale embeddings left


def test_the_loaded_retriever_searches_the_indexed_reports(dirs) -> None:
    index.main(["--docs", DOC], **dirs)
    retriever = index.load_retriever([DOC], dirs["out_dir"], dirs["index_dir"])
    assert retriever.search("scope 1 emissions", k=1) == [f"{DOC}:section:1"]
    assert index.load_retriever(["other"], dirs["out_dir"], dirs["index_dir"]).search("x", 3) == []


def test_stops_when_ollama_is_not_running(dirs, monkeypatch, capsys) -> None:
    monkeypatch.setattr(index.llm, "is_local", lambda model: True)  # a local embedding model
    monkeypatch.setattr(index, "ollama_running", lambda: False)
    assert index.main(["--docs", DOC], **dirs) == 1
    assert "Ollama is not running" in capsys.readouterr().err


def test_the_table_reader_is_part_of_the_index_fingerprint(monkeypatch, tmp_path) -> None:
    from esg.extraction import pdf_tables, tables, values
    from esg.indexing import chunks

    seen = []
    monkeypatch.setattr(index, "code_fingerprint", lambda *modules: seen.extend(modules) or "x")
    (tmp_path / "d.jsonl").write_text("{}\n")
    index.inputs("d", tmp_path)
    # table rows are written by the table reader: a change to it rewrites the chunks (E29)
    assert {chunks, tables, pdf_tables, values} <= set(seen)


def test_questions_that_come_at_once_open_the_store_one_at_a_time(tmp_path) -> None:
    """ChromaDB's first client on a folder is not ready while another thread makes it: two
    questions at the start of the app got "Could not connect to tenant"."""
    from concurrent.futures import ThreadPoolExecutor

    pytest.importorskip("chromadb")
    for n in range(5):
        with ThreadPoolExecutor(8) as pool:
            folder = tmp_path / str(n)
            found = list(pool.map(lambda _, at=folder: index.store(at).count(), range(8)))
        assert found == [0] * 8


# Adds a second report to the store from a process of its own, as a build does.
ADD_FROM_ANOTHER_PROCESS = """
import sys
from pathlib import Path
from esg.indexing import index
index.store(Path(sys.argv[1])).add(
    ids=["new:0"], embeddings=[[9.0, 0.0, 0.0, 0.0, 0.0]], documents=["new"],
    metadatas=[{"doc_id": "new", "page": 1, "row": -1}])
"""


def test_a_report_another_process_added_is_found_once_the_store_is_reopened(dirs) -> None:
    """The app answers from the store while a build, a process of its own, writes a report to it:
    ChromaDB failed on that report ("Error finding id") until the app was started again."""
    index.main(["--docs", DOC], **dirs)
    question = [1.0, 0.0, 0.0, 0.0, 0.0]
    index.store(dirs["index_dir"]).query(query_embeddings=[question], n_results=1)  # now open
    code = [sys.executable, "-c", ADD_FROM_ANOTHER_PROCESS, str(dirs["index_dir"])]
    subprocess.run(code, check=True)

    index.reopen()
    found = index.store(dirs["index_dir"]).query(
        query_embeddings=[question], n_results=1, where={"doc_id": "new"}
    )
    assert found["ids"] == [["new:0"]]
