"""A follow-up written to stand on its own: what the model reads, and the question coming back
unchanged when there is no conversation or no usable answer; no network."""

from esg.qa import followup
from esg.qa.followup import Standalone, Turn

NVIDIA = "nvidia_fy2025_sr"
HISTORY = [
    Turn("What were NVIDIA's Scope 1 emissions?", "NVIDIA reported 12,952 MT CO2e in FY25."),
    Turn("How does NVIDIA reduce the water it uses?", "Low-flow fixtures, recycled water. " * 40),
]


class Model:
    def __init__(self, reply: Standalone | None) -> None:
        self.reply = reply
        self.prompts: list[str] = []

    def __call__(self, prompt, output, config):
        self.prompts.append(prompt)
        return self.reply


def test_a_question_without_a_conversation_is_not_sent_to_the_model() -> None:
    model = Model(Standalone(question="something else"))
    assert followup.standalone("this year?", [], [NVIDIA], ask=model) == "this year?"
    assert model.prompts == []


def test_a_follow_up_is_written_out_from_the_conversation() -> None:
    model = Model(Standalone(question="What were NVIDIA's Scope 1 emissions in 2025?"))
    asked = followup.standalone("and this year?", HISTORY, [NVIDIA], ask=model)
    assert asked == "What were NVIDIA's Scope 1 emissions in 2025?"
    (prompt,) = model.prompts
    assert "Q: What were NVIDIA's Scope 1 emissions?" in prompt
    assert "and this year?" in prompt and "FY2025" in prompt  # the report's year, for "this year"
    assert "…" in prompt and len(prompt) < 4000  # a long answer is cut


def test_only_the_last_turns_are_read() -> None:
    model = Model(Standalone(question="q"))
    turns = [Turn(f"question {n}", f"answer {n}") for n in range(6)]
    followup.standalone("and then?", turns, [NVIDIA], ask=model)
    assert "question 2" not in model.prompts[0] and "question 3" in model.prompts[0]


def test_no_usable_answer_leaves_the_question_as_asked() -> None:
    for reply in (None, Standalone(question="  "), Standalone(question="x" * 1001)):
        assert followup.standalone("and this year?", HISTORY, [NVIDIA], ask=Model(reply)) == (
            "and this year?"
        )
