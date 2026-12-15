"""Tests for the LLM model factory and the credential check every run makes.

The suite stubs ``verify_llm_credentials`` globally so nothing reaches a real provider;
these are the tests *of* that function, so the name is bound here, at import, to the real
one.
"""
import json
import typing

import httpx2
import pytest
from pydantic_ai import Agent
from pydantic_ai.exceptions import (
    ModelAuthenticationError,
    ModelHTTPError,
    ModelQuotaExceededError,
    ModelRateLimitError,
    ModelUnavailableError,
)
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.models.function import FunctionModel

from openoutfind.core import llm
from openoutfind.core.config import ModelSlot
from openoutfind.core.errors import ErrorType, LLMUnavailable
from openoutfind.core.llm import verify_llm_credentials


def _reply(text):
    """An Anthropic Messages API response that answers *text*."""
    return httpx2.Response(200, json={
        "id": "msg_1", "type": "message", "role": "assistant", "model": "some-model",
        "content": [{"type": "text", "text": text}],
        "stop_reason": "end_turn", "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    })


def test_build_llm_model_unknown_provider_raises():
    with pytest.raises(ValueError, match="Unknown LLM provider"):
        llm.build_llm_model("nope:some-model", "key")


@pytest.mark.parametrize("provider", list(llm._PROVIDER_BUILDERS))
def test_every_provider_builds_offline(provider):
    """Each builder imports and constructs its pydantic-ai model without a request.

    pydantic-ai renamed `OpenAIModel` to `OpenAIChatModel`, and both OpenAI builders
    kept importing the old name: every `openai:*` and `openai_compatible:*` install
    died on an `ImportError` while the Anthropic ones carried on (issue #959).
    """
    model = llm.build_llm_model(f"{provider}:some-model", "sk-key", "https://llm.invalid/v1")
    assert model.model_name == "some-model"


def test_openai_compatible_requires_an_api_base():
    with pytest.raises(ValueError, match="openai_compatible"):
        llm.build_llm_model("openai_compatible:some-model", "sk-key")


def test_anthropic_request_survives_union_message_param(monkeypatch):
    """A full Anthropic request goes out and its answer comes back on `anthropic` 2.x.

    2.0 made `BetaMessageParam` a `Union` that pydantic-ai calls as a constructor, so
    every Anthropic request died with `TypeError: Cannot instantiate typing.Union` —
    OpenOutSend's sequences stopped on it for a day.
    """
    from anthropic import AsyncAnthropic
    from pydantic_ai import Agent
    # Imported before the client is patched: the provider module builds a type union
    # over `AsyncAnthropic` at import time.
    import pydantic_ai.models.anthropic  # noqa: F401
    import pydantic_ai.providers.anthropic  # noqa: F401

    requests = []

    def reply(request):
        requests.append(json.loads(request.content))
        return _reply("pong")

    client = AsyncAnthropic(
        api_key="sk-key", http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(reply)),
    )
    monkeypatch.setattr("anthropic.AsyncAnthropic", lambda **kwargs: client)

    model = llm.build_llm_model("anthropic:some-model", "sk-key")
    result = llm.run_agent_sync(Agent(model).run("ping"))

    assert result.output == "pong"
    assert requests[0]["messages"] == [
        {"role": "user", "content": [{"text": "ping", "type": "text"}]},
    ]


def test_message_param_shim_leaves_a_constructible_type_alone(monkeypatch):
    import pydantic_ai.models.anthropic as pydantic_ai_anthropic

    class MessageParam(typing.TypedDict):
        role: str

    monkeypatch.setattr(pydantic_ai_anthropic, "BetaMessageParam", MessageParam)
    llm._accept_union_message_param()

    assert pydantic_ai_anthropic.BetaMessageParam is MessageParam


def test_verify_llm_credentials_ok(monkeypatch):
    monkeypatch.setattr(llm, "_ping_model", lambda *a, **k: None)
    assert verify_llm_credentials([ModelSlot("anthropic:claude", "sk-key")]) is None


def test_verify_llm_credentials_reports_a_provider_refusal(monkeypatch):
    from pydantic_ai.exceptions import ModelHTTPError

    def boom(*a, **k):
        raise ModelHTTPError(status_code=401, model_name="claude", body="invalid api key")

    monkeypatch.setattr(llm, "_ping_model", boom)
    error_type, message = verify_llm_credentials([ModelSlot("anthropic:claude", "bad")])
    assert error_type == ErrorType.BAD_CONFIG
    assert "invalid api key" in message


def test_verify_llm_credentials_reports_an_unusable_model_id(monkeypatch):
    # `build_llm_model` rejects the id before any request is made; that is an answer
    # about a value the operator set, not a bug.
    def boom(*a, **k):
        raise ValueError("AI_MODEL 'mystery' has no provider prefix.")

    monkeypatch.setattr(llm, "_ping_model", boom)
    error_type, message = verify_llm_credentials([ModelSlot("mystery", "sk-key")])
    assert error_type == ErrorType.BAD_CONFIG
    assert "no provider prefix" in message


def test_verify_llm_credentials_does_not_swallow_a_bug(monkeypatch):
    """A library incompatibility must not read as a rejected key.

    This is the `anthropic` 1.0.0 failure: it dropped `temperature`, pydantic-ai
    passed it anyway, and the `TypeError` came back as
    `bad_config: OPENOUTFIND_LLM_API_KEY` — sending the operator after a key that
    was fine. Only what a configuration can cause is an answer here.
    """
    def boom(*a, **k):
        raise TypeError("create() got an unexpected keyword argument 'temperature'")

    monkeypatch.setattr(llm, "_ping_model", boom)
    with pytest.raises(TypeError, match="temperature"):
        verify_llm_credentials([ModelSlot("anthropic:claude", "sk-key")])


# ── the fallback chain ──────────────────────────────────────────────


def _raises(exc):
    def respond():
        raise exc
    return respond


def _answers(text="pong"):
    return lambda: ModelResponse(parts=[TextPart(text)])


def _capacity(category, status, name):
    """The error a provider's model raises at capacity, carrying its own model name."""
    return ModelHTTPError.for_category(category, status_code=status, model_name=name)


@pytest.fixture
def chain(monkeypatch):
    """Slots whose models answer as each test says, recording which were called.

    ``chain(first=_raises(...), second=_answers())`` returns the slots, in that order;
    each slot's model is a `FunctionModel` named after it, so the errors it raises carry
    the name the bench is keyed on, as a provider's do.
    """
    calls = []

    def build(**behaviours):
        def build_model(ai_model, api_key, api_base=""):
            name = ai_model.partition(":")[2]

            def respond(messages, info):
                calls.append(name)
                return behaviours[name]()

            return FunctionModel(respond, model_name=name)

        monkeypatch.setattr(llm, "build_llm_model", build_model)
        return [ModelSlot(f"groq:{name}", "key") for name in behaviours]

    build.calls = calls
    return build


def _ask(slots):
    return llm.run_agent_sync(Agent(llm.build_llm_chain(slots)).run("ping")).output


def test_one_model_is_still_a_chain(configure):
    """No fallback configured is a chain of one, so capacity fails the same one way."""
    configure(ai_model="anthropic:some-model", llm_api_key="sk-key")

    model = llm.get_llm_model()

    assert isinstance(model, FallbackModel)
    assert [m.model_name for m in model.models] == ["some-model"]


def test_the_fallback_slots_are_read_in_order(configure, monkeypatch):
    configure(ai_model="groq:first", llm_api_key="k1")
    monkeypatch.setenv("OPENOUTFIND_AI_MODEL_2", "google:second")
    monkeypatch.setenv("OPENOUTFIND_LLM_API_KEY_2", "k2")
    monkeypatch.setenv("OPENOUTFIND_AI_MODEL_3", "anthropic:third")
    monkeypatch.setenv("OPENOUTFIND_LLM_API_KEY_3", "k3")

    model = llm.get_llm_model()

    assert [m.model_name for m in model.models] == ["first", "second", "third"]


def test_a_rate_limited_model_hands_the_call_on_and_is_benched(chain):
    """Its own SDK retries already gave up, so it will not recover this run."""
    slots = chain(first=_raises(_capacity(ModelRateLimitError, 429, "first")),
                  second=_answers())

    assert _ask(slots) == "pong"
    assert chain.calls == ["first", "second"]

    # The next call never tries it again.
    _ask(slots)
    assert chain.calls == ["first", "second", "second"]
    assert [m.model_name for m in llm.build_llm_chain(slots).models] == ["second"]


def test_an_exhausted_quota_benches_the_model(chain):
    slots = chain(first=_raises(_capacity(ModelQuotaExceededError, 429, "first")),
                  second=_answers())

    _ask(slots)

    assert [m.model_name for m in llm.build_llm_chain(slots).models] == ["second"]


def test_a_transient_failure_switches_without_benching(chain):
    """An overload or a 5xx is momentary: the next call tries the model first again."""
    slots = chain(first=_raises(_capacity(ModelUnavailableError, 503, "first")),
                  second=_answers())

    assert _ask(slots) == "pong"
    assert [m.model_name for m in llm.build_llm_chain(slots).models] == ["first", "second"]


def test_a_rejected_key_never_reaches_the_fallback(chain):
    """A bad key is the operator's to fix; a working fallback must not hide it."""
    slots = chain(first=_raises(_capacity(ModelAuthenticationError, 401, "first")),
                  second=_answers())

    with pytest.raises(ModelHTTPError):
        _ask(slots)

    assert chain.calls == ["first"]


def test_every_model_at_capacity_is_llm_unavailable(chain):
    slots = chain(first=_raises(_capacity(ModelRateLimitError, 429, "first")),
                  second=_raises(_capacity(ModelQuotaExceededError, 429, "second")))

    with pytest.raises(LLMUnavailable) as raised:
        _ask(slots)

    assert raised.value.error_type == ErrorType.LLM_UNAVAILABLE
    assert "first" in raised.value.message and "second" in raised.value.message

    # Both are benched, so the next call is refused before any request.
    with pytest.raises(LLMUnavailable, match="benched"):
        llm.build_llm_chain(slots)
    assert chain.calls == ["first", "second"]


@pytest.fixture
def no_ping_backoff(monkeypatch):
    from tenacity import wait_none

    monkeypatch.setattr(llm._ping_model.retry, "wait", wait_none())


def test_the_ping_passes_when_a_fallback_answers(chain, no_ping_backoff):
    """A spent primary must not stop the run at the door: the check is the chain's."""
    slots = chain(first=_raises(_capacity(ModelRateLimitError, 429, "first")),
                  second=_answers())

    assert verify_llm_credentials(slots) is None
    assert [m.model_name for m in llm.build_llm_chain(slots).models] == ["second"]


def test_the_ping_reports_capacity_as_llm_unavailable_not_a_bad_key(chain, no_ping_backoff):
    slots = chain(first=_raises(_capacity(ModelRateLimitError, 429, "first")),
                  second=_raises(_capacity(ModelRateLimitError, 429, "second")))

    error_type, _ = verify_llm_credentials(slots)

    assert error_type == ErrorType.LLM_UNAVAILABLE


def test_every_provider_sdk_is_silenced_at_debug():
    """A new provider must arrive with its SDK on the silenced list.

    Otherwise `--log-level debug` becomes unreadable the first time someone switches
    models: every LLM SDK dumps the whole request body at DEBUG (`Request options:
    {'method': 'post', ...}`, one screen per call), which buries the discovery walk's
    reasoning that the flag exists to show. This failed for `anthropic` in the wild —
    only `openai` was listed.
    """
    from openoutfind.core.llm import _PROVIDER_BUILDERS
    from openoutfind.core.logging import SILENCED_LOGGERS

    # The SDK package each provider actually imports, where it differs from the key.
    sdk_for = {"mistral": "mistralai", "openai_compatible": "openai"}
    missing = [
        provider for provider in _PROVIDER_BUILDERS
        if sdk_for.get(provider, provider) not in SILENCED_LOGGERS
    ]
    assert not missing, f"providers whose SDK logger is not silenced: {missing}"
