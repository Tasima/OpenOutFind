"""The brief — our reading of the customer's two texts, written once, read by every prompt.

The customer's words (``product_docs``, ``campaign_target``) come in through the
environment and are never rewritten. What we conclude from them used to live nowhere a
model could read: the qualifier got the two paragraphs and a generic checklist, and many
of its fits broke rules a person would have applied — suppliers accepted as buyers,
brands outside the product the customer serves, finance and sales roles the target never
named.

So the reading is one stored row (``core.models.Brief``), rendered beside the customer's
text into the seed, the anchors and every verdict. It is written by ``AI_MODEL`` the first
time a prompt needs it, or handed in with ``find --brief PATH`` — how a stronger model
than the one judging (the agent running an order) writes it once, so the cheap model
judges every lead against rules a good one wrote.

**The buyer has a shape, and the brief is written for one.** Either a person inside a
company that buys (``company``: which companies, which roles in them) or a person running
their own practice, where person and business are one (``person``: what the practice is,
no company list), a firm that resells, implements or recommends the product to its own
clients (``channel``: the agencies and consultants every other shape turns away are the
buyers), or a role in a public institution that buys through procurement (``public``:
institution kinds and their LinkedIn industry labels, the roles that specify a purchase).
``OPENOUTFIND_BUYER`` names it; left blank, the writer reads it off the
two texts and answers ``unclear`` when they do not say, and the run stops with
``buyer_unclear`` rather than guess, since a brief in the wrong shape spoils every verdict
after it. A model-written brief is rewritten when the variable later names the other shape;
a handed-in one belongs to the caller and is kept.

**The fit list is open by kind and closed by name.** It describes a kind of person, so a
profession it does not name is still a fit in the same situation, which is how a run
finds a market the customer never named (a solo-practitioner brief that listed only the
professions it thought of would reject every other one, and each rejection trains the GP
and the walk away from it). What keeps finance and sales roles out, the reason the list
was once closed outright, is the mandatory list of the roles that look close and are not
the buyer, named one by one.
"""
from __future__ import annotations

import logging
from typing import Literal

import jinja2
from pydantic import BaseModel, Field
from termcolor import colored

from openoutfind.core.conf import BUYER_TEMPLATES_DIR, brief_template
from openoutfind.core.config import BUYER_SHAPES, ENV_PREFIX
from openoutfind.core.errors import ErrorType, OpenOutFindError

logger = logging.getLogger(__name__)

# What a brief handed in with ``--brief`` is recorded as having been written by.
GIVEN = "--brief"


class _WrittenBrief(BaseModel):
    """The model's answer: the buyer's shape, and the rules as the plain-text list a
    person would write."""

    buyer: Literal["person", "company", "channel", "public", "unclear"] = Field(
        description="'company' when the buyer is a person inside a company that buys, "
                    "'person' when the buyer runs their own practice or small business, "
                    "'channel' when the buyer is a firm that resells, implements or "
                    "recommends the product to its own clients, 'public' when the buyer "
                    "is a role in a public institution that buys through procurement, "
                    "'unclear' when the texts could be read more than one way.",
    )
    rules: str = Field(
        description="The judging rules as plain-text bullets under 'A fit is' and "
                    "'Not a fit'. Empty when buyer is 'unclear'.",
    )


def stored():
    """The brief row, or ``None`` when this store has none yet."""
    from openoutfind.core.models import Brief

    return Brief.objects.first()


def buyer_shape() -> str:
    """The buyer shape in force: ``OPENOUTFIND_BUYER``, else the brief's, else ``""``.

    ``""`` is what a calling agent is told when nothing has settled it: it asks the person
    it works for before writing a ``--brief``, as the CLI would have stopped to.
    """
    from openoutfind.core.config import SiteConfig

    buyer = SiteConfig.load().buyer
    if buyer:
        return buyer
    brief = stored()
    return brief.buyer if brief is not None else ""


def validate(rules: str) -> str:
    """``rules`` stripped, or ``bad_config`` when nothing is left.

    Called before ``check_ready`` — which pings the model and writes the operator row — so a
    blank brief is refused before anything happens, and by ``adopt`` itself, so no caller
    can replace a real brief with nothing (which would also clear every keyword guess).
    """
    from openoutfind.core.errors import ErrorType, OpenOutFindError

    rules = (rules or "").strip()
    if not rules:
        raise OpenOutFindError(ErrorType.BAD_CONFIG,
                               "the brief is blank — pass the rules to judge by, or no brief")
    return rules


def adopt(rules: str) -> None:
    """Store ``rules`` as this store's brief, replacing any brief already there.

    Silent: ``find`` echoes the brief in force at the start of every run anyway. A blank
    brief is ``bad_config`` (``validate``).
    """
    from openoutfind.core.config import SiteConfig

    rules = validate(rules)
    brief = stored()
    if brief is not None and brief.rules == rules:
        return
    _replace(rules, written_by=GIVEN, buyer=SiteConfig.load().buyer, clear_guesses=True)


def _replace(rules: str, written_by: str, buyer: str, clear_guesses: bool) -> None:
    """Store ``rules`` as the one brief row, dropping the guesses when told to.

    Who fits changed, so every guessed count of fits is stale — except under a store's
    first model-written brief, which every guess was already made under.
    """
    from openoutfind.core.models import Brief, KeywordGuess, MarketGuess

    Brief.objects.all().delete()
    if clear_guesses:
        MarketGuess.objects.all().delete()
        KeywordGuess.objects.all().delete()
    Brief.objects.create(rules=rules, written_by=written_by, buyer=buyer)


def ensure_rules(site_config) -> str:
    """The brief's rules, written by ``AI_MODEL`` now if this store has none.

    ``""`` when there is nothing to write them from (no ICP text) or nobody to write them
    (``--agent-qualify``, which calls no model — the agent hands one in with ``--brief``,
    or judges without).

    A brief ``AI_MODEL`` wrote for one buyer shape is written again when
    ``OPENOUTFIND_BUYER`` now names the other. Raises ``buyer_unclear`` when the variable
    is blank and the writer cannot tell the shape from the two texts.
    """
    from openoutfind.core import agent_qualify

    brief = stored()
    if brief is not None and not _written_for_another_buyer(brief, site_config.buyer):
        return brief.rules
    if agent_qualify.active() or not (site_config.product_docs or site_config.campaign_target):
        return brief.rules if brief is not None else ""

    written = _write_with_llm(site_config)
    # The operator's word beats the writer's reading.
    buyer = site_config.buyer or written.buyer
    if buyer == "unclear":
        raise OpenOutFindError(
            ErrorType.BUYER_UNCLEAR,
            "the product and target texts do not say what shape the buyer is — set "
            f"{ENV_PREFIX}BUYER to " + " or ".join(BUYER_SHAPES) + " and run again.",
        )
    rules = written.rules.strip()
    _replace(rules, written_by=site_config.ai_model, buyer=buyer,
             clear_guesses=brief is not None)
    log_brief_echo()
    return rules


def _written_for_another_buyer(brief, buyer: str) -> bool:
    """Whether a model-written brief was written for a shape the operator now overrides."""
    return bool(buyer) and brief.written_by != GIVEN and brief.buyer != buyer


def _write_with_llm(site_config) -> _WrittenBrief:
    """Ask ``AI_MODEL`` for the buyer's shape and the rules."""
    from pydantic_ai import Agent

    from openoutfind.core.llm import get_llm_model, run_agent_sync

    env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(BUYER_TEMPLATES_DIR)))
    prompt = env.get_template(brief_template(site_config.buyer)).render(
        product_docs=site_config.product_docs,
        campaign_target=site_config.campaign_target,
    )
    agent = Agent(get_llm_model(), output_type=_WrittenBrief, model_settings={"timeout": 120})
    return run_agent_sync(agent.run(prompt)).output


def log_brief_echo() -> None:
    """Tell the operator the rules this store judges by. No-op without a brief.

    Printed when ``AI_MODEL`` writes one and at the start of every run, beside the ICP
    echo: it is the cheapest place to catch a misreading, before hundreds of verdicts
    are given under it.
    """
    brief = stored()
    if brief is None:
        return
    shape = f"buyer: {brief.buyer}" if brief.buyer else "buyer: not stated"
    logger.info("%s %s", colored("Judging by:", "cyan", attrs=["bold"]),
                colored(f"({brief}, {shape})", "cyan"))
    for line in brief.rules.splitlines():
        if line.strip():
            logger.info("    %s", line.rstrip())
