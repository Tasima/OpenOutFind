# tests/enrichment/test_redirects.py
"""A provider's key never follows a redirect to another host.

Both keys ride in a custom header (``X-API-Key`` / ``x-api-key``), and requests strips only
``Authorization`` when a redirect changes host — so a followed 302 would hand the key to
whatever host it named. Two real local servers, on two host names, settle it: the first
answers 302 to the second, and the second records what it was sent.
"""
import http.server
import threading
from unittest.mock import MagicMock, patch

import pytest

from openoutfind.enrichment import apollo, bettercontact


class _Server:
    def __init__(self, handle):
        self.received = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _any(self):
                outer.received.append(dict(self.headers))
                handle(self)

            do_GET = do_POST = _any

            def log_message(self, *args):
                pass

        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


@pytest.fixture
def servers():
    def ok(request):
        request.send_response(200)
        request.send_header("Content-Type", "application/json")
        request.end_headers()
        request.wfile.write(b"{}")

    elsewhere = _Server(ok)

    def redirect(request):
        request.send_response(302)
        # Another host name — "localhost", not "127.0.0.1" — so requests sees a host change.
        request.send_header("Location", f"http://localhost:{elsewhere.port}/stolen")
        request.end_headers()

    origin = _Server(redirect)
    yield origin, elsewhere
    origin.close()
    elsewhere.close()


def test_bettercontact_refuses_a_redirect_and_the_key_stays_home(servers):
    origin, elsewhere = servers

    with patch.object(bettercontact, "_BUDGET", MagicMock()):
        with pytest.raises(bettercontact.BetterContactUnavailable, match="redirected"):
            bettercontact._request(bettercontact._session("bc-secret"), "GET",
                                   f"http://127.0.0.1:{origin.port}/api/v2/account-x")

    assert origin.received and origin.received[0].get("X-API-Key") == "bc-secret"
    assert elsewhere.received == []


def test_apollo_refuses_a_redirect_and_the_key_stays_home(servers, configure):
    origin, elsewhere = servers
    configure(apollo_api_key="ap-secret")

    with pytest.raises(apollo.ApolloUnavailable, match="redirected"):
        apollo._post(f"http://127.0.0.1:{origin.port}/api/v1/people/match", {})

    assert origin.received and origin.received[0].get("x-api-key") == "ap-secret"
    assert elsewhere.received == []


def test_a_providers_retry_after_is_held_to_two_minutes():
    for retry in (bettercontact._RETRY, apollo._RETRY):
        assert retry.retry_after_max == 120
