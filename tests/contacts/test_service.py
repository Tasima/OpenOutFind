# tests/contacts/test_service.py
"""Contacts store client — mock at the HTTP boundary (``service.requests``).

Two best-effort calls: ``resolve`` (ask the hub before paying BetterContact) and
``contribute`` (give back what we find, non-EU only, registering on first use).
"""
import os
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
import requests

from openoutfind.contacts import service
from tests.factories import LeadFactory


def _resp(status_code=200, body=None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = body or {}
    resp.raise_for_status.side_effect = (
        None if status_code < 400 else requests.HTTPError(str(status_code))
    )
    return resp


def _config(token="tok", operator_country_code="us"):
    """This run's contacts configuration — the environment, which is all there is.

    ``operator_country_code`` is the operator's jurisdiction (the give-back gate); the
    default is non-EEA so ``contribute`` proceeds, and the EEA test overrides it.
    """
    from openoutfind.core.config import SiteConfig, variable_for

    for field, value in (("contacts_api_token", token),
                         ("operator_country_code", operator_country_code)):
        os.environ[variable_for(field)] = value
    return SiteConfig.load()


@pytest.fixture(autouse=True)
def _no_token_held_over(configure):
    """A token minted in one test must not identify the next one."""
    service._minted_token = None
    _config()
    yield
    service._minted_token = None


@pytest.fixture(autouse=True)
def _operator(db):
    """The register path stamps the operator's email; give it one to find."""
    from tests.factories import UserFactory

    return UserFactory(username="me", email="me@x.com")


# ── resolve ──────────────────────────────────────────────────────────


@pytest.mark.django_db
class TestResolve:
    def test_no_token_returns_none_without_a_call(self):
        _config(token="")
        lead = LeadFactory(profile_url="jane-doe")
        with patch.object(service.requests, "get") as get:
            assert service.resolve(lead) is None
        get.assert_not_called()

    def test_hit_returns_email(self):
        _config()
        lead = LeadFactory(profile_url="jane-doe")
        body = {"public_identifier": "jane-doe", "emails": ["jane@acme.com"]}
        with patch.object(service.requests, "get", return_value=_resp(200, body)):
            assert service.resolve(lead) == "jane@acme.com"

    def test_hit_with_multiple_emails_takes_first(self):
        _config()
        lead = LeadFactory(profile_url="jane-doe")
        body = {"public_identifier": "jane-doe", "emails": ["jane@acme.com", "j@personal.com"]}
        with patch.object(service.requests, "get", return_value=_resp(200, body)):
            assert service.resolve(lead) == "jane@acme.com"

    def test_hit_with_empty_emails_returns_none(self):
        _config()
        lead = LeadFactory(profile_url="jane-doe")
        with patch.object(service.requests, "get", return_value=_resp(200, {"emails": []})):
            assert service.resolve(lead) is None

    def test_miss_returns_none(self):
        _config()
        lead = LeadFactory()
        with patch.object(service.requests, "get", return_value=_resp(404, {})):
            assert service.resolve(lead) is None

    def test_outage_returns_none(self):
        _config()
        lead = LeadFactory()
        with patch.object(
            service.requests, "get", side_effect=requests.ConnectionError("boom"),
        ):
            assert service.resolve(lead) is None

    def test_zero_balance_miss_logs_as_no_balance_not_as_a_store_miss(self, caplog):
        """A permanent zero must not read like a miss — the client can tell the two
        zeros apart on the wire (``credits``) and must say which it is."""
        _config()
        lead = LeadFactory(profile_url="jane-doe")
        with patch.object(service.requests, "get", return_value=_resp(404, {"credits": 0})):
            with caplog.at_level("INFO"):
                assert service.resolve(lead) is None
        assert any("no balance" in r.message for r in caplog.records)
        assert not any("no stored email" in r.message for r in caplog.records)

    def test_positive_balance_miss_logs_as_a_store_miss(self, caplog):
        _config()
        lead = LeadFactory(profile_url="jane-doe")
        with patch.object(service.requests, "get", return_value=_resp(404, {"credits": 3})):
            with caplog.at_level("INFO"):
                assert service.resolve(lead) is None
        assert any("no stored email" in r.message for r in caplog.records)
        assert not any("no balance" in r.message for r in caplog.records)


# ── contribute ───────────────────────────────────────────────────────


@pytest.mark.django_db
class TestContribute:
    def test_empty_emails_is_a_noop(self):
        _config()
        lead = LeadFactory(country_code="in")
        with patch.object(service.requests, "post") as post:
            service.contribute(lead, [], service.ORIGIN_BETTERCONTACT)
        post.assert_not_called()

    def test_eea_lead_is_skipped_client_side(self):
        _config()
        lead = LeadFactory(country_code="de")
        with patch.object(service.requests, "post") as post:
            service.contribute(lead, ["jane@acme.com"], service.ORIGIN_BETTERCONTACT)
        post.assert_not_called()

    def test_a_lead_located_in_the_eea_is_skipped_whatever_was_searched(self):
        _config()
        lead = LeadFactory(country_code="us",
                           source_fields={"contact_location_country": "United Kingdom"})
        with patch.object(service.requests, "post") as post:
            service.contribute(lead, ["jane@acme.com"], service.ORIGIN_BETTERCONTACT)
        post.assert_not_called()

    def test_unknown_country_is_skipped(self):
        _config()
        lead = LeadFactory(country_code="")
        with patch.object(service.requests, "post") as post:
            service.contribute(lead, ["jane@acme.com"], service.ORIGIN_BETTERCONTACT)
        post.assert_not_called()

    def test_with_token_posts_the_record(self):
        _config(token="tok")
        lead = LeadFactory(profile_url="jane-doe", country_code="in")
        with patch.object(
            service.requests, "post", return_value=_resp(200, {"accepted": 1, "credits": 7}),
        ) as post:
            # the empty string is filtered out
            service.contribute(lead, ["jane@acme.com", ""], service.ORIGIN_PROFILE_INFO)
        url, kwargs = post.call_args.args[0], post.call_args.kwargs
        assert url.endswith("/api/v2/contribute/")
        assert kwargs["headers"]["Authorization"] == "Bearer tok"
        # The build fields ride along on every record (see TestBuildReporting);
        # this asserts the payload proper.
        record = {k: v for k, v in kwargs["json"].items() if not k.startswith("client_")}
        assert record == {
            "public_identifier": "jane-doe",
            "country_code": "in",
            "emails": ["jane@acme.com"],
            "origin": "profile_info",
        }

    def test_a_run_with_no_token_registers_first_and_then_contributes(self):
        """Identity is minted record-less, and the record follows under it.

        The fold — a register carrying the contribution — is the compatibility path for a
        hub that still demands one, and it only runs when the plain register failed.
        """
        _config(token="")
        lead = LeadFactory(profile_url="jane-doe", country_code="br")
        with patch.object(
            service.requests, "post", return_value=_resp(200, {"token": "NEW", "credits": 1}),
        ) as post:
            service.contribute(lead, ["jane@acme.com"], service.ORIGIN_BETTERCONTACT)

        registered, contributed = post.call_args_list
        assert registered.args[0].endswith("/api/v2/register/")
        assert registered.kwargs["json"]["operator_email"] == "me@x.com"
        assert "public_identifier" not in registered.kwargs["json"]

        assert contributed.args[0].endswith("/api/v2/contribute/")
        assert contributed.kwargs["json"]["origin"] == "bettercontact"
        assert contributed.kwargs["headers"]["Authorization"] == "Bearer NEW"
        assert service._minted_token == "NEW"

    def test_no_operator_email_means_no_hub_call(self, _operator):
        """An install run without an email has nobody to register as."""
        _operator.email = ""
        _operator.save()
        _config(token="")
        lead = LeadFactory(country_code="in")
        with patch.object(service.requests, "post") as post:
            service.contribute(lead, ["jane@acme.com"], service.ORIGIN_BETTERCONTACT)
        post.assert_not_called()

    def test_outage_is_swallowed_and_no_token_stored(self):
        _config(token="")
        lead = LeadFactory(country_code="in")
        with patch.object(
            service.requests, "post", side_effect=requests.ConnectionError("boom"),
        ):
            # must not raise
            service.contribute(lead, ["jane@acme.com"], service.ORIGIN_BETTERCONTACT)
        assert not service._minted_token

    def test_eea_operator_contributes_nothing(self):
        """An operator inside the EEA/UK/CH does not give back (jurisdiction gate)."""
        _config(token="tok", operator_country_code="de")
        lead = LeadFactory(country_code="in")
        with patch.object(service.requests, "post") as post:
            service.contribute(lead, ["jane@acme.com"], service.ORIGIN_BETTERCONTACT)
        post.assert_not_called()

    def test_undeclared_operator_country_contributes(self):
        """No declared jurisdiction is no gate — the give-back goes out."""
        _config(token="tok", operator_country_code="")
        lead = LeadFactory(country_code="in")
        with patch.object(
            service.requests, "post", return_value=_resp(200, {"accepted": 1, "credits": 7}),
        ) as post:
            service.contribute(lead, ["jane@acme.com"], service.ORIGIN_BETTERCONTACT)
        post.assert_called_once()

    def test_no_vector_rides_along(self):
        """The vector reaches the hub with the discovery page, not a second time here."""
        _config(token="tok")
        lead = LeadFactory(country_code="in", profile_text="head of ops acme", embedded=True)
        with patch.object(
            service.requests, "post", return_value=_resp(200, {"accepted": 1, "credits": 7}),
        ) as post:
            service.contribute(lead, ["jane@acme.com"], service.ORIGIN_BETTERCONTACT)
        assert "embedding" not in post.call_args.kwargs["json"]


# ── profiles: every discovery page, given back ───────────────────────


def _lead_finder_row(url="https://www.linkedin.com/in/jane-doe", **over):
    row = {
        "contact_linkedin_profile_url": url,
        "contact_full_name": "Jane Doe",
        "contact_headline": "Head of Ops at Acme",
        "contact_job_title": "Head of Operations",
        "contact_industry": "Software",
        "contact_seniority": "Head",
        "contact_location_state": "California",
        "contact_location_country": "United states",
        "company_name": "Acme",
        "company_domain": "acme.com",
        "company_industry": "Software",
        "company_description": "Meta builds technologies that help people connect.",
        "company_keywords": "social, metaverse",
    }
    row.update(over)
    return row


@pytest.mark.django_db
class TestShareProfiles:
    def _share(self, rows, country="us", response=None, vectors=None):
        with patch.object(
            service.requests, "post",
            return_value=response or _resp(200, {"accepted": len(rows)}),
        ) as post:
            service.share_profiles(rows, country, {} if vectors is None else vectors)
        return post

    def test_a_held_vector_is_sent_and_nothing_is_embedded(self):
        from openoutfind.discovery import profile_text_for

        _config(token="tok")
        row = _lead_finder_row()
        with patch("openoutfind.core.ml.embeddings.embed_texts") as embed:
            post = self._share([row], vectors={profile_text_for(row): np.full(384, 0.5)})
        embed.assert_not_called()
        assert post.call_args.kwargs["json"]["profiles"][0]["embedding"] == [0.5] * 384

    def test_only_what_is_not_held_is_embedded_and_then_held(self):
        from openoutfind.discovery import profile_text_for

        _config(token="tok")
        held = _lead_finder_row()
        dropped = _lead_finder_row(url="https://x/in/b", contact_headline="other text")
        vectors = {profile_text_for(held): np.full(384, 0.5)}
        with patch("openoutfind.core.ml.embeddings.embed_texts",
                   side_effect=lambda texts: np.ones((len(texts), 384))) as embed:
            self._share([held, dropped], vectors=vectors)
            self._share([dropped], vectors=vectors)
        embed.assert_called_once_with([profile_text_for(dropped)])
        assert profile_text_for(dropped) in vectors

    def test_a_row_held_by_no_vector_and_blocked_by_the_gate_embeds_nothing(self):
        _config(token="tok")
        with patch("openoutfind.core.ml.embeddings.embed_texts") as embed:
            self._share([_lead_finder_row()], country="de").assert_not_called()
        embed.assert_not_called()

    def test_a_page_is_one_request_to_the_profiles_endpoint(self):
        _config(token="tok")
        post = self._share([_lead_finder_row(), _lead_finder_row(url="https://x/in/b")])
        post.assert_called_once()
        assert post.call_args.args[0].endswith("/api/v2/profiles/")
        assert post.call_args.kwargs["headers"]["Authorization"] == "Bearer tok"
        assert len(post.call_args.kwargs["json"]["profiles"]) == 2

    def test_a_record_carries_its_fields_apart_and_a_tagged_vector(self):
        _config(token="tok")
        record = self._share([_lead_finder_row()]).call_args.kwargs["json"]["profiles"][0]
        assert record["public_identifier"] == "https://www.linkedin.com/in/jane-doe"
        assert record["country_code"] == "us"
        assert record["fields"]["contact_full_name"] == "Jane Doe"
        assert record["fields"]["company_domain"] == "acme.com"
        assert len(record["embedding"]) == 384
        assert record["embedding_model"] == "BAAI/bge-small-en-v1.5"

    def test_the_vector_is_the_profile_alone(self):
        """No query terms: the same person gets the same vector from any install."""
        from openoutfind.discovery import profile_text_for

        _config(token="tok")
        row = _lead_finder_row()
        with patch("openoutfind.core.ml.embeddings.embed_texts",
                   side_effect=lambda texts: np.ones((len(texts), 384))) as embed:
            self._share([row])
        embed.assert_called_once_with([profile_text_for(row)])

    def test_the_sent_fields_rebuild_the_qualifiers_text(self):
        """The lake can re-derive ``profile_text`` without paging Lead Finder."""
        from openoutfind.core.db.leads import store_rows
        from openoutfind.crm.models import Lead
        from openoutfind.discovery import profile_text_for

        _config(token="tok")
        row = _lead_finder_row()
        store_rows([row], country_code="us")
        sent = self._share([row]).call_args.kwargs["json"]["profiles"][0]["fields"]
        assert profile_text_for(sent) == Lead.objects.get().profile_text

    def test_the_company_free_text_stays_home(self):
        _config(token="tok")
        fields = self._share([_lead_finder_row()]).call_args.kwargs["json"]["profiles"][0]["fields"]
        assert "company_description" not in fields
        assert "company_keywords" not in fields

    def test_the_employers_linkedin_page_is_not_attached_to_the_person(self):
        """The hub gets a company's page on the company record alone, with nobody
        attached. Storing the page on the lead must not start sending it here."""
        _config(token="tok")
        row = _lead_finder_row(company_linkedin_url="https://www.linkedin.com/company/acme")
        fields = self._share([row]).call_args.kwargs["json"]["profiles"][0]["fields"]
        assert "company_linkedin_url" not in fields

    def test_the_build_rides_on_the_envelope(self):
        _config(token="tok")
        with patch.object(service.version, "commit_sha", return_value="abc123"):
            body = self._share([_lead_finder_row()]).call_args.kwargs["json"]
        assert body["client_sha"] == "abc123"

    @pytest.mark.parametrize("country", ["de", "gb", "ch", "", "uk", "gbr", "el", "xx"])
    def test_a_page_searched_in_eea_uk_ch_or_nowhere_is_not_sent(self, country):
        """``uk``, ``gbr``, ``el`` and ``xx`` are not codes the EEA set holds; each used to
        read as "outside the EEA" and ship the page."""
        _config(token="tok")
        self._share([_lead_finder_row()], country=country).assert_not_called()

    def test_a_person_located_in_the_eea_is_left_out_of_a_us_page(self):
        _config(token="tok")
        here = _lead_finder_row()
        there = _lead_finder_row(url="https://x/in/b", contact_location_country="Germany")
        with patch("openoutfind.core.ml.embeddings.embed_texts",
                   side_effect=lambda texts: np.ones((len(texts), 384))):
            body = self._share([here, there]).call_args.kwargs["json"]
        assert [p["public_identifier"] for p in body["profiles"]] == [
            here["contact_linkedin_profile_url"]]

    def test_an_eea_operator_sends_nothing(self):
        _config(token="tok", operator_country_code="fr")
        self._share([_lead_finder_row()]).assert_not_called()

    @pytest.mark.parametrize("operator", ["UK", "Germany"])
    def test_an_operator_country_the_set_cannot_read_sends_nothing(self, operator):
        _config(token="tok", operator_country_code=operator)
        self._share([_lead_finder_row()]).assert_not_called()

    def test_no_token_sends_nothing(self, _operator):
        _operator.email = ""
        _operator.save()
        _config(token="")
        self._share([_lead_finder_row()]).assert_not_called()

    def test_rows_without_a_profile_url_are_not_sent(self):
        _config(token="tok")
        self._share([_lead_finder_row(contact_linkedin_profile_url="")]).assert_not_called()

    def test_an_outage_is_swallowed(self):
        _config(token="tok")
        with patch.object(
            service.requests, "post", side_effect=requests.ConnectionError("down"),
        ):
            service.share_profiles([_lead_finder_row()], "us", {})  # must not raise

    def test_an_error_status_is_swallowed(self):
        _config(token="tok")
        self._share([_lead_finder_row()], response=_resp(500))  # must not raise


# ── companies: each page's employers, given back ─────────────────────


def _company_row(url="https://www.linkedin.com/company/northside-roasters", **over):
    company = {
        "company_linkedin_url": url,
        "company_name": "Northside Roasters",
        "company_domain": "northsideroasters.com",
        "company_industry": "Food and Beverage Manufacturing",
        "company_keywords": ["specialty coffee", "food & beverages"],
        "company_description": "A vertically integrated multi-state specialty coffee roaster.",
        "company_employees_range_start": 1001,
        "company_employees_range_end": 5000,
        "company_head_quarters_country": "United States",
    }
    return _lead_finder_row(**{**company, **over})


@pytest.mark.django_db
class TestShareCompanies:
    def _share(self, rows, country="us", vectors=None):
        with patch.object(
            service.requests, "post", return_value=_resp(200, {"accepted": 1}),
        ) as post:
            service.share_companies(rows, country, {} if vectors is None else vectors)
        return post

    def test_a_company_on_a_second_page_is_not_embedded_again(self):
        _config(token="tok")
        vectors = {}
        with patch("openoutfind.core.ml.embeddings.embed_texts",
                   side_effect=lambda texts: np.ones((len(texts), 384))) as embed:
            first = self._share([_company_row()], vectors=vectors)
            second = self._share([_company_row()], vectors=vectors)
        embed.assert_called_once()
        assert (second.call_args.kwargs["json"]["companies"]
                == first.call_args.kwargs["json"]["companies"])

    def test_a_page_is_one_request_with_one_record_per_company(self):
        _config(token="tok")
        other = "https://www.linkedin.com/company/harbour-coffee-co"
        post = self._share([_company_row(), _company_row(), _company_row(url=other)])
        post.assert_called_once()
        assert post.call_args.args[0].endswith("/api/v2/companies/")
        urls = [r["linkedin_url"] for r in post.call_args.kwargs["json"]["companies"]]
        assert urls == ["https://www.linkedin.com/company/northside-roasters", other]

    def test_a_record_is_the_company_alone_with_its_text_and_size(self):
        _config(token="tok")
        record = self._share([_company_row()]).call_args.kwargs["json"]["companies"][0]
        fields = record["fields"]
        assert fields["company_keywords"] == "specialty coffee, food & beverages"
        assert fields["company_description"].startswith("A vertically integrated")
        assert fields["company_employees_range_end"] == "5000"
        assert not any(key.startswith("contact_") for key in fields)
        assert len(record["embedding"]) == 384

    def test_the_vector_is_the_companys_own_text(self):
        from openoutfind.discovery import company_records, company_text_for

        _config(token="tok")
        row = _company_row()
        with patch("openoutfind.core.ml.embeddings.embed_texts",
                   side_effect=lambda texts: np.ones((len(texts), 384))) as embed:
            self._share([row])
        expected = company_text_for(company_records([row])[0]["fields"])
        embed.assert_called_once_with([expected])
        assert expected.startswith(
            "northside roasters food and beverage manufacturing specialty coffee")

    def test_a_placeholder_employer_or_no_company_page_is_not_sent(self):
        _config(token="tok")
        rows = [
            _company_row(company_name="Self employed"),
            _company_row(company_linkedin_url=""),
        ]
        self._share(rows).assert_not_called()

    @pytest.mark.parametrize("country", ["de", "gb", "ch", ""])
    def test_a_page_searched_in_eea_uk_ch_or_nowhere_is_not_sent(self, country):
        _config(token="tok")
        self._share([_company_row()], country=country).assert_not_called()

    def test_an_eea_operator_sends_nothing(self):
        _config(token="tok", operator_country_code="fr")
        self._share([_company_row()]).assert_not_called()

    def test_an_outage_is_swallowed(self):
        _config(token="tok")
        with patch.object(
            service.requests, "post", side_effect=requests.ConnectionError("down"),
        ):
            service.share_companies([_company_row()], "us", {})  # must not raise


# ── identity, minted at onboarding ───────────────────────────────────


@pytest.mark.django_db
class TestRegisterOperator:
    """Identity is not entitlement.

    The token says *which install this is*; the balance says what it may read. They
    used to be one act — a token existed only as a side effect of a first
    contribution — so an install that cannot contribute had no identity at all.
    """

    def test_it_mints_from_the_email_alone_with_no_record(self):
        _config(token="")
        with patch.object(
            service.requests, "post", return_value=_resp(200, {"token": "NEW"}),
        ) as post:
            assert service.register_operator() is True

        url, kwargs = post.call_args.args[0], post.call_args.kwargs
        assert url.endswith("/api/v2/register/")
        assert kwargs["json"]["operator_email"] == "me@x.com"
        # No record rides along — that is the whole point of the standalone mint.
        assert "public_identifier" not in kwargs["json"]
        assert "emails" not in kwargs["json"]
        assert service._minted_token == "NEW"

    def test_it_names_the_build_it_is_running(self):
        """An install that never contributes reports its version here or nowhere."""
        _config(token="")
        with patch.object(
            service.requests, "post", return_value=_resp(200, {"token": "NEW"}),
        ) as post, patch.object(service.version, "commit_sha", return_value="abc123"), \
                patch.object(service.version, "is_dirty", return_value=False):
            assert service.register_operator() is True

        assert post.call_args.kwargs["json"]["client_sha"] == "abc123"
        assert post.call_args.kwargs["json"]["client_dirty"] is False

    def test_an_eea_operator_still_gets_a_token(self):
        """The jurisdiction rule governs *contributing records*, a different act.

        Minting was gated on it only because the two were the same call. An install
        that can never contribute must still be addressable, or it is invisible to
        the hub for its whole life.
        """
        _config(token="", operator_country_code="de")
        with patch.object(
            service.requests, "post", return_value=_resp(200, {"token": "NEW"}),
        ):
            assert service.register_operator() is True

        assert service._minted_token == "NEW"

    def test_an_install_that_already_has_one_asks_for_nothing(self):
        _config(token="tok")
        with patch.object(service.requests, "post") as post:
            assert service.register_operator() is True

        post.assert_not_called()

    def test_a_hub_outage_is_a_no_op_the_next_run_retries(self):
        _config(token="")
        with patch.object(
            service.requests, "post", side_effect=requests.ConnectionError("boom"),
        ):
            assert service.register_operator() is False  # must not raise

        assert not service._minted_token

    def test_a_hub_that_still_demands_a_record_leaves_the_token_unset(self):
        """The compatibility case: a hub predating the record-less register answers
        400, and the first contribution mints the old way instead."""
        _config(token="")
        with patch.object(service.requests, "post", return_value=_resp(400)):
            assert service.register_operator() is False

        assert not service._minted_token


# ── which build sent it ──────────────────────────────────────────────


@pytest.mark.django_db
class TestBuildReporting:
    """The client names its build; the hub decides what that name means."""

    def test_contribute_sends_the_commit_sha_and_dirty_flag(self):
        _config()
        lead = LeadFactory(profile_url="jane-doe", country_code="us")
        with patch.object(service.version, "commit_sha", return_value="a" * 40), \
             patch.object(service.version, "is_dirty", return_value=True), \
             patch.object(service.requests, "post", return_value=_resp(body={"credits": 1})) as post:
            service.contribute(lead, ["jane@acme.com"], service.ORIGIN_BETTERCONTACT)
        body = post.call_args.kwargs["json"]
        assert body["client_sha"] == "a" * 40
        assert body["client_dirty"] is True

    def test_undeterminable_dirtiness_is_omitted_not_sent_as_false(self):
        _config()
        lead = LeadFactory(profile_url="jane-doe", country_code="us")
        with patch.object(service.version, "commit_sha", return_value="a" * 40), \
             patch.object(service.version, "is_dirty", return_value=None), \
             patch.object(service.requests, "post", return_value=_resp(body={"credits": 1})) as post:
            service.contribute(lead, ["jane@acme.com"], service.ORIGIN_BETTERCONTACT)
        assert "client_dirty" not in post.call_args.kwargs["json"]

    def test_every_call_carries_the_version_user_agent(self):
        """Including resolve, which never reaches a stored row."""
        _config()
        lead = LeadFactory(profile_url="jane-doe")
        with patch.object(service.version, "version_string", return_value="2026.08.07+gabc1234"), \
             patch.object(service.requests, "get", return_value=_resp(body={"emails": []})) as get:
            service.resolve(lead)
        assert get.call_args.kwargs["headers"]["User-Agent"] == "OpenOutFind/2026.08.07+gabc1234"

    def test_register_carries_the_build_of_the_first_contribution(self):
        _config(token="")
        lead = LeadFactory(profile_url="jane-doe", country_code="us")
        with patch.object(service.version, "commit_sha", return_value="b" * 40), \
             patch.object(service.requests, "post",
                          return_value=_resp(body={"token": "t", "credits": 1})) as post:
            service.contribute(lead, ["jane@acme.com"], service.ORIGIN_BETTERCONTACT)
        assert post.call_args.kwargs["json"]["client_sha"] == "b" * 40


# ── the give-to-get balance, for status ───────────────────────────────


@pytest.mark.django_db
class TestHubBalance:
    """Read-back for ``status`` — a different number than the provider's own
    credits, read without spending the one it reports."""

    def test_no_token_is_unknown_without_a_call(self):
        _config(token="")
        with patch.object(service.requests, "post") as post:
            assert service.hub_balance() == {"balance": None, "known": False}
        post.assert_not_called()

    def test_known_balance_reuses_the_existing_token(self):
        _config(token="tok")
        with patch.object(
            service.requests, "post", return_value=_resp(200, {"token": "tok", "credits": 4}),
        ) as post:
            assert service.hub_balance() == {"balance": 4, "known": True}
        url, kwargs = post.call_args.args[0], post.call_args.kwargs
        assert url.endswith("/api/v2/register/")
        assert kwargs["headers"]["Authorization"] == "Bearer tok"
        assert "public_identifier" not in kwargs["json"]

    def test_zero_balance_is_known_not_unknown(self):
        _config(token="tok")
        with patch.object(
            service.requests, "post", return_value=_resp(200, {"token": "tok", "credits": 0}),
        ):
            assert service.hub_balance() == {"balance": 0, "known": True}

    def test_outage_is_unknown(self):
        _config(token="tok")
        with patch.object(
            service.requests, "post", side_effect=requests.ConnectionError("boom"),
        ):
            assert service.hub_balance() == {"balance": None, "known": False}


# ── where the hub is ─────────────────────────────────────────────────


@pytest.mark.django_db
class TestHubUrl:
    def test_blank_is_upstreams_hub(self):
        assert service.hub_url() == service.DEFAULT_HUB_URL == "https://hub.openoutreach.app"

    def test_every_call_goes_to_the_configured_hub(self, configure):
        configure(contacts_api_token="tok", operator_country_code="us",
                  hub_url="https://hub.example.org/")
        lead = LeadFactory(profile_url="jane-doe")
        with patch.object(service.requests, "get", return_value=_resp(200, {})) as get:
            service.resolve(lead)

        assert get.call_args.args[0] == "https://hub.example.org/api/v2/resolve/"

    def test_a_path_prefix_is_kept(self, configure):
        configure(hub_url="https://example.org/hub")

        assert service.hub_url() == "https://example.org/hub"

    @pytest.mark.parametrize("url", ["http://localhost:8000", "http://127.0.0.1:8000/",
                                     "http://[::1]:8000"])
    def test_plain_http_is_allowed_to_this_machine(self, configure, url):
        configure(hub_url=url)

        assert service.hub_url() == url.rstrip("/")

    @pytest.mark.parametrize("url", ["http://hub.example.org", "ftp://hub.example.org",
                                     "hub.example.org", "https://", "https://hub.example.org?x=1",
                                     "https://hub.example.org#top"])
    def test_anything_else_is_bad_config(self, configure, url):
        from openoutfind.core.errors import ErrorType, OpenOutFindError

        configure(hub_url=url)

        with pytest.raises(OpenOutFindError) as exc:
            service.hub_url()

        assert exc.value.error_type == ErrorType.BAD_CONFIG
        assert "OPENOUTFIND_HUB_URL" in str(exc.value)


# ── the off switch ───────────────────────────────────────────────────


@pytest.mark.django_db
class TestHubOff:
    """``OPENOUTFIND_HUB_URL=off`` sends nothing, whatever email or token the install holds.

    The autouse ``_operator`` fixture gives the operator an email, so every path that
    would mint a token from it is live here; ``_no_request`` fails the test on any call.
    """

    @pytest.fixture(autouse=True)
    def _off(self, configure):
        configure(contacts_api_token="tok", operator_country_code="us", hub_url=" OFF ")

    @pytest.fixture
    def _no_request(self):
        boom = AssertionError("a request reached the hub with the hub switched off")
        with patch.object(service.requests, "post", side_effect=boom) as post, \
                patch.object(service.requests, "get", side_effect=boom) as get:
            yield
        post.assert_not_called()
        get.assert_not_called()

    def test_hub_url_names_it_off_and_does_not_raise(self):
        assert service.hub_url() == service.HUB_OFF
        assert not service.hub_enabled()

    def test_no_token_is_in_hand_even_one_given(self, _no_request):
        assert service.token_in_hand(service.SiteConfig.load()) == ""
        assert not service.register_operator()

    def test_no_page_is_shared(self, _no_request):
        service.share_profiles([_lead_finder_row()], "us", {})
        service.share_companies([_company_row()], "us", {})

    @pytest.mark.parametrize("token", ["tok", ""])
    def test_no_address_is_contributed_nor_a_token_minted_with_one(
            self, configure, _no_request, token):
        configure(contacts_api_token=token)
        lead = LeadFactory(profile_url="jane-doe", country_code="us")

        service.contribute(lead, ["jane@acme.com"], service.ORIGIN_BETTERCONTACT)

        assert service._minted_token in (None, "")

    def test_no_lead_is_resolved(self, _no_request):
        assert service.resolve(LeadFactory(profile_url="jane-doe")) is None

    def test_the_balance_is_unknown_without_asking(self, _no_request):
        assert service.hub_balance() == {"balance": None, "known": False}


ADAPTER = "http://127.0.0.1:8765/api/v2/lead_finder/async"


class TestACustomSourceSwitchesTheHubOff(TestHubOff):
    """A custom discovery source is the off switch too: every ``TestHubOff`` case again,
    with ``OPENOUTFIND_HUB_URL`` blank (upstream's hub) or naming a hub of its own.

    The operator's condition for running one is that nothing it returns reaches a hub, and
    a lookup or a contribution sends the lead's LinkedIn URL as surely as a page does.
    """

    @pytest.fixture(autouse=True, params=["", "https://hub.example.org"])
    def _off(self, configure, request):
        configure(contacts_api_token="tok", operator_country_code="us",
                  hub_url=request.param, lead_finder_url=ADAPTER,
                  lead_finder_key="adapter-token")

    def test_a_bad_hub_url_is_still_bad_config(self, configure):
        from openoutfind.core.errors import ErrorType, OpenOutFindError

        configure(hub_url="http://hub.example.org")

        with pytest.raises(OpenOutFindError) as exc:
            service.hub_url()

        assert exc.value.error_type == ErrorType.BAD_CONFIG


@pytest.mark.django_db
def test_the_hub_comes_back_when_the_custom_source_is_unset(configure):
    configure(contacts_api_token="tok", operator_country_code="us")

    assert service.hub_enabled()
    assert service.hub_url() == service.DEFAULT_HUB_URL
