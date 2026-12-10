# tests/test_settings.py
"""The settings a wheel ships must not open the Admin to anyone who finds it.

Read in a fresh interpreter: pytest-django turns ``DEBUG`` off on its own, which would hide
what the module itself does.
"""
import json
import os
import subprocess
import sys

import pytest

OLD_LITERAL = "openoutfind-local-dev-key-change-in-production"


def _settings(**env) -> dict:
    environ = {k: v for k, v in os.environ.items()
               if k not in ("OPENOUTFIND_SECRET_KEY", "OPENOUTFIND_DEBUG")}
    script = ("import json, openoutfind.settings as s; print(json.dumps("
              "{'key': s.SECRET_KEY, 'debug': s.DEBUG, 'hosts': s.ALLOWED_HOSTS}))")
    out = subprocess.run([sys.executable, "-c", script], env={**environ, **env},
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def test_no_key_is_shipped_and_each_process_mints_its_own():
    first, second = _settings(), _settings()
    assert OLD_LITERAL not in (first["key"], second["key"])
    assert first["key"] != second["key"]


def test_a_key_given_in_the_environment_is_used():
    assert _settings(OPENOUTFIND_SECRET_KEY="pinned")["key"] == "pinned"


@pytest.mark.parametrize("value,debug", [(None, False), ("0", False), ("1", True)])
def test_debug_is_off_unless_asked_for(value, debug):
    assert _settings(**({} if value is None else {"OPENOUTFIND_DEBUG": value}))["debug"] is debug


def test_only_local_hosts_are_served():
    assert set(_settings()["hosts"]) == {"localhost", "127.0.0.1", "[::1]"}
