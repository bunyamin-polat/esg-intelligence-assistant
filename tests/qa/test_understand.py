"""Every question understood before it is answered: what the model reads, the question as it is
answered, an off-topic question, and the question as asked when the model gives nothing usable;
no network."""

from esg.qa import understand
from esg.qa.understand import Reading, Turn, Understood

NVIDIA = "nvidia_fy2025_sr"
HISTORY = [
    Turn("What were NVIDIA's Scope 1 emissions?", "NVIDIA reported 12,952 MT CO2e in FY25."),
    Turn("How does NVIDIA reduce the water it uses?", "Low-flow fixtures, recycled water. " * 40),
]


class Model:
    def __init__(self, reply: Reading | None) -> None:
        self.reply = reply
        self.prompts: list[str] = []

    def __call__(self, prompt, output, config):
        self.prompts.append(prompt)
        return self.reply


def test_a_follow_up_is_written_out_from_the_conversation() -> None:
    model = Model(Reading(kind="reports", question="What were NVIDIA's Scope 1 emissions in 2025?"))
    got = understand.understand("and this year?", HISTORY, [NVIDIA], ask=model)
    assert got == Understood("What were NVIDIA's Scope 1 emissions in 2025?")
    (prompt,) = model.prompts
    assert "Q: What were NVIDIA's Scope 1 emissions?" in prompt
    assert "and this year?" in prompt and "FY2025" in prompt  # the report's year, for "this year"
    assert "Renewable electricity share" in prompt  # the KPIs, for everyday words
    assert "…" in prompt and len(prompt) < 6000  # a long answer is cut


def test_a_question_without_a_conversation_is_understood_too() -> None:
    model = Model(Reading(kind="reports", question="How much water did NVIDIA withdraw?"))
    assert understand.understand("water?", [], [NVIDIA], ask=model).question == (
        "How much water did NVIDIA withdraw?"
    )
    assert "(none)" in model.prompts[0]  # no conversation


def test_an_off_topic_question_is_kept_as_asked_and_marked() -> None:
    model = Model(Reading(kind="off_topic", question="sorted list in Python"))
    got = understand.understand("Write Python code to sort a list", [], [NVIDIA], ask=model)
    assert got == Understood("Write Python code to sort a list", "off_topic")


def test_only_the_last_turns_are_read() -> None:
    model = Model(Reading(kind="reports", question="q"))
    turns = [Turn(f"question {n}", f"answer {n}") for n in range(6)]
    understand.understand("and then?", turns, [NVIDIA], ask=model)
    assert "question 2" not in model.prompts[0] and "question 3" in model.prompts[0]


def test_no_usable_answer_leaves_the_question_as_asked() -> None:
    for reply in (None, Reading(kind="reports", question="  "),
                  Reading(kind="reports", question="x" * 1001)):  # fmt: skip
        got = understand.understand("and this year?", HISTORY, [NVIDIA], ask=Model(reply))
        assert got == Understood("and this year?")


def test_a_question_naming_a_company_in_scope_is_never_off_topic() -> None:
    model = Model(Reading(kind="off_topic", question=""))
    wafers = "Which companies produce NVIDIA's semiconductor wafers?"  # refused by the model in E23
    assert understand.understand(wafers, [], [NVIDIA], ask=model) == Understood(wafers)
    joke = "Tell me a joke."
    assert understand.understand(joke, [], [NVIDIA], ask=model).kind == "off_topic"


def test_a_company_is_named_by_its_name_or_an_alias() -> None:
    assert understand.names_a_company("Who makes the chips for NVIDIA?", [NVIDIA])
    assert understand.names_a_company("How green is AWS?", ["amazon_fy2025_sr"])  # an alias
    assert not understand.names_a_company("How green is AWS?", [NVIDIA])  # not in scope
    assert not understand.names_a_company("Sort a list in Python", [NVIDIA])


def test_a_failed_call_leaves_the_question_as_asked(capsys) -> None:
    def broken(prompt, output, config):
        raise RuntimeError("OPENROUTER_API_KEY is not set")

    got = understand.understand("and this year?", HISTORY, [NVIDIA], ask=broken)
    assert got == Understood("and this year?")
    assert "answering as asked" in capsys.readouterr().err
