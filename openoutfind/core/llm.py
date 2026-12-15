"""LLM model factory + sync boundary for pydantic-ai.

Two public entry points:

- `get_llm_model()` — builds the model chain from the configured slots
  (`config.model_slots`), each routed to the right provider and wrapped in one
  pydantic-ai `FallbackModel`: a provider at capacity hands the call to the next.
- `run_agent_sync(coro)` — drives a pydantic-ai coroutine to completion
  from sync code, on a dedicated worker thread with a long-lived event
  loop. Used everywhere instead of `Agent.run_sync`.

Why a persistent worker thread (not `Agent.run_sync`, not `asyncio.run`):

- `Agent.run_sync` uses an anyio portal that leaves the caller thread's
  running-loop slot populated, poisoning later sync code on that thread
  (anything that checks for a running loop then wrongly sees one).
- `asyncio.run` per call closes its loop on exit. The openai / anthropic
  SDKs wrap `httpx.AsyncClient` in a subclass whose `__del__` does
  `get_running_loop().create_task(self.aclose())`. If GC fires the
  wrapper from call N during call N+1's loop, the cleanup task tries to
  close a transport bound to call N's now-closed loop →
  `RuntimeError: Event loop is closed`.

A single long-lived loop on a dedicated thread eliminates both: all HTTP
clients live on the same loop forever, and the runner thread's asyncio
slot stays inside this module — the caller thread is never touched.
"""
from __future__ import annotations

import asyncio
import logging
import threading
from typing import Awaitable, Callable, TypeVar

from pydantic_ai.exceptions import (
    FallbackExceptionGroup,
    ModelConnectionError,
    ModelOverloadedError,
    ModelQuotaExceededError,
    ModelRateLimitError,
    ModelServerError,
    ModelTimeoutError,
    ModelUnavailableError,
)
from tenacity import retry, stop_after_attempt, wait_exponential

from openoutfind.core.errors import ErrorType, LLMUnavailable

logger = logging.getLogger(__name__)

_T = TypeVar("_T")

# Override the SDK default of 2. Each retry uses the SDK's built-in jittered
# exponential backoff and honors `Retry-After`, so 8 attempts ride through
# typical 429/529 capacity blips (~1–2 minutes) instead of failing in ~1.5s.
_MAX_RETRIES = 8


# ── The fallback chain ───────────────────────────────────────────────

# Errors that mean "this provider can't serve the request right now". Anything else (a rejected
# key, a malformed request, an unknown model) is the operator's to fix, and switching would hide it.
_CAPACITY_ERRORS = (
    ModelRateLimitError, ModelQuotaExceededError, ModelOverloadedError,
    ModelUnavailableError, ModelServerError, ModelTimeoutError, ModelConnectionError,
)
# A rate limit only reaches us after the SDK's own retries gave up, so it is not a burst any
# more. Groq reports its daily limit as an ordinary 429, never as a quota error, which is why
# a rate limit benches too.
_BENCHING_ERRORS = (ModelQuotaExceededError, ModelRateLimitError)

# Models skipped for the rest of this process, by the name their errors carry. In memory
# only: the next run tries them again.
_BENCHED: set[str] = set()


def reset_bench() -> None:
    """Forget every benched model (tests; a process otherwise keeps its bench)."""
    _BENCHED.clear()


def _falls_back(exc: Exception) -> bool:
    """FallbackModel's `fallback_on`: switch on capacity, bench what will not recover this run."""
    if not isinstance(exc, _CAPACITY_ERRORS):
        return False
    model = getattr(exc, "model_name", None) or "?"
    if isinstance(exc, _BENCHING_ERRORS):
        _BENCHED.add(model)
        logger.info("model %s is at capacity (%s), benched for this run; trying the next one",
                    model, type(exc).__name__)
    else:
        logger.info("model %s failed (%s); trying the next one", model, type(exc).__name__)
    return True


def _describe_failures(group: FallbackExceptionGroup) -> str:
    """One line naming each model the call tried and what it answered."""
    return "every model is at capacity — " + "; ".join(
        f"{getattr(exc, 'model_name', None) or '?'}: {type(exc).__name__}"
        for exc in group.exceptions
    )


# ── Async runner ─────────────────────────────────────────────────────

class _AgentRunner:
    """Owns one persistent asyncio loop on a dedicated daemon thread.

    Construct lazily via `_get_runner()` so importing this module is free.
    The thread is a daemon, so no explicit shutdown is needed — it ends
    with the process.
    """

    def __init__(self):
        self._loop = asyncio.new_event_loop()
        ready = threading.Event()
        threading.Thread(
            target=self._serve, args=(ready,), daemon=True, name="llm-runner",
        ).start()
        ready.wait()

    def _serve(self, ready: threading.Event) -> None:
        asyncio.set_event_loop(self._loop)
        ready.set()
        self._loop.run_forever()

    def run(self, coro: Awaitable[_T]) -> _T:
        """Submit *coro* to the runner loop; block until it completes."""
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result()


_runner: _AgentRunner | None = None
_runner_lock = threading.Lock()


def _get_runner() -> _AgentRunner:
    """Return the process-wide runner, creating it on first call."""
    global _runner
    if _runner is None:
        with _runner_lock:
            if _runner is None:
                _runner = _AgentRunner()
    return _runner


def run_agent_sync(coro: Awaitable[_T]) -> _T:
    """Drive *coro* on the dedicated LLM runner thread + loop.

    Every model call passes through here, so this is where a chain that ran out of models
    becomes `llm_unavailable`, and where the model that answered is logged — the only
    trace of which model judged a verdict.
    """
    try:
        result = _get_runner().run(coro)
    except FallbackExceptionGroup as group:
        raise LLMUnavailable(_describe_failures(group)) from group
    response = getattr(result, "response", None)
    if response is not None:
        logger.debug("answered by %s", response.model_name)
    return result


# ── Per-provider builders ────────────────────────────────────────────

def _build_openai(model, api_key, api_base):
    from openai import AsyncOpenAI
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.providers.openai import OpenAIProvider
    client = AsyncOpenAI(api_key=api_key, max_retries=_MAX_RETRIES)
    return OpenAIChatModel(model, provider=OpenAIProvider(openai_client=client))


def _accept_union_message_param() -> None:
    """Let pydantic-ai build Anthropic messages against `anthropic` 2.x.

    `anthropic` 2.0 made `BetaMessageParam` a `Union` of per-role TypedDicts, and
    pydantic-ai still calls it as a constructor, so every request raised `TypeError:
    Cannot instantiate typing.Union` (pydantic/pydantic-ai#10923). Calling a TypedDict
    only ever built a plain dict, so `dict` is the same call. A no-op once pydantic-ai
    stops calling it.
    """
    import typing

    import pydantic_ai.models.anthropic as pydantic_ai_anthropic

    if typing.get_origin(pydantic_ai_anthropic.BetaMessageParam) is typing.Union:
        pydantic_ai_anthropic.BetaMessageParam = dict


def _build_anthropic(model, api_key, api_base):
    from anthropic import AsyncAnthropic
    from pydantic_ai.models.anthropic import AnthropicModel
    from pydantic_ai.providers.anthropic import AnthropicProvider
    _accept_union_message_param()
    client = AsyncAnthropic(api_key=api_key, max_retries=_MAX_RETRIES)
    return AnthropicModel(model, provider=AnthropicProvider(anthropic_client=client))


def _build_google(model, api_key, api_base):
    from google.genai.types import HttpRetryOptions
    from pydantic_ai.models.google import GoogleModel
    from pydantic_ai.providers.google import GoogleProvider
    # google-genai retries nothing unless asked. Without this a Gemini per-minute 429 would
    # bench the model on the first burst instead of riding it out like the other SDKs.
    retries = HttpRetryOptions(attempts=_MAX_RETRIES + 1, max_delay=60)
    return GoogleModel(model, provider=GoogleProvider(api_key=api_key, retry_options=retries))


def _build_groq(model, api_key, api_base):
    from groq import AsyncGroq
    from pydantic_ai.models.groq import GroqModel
    from pydantic_ai.providers.groq import GroqProvider
    client = AsyncGroq(api_key=api_key, max_retries=_MAX_RETRIES)
    return GroqModel(model, provider=GroqProvider(groq_client=client))


def _build_mistral(model, api_key, api_base):
    from pydantic_ai.models.mistral import MistralModel
    from pydantic_ai.providers.mistral import MistralProvider
    return MistralModel(model, provider=MistralProvider(api_key=api_key))


def _build_cohere(model, api_key, api_base):
    from pydantic_ai.models.cohere import CohereModel
    from pydantic_ai.providers.cohere import CohereProvider
    return CohereModel(model, provider=CohereProvider(api_key=api_key))


def _build_openai_compatible(model, api_key, api_base):
    if not api_base:
        raise ValueError("LLM_API_BASE is required for the openai_compatible provider.")
    from openai import AsyncOpenAI
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.providers.openai import OpenAIProvider
    client = AsyncOpenAI(base_url=api_base, api_key=api_key, max_retries=_MAX_RETRIES)
    return OpenAIChatModel(model, provider=OpenAIProvider(openai_client=client))


_PROVIDER_BUILDERS: dict[str, Callable] = {
    "openai": _build_openai,
    "anthropic": _build_anthropic,
    "google": _build_google,
    "groq": _build_groq,
    "mistral": _build_mistral,
    "cohere": _build_cohere,
    "openai_compatible": _build_openai_compatible,
}

# Bare-model fallbacks: only these prefixes are unambiguous enough to route
# without an explicit `provider:` prefix (mirrors pydantic-ai's own legacy map).
# groq/mistral/cohere/openai_compatible carry no reliable prefix, so they must
# be written `provider:model`.
_LEGACY_MODEL_PREFIXES = {
    "gpt": "openai", "o1": "openai", "o3": "openai",
    "claude": "anthropic", "gemini": "google",
}


def split_model_id(ai_model: str) -> tuple[str, str]:
    """Split a `provider:model` identifier into ``(provider, model)``.

    A bare model name is accepted only when its prefix unambiguously implies a
    provider (see ``_LEGACY_MODEL_PREFIXES``); anything else raises so the
    misconfiguration surfaces instead of silently hitting the wrong API.
    """
    if ":" in ai_model:
        provider, _, model = ai_model.partition(":")
        return provider, model
    for prefix, provider in _LEGACY_MODEL_PREFIXES.items():
        if ai_model.startswith(prefix):
            return provider, ai_model
    raise ValueError(
        f"AI_MODEL {ai_model!r} has no provider prefix. "
        f"Use 'provider:model', e.g. 'anthropic:{ai_model}'."
    )


# ── Model factory ────────────────────────────────────────────────────

def _validated_site_config():
    """This run's config, with the required LLM fields asserted present."""
    from openoutfind.core.config import (
        REQUIRED_LLM_FIELDS, SiteConfig, missing,
    )

    cfg = SiteConfig.load()
    unset = missing(cfg, REQUIRED_LLM_FIELDS)
    if unset:
        raise ValueError(f"no model to write with — set {', '.join(unset)}.")
    return cfg


def build_llm_model(ai_model: str, api_key: str, api_base: str = ""):
    """Build a pydantic-ai `Model` from explicit credentials.

    One slot of the chain; `build_llm_chain` calls it for each.
    """
    provider, model = split_model_id(ai_model)
    builder = _PROVIDER_BUILDERS.get(provider)
    if builder is None:
        raise ValueError(
            f"Unknown LLM provider {provider!r} in AI_MODEL {ai_model!r}. "
            f"Use one of: {', '.join(_PROVIDER_BUILDERS)}."
        )
    return builder(model, api_key, api_base)


def build_llm_chain(slots):
    """Wrap every slot not benched this run in one `FallbackModel`, in slot order.

    Always a chain, even of one model, so a model at capacity fails one way
    (`llm_unavailable`) whether or not a fallback is configured. A slot is skipped once
    its model is benched (`_falls_back`); callers build a fresh `Agent` per call, so the
    next call no longer tries it.
    """
    from pydantic_ai.models.fallback import FallbackModel

    models = [build_llm_model(slot.ai_model, slot.api_key, slot.api_base) for slot in slots]
    ready = [model for model in models if model.model_name not in _BENCHED]
    if not ready:
        raise LLMUnavailable(
            "every model is benched for this run after running out of capacity ("
            + ", ".join(slot.ai_model for slot in slots)
            + ") — wait, or add a fallback model (OPENOUTFIND_AI_MODEL_n)"
        )
    return FallbackModel(*ready, fallback_on=_falls_back)


def get_llm_model():
    """Return the configured model chain for this run (`config.model_slots`)."""
    from openoutfind.core.config import model_slots

    return build_llm_chain(model_slots(_validated_site_config()))


@retry(stop=stop_after_attempt(3), wait=wait_exponential(max=10), reraise=True)
def _ping_model(slots) -> None:
    """Send one trivial request through the chain to prove it answers (or raise)."""
    from pydantic_ai import Agent

    run_agent_sync(Agent(build_llm_chain(slots)).run("ping"))


def verify_llm_credentials(slots) -> tuple[str, str] | None:
    """Live ping: ``None`` if a model in the chain answers, else ``(error type, message)``.

    A chain whose every model is at capacity is ``llm_unavailable``, never a key problem:
    a spent free quota used to read as ``bad_config``, sending the operator after a key
    that was fine. The ping benches the spent models on its way, so the run starts on
    the first one that answered.

    Only the provider's own refusals and an unusable model id are answers. Anything
    else — an incompatible library, a broken install — propagates as the bug it is,
    because the caller reports what it catches here as the operator's credentials
    being wrong, and sending someone after a key that is fine is worse than a
    traceback. (`anthropic` 1.0.0 dropping `temperature` read as a rejected key for
    an afternoon; it was a `TypeError` in our own process.)
    """
    from pydantic_ai.exceptions import ModelAPIError, UserError

    try:
        _ping_model(slots)
        return None
    except LLMUnavailable as exc:
        return ErrorType.LLM_UNAVAILABLE, exc.message
    except (ModelAPIError, UserError, ValueError) as exc:
        return ErrorType.BAD_CONFIG, str(exc)
