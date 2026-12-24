"""Which client a model name gets, the API key lookup and the usage ledger; no network."""

from types import SimpleNamespace

import pytest

from esg import llm

CONFIG = {"temperature": 0, "seed": 42, "num_ctx": 8192, "num_predict": 512}


def test_an_openrouter_name_gets_the_api_client(monkeypatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    model = llm.chat_model(CONFIG | {"model": "openrouter:google/gemini-4-hydrogen"})
    assert type(model).__name__ == "ChatOpenAI"
    assert model.model_name == "google/gemini-4-hydrogen"
    assert str(model.openai_api_base).startswith("https://openrouter.ai/api/v1")
    assert model.max_tokens == 512 + llm.REASONING_HEADROOM  # room to think


def test_any_other_name_is_a_local_ollama_model() -> None:
    model = llm.chat_model(CONFIG | {"model": "qwen3.8:27b"})
    assert type(model).__name__ == "ChatOllama" and model.model == "qwen3.8:27b"


def test_a_missing_key_is_a_clear_error(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(llm.paths, "ROOT", tmp_path)  # no .env there
    with pytest.raises(RuntimeError, match="OPENROUTER_API_KEY"):
        llm.chat_model(CONFIG | {"model": "openrouter:openai/gpt-6.2-sol"})


def test_the_key_is_read_from_the_env_file(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    (tmp_path / ".env").write_text("# keys\nOPENROUTER_API_KEY='from-file'\n")
    monkeypatch.setattr(llm.paths, "ROOT", tmp_path)
    assert llm.secret("OPENROUTER_API_KEY") == "from-file"


def test_each_reply_adds_its_tokens_and_cost() -> None:
    llm.USAGE.clear()
    reply = SimpleNamespace(
        usage_metadata={
            "input_tokens": 1200,
            "output_tokens": 80,
            "input_token_details": {"cache_read": 1000},  # the provider's prefix cache
            "output_token_details": {"reasoning": 30},
        },
        response_metadata={"token_usage": {"cost": 0.0021}},
    )
    llm.record_usage(reply)
    no_cache = {"input_tokens": 10, "output_tokens": 5, "input_token_details": {"cache_read": None}}
    llm.record_usage(SimpleNamespace(usage_metadata=no_cache))
    llm.record_usage(None)  # a reply without metadata still counts as a call
    assert llm.usage_metrics() == {
        "usage_calls": 3.0,
        "usage_input_tokens": 1210.0,
        "usage_cached_input_tokens": 1000.0,  # read from the cache, at a quarter of the price
        "usage_output_tokens": 85.0,
        "usage_max_output_tokens": 80.0,  # the longest answer, for choosing `num_predict`
        "usage_reasoning_tokens": 30.0,
        "usage_cost_usd": 0.0021,
    }


def test_an_answer_cut_at_its_bound_counts_as_no_answer(monkeypatch) -> None:
    import openai

    usage = SimpleNamespace(
        prompt_tokens=196,
        completion_tokens=100,
        cost=0.001,
        prompt_tokens_details=SimpleNamespace(cached_tokens=128),
        completion_tokens_details=SimpleNamespace(reasoning_tokens=100),
    )

    class Cut:
        def with_structured_output(self, *args, **kwargs):
            return self

        def invoke(self, prompt):
            raise openai.LengthFinishReasonError(completion=SimpleNamespace(usage=usage))

    monkeypatch.setattr(llm, "chat_model", lambda config: Cut())
    llm.USAGE.clear()
    assert llm.ask("prompt", object, {}) is None  # cut twice: asked once more, then no answer
    assert llm.usage_metrics()["usage_reasoning_tokens"] == 200.0
    assert llm.usage_metrics()["usage_cost_usd"] == 0.002
    assert llm.usage_metrics()["usage_reasked"] == 1.0
    assert llm.usage_metrics()["usage_cached_input_tokens"] == 256.0


def test_api_calls_go_only_to_providers_that_take_the_schema(monkeypatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    model = llm.chat_model(CONFIG | {"model": "openrouter:qwen/qwen3.8-27b"})
    assert model.extra_body["provider"] == {"require_parameters": True}
    pinned = llm.chat_model(
        CONFIG | {"model": "openrouter:qwen/qwen3.8-27b", "quantizations": ["fp8"]}
    )
    assert pinned.extra_body["provider"]["quantizations"] == ["fp8"]


def test_a_config_can_ask_for_a_tool_call_instead_of_a_schema(monkeypatch) -> None:
    methods = []

    class Model:
        def with_structured_output(self, output, method, include_raw):
            methods.append(method)
            return self

        def invoke(self, prompt):
            return {"raw": None, "parsed": "answer"}

    monkeypatch.setattr(llm, "chat_model", lambda config: Model())
    llm.ask("p", object, {})
    llm.ask("p", object, {"structured_method": "function_calling"})
    assert methods == ["json_schema", "function_calling"]


def test_an_answer_that_ignores_the_schema_counts_as_no_answer(monkeypatch) -> None:
    from pydantic import BaseModel

    class Extraction(BaseModel):
        entities: list[str]

    class Markdown:
        def with_structured_output(self, *args, **kwargs):
            return self

        def invoke(self, prompt):
            return Extraction.model_validate_json("- **The Centre** — organization")

    monkeypatch.setattr(llm, "chat_model", lambda config: Markdown())
    llm.USAGE.clear()
    assert llm.ask("prompt", Extraction, {}) is None
    assert llm.usage_metrics()["usage_calls"] == 2.0  # asked once more


def test_gpt_and_claude_are_sent_no_temperature_or_seed(monkeypatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    qwen = llm.chat_model(CONFIG | {"model": "openrouter:qwen/qwen3.8-27b"})
    assert (qwen.temperature, qwen.seed) == (0, 42)
    for name in ("openrouter:openai/gpt-6.2-sol", "openrouter:anthropic/claude-sonnet-5.5"):
        model = llm.chat_model(CONFIG | {"model": name})
        assert (model.temperature, model.seed) == (None, None)


class Flaky:
    """A model whose first calls fail with the given errors, then answers."""

    def __init__(self, *errors: type[Exception]) -> None:
        self.errors = list(errors)
        self.calls = 0

    def with_structured_output(self, *args, **kwargs):
        return self

    def invoke(self, prompt):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)("failed")
        return {"raw": None, "parsed": "answer"}


def error(name: str) -> type[Exception]:
    return type(name, (Exception,), {})  # named like the OpenAI client's errors


def test_a_timed_out_attempt_is_tried_again_and_counted(monkeypatch, capsys) -> None:
    model = Flaky(error("APITimeoutError"), error("RateLimitError"))
    monkeypatch.setattr(llm, "chat_model", lambda config: model)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    llm.USAGE.clear()
    assert llm.ask("p", object, {"model": "m"}) == "answer"
    assert model.calls == 3
    usage = llm.usage_metrics()
    assert (usage["usage_retries"], usage["usage_timeouts"], usage["usage_calls"]) == (2, 1, 1)
    assert "attempt 1 failed" in capsys.readouterr().err


def test_a_call_that_keeps_failing_raises_after_the_role_s_retries(monkeypatch) -> None:
    timeout = error("APIConnectionError")
    model = Flaky(timeout, timeout, timeout, timeout)
    monkeypatch.setattr(llm, "chat_model", lambda config: model)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    with pytest.raises(Exception, match="failed"):
        llm.ask("p", object, {"retries": 2})
    assert model.calls == 3


def test_any_other_error_is_raised_at_once(monkeypatch) -> None:
    model = Flaky(RuntimeError)
    monkeypatch.setattr(llm, "chat_model", lambda config: model)
    with pytest.raises(RuntimeError):
        llm.ask("p", object, {})
    assert model.calls == 1


def test_a_role_sets_its_timeout_and_the_client_retries_nothing(monkeypatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    model = llm.chat_model(CONFIG | {"model": "openrouter:qwen/qwen3.8-27b", "timeout": 90})
    assert (model.request_timeout, model.max_retries) == (90, 0)
    default = llm.chat_model(CONFIG | {"model": "openrouter:qwen/qwen3.8-27b"})
    assert default.request_timeout == llm.TIMEOUT_S


def test_an_embedding_call_adds_its_usage() -> None:
    llm.USAGE.clear()
    llm.add_usage(calls=1, input_tokens=300, cost_usd=0.001)
    assert llm.usage_metrics() == {
        "usage_calls": 1.0,
        "usage_input_tokens": 300.0,
        "usage_cost_usd": 0.001,
    }


def test_the_provider_of_each_reply_is_counted() -> None:
    import httpx

    llm.USAGE.clear()
    url = "https://openrouter.ai/api/v1/chat/completions"
    for provider in ("Parasail", "Parasail", "Tenstorrent"):
        reply = httpx.Response(200, json={"provider": provider}, request=httpx.Request("POST", url))
        llm.note_provider(reply)
    llm.note_provider(httpx.Response(500, request=httpx.Request("POST", url)))  # an error: none
    assert llm.usage_metrics() == {
        "usage_provider_Parasail": 2.0,
        "usage_provider_Tenstorrent": 1.0,
    }


def test_an_answer_that_ran_to_its_bound_is_asked_once_more(monkeypatch) -> None:
    import openai

    class FirstCut:
        calls = 0

        def with_structured_output(self, *args, **kwargs):
            return self

        def invoke(self, prompt):
            FirstCut.calls += 1
            if FirstCut.calls == 1:  # a model looping until its bound
                raise openai.LengthFinishReasonError(completion=SimpleNamespace(usage=None))
            return {"raw": None, "parsed": "the answer"}

    monkeypatch.setattr(llm, "chat_model", lambda config: FirstCut())
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    assert llm.ask("prompt", object, {}) == "the answer" and FirstCut.calls == 2


def test_pinned_providers_serve_the_call_without_fallback(monkeypatch) -> None:
    assert llm.routing({"quantizations": ["fp8"]}) == {
        "require_parameters": True,
        "quantizations": ["fp8"],
    }  # any provider at that precision
    pinned = llm.routing({"quantizations": ["fp8"], "providers": ["a/fp8", "b/fp8"]})
    assert pinned["order"] == ["a/fp8", "b/fp8"] and pinned["allow_fallbacks"] is False
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    model = llm.chat_model(CONFIG | {"model": "openrouter:qwen/qwen3.8-27b", "providers": ["a"]})
    assert model.extra_body["provider"]["order"] == ["a"]


def test_an_answer_asked_again_goes_to_the_next_pinned_provider(monkeypatch) -> None:
    import openai

    asked = []

    class Model:
        def __init__(self, config):
            self.providers = config.get("providers")

        def with_structured_output(self, *args, **kwargs):
            return self

        def invoke(self, prompt):
            asked.append(self.providers)
            if len(asked) == 1:
                raise openai.LengthFinishReasonError(completion=SimpleNamespace(usage=None))
            return {"raw": None, "parsed": "the answer"}

    monkeypatch.setattr(llm, "chat_model", Model)
    assert llm.ask("prompt", object, {"providers": ["a", "b"]}) == "the answer"
    assert asked == [["a", "b"], ["b", "a"]]
    assert llm.next_provider({"providers": ["a"]}) == {"providers": ["a"]}


def test_a_prompt_is_filled_in_one_pass(monkeypatch, tmp_path) -> None:
    (tmp_path / "p.md").write_text("{{passage}} | {{question}} | {{kept}}", encoding="utf-8")
    monkeypatch.setattr(llm, "PROMPTS", tmp_path)
    filled = llm.fill("p.md", passage="a report writing {{question}}", question="Scope 1?")
    assert filled == "a report writing {{question}} | Scope 1? | {{kept}}"
