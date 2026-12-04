"""Entity definitions: Wikipedia lookups, the model's choice, the checks and the fallback.
Wikipedia and the model are stubbed; nothing goes over the network."""

import urllib.parse

from esg.ner import definitions as d

PAGES = {
    "Global Reporting Initiative": {
        "description": "International standards organization",
        "extract": "The Global Reporting Initiative (GRI) is an international independent "
        "standards organization.",
    },
    "GRI": {"description": "Topics referred to by the same term", "extract": "GRI may refer to:",
            "pageprops": {"disambiguation": ""}},
    "100% renewable energy": {
        "description": "Exclusively using renewable resources",
        "extract": "100% renewable energy is the goal of using fully renewable resources.",
    },
    "Ceres (organization)": {
        "description": "U.S. nonprofit organization",
        "extract": "Ceres is a non-profit sustainability advocacy organization based in Boston.",
    },
}  # fmt: skip
REDIRECTS = {"RE100": "100% renewable energy"}


def fake_fetch(calls: list):
    def fetch(url: str) -> dict:
        params = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        calls.append(params)
        if "titles" in params:
            titles = params["titles"].split("|")
            redirects = [{"from": t, "to": REDIRECTS[t]} for t in titles if t in REDIRECTS]
            targets = [REDIRECTS.get(t, t) for t in titles]
            pages = [
                {"title": t, **PAGES[t]} if t in PAGES else {"title": t, "missing": True}
                for t in targets
            ]
            return {"query": {"redirects": redirects, "pages": pages}}
        if "Ceres" not in params["gsrsearch"]:
            return {"batchcomplete": True}  # what Wikipedia sends when a search finds nothing
        pages = [{"title": "Ceres (organization)", "index": 1, **PAGES["Ceres (organization)"]}]
        return {"query": {"pages": pages}}

    return fetch


def entity(name: str, label: str, aliases=(), text: str = "") -> d.Entity:
    return d.Entity("apple_fy2025_epr", label, name, [(72, text or f"About {name}.")], aliases)


def definer(answers: list, calls: list) -> d.Definer:
    def ask(prompt, output, config):
        answers_given.append((output.__name__, prompt))
        return answers.pop(0)

    answers_given: list = []
    found = d.Definer(d.Wikipedia(fetch=fake_fetch(calls)), ask=ask, today="2026-12-03")
    found.prompts = answers_given
    return found


def test_an_article_the_model_picks_gives_its_first_sentence_and_link() -> None:
    calls: list = []
    gri = entity("GRI", "standard", aliases=("Global Reporting Initiative",))
    [found] = definer([d.Choice(article=1)], calls).define([gri], cache := {})
    assert found.source == "wikipedia" and found.description.startswith("The Global Reporting")
    assert found.url == "https://en.wikipedia.org/wiki/Global_Reporting_Initiative"
    assert len(calls) == 1  # one lookup for both names; no search, the full name has an article
    assert cache["standard\tGRI"]["looked_up"] == "2026-12-03"


def test_a_broader_topic_is_refused_and_the_report_describes_the_entity() -> None:
    calls: list = []
    re100 = entity("RE100", "initiative", text="RE100 is a global initiative of businesses.")
    answers = [d.Choice(article=0), d.Described(found=True, sentence="RE100 is ...", page=72)]
    run = definer(answers, calls)
    [found] = run.define([re100], {})
    assert (found.source, found.description, found.doc_id, found.page) == (
        "report", "RE100 is ...", "apple_fy2025_epr", 72
    )  # fmt: skip
    assert "100% renewable energy" in run.prompts[0][1]


def test_a_disambiguation_page_leads_to_a_search_with_a_hint() -> None:
    calls: list = []
    ceres = entity("Ceres", "organization")
    PAGES["Ceres"] = {"description": "Topics", "extract": "Ceres may refer to:",
                      "pageprops": {"disambiguation": ""}}  # fmt: skip
    try:
        [found] = definer([d.Choice(article=1)], calls).define([ceres], {})
    finally:
        del PAGES["Ceres"]
    assert calls[1]["gsrsearch"] == "Ceres organization"
    assert found.url.endswith("Ceres_%28organization%29")


def test_a_chosen_article_without_the_name_is_refused() -> None:
    calls: list = []
    pledge = entity("Climate Pledge Friendly", "certification", text="Climate Pledge Friendly.")
    REDIRECTS["Climate Pledge Friendly"] = "100% renewable energy"
    try:
        answers = [d.Choice(article=1), d.Described(found=False, sentence="", page=72)]
        [found] = definer(answers, calls).define([pledge], {})
    finally:
        del REDIRECTS["Climate Pledge Friendly"]
    assert (found.source, found.description, found.page) == ("none", "", None)


def test_cached_entities_are_not_looked_up_again() -> None:
    calls: list = []
    cache = {"standard\tGRI": {"label": "standard", "name": "GRI", "description": "x",
             "source": "wikipedia", "url": "u", "doc_id": "", "page": None,
             "looked_up": "2026-12-01"}}  # fmt: skip
    [found] = definer([], calls).define([entity("GRI", "standard")], cache)
    assert found.description == "x" and calls == []


def test_a_name_must_occur_in_the_title_or_first_sentence() -> None:
    article = d.Article("Asia-Pacific", "region", "The Asia-Pacific (APAC) is a region.", False)
    assert d.names_match(["APAC"], article) and not d.names_match(["EMEA"], article)
    permit = d.Article("Building permit", "", "A building permit is a permission.", False)
    assert not d.names_match(["RMI"], permit)  # not inside another word


def test_a_search_without_results_falls_back_to_the_report() -> None:
    calls: list = []
    unknown = entity("Wellness4All", "initiative", text="Wellness4All is a worker programme.")
    answers = [d.Described(found=True, sentence="Wellness4All is ...", page=72)]
    [found] = definer(answers, calls).define([unknown], {})
    assert calls[1]["gsrsearch"] == "Wellness4All initiative"
    assert found.source == "report"


def test_a_dropped_connection_is_retried(monkeypatch) -> None:
    import http.client
    import io
    import json

    answers = [http.client.RemoteDisconnected("closed"), io.BytesIO(json.dumps({"ok": 1}).encode())]

    def urlopen(request, timeout):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(d.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(d.time, "sleep", lambda seconds: None)
    assert d.Wikipedia(min_interval=0).http_get("https://example.org") == {"ok": 1}
