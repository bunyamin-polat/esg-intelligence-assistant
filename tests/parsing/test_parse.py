import json
from pathlib import Path

import pytest
from docling_core.types.doc import (
    BoundingBox,
    ContentLayer,
    DocItemLabel,
    DoclingDocument,
    PictureClassificationMetaField,
    PictureClassificationPrediction,
    PictureMeta,
    ProvenanceItem,
    Size,
)

from esg.parsing.parse import (
    OPTIONS,
    Outputs,
    is_up_to_date,
    select_docs,
    summarize,
    write_outputs,
)

SHA = "a" * 64


def prov(page: int) -> ProvenanceItem:
    bbox = BoundingBox(l=10, t=500, r=300, b=480)  # bottom-left origin, inside the page
    return ProvenanceItem(page_no=page, bbox=bbox, charspan=(0, 1))


def small_doc() -> DoclingDocument:
    doc = DoclingDocument(name="nvidia_fy2025_sr")
    for page in (1, 2):
        doc.add_page(page_no=page, size=Size(width=1008, height=612))
    doc.add_text(label=DocItemLabel.TEXT, text="Scope 1 emissions were 12,952 t.", prov=prov(2))
    doc.add_text(
        label=DocItemLabel.PAGE_HEADER,
        text="Message From Our CEO",
        prov=prov(2),
        content_layer=ContentLayer.FURNITURE,
    )
    chart = doc.add_picture(prov=prov(2))
    chart.meta = PictureMeta(
        classification=PictureClassificationMetaField(
            predictions=[PictureClassificationPrediction(class_name="bar_chart", confidence=0.9)]
        )
    )
    doc.add_picture(prov=prov(1))  # not classified
    return doc


def write(tmp_path: Path, **overrides) -> Outputs:
    outputs = Outputs.for_doc("nvidia_fy2025_sr", tmp_path)
    args = {"doc_id": "nvidia_fy2025_sr", "sha256": SHA, "docling_version": "2.150.1"}
    write_outputs(small_doc(), outputs, seconds=1.23, peak_rss_mb=512.0, **(args | overrides))
    return outputs


def test_summarize_counts_every_layer_and_picture_class() -> None:
    summary = summarize(small_doc())
    assert summary["labels"] == {"page_header": 1, "picture": 2, "text": 1}
    assert summary["picture_classes"] == {"bar_chart": 1, "unclassified": 1}


def test_write_outputs_round_trips_and_records_meta(tmp_path: Path) -> None:
    outputs = write(tmp_path)
    reloaded = DoclingDocument.load_from_json(outputs.json)
    assert [t.text for t in reloaded.texts] == [t.text for t in small_doc().texts]
    assert reloaded.texts[0].prov[0].page_no == 2
    assert "12,952" in outputs.markdown.read_text(encoding="utf-8")
    meta = json.loads(outputs.meta.read_text(encoding="utf-8"))
    assert meta["pdf_sha256"] == SHA
    assert meta["options"] == OPTIONS
    assert meta["n_pages"] == 2
    assert meta["seconds"] == 1.2
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "nvidia_fy2025_sr.json",
        "nvidia_fy2025_sr.md",
        "nvidia_fy2025_sr.meta.json",
    ]


def test_is_up_to_date_only_for_same_pdf_version_and_options(tmp_path: Path) -> None:
    outputs = write(tmp_path)
    assert is_up_to_date(outputs, SHA, "2.150.1")
    assert not is_up_to_date(outputs, "b" * 64, "2.150.1")  # PDF changed
    assert not is_up_to_date(outputs, SHA, "2.151.0")  # Docling upgraded

    meta = json.loads(outputs.meta.read_text(encoding="utf-8"))
    meta["options"] = OPTIONS | {"do_ocr": True}
    outputs.meta.write_text(json.dumps(meta), encoding="utf-8")
    assert not is_up_to_date(outputs, SHA, "2.150.1")  # options changed


def test_is_up_to_date_false_when_an_output_is_missing(tmp_path: Path) -> None:
    outputs = write(tmp_path)
    outputs.json.unlink()
    assert not is_up_to_date(outputs, SHA, "2.150.1")


def test_select_docs_defaults_to_active_docs_and_checks_given_ids(tmp_path: Path) -> None:
    params = tmp_path / "params.yaml"
    params.write_text("active_docs:\n  - nvidia_fy2025_sr\n", encoding="utf-8")
    assert select_docs([], params) == ["nvidia_fy2025_sr"]
    given = ["amd_fy2025_crr", "amazon_fy2025_sr"]
    assert select_docs(["--docs", *given], params) == given
    with pytest.raises(SystemExit):
        select_docs(["--docs", "amd_fy2099_crr"], params)


def test_the_pipeline_builds_the_uploads_too(tmp_path: Path) -> None:
    from esg import paths

    header = paths.MANIFEST.read_text(encoding="utf-8").splitlines()[0]
    row = "acme_fy2024_upload,acme,Report,sustainability,2024,2024-01-01,2024-12-31,2025,upload,,,"
    paths.UPLOAD_MANIFEST.write_text(f"{header}\n{row}\n", encoding="utf-8")
    params = tmp_path / "params.yaml"
    params.write_text("active_docs:\n  - nvidia_fy2025_sr\n", encoding="utf-8")
    assert select_docs([], params) == ["nvidia_fy2025_sr", "acme_fy2024_upload"]
    assert select_docs(["--docs", "nvidia_fy2025_sr"], params) == ["nvidia_fy2025_sr"]
