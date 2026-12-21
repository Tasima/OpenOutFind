# openoutfind/core/readiness.py
"""What a run has to be given before it can find anybody.

Three things, and none of them is a preference. This install has to say what it sells
and to whom, or there is no ICP to search or judge against. A model has to be reachable,
or there is nothing to judge with. And discovery has to have a key, because the search
itself runs on one.

The operator's email and country are not among them. The email gives the install a hub
identity and names the operator row; without it the row is ``operator`` and the hub is
never asked. The country only narrows the contacts-store give-back
(`contacts/service.py:contribute`), and a run that declares none contributes.

**Everything comes from the environment. Nothing is asked.** This program is a library,
a pipe stage and a scripted command as often as it is something a person types at, and
none of those can answer a prompt. So a run that is missing something raises one error
naming every variable that would have satisfied it, rather than blocking on a question
nobody is there to answer. An operator who wants to be asked runs the wizard in
OpenOutreach, which owns the human half and exports these names.

**The model is checked, not stored.** One ping before any work starts is what makes
reading configuration fresh on every run safe: a key rotated out from under a timer fails
here, before a lead is chosen, instead of halfway through a pass with a lead already in
hand. That was the whole objection to reading config from the environment, and it is
answered by checking rather than by remembering.

**The operator is a record, not an answer.** It is a ``User`` row, written once from the
environment — a renamed variable must not rename the person a campaign belongs to.
"""
from __future__ import annotations

import logging

from openoutfind.core.config import (
    BUYER_SHAPES,
    REQUIRED_ICP_FIELDS,
    REQUIRED_LLM_FIELDS,
    ENV_PREFIX,
    SiteConfig,
    discovery_fields,
    missing,
    missing_fallback_keys,
    model_slots,
    variable_for,
)
from openoutfind.core import company_cap
from openoutfind.core.errors import ErrorType, OpenOutFindError
from openoutfind.enrichment import provider

logger = logging.getLogger(__name__)

OPERATOR_EMAIL = ENV_PREFIX + "OPERATOR_EMAIL"

# The groups a run is checked in, in the order somebody would go and find the values.
# They are how the failure reads, not how it is enforced — every one is variables.
GROUPS = ("campaign", "llm", "bettercontact")


def check_ready() -> None:
    """Verify this run has everything finding needs, or stop naming what would give it.

    One error at the end rather than one per round trip: a run missing three things
    should learn all three from a single failure.
    """
    unsatisfied = [name for names in missing_variables().values() for name in names]
    if unsatisfied:
        raise OpenOutFindError(
            ErrorType.ONBOARDING_INCOMPLETE,
            "not ready to find — set " + ", ".join(unsatisfied) + ".\n"
            f"Optional: {ENV_PREFIX}LLM_API_BASE (required for openai_compatible:*), "
            f"{ENV_PREFIX}AI_MODEL_2 with {ENV_PREFIX}LLM_API_KEY_2 (a fallback model; _3… "
            "for more), "
            f"{OPERATOR_EMAIL}, {ENV_PREFIX}OPERATOR_COUNTRY, {ENV_PREFIX}BUYER, "
            f"{ENV_PREFIX}EMAIL_FINDER with {ENV_PREFIX}APOLLO_API_KEY, "
            f"{ENV_PREFIX}HUB_URL, "
            f"{ENV_PREFIX}LEAD_FINDER_URL with {ENV_PREFIX}LEAD_FINDER_KEY (a custom "
            f"discovery source, in place of {ENV_PREFIX}BETTERCONTACT_API_KEY for search).",
        )

    # A malformed cap or finder name stops the run here, before any page is fetched or
    # verdict asked.
    company_cap.limit()
    provider.chosen()
    _check_buyer()
    _check_operator_country()
    _check_hub_url()
    _check_lead_finder_url()

    if not _agent_qualify_active():
        _check_llm()
    _ensure_operator()


def missing_variables() -> dict[str, list[str]]:
    """Each unsatisfied group mapped to the variables that would satisfy it.

    The groups are the questions a person is asked, kept because that is how the failure
    reads to somebody who has to go and find the values. An empty dict is a ready run.
    """
    config = SiteConfig.load()
    groups = {
        "campaign": missing(config, REQUIRED_ICP_FIELDS),
        # `--agent-qualify` never calls AI_MODEL for a verdict — the whole point is a
        # calling agent answering instead of a second, separately-keyed model — so an
        # install running only that way is not asked for a key it will never spend.
        "llm": [] if _agent_qualify_active() else (
            missing(config, REQUIRED_LLM_FIELDS) + missing_fallback_keys()),
        # The BetterContact key, or a custom source's URL and its own key — both halves
        # once either is set, since its key goes nowhere else (`config.discovery_fields`).
        "bettercontact": missing(config, discovery_fields(config)),
    }
    return {group: names for group, names in groups.items() if names}


def _check_buyer() -> None:
    """A buyer shape that is set must be one of the four; blank is left to the brief."""
    buyer = SiteConfig.load().buyer
    if buyer and buyer not in BUYER_SHAPES:
        raise OpenOutFindError(
            ErrorType.BAD_CONFIG,
            f"{ENV_PREFIX}BUYER={buyer!r} is not a buyer shape: use "
            + " or ".join(BUYER_SHAPES) + ", or leave it unset.",
        )


def _agent_qualify_active() -> bool:
    from openoutfind.core import agent_qualify

    return agent_qualify.active()


def _check_operator_country() -> None:
    """Refuse an operator country that is not an ISO code.

    It decides whether this install gives anything to the contacts store, so a value
    the EEA/UK/CH set cannot recognise — ``Germany``, ``DEU`` — must not quietly read as
    "outside the EEA". ``UK`` is accepted as ``gb``. Unset is allowed: it contributes.
    """
    from openoutfind.core.geo import normalize_country_code

    value = SiteConfig.load().operator_country_code
    if value and normalize_country_code(value) is None:
        raise OpenOutFindError(
            ErrorType.BAD_CONFIG,
            f"{variable_for('operator_country_code')}={value!r} — set your country's "
            "ISO-3166-1 alpha-2 code (gb, de, us), or leave it unset.",
        )


def _check_hub_url() -> None:
    """Refuse a hub address that is not https (or http to this machine), and say which
    hub a run uses when it is not the default — that is where its pages are shared."""
    from openoutfind.contacts.service import DEFAULT_HUB_URL, HUB_OFF, hub_url

    url = hub_url()
    if url == HUB_OFF:
        logger.info("contacts store: off — nothing is shared with a hub")
    elif url != DEFAULT_HUB_URL:
        logger.info("contacts store: %s", url)


def _check_lead_finder_url() -> None:
    """Refuse a custom discovery source that is not https (or http to this machine), and
    name the source when one is set — the hub is off while it is (``hub_enabled``)."""
    from urllib.parse import urlsplit

    from openoutfind.discovery import is_custom_source, lead_finder_url

    url = lead_finder_url()
    if is_custom_source():
        logger.info("discovery: custom source %s — the hub is off with it: no lookup, "
                    "address or page reaches one", urlsplit(url).hostname)


# ── the model ─────────────────────────────────────────────────────


def _check_llm() -> None:
    """Confirm the model will answer to the key it was given.

    The ping costs a round trip and runs on every pass, which is the price of not storing
    the answer. It buys what storing never did: the key is known to work before the run
    spends a credit, not after.
    """
    from openoutfind.core.llm import verify_llm_credentials

    config = SiteConfig.load()
    slots = model_slots(config)
    refused = verify_llm_credentials(slots)
    if refused:
        error_type, detail = refused
        if error_type == ErrorType.LLM_UNAVAILABLE:
            raise OpenOutFindError(error_type, f"no model answered the check: {detail}")
        who = config.ai_model if len(slots) == 1 else "a model in the chain"
        raise OpenOutFindError(ErrorType.BAD_CONFIG, f"{who} refused these credentials: {detail}")

    fallbacks = [slot.ai_model for slot in slots[1:]]
    if fallbacks:
        logger.info("judging with %s (fallbacks: %s)", config.ai_model, ", ".join(fallbacks))
    else:
        logger.info("judging with %s", config.ai_model)


# ── the operator ──────────────────────────────────────────────────


def _ensure_operator() -> None:
    """Record who runs this install, once.

    This is identity, and the Django ``User`` row is what the rest of the codebase reads
    — the contacts-store key and the seller name the agents write as. Both children share
    it under one registry when OpenOutreach hosts them.

    The email is optional. Without one the operator is a row named ``operator`` and the
    install has no hub identity. An email given later fills that blank once; an email
    already on the row is never replaced, since a renamed variable must not rename the
    person a campaign belongs to.
    """
    import os

    from openoutfind.contacts.service import register_operator
    from openoutfind.core.operator import get_active_user

    email =(os.environ.get(OPERATOR_EMAIL) or "").strip()
    user = get_active_user()

    if user is None:
        user = _create_operator(email)
        logger.info("running as %s", user.username)
    elif email and not user.email:
        user.email = email
        user.save(update_fields=["email"])
    else:
        return

    # Identity, not entitlement: the hub token names this install so it can hold a
    # balance, be metered and be revoked. Minted **regardless of jurisdiction** — the
    # EEA/UK/CH rule governs contributing records, which is a different act. Best-effort:
    # a hub that is down leaves the run without one, and the first contribution mints it
    # the old way.
    if user.email:
        register_operator()


def _create_operator(email: str):
    """Create the operator Django ``User``, named from their email when there is one."""
    from django.contrib.auth.models import User

    handle = email.split("@")[0].lower().replace(".", "_").replace("+", "_") or "operator"
    user, created = User.objects.get_or_create(
        username=handle,
        defaults={"is_staff": True, "is_active": True, "email": email},
    )
    if created:
        user.set_unusable_password()
        user.save()
    return user
