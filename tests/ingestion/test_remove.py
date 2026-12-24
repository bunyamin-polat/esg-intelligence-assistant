from pathlib import Path

import pytest
import yaml

from esg.ingestion import remove as rm
from esg.ingestion import upload
from esg.ingestion.manifest import load_companies, load_manifest, parse_report
from esg.ingestion.register import read_registry, write_registry

ACME = ["acme_fy2024_upload", "acme_fy2023_upload"]


class Store:
    """Vectors by report, as the vector store answers `get` and `delete`."""

    def __init__(self, ids: dict[str, list[str]]) -> None:
        self.ids = ids

    def get(self, where, include):
        return {"ids": list(self.ids.get(where["doc_id"], []))}

    def delete(self, ids):
        for doc, held in self.ids.items():
            self.ids[doc] = [i for i in held if i not in ids]


@pytest.fixture
def library(tmp_path: Path) -> dict:
    """Two uploads of one company and a catalogue report, each built."""
    folders = [tmp_path / "kpi", tmp_path / "chunks"]
    for folder in folders:
        folder.mkdir()
        for doc in [*ACME, "acme_fy2024_upload2", "nvidia_fy2025_sr"]:  # `..._upload2`: same start
            (folder / f"{doc}.jsonl").write_text("{}\n")
            (folder / f"{doc}.meta.json").write_text("{}\n")
    manifest = tmp_path / "uploads" / "manifest.csv"
    raw = tmp_path / "raw"
    for doc in ACME:
        report = parse_report({
            "doc_id": doc, "company": "acme", "report_title": "Acme Report",
            "report_type": "sustainability", "coverage_fiscal_year": doc[7:11],
            "period_start": f"{doc[7:11]}-01-01", "period_end": f"{doc[7:11]}-12-31",
            "publication_year": doc[7:11], "source": "upload", "source_url": "",
            "notes": "uploaded through the app",
        })  # fmt: skip
        upload._append_row(manifest, report)
        report.pdf_path(raw).parent.mkdir(parents=True, exist_ok=True)
        report.pdf_path(raw).write_bytes(b"%PDF-1.4")
    (raw / "official").mkdir()
    (raw / "official" / "nvidia_fy2025_sr.pdf").write_bytes(b"%PDF-1.4")
    companies = tmp_path / "uploads" / "companies.yaml"
    companies.write_text(
        yaml.safe_dump({"companies": {"acme": {"name": "Acme AG", "aliases": []}}})
    )
    registry = tmp_path / "registry.csv"
    write_registry([{"doc_id": d, "sha256": d} for d in [*ACME, "nvidia_fy2025_sr"]], registry)
    store = Store({d: [f"{d}:section:0", f"{d}:section:1"] for d in [*ACME, "nvidia_fy2025_sr"]})
    rebuilt = []
    return {
        "args": dict(raw_root=raw, manifest=manifest, company_file=companies, registry=registry,
                     folders=folders, store=store, rebuild=lambda: rebuilt.append(1)),
        "folders": folders, "raw": raw, "manifest": manifest, "companies": companies,
        "registry": registry, "store": store, "rebuilt": rebuilt,
    }  # fmt: skip


def names(folder: Path) -> set[str]:
    return {p.name for p in folder.iterdir()}


def test_an_upload_goes_as_a_whole_and_its_company_with_the_last_one(library) -> None:
    out = rm.remove("acme_fy2024_upload", **library["args"])
    assert out == rm.Removed("acme_fy2024_upload", True, 4, 2)
    for folder in library["folders"]:
        assert not {n for n in names(folder) if n.startswith("acme_fy2024_upload.")}
        assert "acme_fy2024_upload2.jsonl" in names(folder)  # another report, the same start
    assert not (library["raw"] / "upload" / "acme_fy2024_upload.pdf").exists()
    assert [r.doc_id for r in load_manifest(library["manifest"])] == ["acme_fy2023_upload"]
    assert [r["doc_id"] for r in read_registry(library["registry"])] == [
        "acme_fy2023_upload", "nvidia_fy2025_sr",
    ]  # fmt: skip
    assert "acme" in load_companies(uploads=library["companies"])  # one upload is left
    assert library["rebuilt"] == [1]

    rm.remove("acme_fy2023_upload", **library["args"])
    assert "acme" not in load_companies(uploads=library["companies"])


def test_a_catalogue_report_loses_its_build_but_stays_in_the_catalogue(library) -> None:
    out = rm.remove("nvidia_fy2025_sr", **library["args"])
    assert out == rm.Removed("nvidia_fy2025_sr", False, 4, 2)
    assert library["store"].ids["nvidia_fy2025_sr"] == []
    assert (library["raw"] / "official" / "nvidia_fy2025_sr.pdf").exists()  # may be fetched by hand
    assert "nvidia_fy2025_sr" in [r["doc_id"] for r in read_registry(library["registry"])]
    assert len(load_manifest(library["manifest"])) == 2  # the uploads are untouched


def test_an_unknown_report_is_refused(library) -> None:
    with pytest.raises(KeyError):
        rm.remove("nobody_fy2024_upload", **library["args"])
    assert library["rebuilt"] == []


def test_every_build_stage_folder_is_cleared() -> None:
    folders = {p.name for p in rm.stage_folders()}
    assert {"docling", "clean", "kpi", "chunks", "entities", "summaries"} <= folders
