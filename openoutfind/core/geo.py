# openoutfind/core/geo.py
"""Country-code jurisdiction detection — two separate regime lines.

Both read an ISO-3166-1 alpha-2 country code and answer different questions. The
operator's code now comes from onboarding (the operator tells us their country);
a lead's code comes from the discovery row. Neither is scraped from any network.

- ``is_gdpr_protected`` / ``GDPR_COUNTRY_CODES`` — the broad *email-marketing
  opt-in* set (EU/EEA + UK + CH + CA/BR/AU/JP/KR/NZ). Nothing here reads it;
  OpenOutreach's wizard does, to decide whether to ask before subscribing the
  operator to the newsletter.
- ``is_eea_located`` / ``EEA_UK_CH`` — the narrower *data-collection regime*
  set (EU/EEA + UK + CH only). Gates contribution into the central contacts
  store and the operator-level forced-give-back override.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

# ── Jurisdictions with clear opt-in consent for commercial emails ────
# EU/EEA (ePrivacy + GDPR), UK (PECR), Switzerland (nFADP/UWG),
# Canada (CASL), Brazil (LGPD), Australia (Spam Act 2003),
# Japan (Act on Specified Electronic Mail), South Korea (PIPA/ICT),
# New Zealand (Unsolicited Electronic Messages Act 2007).
GDPR_COUNTRY_CODES: set[str] = {
    # EU member states
    "at", "be", "bg", "hr", "cy",
    "cz", "dk", "ee", "fi", "fr",
    "de", "gr", "hu", "ie", "it",
    "lv", "lt", "lu", "mt", "nl",
    "pl", "pt", "ro", "sk", "si",
    "es", "se",
    # EEA (non-EU)
    "is", "li", "no",
    # UK
    "gb",
    # Other opt-in jurisdictions
    "ch", "ca", "br", "au", "jp", "kr", "nz",
}


def is_gdpr_protected(country_code: str | None) -> bool:
    """Check whether *country_code* falls under opt-in email marketing laws.

    Missing / ``None`` codes default to ``True`` (err on side of caution).
    """
    if not country_code:
        return True
    return country_code.lower() in GDPR_COUNTRY_CODES


# ── Data-collection regime line (EEA/UK/CH) ──────────────────────────
# Narrower than GDPR_COUNTRY_CODES above: the set that governs whether we
# may *collect* a profile into the central contacts store, NOT the broader
# email-marketing-consent set.  EU-27 + EEA (NO/IS/LI) + UK + Switzerland
# only — deliberately excludes ca/br/au/jp/kr/nz (their email-opt-in laws
# don't bear on collection), so Brazil/Canada/etc. leads are collectable.
EEA_UK_CH: set[str] = {
    # EU member states
    "at", "be", "bg", "hr", "cy",
    "cz", "dk", "ee", "fi", "fr",
    "de", "gr", "hu", "ie", "it",
    "lv", "lt", "lu", "mt", "nl",
    "pl", "pt", "ro", "sk", "si",
    "es", "se",
    # EEA (non-EU)
    "is", "li", "no",
    # UK
    "gb",
    # Switzerland
    "ch",
}


#: Every officially assigned ISO-3166-1 alpha-2 code, plus ``xk`` (Kosovo, which LinkedIn
#: and the providers use). A code outside it is not a country, whatever wrote it.
ISO_ALPHA2: frozenset[str] = frozenset("""
    ad ae af ag ai al am ao aq ar as at au aw ax az ba bb bd be bf bg bh bi bj bl bm bn bo
    bq br bs bt bv bw by bz ca cc cd cf cg ch ci ck cl cm cn co cr cu cv cw cx cy cz de dj
    dk dm do dz ec ee eg eh er es et fi fj fk fm fo fr ga gb gd ge gf gg gh gi gl gm gn gp
    gq gr gs gt gu gw gy hk hm hn hr ht hu id ie il im in io iq ir is it je jm jo jp ke kg
    kh ki km kn kp kr kw ky kz la lb lc li lk lr ls lt lu lv ly ma mc md me mf mg mh mk ml
    mm mn mo mp mq mr ms mt mu mv mw mx my mz na nc ne nf ng ni nl no np nr nu nz om pa pe
    pf pg ph pk pl pm pn pr ps pt pw py qa re ro rs ru rw sa sb sc sd se sg sh si sj sk sl
    sm sn so sr ss st sv sx sy sz tc td tf tg th tj tk tl tm tn to tr tt tv tw tz ua ug um
    us uy uz va vc ve vg vi vn vu wf ws ye yt za zm zw xk
""".split())

#: Codes people and models write that ISO spells otherwise: the UK is ``gb``, and ``el``
#: is the EU's own abbreviation for Greece (``gr``).
_ALIASES = {"uk": "gb", "el": "gr"}

#: The EEA/UK/CH countries by the names a profile's location carries, lowercased.
EEA_UK_CH_NAMES: frozenset[str] = frozenset({
    "austria", "belgium", "bulgaria", "croatia", "cyprus", "czechia", "czech republic",
    "denmark", "estonia", "finland", "france", "germany", "greece", "hungary", "ireland",
    "republic of ireland", "italy", "latvia", "lithuania", "luxembourg", "malta",
    "netherlands", "the netherlands", "poland", "portugal", "romania", "slovakia",
    "slovak republic", "slovenia", "spain", "sweden",
    "iceland", "liechtenstein", "norway",
    "united kingdom", "uk", "great britain", "england", "scotland", "wales",
    "northern ireland",
    "switzerland",
})


def normalize_country_code(raw: str | None) -> str | None:
    """*raw* as a lowercase ISO-3166-1 alpha-2 code, or ``None`` when it is not one.

    ``"UK"`` → ``"gb"``, ``" De "`` → ``"de"``; ``"gbr"``, ``"Germany"``, ``"xx"`` and a
    blank are ``None``. Every jurisdiction gate reads codes through this, so a spelling
    the set does not hold can never read as "outside the EEA".
    """
    if not raw or not raw.strip():
        return None
    code = raw.strip().lower()
    code = _ALIASES.get(code, code)
    return code if code in ISO_ALPHA2 else None


def is_eea_located(country_code: str | None) -> bool:
    """Check whether *country_code* is in the EEA/UK/CH data-collection regime.

    Gates contribution to the central contacts store (a located profile is
    dropped, never stored) and the operator-level forced-give-back override.
    Missing / ``None`` / blank codes default to ``True`` (err on the side of
    exclusion — a false drop costs one lead, a false keep is the only risk), and so
    does anything that is not an ISO code: ``"uk"`` is read as ``gb``, and ``"gbr"``
    or ``"Germany"`` are unknown, so excluded.
    """
    code = normalize_country_code(country_code)
    return code is None or code in EEA_UK_CH


def names_eea_country(country_name: str | None) -> bool:
    """Whether a location's country *name* is an EEA/UK/CH country.

    For a person's own reported location, which can disagree with the country a search
    was run in. A blank name says nothing, so it is ``False`` here — the searched
    country's code (``is_eea_located``) is the gate that fails closed.
    """
    if not country_name:
        return False
    return country_name.strip().lower() in EEA_UK_CH_NAMES
