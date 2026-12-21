# tests/core/test_readiness.py
"""`check_ready` — everything a run has to have been given, checked before it spends.

This is the gate every verb passes through, and `find` and `check` both patch it out to
test what comes after, so nothing else in the suite exercises its body. These call it for
real: an install that is missing something must learn all of it from one error, and an
install that has everything must not be asked a question, because there is nobody there.
"""
from unittest.mock import patch

import pytest

from openoutfind.core import readiness
from openoutfind.core.errors import ErrorType, OpenOutFindError

READY = {
    "product_docs": "a self-hosted CI dashboard",
    "campaign_target": "engineering leaders at growth-stage SaaS",
    "ai_model": "anthropic:claude-sonnet-4-5",
    "llm_api_key": "sk-test",
    "bettercontact_api_key": "bc-test",
    "operator_country_code": "us",
}


@pytest.fixture
def ready(configure, monkeypatch):
    """Everything a run needs, as the environment it would arrive in."""
    monkeypatch.setenv(readiness.OPERATOR_EMAIL, "me@example.com")
    return configure(**READY)


@pytest.mark.django_db
class TestAGivenRunIsReady:
    def test_nothing_is_missing_and_nothing_is_asked(self, ready):
        assert readiness.missing_variables() == {}
        assert readiness.check_ready() is None

    def test_the_operator_becomes_a_row_written_once(self, ready, monkeypatch):
        from django.contrib.auth.models import User

        readiness.check_ready()
        user = User.objects.get()
        assert user.email == "me@example.com"

        # Identity is a record, not an answer: renaming the variable must not rename the
        # person a campaign belongs to.
        monkeypatch.setenv(readiness.OPERATOR_EMAIL, "someone.else@example.com")
        readiness.check_ready()

        assert User.objects.get().email == "me@example.com"

    def test_the_email_is_optional(self, ready, monkeypatch):
        """No email is an operator named `operator` with no hub identity — not a stop."""
        from django.contrib.auth.models import User

        monkeypatch.delenv(readiness.OPERATOR_EMAIL)
        assert readiness.missing_variables() == {}

        with patch("openoutfind.contacts.service.register_operator") as register:
            readiness.check_ready()

        assert User.objects.get().username == "operator"
        register.assert_not_called()

    def test_an_email_given_later_fills_the_blank_once(self, ready, monkeypatch):
        from django.contrib.auth.models import User

        monkeypatch.delenv(readiness.OPERATOR_EMAIL)
        readiness.check_ready()
        monkeypatch.setenv(readiness.OPERATOR_EMAIL, "me@example.com")

        with patch("openoutfind.contacts.service.register_operator") as register:
            readiness.check_ready()

        assert User.objects.get().email == "me@example.com"
        register.assert_called_once()

    def test_a_misspelt_email_finder_stops_the_run(self, ready, configure):
        """A typo must not quietly turn the paid lookup off."""
        configure(**READY, email_finder="apolo")

        with pytest.raises(OpenOutFindError) as exc:
            readiness.check_ready()

        assert exc.value.error_type == ErrorType.BAD_CONFIG

    def test_a_misspelt_buyer_shape_stops_the_run(self, ready, configure):
        """A typo must not quietly fall back to inferring the shape."""
        configure(**READY, buyer="people")

        with pytest.raises(OpenOutFindError) as exc:
            readiness.check_ready()

        assert exc.value.error_type == ErrorType.BAD_CONFIG
        assert "OPENOUTFIND_BUYER" in exc.value.message

    @pytest.mark.parametrize("buyer", ["person", "company", "channel", "public"])
    def test_every_buyer_shape_is_accepted(self, ready, configure, buyer):
        configure(**READY, buyer=buyer)

        readiness.check_ready()

    @pytest.mark.parametrize("country", ["Germany", "DEU", "xx"])
    def test_an_operator_country_that_is_not_a_code_stops_the_run(self, ready, configure,
                                                                   country):
        """It decides whether anything goes to the hub, so a value the EEA/UK/CH set
        cannot read must not quietly mean "outside the EEA"."""
        configure(**{**READY, "operator_country_code": country})

        with pytest.raises(OpenOutFindError) as exc:
            readiness.check_ready()

        assert exc.value.error_type == ErrorType.BAD_CONFIG
        assert "OPENOUTFIND_OPERATOR_COUNTRY" in str(exc.value)

    @pytest.mark.parametrize("url", ["http://hub.example.org", "hub.example.org",
                                     "https://hub.example.org?x=1"])
    def test_a_hub_url_that_is_not_https_is_bad_config(self, ready, configure, url):
        """It is where every shared page and the bearer token go, so a value that would
        send them in the clear, or nowhere sensible, stops the run."""
        configure(**{**READY, "hub_url": url})

        with pytest.raises(OpenOutFindError) as exc:
            readiness.check_ready()

        assert exc.value.error_type == ErrorType.BAD_CONFIG
        assert "OPENOUTFIND_HUB_URL" in str(exc.value)

    def test_a_https_hub_url_is_accepted(self, ready, configure):
        configure(**{**READY, "hub_url": "https://hub.example.org"})

        readiness.check_ready()

    def test_the_hub_can_be_switched_off(self, ready, configure, caplog):
        import logging

        configure(**{**READY, "hub_url": "off"})

        with caplog.at_level(logging.INFO):
            readiness.check_ready()

        assert "contacts store: off" in caplog.text

    @pytest.mark.parametrize("url", ["http://adapter.example.org/api/v2/lead_finder/async",
                                     "127.0.0.1:8765/api/v2/lead_finder/async",
                                     "https://adapter.example.org/lf?key=x"])
    def test_a_lead_finder_url_that_is_not_https_is_bad_config(self, ready, configure, url):
        """Its key rides every search, so a value that would send it in the clear stops the
        run — never a quiet fallback to BetterContact."""
        configure(**{**READY, "lead_finder_url": url, "lead_finder_key": "adapter-token"})

        with pytest.raises(OpenOutFindError) as exc:
            readiness.check_ready()

        assert exc.value.error_type == ErrorType.BAD_CONFIG
        assert "OPENOUTFIND_LEAD_FINDER_URL" in str(exc.value)

    def test_a_custom_source_is_named_at_info(self, ready, configure, caplog):
        import logging

        configure(**{**READY, "lead_finder_url": "http://127.0.0.1:8765/api/v2/lead_finder/async",
                     "lead_finder_key": "adapter-token"})

        with caplog.at_level(logging.INFO):
            readiness.check_ready()

        assert "discovery: custom source 127.0.0.1 — the hub is off with it" in caplog.text
        assert "contacts store: off" in caplog.text

    def test_bettercontacts_lead_finder_is_not_named(self, ready, caplog):
        import logging

        with caplog.at_level(logging.INFO):
            readiness.check_ready()

        assert "custom source" not in caplog.text

    def test_the_uk_is_accepted_as_an_operator_country(self, ready, configure):
        configure(**{**READY, "operator_country_code": "UK"})

        readiness.check_ready()

    def test_the_model_is_pinged_every_run(self, ready):
        """Nothing is stored, so nothing is trusted from last time: a key rotated out
        from under a timer fails here rather than mid-pass with a lead in hand."""
        with patch("openoutfind.core.llm.verify_llm_credentials",
                   return_value=None) as verify:
            readiness.check_ready()
            readiness.check_ready()

        assert verify.call_count == 2

    def test_a_refused_key_is_a_typed_error_naming_the_model(self, ready):
        with patch("openoutfind.core.llm.verify_llm_credentials",
                   return_value=(ErrorType.BAD_CONFIG, "401 invalid x-api-key")):
            with pytest.raises(OpenOutFindError) as raised:
                readiness.check_ready()

        assert raised.value.error_type == ErrorType.BAD_CONFIG
        assert "anthropic:claude-sonnet-4-5" in str(raised.value)

    def test_a_model_at_capacity_is_not_reported_as_a_bad_key(self, ready):
        """A spent free quota used to read as `bad_config: … refused these credentials`,
        sending the operator after a key that was fine."""
        with patch("openoutfind.core.llm.verify_llm_credentials",
                   return_value=(ErrorType.LLM_UNAVAILABLE, "every model is at capacity")):
            with pytest.raises(OpenOutFindError) as raised:
                readiness.check_ready()

        assert raised.value.error_type == ErrorType.LLM_UNAVAILABLE
        assert "credentials" not in str(raised.value)

    def test_the_whole_chain_is_pinged(self, ready, monkeypatch):
        monkeypatch.setenv("OPENOUTFIND_AI_MODEL_2", "google:gemini-flash")
        monkeypatch.setenv("OPENOUTFIND_LLM_API_KEY_2", "g-test")

        with patch("openoutfind.core.llm.verify_llm_credentials",
                   return_value=None) as verify:
            readiness.check_ready()

        (slots,), _ = verify.call_args
        assert [slot.ai_model for slot in slots] == [READY["ai_model"], "google:gemini-flash"]


@pytest.mark.django_db
class TestItNamesEverythingMissingAtOnce:
    def test_a_bare_environment_names_every_group(self, site_config):
        missing = readiness.missing_variables()

        assert set(missing) == {"campaign", "llm", "bettercontact"}
        with pytest.raises(OpenOutFindError) as raised:
            readiness.check_ready()

        assert raised.value.error_type == ErrorType.ONBOARDING_INCOMPLETE
        for variable in ("OPENOUTFIND_PRODUCT_DOCS", "OPENOUTFIND_LLM_API_KEY",
                         "OPENOUTFIND_BETTERCONTACT_API_KEY"):
            assert variable in str(raised.value)

    def test_the_operator_country_is_optional(self, ready, monkeypatch):
        monkeypatch.delenv("OPENOUTFIND_OPERATOR_COUNTRY", raising=False)

        assert readiness.missing_variables() == {}

    def test_one_missing_value_leaves_the_rest_satisfied(self, ready, monkeypatch):
        monkeypatch.delenv("OPENOUTFIND_BETTERCONTACT_API_KEY")

        assert readiness.missing_variables() == {
            "bettercontact": ["OPENOUTFIND_BETTERCONTACT_API_KEY"]}

    def test_a_custom_source_and_its_key_stand_in_for_the_bettercontact_key(
            self, ready, configure, monkeypatch):
        monkeypatch.delenv("OPENOUTFIND_BETTERCONTACT_API_KEY")
        configure(lead_finder_url="http://127.0.0.1:8765/api/v2/lead_finder/async",
                  lead_finder_key="adapter-token")

        assert readiness.missing_variables() == {}

    def test_a_custom_source_without_its_key_is_missing_even_with_a_bettercontact_key(
            self, ready, configure):
        """The BetterContact key never goes to a custom source, so it cannot stand in for
        that source's own key."""
        configure(lead_finder_url="http://127.0.0.1:8765/api/v2/lead_finder/async")

        assert readiness.missing_variables() == {
            "bettercontact": ["OPENOUTFIND_LEAD_FINDER_KEY"]}

    def test_a_custom_key_without_its_url_is_missing(self, ready, configure):
        """Nor does a custom source's key go to BetterContact: without its URL it is half a
        source, not a second BetterContact key."""
        configure(lead_finder_key="adapter-token")

        assert readiness.missing_variables() == {
            "bettercontact": ["OPENOUTFIND_LEAD_FINDER_URL"]}

    def test_a_fallback_model_without_its_key_is_missing(self, ready, monkeypatch):
        monkeypatch.setenv("OPENOUTFIND_AI_MODEL_2", "google:gemini-flash")

        assert readiness.missing_variables() == {"llm": ["OPENOUTFIND_LLM_API_KEY_2"]}

    def test_agent_qualify_never_needs_an_llm_key(self, ready, monkeypatch):
        """The point of --agent-qualify is a calling agent answering instead of a second,
        separately-keyed model — an install running only that way is not asked for a key
        it will never spend, nor is one pinged."""
        from openoutfind.core import agent_qualify

        monkeypatch.delenv("OPENOUTFIND_AI_MODEL")
        monkeypatch.delenv("OPENOUTFIND_LLM_API_KEY")
        agent_qualify.enable(None)

        with patch("openoutfind.core.llm.verify_llm_credentials") as ping:
            readiness.check_ready()

        ping.assert_not_called()
