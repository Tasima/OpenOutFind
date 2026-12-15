# tests/core/test_geo.py
"""Two country sets: the broad email opt-in one (``is_gdpr_protected``, read by the
OpenOutreach wizard) and the EEA/UK/CH data-collection one (``is_eea_located``, which gates
the hub give-back). An unknown country is treated as protected by both."""
import pytest

from openoutfind.core.geo import (
    EEA_UK_CH,
    GDPR_COUNTRY_CODES,
    ISO_ALPHA2,
    is_eea_located,
    is_gdpr_protected,
    names_eea_country,
    normalize_country_code,
)

EU = {"at", "be", "bg", "hr", "cy", "cz", "dk", "ee", "fi", "fr", "de", "gr", "hu", "ie",
      "it", "lv", "lt", "lu", "mt", "nl", "pl", "pt", "ro", "sk", "si", "es", "se"}


def test_every_eu_member_is_in_both_sets():
    assert EU <= GDPR_COUNTRY_CODES
    assert all(is_eea_located(code) for code in EU)


@pytest.mark.parametrize("code,opt_in,eea", [
    ("DE", True, True),     # case-insensitive
    ("no", True, True),     # EEA, not EU
    ("li", True, True),
    ("gb", True, True),
    ("ch", True, True),
    ("Br", True, False),    # email opt-in, but collectable: not EEA/UK/CH
    ("ca", True, False),
    ("au", True, False),
    ("jp", True, False),
    ("kr", True, False),
    ("nz", True, False),
    ("us", False, False),
    ("in", False, False),
    ("sg", False, False),
    (None, True, True),     # unknown is protected
    ("", True, True),
])
def test_each_country_falls_in_its_sets(code, opt_in, eea):
    assert is_gdpr_protected(code) is opt_in
    assert is_eea_located(code) is eea


def test_a_blank_country_is_eea_located():
    assert is_eea_located("   ") is True


@pytest.mark.parametrize("code", ["uk", "UK", "gbr", "el", "deu", "xx", "Germany", "u s"])
def test_a_code_the_set_does_not_hold_is_excluded_not_waved_through(code):
    """Membership alone read every misspelling as "outside the EEA"; the gate shipped
    UK people under ``uk`` and Greek ones under the EU's own ``el``."""
    assert is_eea_located(code) is True


@pytest.mark.parametrize("raw,code", [
    ("uk", "gb"), (" De ", "de"), ("el", "gr"), ("US", "us"),
    ("gbr", None), ("Germany", None), ("", None), (None, None),
])
def test_normalize_country_code(raw, code):
    assert normalize_country_code(raw) == code


def test_every_regime_code_is_a_real_code():
    assert EEA_UK_CH <= ISO_ALPHA2 and GDPR_COUNTRY_CODES <= ISO_ALPHA2


@pytest.mark.parametrize("name,eea", [
    ("Germany", True), ("united kingdom", True), (" Switzerland ", True),
    ("United States", False), ("", False), (None, False),
])
def test_names_eea_country(name, eea):
    assert names_eea_country(name) is eea
