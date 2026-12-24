"""The one way the project calls a language model: `ask` serves every LLM role.

A model named `openrouter:<id>`, such as `openrouter:google/gemini-4-hydrogen`, runs through
OpenRouter's API (key OPENROUTER_API_KEY in .env, experiment E12), one named `<server>:<id>` on a
server of your own, and any other name is a local Ollama model. Every call adds its tokens and,
for OpenRouter, its cost in US dollars to `USAGE`, which the evaluations log to MLflow and the
stages write to their metadata, with the calls' seconds, the slowest call, and the attempts that
timed out or failed and were tried again. A role's `timeout` (seconds per attempt) and `retries`
in configs/models.yaml bound how long a call can wait; a retry and a slow call are printed.

Prompts are files in prompts/ (`fill`); models and their settings are in configs/models.yaml. The
stages do not fingerprint this module: how a call is made does not decide what a stage asks for.
Tests replace `ask` and run without a model.
"""

from __future__ import annotations

import os
import re
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from typing import Any

import httpx
import yaml
from pydantic import BaseModel

from esg import paths

OPENROUTER = "openrouter:"
OPENROUTER_URL = "https://openrouter.ai/api/v1"
USAGE: Counter = Counter()  # calls, tokens, cost, seconds and retries of the calls so far
_USAGE_LOCK = threading.Lock()  # calls may run in threads
TIMEOUT_S = 300  # per attempt, unless the role's config says otherwise
RETRIES = 3
SLOW_CALL_S = 60  # a call that takes longer is printed
BACKOFF_S = 2  # before a second attempt; doubled for each further one
# Errors worth a second attempt (by the OpenAI client's class names): the call timed out, the
# connection dropped, the provider was busy or failed. Any other error is raised at once.
RETRYABLE = ("APITimeoutError", "APIConnectionError", "RateLimitError", "InternalServerError")
# API models cannot switch thinking off (OpenRouter: "reasoning is mandatory"); at effort "low"
# most think little, but the answer's token bound has to leave them room for it
REASONING_HEADROOM = 4096
NO_SAMPLING = ("openai/", "anthropic/")  # API models that take no temperature or seed
MODELS = paths.ROOT / "configs" / "models.yaml"
PROMPTS = paths.ROOT / "prompts"
PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")


def models() -> dict[str, Any]:
    return yaml.safe_load(MODELS.read_text(encoding="utf-8"))


def resolve(model: str) -> str:
    """A role's model: `llm` stands for the model configs/models.yaml names once for every role."""
    return str(models()["llm"]) if model == "llm" else model


def model_config(role: str = "kpi_mapper") -> dict[str, Any]:
    """A role's settings with its model resolved, so a fingerprint hashes the model itself."""
    config = models()[role]
    return config | {"model": resolve(config["model"])} if "model" in config else config


def servers() -> dict[str, dict[str, Any]]:
    """The OpenAI-compatible servers of your own (configs/models.yaml `servers`)."""
    return models().get("servers") or {}


def provider(model: str) -> tuple[str, str]:
    """Where a model runs and its id there: ("openrouter", id), a server's name and the id, or
    ("ollama", name) for `ollama:<name>` and for a name with no provider ("qwen3.8:27b")."""
    name, sep, rest = model.partition(":")
    if sep and (name in ("openrouter", "ollama") or name in servers()):
        return name, rest
    return "ollama", model


def fill(prompt_file: str, **fills: Any) -> str:
    """The prompt of a file in prompts/ with each {{name}} filled in, in one pass: a filled-in
    text that itself writes "{{question}}" stays as it is."""
    text = (PROMPTS / prompt_file).read_text(encoding="utf-8")
    return PLACEHOLDER.sub(lambda m: str(fills[m[1]]) if m[1] in fills else m[0], text)


def is_local(model: str) -> bool:
    """Whether a model runs on this machine through Ollama (needs Ollama running)."""
    return provider(model)[0] == "ollama"


def secret(name: str) -> str | None:
    """An environment variable, else its line in the project's .env file (never committed)."""
    if name in os.environ:
        return os.environ[name]
    env = paths.ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() == name:
                return value.strip().strip('"').strip("'")
    return None


def note_provider(response: httpx.Response) -> None:
    """Count which provider answered an OpenRouter call, as `usage_provider_<name>`: the reply's
    `provider` field, which LangChain drops. Runs that differ can then be traced to providers."""
    if response.status_code != 200 or not response.request.url.path.endswith("/completions"):
        return
    try:
        response.read()
        provider = response.json().get("provider")
    except Exception:  # the count must never break a call
        return
    if provider:
        add_usage(**{"provider_" + re.sub(r"[^A-Za-z0-9_.-]", "_", str(provider)): 1})


@cache
def openrouter_http() -> httpx.Client:
    """One HTTP client for every OpenRouter call: its connections are reused across calls, and
    it notes the provider of each reply."""
    return httpx.Client(event_hooks={"response": [note_provider]})


def routing(config: dict[str, Any]) -> dict[str, Any]:
    """Which OpenRouter providers may serve a call: those that support the parameters asked for
    (the JSON schema); if the config names them, those at its `quantizations`; and if it names
    `providers`, only those, in that order, with no fallback to others (E21: the same table
    mapped by different providers gave different answers, T131)."""
    out: dict[str, Any] = {"require_parameters": True}
    if config.get("quantizations"):
        out["quantizations"] = config["quantizations"]
    if config.get("providers"):
        out |= {"order": list(config["providers"]), "allow_fallbacks": False}
    return out


def next_provider(config: dict[str, Any]) -> dict[str, Any]:
    """The config with its first pinned provider moved last, so a call asked again goes to the
    next one; unchanged when it pins none or one."""
    pinned = list(config.get("providers") or [])
    return config | {"providers": pinned[1:] + pinned[:1]} if len(pinned) > 1 else config


def chat_model(config: dict[str, Any]) -> Any:
    """The LangChain chat model a config names: OpenRouter, a server of your own, or Ollama
    (`provider`). `num_predict` bounds the answer's tokens: a model caught repeating itself inside
    a JSON string stops there, and the cut answer fails to parse instead of running for ever."""
    model = resolve(config["model"])
    where, model_id = provider(model)
    if where not in ("openrouter", "ollama"):
        from langchain_openai import ChatOpenAI  # imported here: only API runs need it

        server = servers()[where]
        key = secret(server["key"]) if server.get("key") else None
        return ChatOpenAI(
            model=model_id,
            base_url=server["base_url"],
            api_key=key or "none",  # a local server may take no key
            temperature=config["temperature"],
            seed=config.get("seed"),
            max_tokens=config.get("num_predict"),
            timeout=config.get("timeout", TIMEOUT_S),
            max_retries=0,  # `ask` retries, so each attempt is seen
        )
    if where == "openrouter":
        from langchain_openai import ChatOpenAI  # imported here: only API runs need it

        key = secret("OPENROUTER_API_KEY")
        if not key:
            raise RuntimeError("OPENROUTER_API_KEY is not set: add it to .env")
        # GPT's and Claude's endpoints take no temperature or seed while they reason, and their
        # reasoning cannot be switched off: asked for either, no provider takes the call
        fixed = not model_id.startswith(NO_SAMPLING)
        return ChatOpenAI(
            model=model_id,
            base_url=OPENROUTER_URL,
            api_key=key,
            temperature=config["temperature"] if fixed else None,
            seed=config.get("seed") if fixed else None,
            max_tokens=config["num_predict"] + REASONING_HEADROOM
            if config.get("num_predict")
            else None,
            timeout=config.get("timeout", TIMEOUT_S),
            max_retries=0,  # `ask` retries, so each attempt is seen
            http_client=openrouter_http(),
            # little or no thinking: the tasks are extraction and short answers; `usage` makes
            # OpenRouter report each call's cost
            extra_body={
                "reasoning": {"effort": config.get("reasoning_effort", "low")},
                "usage": {"include": True},
                "provider": routing(config),
            },
        )
    from langchain_ollama import ChatOllama  # imported here: only the LLM runs need it

    return ChatOllama(
        model=model_id,
        temperature=config["temperature"],
        num_ctx=config["num_ctx"],
        reasoning=config.get("reasoning"),
        seed=config.get("seed"),
        num_predict=config.get("num_predict"),
    )


def record_usage(message: Any) -> None:
    """Add a reply's token counts, and OpenRouter's cost of it, to `USAGE`."""
    with _USAGE_LOCK:
        _record_usage(message)


def _record_usage(message: Any) -> None:
    USAGE["calls"] += 1
    if message is not None and hasattr(message, "prompt_tokens"):  # an API usage record
        details = getattr(message, "completion_tokens_details", None)
        USAGE["input_tokens"] += message.prompt_tokens or 0
        cached = getattr(message, "prompt_tokens_details", None)
        USAGE["cached_input_tokens"] += getattr(cached, "cached_tokens", 0) or 0
        USAGE["output_tokens"] += message.completion_tokens or 0
        longest = max(USAGE["max_output_tokens"], message.completion_tokens or 0)
        USAGE["max_output_tokens"] = longest  # what a role's `num_predict` must stay above
        USAGE["reasoning_tokens"] += getattr(details, "reasoning_tokens", 0) or 0
        USAGE["cost_usd"] += float(getattr(message, "cost", 0.0) or 0.0)
        return
    usage = getattr(message, "usage_metadata", None) or {}
    USAGE["input_tokens"] += usage.get("input_tokens", 0)
    # read from the provider's prompt cache (a prefix sent before), billed at a lower price
    USAGE["cached_input_tokens"] += (usage.get("input_token_details") or {}).get("cache_read") or 0
    USAGE["output_tokens"] += usage.get("output_tokens", 0)
    USAGE["max_output_tokens"] = max(USAGE["max_output_tokens"], usage.get("output_tokens", 0))
    USAGE["reasoning_tokens"] += (usage.get("output_token_details") or {}).get("reasoning", 0)
    token_usage = (getattr(message, "response_metadata", None) or {}).get("token_usage") or {}
    USAGE["cost_usd"] += float(token_usage.get("cost") or 0.0)


def record_time(seconds: float, retried: str | None = None) -> None:
    """Add an attempt's seconds to `USAGE`; `retried` names the error of an attempt tried again."""
    with _USAGE_LOCK:
        USAGE["seconds"] += round(seconds, 1)
        USAGE["max_seconds"] = max(USAGE["max_seconds"], round(seconds, 1))
        if retried:
            USAGE["retries"] += 1
            USAGE["timeouts"] += retried == "APITimeoutError"


def add_usage(**counts: float) -> None:
    """Add counts to `USAGE` from a call that is not a chat reply, such as an embedding."""
    with _USAGE_LOCK:
        for key, value in counts.items():
            USAGE[key] += value


def usage_metrics() -> dict[str, float]:
    with _USAGE_LOCK:
        return {f"usage_{k}": float(v) for k, v in USAGE.items()}


def structured(config: dict[str, Any], output: type[BaseModel], method: str) -> Any:
    return chat_model(config).with_structured_output(output, method=method, include_raw=True)


def ask(prompt: str, output: type[BaseModel], config: dict[str, Any]) -> BaseModel | None:
    """The model's answer parsed into `output`, or None when it does not parse."""
    # "json_schema" constrains the answer to the schema; "function_calling" asks for a tool call
    # instead, for a model whose providers do not take a JSON schema
    method = config.get("structured_method", "json_schema")
    chain = structured(config, output, method)
    attempts = int(config.get("retries", RETRIES)) + 1
    reasked = False  # an answer that does not parse is asked once more
    for attempt in range(1, attempts + 1):
        start = time.perf_counter()
        try:
            reply = chain.invoke(prompt)
        except Exception as e:
            seconds = time.perf_counter() - start
            if type(e).__name__ in RETRYABLE and attempt < attempts:
                record_time(seconds, retried=type(e).__name__)
                why = f"attempt {attempt} failed after {seconds:.0f} s ({type(e).__name__})"
                print(
                    f"llm: {config.get('model')}: {why}; trying again", file=sys.stderr, flush=True
                )
                time.sleep(BACKOFF_S * 2 ** (attempt - 1))
                continue
            record_time(seconds)
            if unparsed(e):
                if not reasked and attempt < attempts:
                    reasked = reask(config, "cut at its bound or off its schema")
                    config = next_provider(config)
                    chain = structured(config, output, method)
                    continue
                return None
            raise
        seconds = time.perf_counter() - start
        record_time(seconds)
        if seconds > SLOW_CALL_S:
            slow = f"llm: {config.get('model')}: a call took {seconds:.0f} s"
            print(slow, file=sys.stderr, flush=True)
        record_usage(reply.get("raw"))
        if reply.get("parsed") is None and not reasked and attempt < attempts:
            reasked = reask(config, "that did not parse")
            config = next_provider(config)
            chain = structured(config, output, method)
            continue
        return reply.get("parsed")
    raise AssertionError("unreachable: the last attempt returns or raises")


def reask(config: dict[str, Any], why: str) -> bool:
    """Note that an answer is asked again: one that ran on to its token bound or ignored its
    schema is usually the model looping on one provider; asked again, the call often goes to
    another (T124: 3 of about 250 KPI answers), or to the next pinned one (`next_provider`)."""
    add_usage(reasked=1)
    print(f"llm: {config.get('model')}: an answer {why}; asking once more", file=sys.stderr)
    return True


def call_settings(stage: str) -> dict[str, Any]:
    """How a build stage calls the model (params.yaml `llm_calls`): `parallel` calls at once and
    `timeout_s` per attempt. They decide how fast a stage runs, not what it writes, so they live
    outside the configs the stages fingerprint."""
    if not paths.PARAMS.is_file():
        return {}
    params = yaml.safe_load(paths.PARAMS.read_text(encoding="utf-8")) or {}
    return dict((params.get("llm_calls") or {}).get(stage) or {})


def parallel_calls(stage: str) -> int:
    """How many model calls a stage runs at once: `ESG_LLM_PARALLEL_CALLS` (any stage, for
    experiments such as E20), else the stage's `parallel` in params.yaml, else 1."""
    value = os.environ.get("ESG_LLM_PARALLEL_CALLS") or call_settings(stage).get("parallel")
    return max(1, int(value or 1))


def with_call_settings(config: dict[str, Any], stage: str) -> dict[str, Any]:
    """A role's config with the stage's timeout, unless the role sets its own."""
    timeout = call_settings(stage).get("timeout_s")
    return config if timeout is None or "timeout" in config else config | {"timeout": timeout}


def in_parallel[T, R](fn: Callable[[T], R], items: Iterable[T], workers: int = 1) -> list[R]:
    """`fn` over `items`, the results in the items' order; up to `workers` run at once in
    threads. The first error is raised."""
    items = list(items)
    if workers <= 1 or len(items) <= 1:
        return [fn(x) for x in items]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(fn, items))


def unparsed(e: Exception) -> bool:
    """Whether an error is an answer that cannot be parsed, which counts as no answer: an API
    answer cut at its token bound, or one that ignores the schema (some providers return
    Markdown), like a local one. Its call is recorded."""
    if type(e).__name__ == "LengthFinishReasonError":
        record_usage(e.completion.usage)  # type: ignore[attr-defined]
        return True
    if type(e).__name__ in ("ValidationError", "JSONDecodeError", "OutputParserException"):
        record_usage(None)
        return True
    return False
