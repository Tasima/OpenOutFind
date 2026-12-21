# tests/enrichment/test_bettercontact.py
"""BetterContact slice — mock at the HTTP boundary (`bettercontact._session`).

The paid finder is a two-leg async handshake: ``submit`` fires a job and returns
its ``request_id``; ``poll_once`` checks that job exactly once and reports
running / hit / miss. A missing key or an unreachable service raises
BetterContactUnavailable rather than a bare error.
"""
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from openoutfind.core.errors import ErrorType
from openoutfind.discovery import LEAD_FINDER_URL
from openoutfind.enrichment import bettercontact
from openoutfind.enrichment.bettercontact import (
    BetterContactQuery,
    BetterContactUnavailable,
)

QUERY = BetterContactQuery(linkedin_url="https://www.linkedin.com/in/alice/")
# A custom discovery source: the local adapter's submit URL.
ADAPTER = "http://127.0.0.1:8765/api/v2/lead_finder/async"


@pytest.fixture
def keyed(db, configure):
    return configure(bettercontact_api_key="secret")


@pytest.fixture
def unkeyed(db, configure):
    return configure(bettercontact_api_key="")


def _response(body, error=None, status_code=200, headers=None):
    resp = MagicMock()
    resp.json.return_value = body
    resp.raise_for_status.side_effect = error
    resp.status_code = status_code
    resp.headers = headers or {}
    return resp


def _fake_session(post=None, get=None):
    """A requests.Session stand-in usable as a context manager.

    Every call now goes through ``session.request(method, url, …)`` — the one place
    the status refusals are typed — so the fake dispatches by method and the tests
    keep mocking the same boundary they always did.
    """
    session = MagicMock()
    session.__enter__.return_value = session
    session.post = post or MagicMock()
    session.get = get or MagicMock()

    def request(method, url, **kwargs):
        handler = session.post if method.upper() == "POST" else session.get
        return handler(url, **kwargs)

    session.request = MagicMock(side_effect=request)
    return session


def _patch_session(post=None, get=None):
    return patch.object(bettercontact, "_session", return_value=_fake_session(post, get))


def _terminal(email, status):
    return _response({
        "status": "terminated",
        "data": [{"contact_email_address": email, "contact_email_address_status": status}],
    })


# ── bettercontact.submit ──────────────────────────────────────────────

class TestSubmit:
    def test_returns_request_id(self, keyed):
        post = MagicMock(return_value=_response({"id": "req1"}))
        with _patch_session(post):
            assert bettercontact.submit(QUERY) == "req1"

    def test_no_key_is_unavailable(self, unkeyed):
        post = MagicMock()
        with _patch_session(post), pytest.raises(BetterContactUnavailable):
            bettercontact.submit(QUERY)
        post.assert_not_called()

    def test_missing_request_id_is_unavailable(self, keyed):
        post = MagicMock(return_value=_response({}))  # no "id"/"request_id"
        with _patch_session(post), pytest.raises(BetterContactUnavailable):
            bettercontact.submit(QUERY)

    def test_http_error_is_unavailable(self, keyed):
        post = MagicMock(return_value=_response({}, error=requests.HTTPError("403")))
        with _patch_session(post), pytest.raises(BetterContactUnavailable):
            bettercontact.submit(QUERY)

    def test_network_error_is_unavailable(self, keyed):
        post = MagicMock(side_effect=requests.ConnectionError("boom"))
        with _patch_session(post), pytest.raises(BetterContactUnavailable):
            bettercontact.submit(QUERY)


# ── a 4xx is an answer, a 5xx an outage ───────────────────────────────

class TestAnswersAndOutages:
    @pytest.mark.parametrize("status", [400, 422])
    def test_a_4xx_is_rejected_with_the_providers_reason(self, keyed, status):
        resp = _response({}, status_code=status)
        resp.text = '{"error":   "lead_location\n is invalid"}'
        with _patch_session(MagicMock(return_value=resp)), \
                pytest.raises(BetterContactUnavailable) as exc:
            bettercontact.submit(QUERY)

        assert exc.value.error_type == ErrorType.PROVIDER_REJECTED
        assert f"HTTP {status}" in str(exc.value)
        assert '{"error": "lead_location is invalid"}' in str(exc.value)

    def test_a_404_on_a_submit_is_rejected(self, keyed):
        """Only a *poll* 404 is read against the balance; a submit the provider answers
        with a 404 is still a refusal of the request."""
        resp = _response({}, status_code=404)
        resp.text = "not found"
        with _patch_session(MagicMock(return_value=resp)), \
                pytest.raises(BetterContactUnavailable) as exc:
            bettercontact.search_and_poll("secret", "https://example.test/lf", {}, 0)

        assert exc.value.error_type == ErrorType.PROVIDER_REJECTED
        assert exc.value.status == 404

    @staticmethod
    def _poll_404_then_account(account):
        """A submit that is accepted, a poll that 404s, then ``account`` for the balance."""
        post = MagicMock(return_value=_response({"request_id": "r1"}))
        missing = _response({}, status_code=404)
        missing.text = "not found"

        def get(url, **kwargs):
            if url == bettercontact._ACCOUNT_URL:
                return account
            return missing

        return post, MagicMock(side_effect=get)

    @pytest.mark.parametrize("left", ["0.05", "0", "0.0"])
    def test_a_poll_404_with_no_balance_is_out_of_credits(self, keyed, left):
        """A search dropped mid-poll because the wallet could not pay for its rows ends
        the run — it must not kill the search and every superset of it for good."""
        post, get = self._poll_404_then_account(_response({"credits_left": left}))
        with _patch_session(post, get), pytest.raises(BetterContactUnavailable) as exc:
            bettercontact.search_and_poll("secret", LEAD_FINDER_URL, {}, 0)

        assert exc.value.error_type == ErrorType.PROVIDER_OUT_OF_CREDITS

    def test_a_poll_404_with_a_balance_is_an_outage(self, keyed):
        """With credits left it says nothing about the search: no trace, no dead search."""
        post, get = self._poll_404_then_account(_response({"credits_left": "12.0"}))
        with _patch_session(post, get), pytest.raises(BetterContactUnavailable) as exc:
            bettercontact.search_and_poll("secret", LEAD_FINDER_URL, {}, 0)

        assert exc.value.error_type == ErrorType.PROVIDER_UNAVAILABLE
        assert "12 credits left" in str(exc.value)

    def test_a_poll_404_with_an_unreadable_balance_is_an_outage(self, keyed):
        post, get = self._poll_404_then_account(_response({}, status_code=500,
                                                          error=requests.HTTPError("500")))
        with _patch_session(post, get), pytest.raises(BetterContactUnavailable) as exc:
            bettercontact.search_and_poll("secret", LEAD_FINDER_URL, {}, 0)

        assert exc.value.error_type == ErrorType.PROVIDER_UNAVAILABLE

    def test_a_poll_404_reading_a_402_is_out_of_credits(self, keyed):
        post, get = self._poll_404_then_account(_response({}, status_code=402))
        with _patch_session(post, get), pytest.raises(BetterContactUnavailable) as exc:
            bettercontact.search_and_poll("secret", LEAD_FINDER_URL, {}, 0)

        assert exc.value.error_type == ErrorType.PROVIDER_OUT_OF_CREDITS

    def test_a_custom_sources_poll_404_is_an_outage_and_reads_no_balance(self, keyed):
        """A custom source's key must never reach BetterContact, so its dropped search is
        not read against BetterContact's balance: it is an outage, and ``GET /account`` is
        never sent — even when that balance would have said the wallet is empty."""
        post, get = self._poll_404_then_account(_response({"credits_left": "0"}))
        adapter = "http://127.0.0.1:8765/api/v2/lead_finder/async"
        with _patch_session(post, get), pytest.raises(BetterContactUnavailable) as exc:
            bettercontact.search_and_poll("adapter-token", adapter, {}, 0)

        assert exc.value.error_type == ErrorType.PROVIDER_UNAVAILABLE
        assert exc.value.status is None
        read = [call.args[0] for call in get.call_args_list]
        assert read == [f"{adapter}/r1"]
        assert bettercontact._ACCOUNT_URL not in read

    def test_a_long_reason_is_cut_short(self, keyed):
        resp = _response({}, status_code=422)
        resp.text = "x" * 5000
        with _patch_session(MagicMock(return_value=resp)), \
                pytest.raises(BetterContactUnavailable) as exc:
            bettercontact.submit(QUERY)

        assert len(str(exc.value)) < 400

    def test_a_search_the_provider_refuses_is_rejected(self, keyed):
        resp = _response({}, status_code=422)
        resp.text = "bad filter"
        with _patch_session(MagicMock(return_value=resp)), \
                pytest.raises(BetterContactUnavailable) as exc:
            bettercontact.search_and_poll("secret", "https://example.test/lf", {}, 0)

        assert exc.value.error_type == ErrorType.PROVIDER_REJECTED

    def test_a_spent_quota_is_out_of_credits_not_a_refused_request(self, keyed):
        """The provider's own words, measured 2026-12-15: it is the wallet, not the search,
        so the run ends rather than the store losing every search it holds."""
        resp = _response({}, status_code=422)
        resp.text = ('{"success":false,"message":"You are out of free lead finder requests. '
                     'Please upgrade your plan to continue using this feature."}')
        with _patch_session(MagicMock(return_value=resp)), \
                pytest.raises(BetterContactUnavailable) as exc:
            bettercontact.search_and_poll("secret", "https://example.test/lf", {}, 0)

        assert exc.value.error_type == ErrorType.PROVIDER_OUT_OF_CREDITS
        assert "upgrade your plan" in str(exc.value)

    def test_a_5xx_is_still_an_outage(self, keyed):
        resp = _response({}, status_code=500, error=requests.HTTPError("500"))
        with _patch_session(MagicMock(return_value=resp)), \
                pytest.raises(BetterContactUnavailable) as exc:
            bettercontact.submit(QUERY)

        assert exc.value.error_type == ErrorType.PROVIDER_UNAVAILABLE


# ── bettercontact.poll_once ───────────────────────────────────────────

class TestPollOnce:
    def test_running(self, keyed):
        get = MagicMock(return_value=_response({"status": "in progress"}))
        with _patch_session(get=get):
            outcome = bettercontact.poll_once("req1")
        assert outcome.running and not outcome.hit and not outcome.miss
        get.assert_called_once()  # a single poll, no retry loop

    def test_hit(self, keyed):
        get = MagicMock(return_value=_terminal("alice@acme.com", "valid"))
        with _patch_session(get=get):
            outcome = bettercontact.poll_once("req1")
        assert outcome.hit and outcome.email == "alice@acme.com"

    def test_a_hit_carries_the_identity_the_waterfall_resolved(self, keyed):
        """The provider derives the contact from the URL and echoes back who it is.

        Same call, same credit — so first/last name come from the provider and nothing
        in this codebase ever splits a full name into parts.
        """
        get = MagicMock(return_value=_response({
            "status": "terminated",
            "data": [{
                "contact_email_address": "elon@tesla.com",
                "contact_email_address_status": "deliverable",
                "contact_first_name": "Elon",
                "contact_last_name": "Musk",
            }],
        }))
        with _patch_session(get=get):
            outcome = bettercontact.poll_once("req1")

        assert outcome.hit
        assert (outcome.first_name, outcome.last_name) == ("Elon", "Musk")

    def test_a_hit_without_name_fields_is_still_a_hit(self, keyed):
        get = MagicMock(return_value=_terminal("alice@acme.com", "valid"))
        with _patch_session(get=get):
            outcome = bettercontact.poll_once("req1")

        assert outcome.hit
        assert outcome.first_name is None and outcome.last_name is None

    def test_terminal_no_usable_email_is_miss(self, keyed):
        get = MagicMock(return_value=_terminal(None, "not_found"))
        with _patch_session(get=get):
            outcome = bettercontact.poll_once("req1")
        assert outcome.miss and not outcome.hit

    def test_no_key_is_unavailable(self, unkeyed):
        get = MagicMock()
        with _patch_session(get=get), pytest.raises(BetterContactUnavailable):
            bettercontact.poll_once("req1")
        get.assert_not_called()

    def test_transport_error_is_unavailable(self, keyed):
        get = MagicMock(return_value=_response({}, error=requests.HTTPError("500")))
        with _patch_session(get=get), pytest.raises(BetterContactUnavailable):
            bettercontact.poll_once("req1")


# ── bettercontact.search_and_poll ─────────────────────────────────────

class TestSearchAndPoll:
    def test_the_first_poll_waits_the_ready_time_and_the_rest_one_second(self):
        get = MagicMock(side_effect=[_response({"status": "not_started"}),
                                     _response({"status": "terminated", "leads": [1]})])
        post = MagicMock(return_value=_response({"request_id": "r1"}))
        with _patch_session(post=post, get=get), \
                patch.object(bettercontact.time, "sleep") as sleep:
            body, ready = bettercontact.search_and_poll("k", "https://lf", {}, first_poll_s=1.7)

        assert body["leads"] == [1]
        assert [c.args[0] for c in sleep.call_args_list] == [1.7, 1]
        assert ready >= 0

    def test_a_transport_failure_is_unavailable(self):
        post = MagicMock(return_value=_response({}, error=requests.HTTPError("500")))
        with _patch_session(post=post), pytest.raises(BetterContactUnavailable):
            bettercontact.search_and_poll("k", "https://lf", {}, first_poll_s=0)


class TestRequestBudget:
    def _budget(self, limit=2):
        clock = {"now": 0.0}

        def sleep(seconds):
            clock["now"] += seconds

        budget = bettercontact.RequestBudget(limit, 60.0, clock=lambda: clock["now"],
                                             sleep=sleep)
        return budget, clock

    def test_requests_within_the_limit_never_wait(self):
        budget, clock = self._budget()
        budget.take()
        budget.take()
        assert clock["now"] == 0.0

    def test_one_over_the_limit_waits_for_the_oldest_to_leave_the_window(self):
        budget, clock = self._budget()
        budget.take()
        clock["now"] = 10.0
        budget.take()
        budget.take()
        assert clock["now"] == pytest.approx(60.0)

    def test_every_request_to_bettercontact_but_the_account_read_takes_a_place(self):
        session = _fake_session(get=MagicMock(return_value=_response({})))
        with patch.object(bettercontact._BUDGET, "take") as take:
            bettercontact._request(session, "GET", bettercontact._ACCOUNT_URL)
            bettercontact._request(session, "GET", f"{LEAD_FINDER_URL}/r1")
            bettercontact._request(session, "GET", f"{bettercontact._ENRICH_URL}/r1")
        assert take.call_count == 2

    def test_a_custom_sources_search_takes_no_place(self):
        """The budget is a share of BetterContact's rate limit; a local adapter is not
        BetterContact, so its submit and polls go at the poll's own pace."""
        get = MagicMock(side_effect=[_response({"status": "not_started"}),
                                     _response({"status": "terminated", "leads": [1]})])
        post = MagicMock(return_value=_response({"request_id": "r1"}))
        with _patch_session(post=post, get=get), patch.object(bettercontact.time, "sleep"), \
                patch.object(bettercontact._BUDGET, "take") as take:
            body, _ = bettercontact.search_and_poll("adapter-token", ADAPTER, {}, first_poll_s=0)

        assert body["leads"] == [1]
        assert post.call_count == 1 and get.call_count == 2
        take.assert_not_called()

    def test_lead_finders_search_still_takes_a_place_per_request(self):
        get = MagicMock(side_effect=[_response({"status": "not_started"}),
                                     _response({"status": "terminated", "leads": [1]})])
        post = MagicMock(return_value=_response({"request_id": "r1"}))
        with _patch_session(post=post, get=get), patch.object(bettercontact.time, "sleep"), \
                patch.object(bettercontact._BUDGET, "take") as take:
            bettercontact.search_and_poll("secret", LEAD_FINDER_URL, {}, first_poll_s=0)

        assert take.call_count == 3

    @pytest.mark.parametrize("url,counted", [
        (LEAD_FINDER_URL, True),
        (f"{LEAD_FINDER_URL}/r1", True),
        ("https://APP.BetterContact.rocks/api/v2/async", True),
        # A custom URL on BetterContact's own domain is still BetterContact's limit.
        ("https://bettercontact.rocks/api/v2/lead_finder/async", True),
        ("https://api.bettercontact.rocks/v3/lead_finder/async/r1", True),
        ("https://app.bettercontact.rocks/api/v2/account", False),
        ("http://127.0.0.1:8765/api/v2/lead_finder/async", False),
        ("http://localhost:8765/api/v2/lead_finder/async/r1", False),
        ("https://adapter.example.org/api/v2/lead_finder/async", False),
        # Lookalikes are not BetterContact.
        ("https://bettercontact.rocks.example.org/api", False),
        ("https://notbettercontact.rocks/api", False),
    ])
    def test_only_bettercontacts_domain_is_counted(self, url, counted):
        assert bettercontact._budgeted(url) is counted


# ── a refusal names who answered ──────────────────────────────────────

ADAPTER_NAME = "the custom discovery source (127.0.0.1)"


def _refusal(status_code, text=""):
    resp = _response({}, status_code=status_code)
    resp.text = text
    return resp


class TestWhoAnswered:
    """A custom source's refusal names that source, so it does not send the operator to a
    BetterContact key or wallet nobody asked; BetterContact's own still name BetterContact.
    The ``ErrorType`` is the contract and is the same either way."""

    REFUSALS = [
        (_refusal(401), ErrorType.PROVIDER_AUTH, "rejected the API key (401)"),
        (_refusal(402), ErrorType.PROVIDER_OUT_OF_CREDITS, "says the credits are exhausted (402)"),
        (_refusal(422, "You are out of free lead finder requests"),
         ErrorType.PROVIDER_OUT_OF_CREDITS, "says the quota is used up (HTTP 422)"),
        (_refusal(422, "bad filter"), ErrorType.PROVIDER_REJECTED,
         "refused the request (HTTP 422): bad filter"),
        (_refusal(302), ErrorType.PROVIDER_UNAVAILABLE, "redirected the call (HTTP 302)"),
    ]

    @pytest.mark.parametrize("url,who", [
        (f"{ADAPTER}/r1", ADAPTER_NAME),
        (f"{LEAD_FINDER_URL}/r1", "BetterContact"),
    ], ids=["custom-source", "lead-finder"])
    @pytest.mark.parametrize("resp,error_type,says", REFUSALS,
                             ids=["401", "402", "quota-422", "rejected-422", "302"])
    def test_each_refusal_names_who_gave_it(self, url, who, resp, error_type, says):
        session = _fake_session(get=MagicMock(return_value=resp))
        with pytest.raises(BetterContactUnavailable) as exc:
            bettercontact._request(session, "GET", url)

        assert str(exc.value).startswith(f"{who} {says}")
        assert exc.value.error_type == error_type

    def test_a_custom_source_rate_limiting_through_the_backoff_is_named(self):
        get = MagicMock(side_effect=requests.exceptions.RetryError("429s"))
        with pytest.raises(BetterContactUnavailable) as exc:
            bettercontact._request(_fake_session(get=get), "GET", f"{ADAPTER}/r1")

        assert str(exc.value).startswith(f"{ADAPTER_NAME} rate-limited this client")
        assert exc.value.error_type == ErrorType.PROVIDER_RATE_LIMITED

    @pytest.mark.parametrize("post,says", [
        (MagicMock(return_value=_response({})), "returned no request id"),
        (MagicMock(side_effect=requests.ConnectionError("refused")), "unreachable: refused"),
    ], ids=["no-request-id", "connection-refused"])
    def test_a_custom_sources_search_failures_name_it(self, post, says):
        with _patch_session(post=post), pytest.raises(BetterContactUnavailable) as exc:
            bettercontact.search_and_poll("adapter-token", ADAPTER, {}, first_poll_s=0)

        assert str(exc.value) == f"{ADAPTER_NAME} {says}"
        assert "BetterContact" not in str(exc.value)

    @pytest.mark.parametrize("url,who", [
        (LEAD_FINDER_URL, "BetterContact"),
        ("https://api.bettercontact.rocks/v3/lead_finder/async", "BetterContact"),
        (ADAPTER, ADAPTER_NAME),
        ("https://adapter.example.org:8443/api/v2/lead_finder/async",
         "the custom discovery source (adapter.example.org)"),
        # The host alone: credentials in the URL never reach a message.
        ("https://user:secret@adapter.example.org/lf",
         "the custom discovery source (adapter.example.org)"),
    ])
    def test_the_name_is_bettercontact_on_its_domain_and_the_host_elsewhere(self, url, who):
        assert bettercontact._provider_for(url) == who


# ── the provider's refusals are three different things ────────────────

class TestRefusals:
    @pytest.mark.parametrize("status_code,expected", [
        (401, ErrorType.PROVIDER_AUTH),
        (402, ErrorType.PROVIDER_OUT_OF_CREDITS),
    ])
    def test_each_refusal_carries_its_own_type(self, keyed, status_code, expected):
        get = MagicMock(return_value=_response({}, status_code=status_code))
        with _patch_session(get=get), pytest.raises(BetterContactUnavailable) as exc:
            bettercontact.credit_balance()

        assert exc.value.error_type == expected

    def test_an_exhausted_429_backoff_is_reported_as_rate_limited(self, keyed):
        get = MagicMock(side_effect=requests.exceptions.RetryError("too many 429s"))
        with _patch_session(get=get), pytest.raises(BetterContactUnavailable) as exc:
            bettercontact.credit_balance()

        assert exc.value.error_type == ErrorType.PROVIDER_RATE_LIMITED

    def test_the_session_backs_off_on_429_and_only_on_429(self):
        """Their docs warn that a client which keeps firing can get the account blocked;
        retrying a 401 or a 402 would just be noise — those are final answers."""
        retry = bettercontact._session("k").get_adapter("https://x").max_retries

        assert retry.status_forcelist == (429,)
        assert retry.total == bettercontact._RATE_LIMIT_ATTEMPTS
        assert retry.backoff_factor >= 5          # seconds, doubling
        assert retry.respect_retry_after_header   # the provider's own number wins


# ── bettercontact.credit_balance ──────────────────────────────────────

class TestCreditBalance:
    @pytest.mark.parametrize("sent,expected", [
        ("520.0", 520.0),  # what the provider really returns — a string holding a float
        (520, 520.0),
        ("0", 0.0),        # an empty wallet is a balance, not a failure to read one
        ("519.7", 519.7),  # kept: discovery charges 0.1 a lead, so fractions are spending
        ("0.3", 0.3),
    ])
    def test_the_balance_is_read_however_the_provider_spells_it(self, keyed, sent, expected):
        """`isinstance(credits, int)` rejected `'520.0'`, so the balance was never readable
        and the run's `add_credits` ask could never fire."""
        get = MagicMock(return_value=_response({"credits_left": sent}))
        with _patch_session(get=get):
            assert bettercontact.credit_balance() == expected

    @pytest.mark.parametrize("body", [
        {}, {"credits_left": None}, {"credits_left": "many"}, {"credits_left": "-5"},
    ])
    def test_an_unreadable_balance_is_still_an_error(self, keyed, body):
        get = MagicMock(return_value=_response(body))
        with _patch_session(get=get), pytest.raises(BetterContactUnavailable):
            bettercontact.credit_balance()


# ── bettercontact.is_configured ───────────────────────────────────────

class TestIsConfigured:
    def test_false_when_key_blank(self, unkeyed):
        assert bettercontact.is_configured() is False

    def test_true_when_key_set(self, keyed):
        assert bettercontact.is_configured() is True


class TestSignupUrl:
    """Attribution is won at signup and cannot be repaired afterwards, so the
    parameter is guarded rather than trusted to whoever writes the next call site.
    """

    def test_survives_a_terminal_that_linkifies_only_part_of_a_url(self):
        """No query string: a terminal that stops at the `?` would otherwise hand the
        reader a bare domain, and an unattributed signup cannot be repaired.
        """
        assert "?" not in bettercontact.SIGNUP_URL
        assert bettercontact.SIGNUP_URL.startswith("https://openoutreach.app/go/")

    def test_nothing_we_ship_writes_the_signup_url_without_it(self):
        """The one path to an account is the constant. A bare literal — in code or in
        the docs a reader follows — is an unattributed signup waiting to happen.
        """
        package = Path(bettercontact.__file__).parent.parent
        root = package.parent
        prose = [path for path in (root / "README.md", *root.glob("docs/**/*.md")) if path.exists()]
        offenders = [
            path.relative_to(root)
            for path in (*package.rglob("*.py"), *prose)
            for line in path.read_text(encoding="utf-8").splitlines()
            # `://bettercontact.rocks` is the signup host as a URL — it does not match
            # the API host (`app.bettercontact.rocks`) or a prose mention of the name.
            if "://bettercontact.rocks" in line and "fpr=openoutreach" not in line
        ]
        assert not offenders, f"signup URL without the affiliate parameter: {offenders}"
