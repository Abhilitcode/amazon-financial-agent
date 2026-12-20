"""Supabase connection settings for the Streamlit app and the FastAPI API.

This module only READS and CHECKS configuration. It does not connect to
Supabase and does not need the Supabase library.

Settings (looked up in this order):
    1. Environment variables (including values loaded from the project's
       .env file).
    2. Streamlit secrets (.streamlit/secrets.toml), used only as a fallback
       for a setting that is missing from the environment.

    SUPABASE_URL              e.g. https://YOUR_PROJECT_REF.supabase.co
    SUPABASE_PUBLISHABLE_KEY  a publishable key (sb_publishable_...) or a
                              legacy "anon" key

Safety rules:
    * Privileged keys are refused: Supabase secret keys (sb_secret_...) and
      legacy JWT keys whose role is "service_role". Those keys bypass Row
      Level Security and must never be used by this application.
    * Error messages name the setting that is wrong, never its value.
    * This module never logs anything.

Usage:
    from supabase_config import load_supabase_config

    config = load_supabase_config()
    config.url
    config.publishable_key
"""

import base64
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from dotenv import load_dotenv


URL_SETTING = "SUPABASE_URL"
KEY_SETTING = "SUPABASE_PUBLISHABLE_KEY"

PUBLISHABLE_KEY_PREFIX = "sb_publishable_"
SECRET_KEY_PREFIX = "sb_secret_"

# http:// is accepted only for a Supabase instance running on this computer.
LOCAL_HOSTS = {"localhost", "127.0.0.1"}

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = PROJECT_ROOT / ".env"


class SupabaseConfigError(Exception):
    """Raised when the Supabase settings are missing, invalid or unsafe.

    The message names the setting but never contains its value.
    """


@dataclass(frozen=True)
class SupabaseConfig:
    """Validated Supabase settings.

    frozen=True   the values cannot be changed after they are checked.
    repr=False    printing or logging this object never shows the key.
    """

    url: str
    publishable_key: str = field(repr=False)


def load_supabase_config(
    environ: Mapping[str, str] | None = None,
    secrets: Mapping[str, Any] | None = None,
) -> SupabaseConfig:
    """Read, check and return the Supabase settings.

    environ:  where to read environment variables. Leave as None in the
              application: the project's .env file is loaded and os.environ
              is used. Tests pass a plain dictionary instead.
    secrets:  fallback values. Leave as None in the application: Streamlit
              secrets are used if they exist. Tests pass a plain dictionary;
              pass {} to switch the fallback off (for example in FastAPI).

    Raises SupabaseConfigError if a setting is missing, invalid or unsafe.
    """
    if environ is None:
        # override=False (the default): real environment variables, such as
        # those Docker Compose sets, win over values in the .env file.
        load_dotenv(ENV_FILE)
        environ = os.environ

    url = _read_setting(URL_SETTING, environ, secrets)
    key = _read_setting(KEY_SETTING, environ, secrets)

    missing = [
        name
        for name, value in ((URL_SETTING, url), (KEY_SETTING, key))
        if value is None
    ]
    if missing:
        raise SupabaseConfigError(
            "Supabase configuration is missing: "
            + ", ".join(missing)
            + ". Add it to the .env file (or Streamlit secrets)."
        )

    return SupabaseConfig(
        url=_validate_url(url),
        publishable_key=_validate_key(key),
    )


def _read_setting(
    name: str,
    environ: Mapping[str, str],
    secrets: Mapping[str, Any] | None,
) -> str | None:
    """Return the setting from the environment, else from the secrets.

    Blank values count as missing. Surrounding spaces are removed.
    """
    value = _clean(environ.get(name))
    if value is not None:
        return value

    if secrets is None:
        return _clean(_read_streamlit_secret(name))

    return _clean(secrets.get(name))


def _clean(value: Any) -> str | None:
    """Turn a raw value into a trimmed string, or None if it is unusable."""
    if not isinstance(value, str):
        return None

    value = value.strip()
    return value or None


def _read_streamlit_secret(name: str) -> Any:
    """Return one Streamlit secret, or None if it cannot be read.

    Any problem (Streamlit not installed, no secrets.toml, a broken
    secrets.toml) is treated as "not set". The original error is
    deliberately discarded because it could quote file contents.
    """
    try:
        import streamlit as st

        return st.secrets.get(name)
    except Exception:
        return None


def _validate_url(url: str) -> str:
    """Check that the URL looks like a Supabase project URL."""
    error = SupabaseConfigError(
        f"{URL_SETTING} is not a valid URL. It must start with https:// "
        "(http:// is allowed only for localhost)."
    )

    try:
        parsed = urlparse(url)
        host = parsed.hostname
    except ValueError:
        raise error from None

    if not host:
        raise error

    if parsed.scheme == "https":
        pass
    elif parsed.scheme == "http" and host in LOCAL_HOSTS:
        pass
    else:
        raise error

    # The Supabase client adds paths such as /auth/v1 itself.
    return url.rstrip("/")


def _validate_key(key: str) -> str:
    """Accept only a publishable key or a legacy anon key."""
    if key.lower().startswith(SECRET_KEY_PREFIX):
        raise SupabaseConfigError(
            f"{KEY_SETTING} contains a Supabase secret key "
            f"({SECRET_KEY_PREFIX}...). Secret keys bypass Row Level "
            "Security and must never be used by this app. "
            "Use the publishable key instead."
        )

    if key.startswith(PUBLISHABLE_KEY_PREFIX) and len(key) > len(
        PUBLISHABLE_KEY_PREFIX
    ):
        return key

    role = _legacy_jwt_role(key)

    if role == "service_role":
        raise SupabaseConfigError(
            f"{KEY_SETTING} contains a legacy service_role key. "
            "That key bypasses Row Level Security and must never be used "
            "by this app. Use the publishable (or legacy anon) key instead."
        )

    if role == "anon":
        return key

    raise SupabaseConfigError(
        f"{KEY_SETTING} is not a recognised Supabase publishable key. "
        f"Expected a key starting with {PUBLISHABLE_KEY_PREFIX} "
        "or a legacy anon key."
    )


def _legacy_jwt_role(key: str) -> str | None:
    """Return the "role" claim of a legacy JWT key, or None.

    A JWT has three parts separated by dots: header.payload.signature.
    The payload is base64url-encoded JSON. We only READ the role to refuse
    dangerous keys; this is not a security check of the token's signature
    (Supabase does that), and the key is our own configuration, not user
    input.
    """
    parts = key.split(".")
    if len(parts) != 3:
        return None

    payload = parts[1]
    padding = "=" * (-len(payload) % 4)

    try:
        claims = json.loads(base64.urlsafe_b64decode(payload + padding))
    except ValueError:
        # Covers bad base64, bad UTF-8 and bad JSON.
        return None

    if not isinstance(claims, dict):
        return None

    role = claims.get("role")
    return role if isinstance(role, str) else None
