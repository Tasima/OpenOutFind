# openoutfind/core/config.py
"""What this install was told, read from the environment on every run.

**These are answers a human gives, and this program is not the one asking.** Remembering
what somebody typed is a convenience for somebody who types; an agent supplies its
environment on every invocation and has nothing to remember. So there is no row and no
singleton here — `OPENOUTFIND_*` is the whole configuration surface, and it is read fresh
each run. The wizard that asks these questions lives in OpenOutreach, which owns the
human half and exports these names.

**What the pipeline produced still lives in the store**, and the line is who produced the
value rather than whether it is a secret:

  * the walk's nodes and vocabulary — measured, `core/models.py`
  * the invented ideal leads — LLM-written once and permanent, and they are *leads*, so
    they are `Lead` rows carrying `synthetic=True` (`core/pipeline/icp.py`)
  * the ICP size band — written onto every ``Search`` it rides, where it is part of the
    search that was actually fired
  * the operator — identity, a `User` row written once, because a renamed variable must
    not rename the person a campaign belongs to

Nothing else was ever produced. The fitted GP used to be dumped into a `model_blob`
column that nothing ever read back: the fit is reproduced from the label rows every time
the evidence changes (`core/ml/qualifier.py:qualifier_for`), so the blob was a cache of a
value already derived, and it is gone.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, fields
from urllib.parse import urlsplit

ENV_PREFIX = "OPENOUTFIND_"

# What each field is read from, where the variable is not simply the field's own name
# upper-cased. `operator_country_code` would otherwise upper-case to
# `OPERATOR_COUNTRY_CODE` — one word longer than the name OpenOutSend already uses
# (`OUTSEND_OPERATOR_COUNTRY`) for the same concept.
_ALIASES = {"operator_country_code": "OPERATOR_COUNTRY"}

# The model needs both halves or it cannot be built; `llm_api_base` is not among them
# because only the `openai_compatible` provider reads it, and that builder raises its own
# error naming it. Requiring it here would stop an Anthropic install over a value it
# never looks at.
REQUIRED_LLM_FIELDS = ("ai_model", "llm_api_key")
# A fallback chain (`model_slots`) adds `AI_MODEL_2`/`LLM_API_KEY_2`/`LLM_API_BASE_2`, then
# `_3`…, read beside these rather than as `SiteConfig` fields, so the primary model is
# configured exactly as without one.

# What the ICP is written from. Without these there is no seed, no anchor and no verdict
# — every LLM call this tool makes renders one of them into its prompt.
REQUIRED_ICP_FIELDS = ("product_docs", "campaign_target")

# Discovery runs on the BetterContact key (0.1 credit per lead returned, per BetterContact's
# docs — not measured here); enrichment spends it too, one credit per verified address.
# An install without one cannot search at all, so it is required rather than optional.
REQUIRED_DISCOVERY_FIELDS = ("bettercontact_api_key",)
# A custom discovery source (`OPENOUTFIND_LEAD_FINDER_URL`, a service speaking Lead
# Finder's submit/poll API) is given as its address and its own key, both or neither: the
# key goes only to that address and the BetterContact key never does, so one without the
# other is a missing variable rather than a fallback to the other source's key.
REQUIRED_CUSTOM_DISCOVERY_FIELDS = ("lead_finder_url", "lead_finder_key")

# Plain http is allowed only to this machine: a key or a token rides every call to a
# configured address (the hub, a custom discovery source), and http to any other host
# would hand it to the network.
LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")

# Who the buyer is, as `OPENOUTFIND_BUYER` names it: a person inside a company that buys
# (`company`), a person who runs their own practice, where person and business are one
# (`person`), a firm that resells, implements or recommends the product to its own clients
# (`channel`: agencies and consultants are the buyers here, not the competition), or a role
# in a public institution that buys through procurement (`public`). Blank means the
# brief's writer reads it off the two texts and stops the run with `buyer_unclear` when
# they do not say (`core/pipeline/brief.py`). Each shape is a folder, `templates/<shape>/`.
BUYER_SHAPES = ("person", "company", "channel", "public")


@dataclass(frozen=True)
class SiteConfig:
    """The configuration this run was given.

    Frozen because nothing may write it: a value edited at runtime would live until the
    process ended and then be gone, which is the silent half-persistence this replaced.
    Empty string rather than None throughout — "unset" and "deliberately blank" are the
    same state to a prompt template, and the template renders every one of them as text.
    """

    # A pydantic-ai model identifier in `provider:model` form (e.g.
    # `anthropic:claude-sonnet-4-5-20250929`, `openai:gpt-4o`, `groq:llama-3.3-70b`). The
    # provider lives inside this single string — there is no separate provider field to
    # drift out of sync. A bare model name whose prefix is unambiguous (`gpt`/`o1`/`o3`
    # →openai, `claude`→anthropic, `gemini`→google) is also accepted; everything else
    # must carry an explicit prefix. See core/llm.py:split_model_id.
    ai_model: str = ""
    llm_api_key: str = ""
    # Only consulted for the openai_compatible provider (OpenRouter / Together / Ollama / vLLM).
    llm_api_base: str = ""

    # BetterContact's key powers Lead Finder *discovery* (0.1 credit per lead returned, per
    # BetterContact's docs — not measured here) and the paid email lookup behind `--emails`.
    bettercontact_api_key: str = ""

    # Which finder resolves the addresses, one per run: `bettercontact` (the default,
    # when blank) or `apollo`. Discovery stays on BetterContact either way.
    # `enrichment/provider.py:active`.
    email_finder: str = ""
    apollo_api_key: str = ""

    # The operator's own ISO-3166 alpha-2 jurisdiction — not to be confused with
    # `Lead.country_code`, the per-lead target country an ICP search surfaced someone
    # under. Optional: an EEA/UK/CH country turns the contacts-store give-back off
    # (core/geo.py:is_eea_located), any other country or none leaves it on.
    operator_country_code: str = ""

    # The campaign content: what this install sells, and to whom. The two things every
    # prompt in the tool is written from.
    product_docs: str = ""
    campaign_target: str = ""
    # Optional: one of `BUYER_SHAPES`, the shape of the buyer the brief is written for
    # (`BUYER_SHAPES`). Blank lets the brief's writer infer it from the two texts above.
    buyer: str = ""

    # Optional: the most qualified leads one company may supply (core/company_cap.py). A
    # campaign's answer like the two above, fixed for its life. Blank means no cap.
    max_per_company: str = ""

    # Central contacts store (see openoutfind/contacts/). The token names this install to
    # the hub; blank means the run registers for one itself and keeps it for the length of
    # the process.
    contacts_api_token: str = ""
    # Where that store is. Blank means upstream's hub (`contacts.service.DEFAULT_HUB_URL`);
    # a value must be an https URL, or http on this machine (`contacts.service.hub_url`),
    # or `off`, which sends nothing to any hub whatever email or token is set.
    hub_url: str = ""

    # A custom discovery source: the submit URL of a service that speaks Lead Finder's
    # async API, and the key it checks in `X-API-Key`. Blank means BetterContact's Lead
    # Finder on `bettercontact_api_key`. A URL must be https, or http on this machine
    # (`discovery.lead_finder_url`), and comes with its key (`discovery_fields`). **No
    # page a custom source returns is shared with a hub** (`discover.harvest`), whatever
    # `hub_url` says.
    lead_finder_url: str = ""
    lead_finder_key: str = ""

    @classmethod
    def load(cls) -> "SiteConfig":
        """This run's configuration, read from `OPENOUTFIND_*`."""
        return cls(**{field.name: _from_environment(variable_for(field.name))
                      for field in fields(cls)})


@dataclass(frozen=True)
class ModelSlot:
    """One model of the chain, with the credentials that build it."""

    ai_model: str
    api_key: str
    api_base: str = ""


def slot_variables(n: int) -> tuple[str, str, str]:
    """The ``AI_MODEL``/``LLM_API_KEY``/``LLM_API_BASE`` variables of fallback slot *n* (n ≥ 2)."""
    return tuple(f"{variable_for(name)}_{n}" for name in ("ai_model", "llm_api_key", "llm_api_base"))


def model_slots(config: SiteConfig | None = None) -> list[ModelSlot]:
    """The models a call may use, in the order they are tried.

    Slot 1 is ``AI_MODEL``/``LLM_API_KEY``/``LLM_API_BASE``, exactly as without a chain. Each
    fallback is the same triple numbered ``_2``, ``_3``… and the chain ends at the first
    unset ``AI_MODEL_n``. A provider that runs out of capacity hands the call to the next
    (``core/llm.py:build_llm_chain``); nothing here is stored.
    """
    config = config or SiteConfig.load()
    slots = [ModelSlot(config.ai_model, config.llm_api_key, config.llm_api_base)]
    n = 2
    while ai_model := _from_environment(slot_variables(n)[0]):
        _, key, base = slot_variables(n)
        slots.append(ModelSlot(ai_model, _from_environment(key), _from_environment(base)))
        n += 1
    return slots


def missing_fallback_keys() -> list[str]:
    """``LLM_API_KEY_n`` for every fallback slot that names a model and no key."""
    return [slot_variables(n)[1] for n, slot in enumerate(model_slots(), start=1)
            if n >= 2 and not slot.api_key]


def variable_for(field_name: str) -> str:
    """The environment variable one field is read from."""
    return ENV_PREFIX + _ALIASES.get(field_name, field_name.upper())


def missing(config: SiteConfig, field_names) -> list[str]:
    """The variables that would have filled the named fields this run lacks."""
    return [variable_for(name) for name in field_names if not getattr(config, name)]


def discovery_fields(config: SiteConfig) -> tuple[str, ...]:
    """What discovery needs this run: a custom source's URL and key once either is set,
    else the BetterContact key."""
    if config.lead_finder_url or config.lead_finder_key:
        return REQUIRED_CUSTOM_DISCOVERY_FIELDS
    return REQUIRED_DISCOVERY_FIELDS


def discovery_configured(config: SiteConfig) -> bool:
    """Whether discovery can search: the BetterContact key, or a custom source's URL and key."""
    return not missing(config, discovery_fields(config))


def discovery_key(config: SiteConfig) -> str:
    """The key discovery's searches carry: the custom source's own when its URL is set,
    else BetterContact's — so neither key is ever sent to the other's host."""
    return config.lead_finder_key if config.lead_finder_url else config.bettercontact_api_key


def is_safe_url(value: str) -> bool:
    """Whether *value* is an https URL, or http to this machine (``LOOPBACK_HOSTS``), with
    no query and no fragment — the shape a configured address that carries a key must have."""
    parts = urlsplit(value)
    secure = parts.scheme == "https" and bool(parts.hostname)
    local = parts.scheme == "http" and parts.hostname in LOOPBACK_HOSTS
    return (secure or local) and not parts.query and not parts.fragment


def _from_environment(variable: str) -> str:
    """One `OPENOUTFIND_*` value, stripped — "" whether it was unset or blank."""
    return (os.environ.get(variable) or "").strip()
