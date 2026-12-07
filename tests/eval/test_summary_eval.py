"""E11 scoring: matching targets, the jury's 2-of-3 agreement and the summary's metrics; no
network (the jury is stubbed)."""

from esg.eval import summary as ev


def target(goal: str, value: str = "", year: str = "", pages=(12,), status="not_stated") -> dict:
    return {"topic": "climate", "goal": goal, "target_value": value, "base_year": "",
            "target_year": year, "status": status, "progress": "", "pages": list(pages),
            "unverified": []}  # fmt: skip


HALVE = target("Reduce absolute scope 1 and 2 emissions 50%", "50%", "FY30")


def test_a_target_is_the_same_by_level_deadline_and_a_shared_page() -> None:
    assert ev.same_target(HALVE, target("Halve scope 1 and 2", "50 percent", "fy30", (11, 12)))
    assert not ev.same_target(HALVE, target("Halve scope 1 and 2", "50%", "FY30", (40,)))
    assert not ev.same_target(HALVE, target("Cut scope 3 intensity 75%", "75%", "FY30"))
    assert not ev.same_target(HALVE, target("Reduce absolute scope 1 and 2 emissions"))
    engage = target("Engage suppliers", "67%", "", (11,))
    assert ev.same_target(engage, target("Engage suppliers", "at least 67%", "", (11, 20)))
    audit = target("Audit strategic suppliers", "100%", "", (20,))
    assert ev.same_target(audit, target("Audit them", "100%", "every two years", (20,)))
    worded = target("Use only conflict-free 3TG minerals in products")
    assert ev.same_target(worded, target("Use conflict-free 3TG minerals in all products"))


def test_a_silver_target_needs_two_of_the_three_models() -> None:
    renewable = target("100% renewable electricity", "100%", "FY25", (11,))
    listings = {
        "openrouter:openai/gpt-6.2-sol": [HALVE, renewable],
        "openrouter:google/gemini-4-hydrogen": [target("Halve scope 1 and 2", "50%", "FY30")],
        "openrouter:anthropic/claude-sonnet-5.5": [target("Scope 3", "75%", "FY30")],
    }
    kept, dropped = ev.agree(listings)
    assert [t["goal"] for t in kept] == [HALVE["goal"]]  # the first juror's wording
    assert kept[0]["votes"] == ["gpt-6.2-sol", "gemini-4-hydrogen"]
    assert [t["goal"] for t in dropped] == ["100% renewable electricity", "Scope 3"]


def test_one_model_listing_a_target_twice_is_one_vote() -> None:
    kept, _ = ev.agree({"a": [HALVE, HALVE], "b": []})
    assert kept == []


def test_the_majority_verdict_of_the_jury() -> None:
    def said(*verdicts: str) -> dict:
        return {str(i): {"verdict": v, "problem": ""} for i, v in enumerate(verdicts)}

    assert ev.majority(said("supported", "supported", "not_supported")) == "supported"
    assert ev.majority(said("supported", "partly", "not_supported")) == "partly"
    assert ev.majority(said("supported", "not_supported")) == "not_supported"


SUMMARY = {
    "topics": [
        {"topic": "climate", "title": "Climate and emissions",
         "state": [{"text": "Scope 1 was 12,952 MT in FY25.", "pages": [29], "unverified": []},
                   {"text": "Down 9% in FY25.", "pages": [29], "unverified": ["9"]}],
         "targets": [{"text": "Halve by FY30.", "pages": [12], "unverified": []}]},
    ],
    "targets": [HALVE, target("Net zero", "net zero", "2040", (5,))],
}  # fmt: skip


def test_the_jury_judges_each_topic_against_its_cited_pages() -> None:
    prompts = []

    def ask(prompt, output, config):
        prompts.append(prompt)
        verdict = "partly" if "sonnet" in config["model"] else "supported"
        return output.model_validate(
            {"verdicts": [{"id": "B1", "verdict": verdict, "problem": ""},
                          {"id": "B2", "verdict": "not_supported", "problem": "9% not stated"}]}
        )  # fmt: skip

    pages = {12: "Halve scope 1 and 2 by FY30.", 29: "Scope 1: 12,952", 40: "other"}
    judged = ev.judge("nvidia_fy2025_sr", SUMMARY, pages, ask=ask)
    assert len(prompts) == 3 and "[p. 29]" in prompts[0] and "[p. 40]" not in prompts[0]
    final = [ev.majority(b["verdicts"]) for b in judged]
    assert final == ["supported", "not_supported", "not_supported"]
    assert judged[2]["verdicts"] == {}  # no juror answered for B3
    metrics = ev.score(SUMMARY, judged, {"targets": [HALVE]})
    assert metrics["bullets"] == 3 and metrics["targets"] == 2
    assert metrics["support"] == 1 / 3 and metrics["at_least_partly"] == 1 / 3
    assert metrics["targets_precision"] == 0.5 and metrics["targets_recall"] == 1.0
    # bullets: 1, 12952, 25 · 9, 25 · 30; targets: 1, 2, 50, 50, 30 · 2040; "9" is unverified
    assert metrics["numbers_found"] == 11 / 12


def test_jurors_that_cannot_take_a_temperature_are_not_sent_one() -> None:
    assert ev.jury_config("openrouter:google/gemini-4-hydrogen")["temperature"] == 0
    for model in ("openrouter:openai/gpt-6.2-sol", "openrouter:anthropic/claude-sonnet-5.5"):
        config = ev.jury_config(model)
        assert config["temperature"] is None and config["seed"] is None
