"""One model for every LLM role, and where a model runs (T179)."""

from esg import llm
from esg.indexing import retrieval
from esg.ner import extractors
from esg.summarization import summaries

MINE = {"mine": {"base_url": "http://localhost:8000/v1", "key": "MY_SERVER_KEY"}}


def test_every_llm_role_names_the_one_model() -> None:
    model = llm.models()["llm"]
    for role in ("kpi_mapper", "qa_answer", "qa_understand", "qa_graph"):
        assert llm.model_config(role)["model"] == model, role
    assert extractors.config()["models"]["llm"]["name"] == model
    assert summaries.config()["model"]["name"] == model
    assert llm.resolve("openrouter:openai/gpt-6.2-sol") == "openrouter:openai/gpt-6.2-sol"


def test_a_model_runs_where_its_provider_says(monkeypatch) -> None:
    monkeypatch.setattr(llm, "servers", lambda: MINE)
    assert llm.provider("openrouter:qwen/qwen3.8-27b") == ("openrouter", "qwen/qwen3.8-27b")
    assert llm.provider("ollama:qwen3.8:27b") == ("ollama", "qwen3.8:27b")
    assert llm.provider("qwen3.8:27b") == ("ollama", "qwen3.8:27b")  # no provider: Ollama
    assert llm.provider("mine:llama-4-70b") == ("mine", "llama-4-70b")
    assert llm.is_local("qwen3.8:27b") and not llm.is_local("mine:llama-4-70b")


def test_a_server_of_your_own_is_called_at_its_address_with_its_key(monkeypatch) -> None:
    monkeypatch.setattr(llm, "servers", lambda: MINE)
    monkeypatch.setenv("MY_SERVER_KEY", "k")
    chat = llm.chat_model({"model": "mine:llama-4-70b", "temperature": 0, "num_predict": 512})
    assert (chat.model_name, str(chat.openai_api_base)) == (
        "llama-4-70b",
        "http://localhost:8000/v1",
    )
    assert chat.max_tokens == 512 and chat.openai_api_key.get_secret_value() == "k"
    assert retrieval.prompts_of("mine:bge-m3") == ("{text}", "{text}")
    assert retrieval.prompts_of("ollama:embeddinggemma-2:740m")[0].startswith("task:")


def test_no_role_someone_waits_for_waits_as_long_as_a_build() -> None:
    for role in ("qa_answer", "qa_understand", "qa_graph", "qa_jury"):
        config = llm.models()[role]
        assert config["timeout"] * (config["retries"] + 1) <= 180, role  # seconds, at worst
