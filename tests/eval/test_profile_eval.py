"""E9 scoring: entities found anywhere count for recall; precision only on the gold pages."""

from esg.eval.profile import report_scores


def test_entities_are_scored_per_report_with_precision_on_the_gold_pages() -> None:
    gold = {("standard", "gri"), ("organization", "rba"), ("location", "taiwan")}
    found = {("standard", "gri"), ("organization", "rba"), ("organization", "tsmc")}
    on_gold_pages = {("standard", "gri"), ("organization", "tsmc")}  # rba was found elsewhere
    per_doc = [
        {"doc_id": "a", "gold": gold, "found": found, "found_on_gold_pages": on_gold_pages,
         "seconds": 100.0},
        {"doc_id": "b", "gold": {("standard", "gri")}, "found": set(),
         "found_on_gold_pages": set(), "seconds": 300.0},
    ]  # fmt: skip
    s = report_scores(per_doc)
    assert s["entity_recall"] == 2 / 4  # gri and rba in a; nothing in b
    assert s["entity_precision"] == 1 / 2  # of gri and tsmc on a's gold pages
    assert s["key_entity_recall"] == 2 / 3  # taiwan is not a key label
    assert s["seconds_per_report"] == 200.0
