"""Tests for src/engine/supabase_config.py.

All keys below are FAKE values made up for testing. The tests pass plain
dictionaries instead of the real environment, so they never read the real
.env file or Streamlit secrets.
"""

import base64
import json

import pytest

from src.engine.supabase_config import (
    KEY_SETTING,
    URL_SETTING,
    SupabaseConfig,
    SupabaseConfigError,
    load_supabase_config,
)


VALID_URL = "https://fake-project-ref.supabase.co"
VALID_KEY = "sb_publishable_FAKE_TEST_KEY_0001"


def make_fake_jwt(claims):
    """Build a fake legacy-style JWT (header.payload.signature).

    The signature is junk: the config module only reads the role claim.
    """

    def encode(data):
        raw = json.dumps(data).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    header = encode({"alg": "HS256", "typ": "JWT"})
    payload = encode(claims)
    return f"{header}.{payload}.FAKE_SIGNATURE_NOT_REAL"


def load(env=None, secrets=None):
    """Load config from test dictionaries only (never the real env)."""
    return load_supabase_config(
        environ=env if env is not None else {},
        secrets=secrets if secrets is not None else {},
    )


# --------------------------------------------------
# Valid configuration
# --------------------------------------------------

def test_valid_publishable_key_and_url():
    config = load({URL_SETTING: VALID_URL, KEY_SETTING: VALID_KEY})

    assert isinstance(config, SupabaseConfig)
    assert config.url == VALID_URL
    assert config.publishable_key == VALID_KEY


def test_legacy_anon_jwt_key_is_accepted():
    anon_key = make_fake_jwt({"role": "anon", "iss": "supabase"})

    config = load({URL_SETTING: VALID_URL, KEY_SETTING: anon_key})

    assert config.publishable_key == anon_key


def test_values_are_trimmed_and_trailing_slash_removed():
    config = load({
        URL_SETTING: "  " + VALID_URL + "/  ",
        KEY_SETTING: "  " + VALID_KEY + "\n",
    })

    assert config.url == VALID_URL
    assert config.publishable_key == VALID_KEY


@pytest.mark.parametrize("local_url", [
    "http://localhost:54321",
    "http://127.0.0.1:54321",
])
def test_http_allowed_only_for_local_supabase(local_url):
    config = load({URL_SETTING: local_url, KEY_SETTING: VALID_KEY})

    assert config.url == local_url


def test_config_cannot_be_changed_after_loading():
    config = load({URL_SETTING: VALID_URL, KEY_SETTING: VALID_KEY})

    with pytest.raises(Exception):
        config.url = "https://other.supabase.co"


# --------------------------------------------------
# Missing settings
# --------------------------------------------------

def test_missing_url():
    with pytest.raises(SupabaseConfigError) as error:
        load({KEY_SETTING: VALID_KEY})

    assert URL_SETTING in str(error.value)
    assert KEY_SETTING not in str(error.value)


def test_missing_key():
    with pytest.raises(SupabaseConfigError) as error:
        load({URL_SETTING: VALID_URL})

    assert KEY_SETTING in str(error.value)
    assert URL_SETTING not in str(error.value)


def test_both_missing_are_reported_together():
    with pytest.raises(SupabaseConfigError) as error:
        load({})

    assert URL_SETTING in str(error.value)
    assert KEY_SETTING in str(error.value)


@pytest.mark.parametrize("blank", ["", "   ", "\n\t"])
def test_blank_values_count_as_missing(blank):
    with pytest.raises(SupabaseConfigError) as error:
        load({URL_SETTING: blank, KEY_SETTING: blank})

    assert URL_SETTING in str(error.value)
    assert KEY_SETTING in str(error.value)


def test_non_text_secret_counts_as_missing():
    # A TOML number or table in secrets.toml is not a usable string.
    with pytest.raises(SupabaseConfigError) as error:
        load(secrets={URL_SETTING: 12345, KEY_SETTING: {"nested": "x"}})

    assert URL_SETTING in str(error.value)
    assert KEY_SETTING in str(error.value)


# --------------------------------------------------
# Invalid URL
# --------------------------------------------------

@pytest.mark.parametrize("bad_url", [
    "fake-project-ref.supabase.co",           # no scheme
    "http://fake-project-ref.supabase.co",    # http on a public host
    "ftp://fake-project-ref.supabase.co",     # wrong scheme
    "https://",                               # no host
    "http://[invalid",                        # unparseable
])
def test_invalid_url_is_rejected(bad_url):
    with pytest.raises(SupabaseConfigError) as error:
        load({URL_SETTING: bad_url, KEY_SETTING: VALID_KEY})

    assert URL_SETTING in str(error.value)


# --------------------------------------------------
# Privileged and unrecognised keys
# --------------------------------------------------

@pytest.mark.parametrize("secret_key", [
    "sb_secret_FAKE_TEST_KEY_0001",
    "SB_SECRET_FAKE_TEST_KEY_0001",
])
def test_sb_secret_key_is_rejected(secret_key):
    with pytest.raises(SupabaseConfigError) as error:
        load({URL_SETTING: VALID_URL, KEY_SETTING: secret_key})

    assert "secret key" in str(error.value)


def test_legacy_service_role_jwt_is_rejected():
    service_key = make_fake_jwt({"role": "service_role", "iss": "supabase"})

    with pytest.raises(SupabaseConfigError) as error:
        load({URL_SETTING: VALID_URL, KEY_SETTING: service_key})

    assert "service_role" in str(error.value)


@pytest.mark.parametrize("bad_key", [
    "just-some-random-text",
    "sb_publishable_",                                   # prefix only
    "aaa.bbb.ccc",                                       # not real base64 JSON
    make_fake_jwt({"role": "authenticated"}),            # a user token, not a key
    make_fake_jwt({"iss": "supabase"}),                  # no role at all
    make_fake_jwt(["not", "a", "dict"]),                 # payload not an object
])
def test_unrecognised_key_is_rejected(bad_key):
    with pytest.raises(SupabaseConfigError) as error:
        load({URL_SETTING: VALID_URL, KEY_SETTING: bad_key})

    assert "not a recognised" in str(error.value)


# --------------------------------------------------
# Environment variables win over Streamlit secrets
# --------------------------------------------------

def test_environment_wins_over_secrets():
    config = load(
        env={URL_SETTING: VALID_URL, KEY_SETTING: VALID_KEY},
        secrets={
            URL_SETTING: "https://from-secrets.supabase.co",
            KEY_SETTING: "sb_publishable_FROM_SECRETS",
        },
    )

    assert config.url == VALID_URL
    assert config.publishable_key == VALID_KEY


def test_secrets_used_when_environment_missing():
    config = load(
        env={},
        secrets={URL_SETTING: VALID_URL, KEY_SETTING: VALID_KEY},
    )

    assert config.url == VALID_URL
    assert config.publishable_key == VALID_KEY


def test_each_setting_falls_back_separately():
    config = load(
        env={URL_SETTING: VALID_URL},
        secrets={KEY_SETTING: VALID_KEY},
    )

    assert config.url == VALID_URL
    assert config.publishable_key == VALID_KEY


def test_blank_environment_value_falls_back_to_secrets():
    config = load(
        env={URL_SETTING: "   ", KEY_SETTING: ""},
        secrets={URL_SETTING: VALID_URL, KEY_SETTING: VALID_KEY},
    )

    assert config.url == VALID_URL


def test_unsafe_environment_key_is_not_rescued_by_secrets():
    # Precedence is decided first, then the chosen value is validated.
    # A secret key in the environment must fail loudly, not be skipped.
    with pytest.raises(SupabaseConfigError):
        load(
            env={URL_SETTING: VALID_URL, KEY_SETTING: "sb_secret_FAKE_0001"},
            secrets={KEY_SETTING: VALID_KEY},
        )


class ExplodingStreamlitSecrets:
    """Stands in for st.secrets when secrets.toml is missing or broken.

    The error message quotes a fake secret, like a TOML parse error might.
    """

    def get(self, name):
        raise FileNotFoundError("secrets.toml line 2: sb_secret_LEAKED_VALUE")


def test_streamlit_secrets_used_when_secrets_argument_is_none(monkeypatch):
    # secrets=None is what the app uses: read the real st.secrets.
    import streamlit as st

    monkeypatch.setattr(
        st, "secrets", {URL_SETTING: VALID_URL, KEY_SETTING: VALID_KEY}
    )

    config = load_supabase_config(environ={}, secrets=None)

    assert config.url == VALID_URL
    assert config.publishable_key == VALID_KEY


def test_broken_streamlit_secrets_count_as_missing_without_leaking(monkeypatch):
    import streamlit as st

    monkeypatch.setattr(st, "secrets", ExplodingStreamlitSecrets())

    with pytest.raises(SupabaseConfigError) as error:
        load_supabase_config(environ={}, secrets=None)

    assert URL_SETTING in str(error.value)
    assert KEY_SETTING in str(error.value)
    assert "LEAKED_VALUE" not in str(error.value)
    assert error.value.__cause__ is None
    assert error.value.__context__ is None


# --------------------------------------------------
# No credential leakage
# --------------------------------------------------

LEAK_MARKER = "LEAKCHECK7f3a"

LEAKY_CASES = [
    pytest.param(
        {URL_SETTING: VALID_URL, KEY_SETTING: f"sb_secret_{LEAK_MARKER}"},
        id="sb_secret key",
    ),
    pytest.param(
        {URL_SETTING: VALID_URL,
         KEY_SETTING: make_fake_jwt({"role": "service_role", "ref": LEAK_MARKER})},
        id="service_role jwt",
    ),
    pytest.param(
        {URL_SETTING: VALID_URL, KEY_SETTING: f"unknown_{LEAK_MARKER}"},
        id="unrecognised key",
    ),
    pytest.param(
        {URL_SETTING: VALID_URL, KEY_SETTING: f"x.{LEAK_MARKER}.y"},
        id="broken jwt",
    ),
    pytest.param(
        {URL_SETTING: f"http://{LEAK_MARKER}.example.com", KEY_SETTING: VALID_KEY},
        id="bad url",
    ),
    pytest.param(
        {URL_SETTING: f"http://[{LEAK_MARKER}", KEY_SETTING: VALID_KEY},
        id="unparseable url",
    ),
    pytest.param(
        {URL_SETTING: VALID_URL},
        id="missing key",
    ),
]


@pytest.mark.parametrize("env", LEAKY_CASES)
def test_errors_never_contain_values(env):
    with pytest.raises(SupabaseConfigError) as error:
        load(env)

    exc = error.value
    values = [v for v in env.values() if v]

    for value in values + [LEAK_MARKER]:
        assert value not in str(exc)
        assert value not in repr(exc)

    # No hidden original error attached that could quote the value.
    assert exc.__cause__ is None
    assert exc.__context__ is None or exc.__suppress_context__


def test_printing_config_does_not_show_key():
    config = load({URL_SETTING: VALID_URL, KEY_SETTING: VALID_KEY})

    assert VALID_KEY not in repr(config)
    assert VALID_KEY not in str(config)
    assert VALID_URL in repr(config)


def test_module_writes_no_log_messages(caplog):
    with caplog.at_level("DEBUG"):
        load({URL_SETTING: VALID_URL, KEY_SETTING: VALID_KEY})

        with pytest.raises(SupabaseConfigError):
            load({URL_SETTING: VALID_URL, KEY_SETTING: "sb_secret_FAKE_0001"})

    assert caplog.records == []
