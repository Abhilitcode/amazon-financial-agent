"""Supabase access-token authentication for the FastAPI API.

What this module does
    Every protected endpoint depends on get_verified_user(). It:
      1. reads the `Authorization: Bearer <access token>` header;
      2. asks the Supabase Auth library to VERIFY the token
         (SyncGoTrueClient.get_claims): signature and expiry;
      3. checks the claims the library does not check: issuer (iss),
         audience (aud), role, and that the subject (sub) is a user ID;
      4. returns a VerifiedUser whose user_id is the verified `sub`.

    The token payload is never trusted on its own: claims are only read
    from get_claims() after it has checked the signature (with Supabase's
    public signing keys, or by asking Supabase for legacy HS256 tokens).

Isolation rules
    * A new auth client (with its own HTTP client) is created for each
      request and closed afterwards. Nothing is shared between users.
    * The user ID comes ONLY from the verified token. Nothing in the
      request body can choose or change it.
    * Only the publishable key is used. load_supabase_config() refuses
      service-role / secret keys.

Errors
    * Missing, malformed, invalid, expired or wrongly issued token: 401
      with `WWW-Authenticate: Bearer`.
    * Supabase Auth unreachable (or answering with a server error): 503.
    * Supabase settings missing or invalid: a safe 500.

Secret handling
    Log lines contain only a short reason (for example "wrong_audience")
    or an error class name. Tokens and user IDs are never logged, and
    library error text is never returned to the caller.
"""

import logging
import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from supabase_auth import SyncGoTrueClient
from supabase_auth.errors import AuthApiError, AuthRetryableError

# Make the existing engine folder importable, as api/main.py does.
ENGINE_PATH = Path(__file__).resolve().parents[1] / "src" / "engine"
if str(ENGINE_PATH) not in sys.path:
    sys.path.insert(0, str(ENGINE_PATH))

from supabase_config import (  # noqa: E402
    SupabaseConfig,
    SupabaseConfigError,
    load_supabase_config,
)


logger = logging.getLogger("api_auth")


# Timeout for calls to Supabase Auth (public keys, or user check).
AUTH_REQUEST_TIMEOUT_SECONDS = 10.0

# The values Supabase puts in a signed-in user's access token.
EXPECTED_AUDIENCE = "authenticated"
EXPECTED_ROLE = "authenticated"

# Messages returned to API callers. They never include library error text.
MSG_INVALID_TOKEN = "Invalid or expired access token."
MSG_AUTH_UNAVAILABLE = (
    "The authentication service is temporarily unavailable. Please try again shortly."
)
MSG_CONFIG_ERROR = (
    "The server's authentication settings are missing or invalid. "
    "Please contact the administrator."
)


# --------------------------------------------------
# Results and errors
# --------------------------------------------------

@dataclass(frozen=True)
class VerifiedUser:
    """A caller whose access token Supabase has verified.

    repr=False on the token: printing this object never shows it.
    """

    user_id: str
    access_token: str = field(repr=False)
    config: SupabaseConfig   # its own repr already hides the key


class TokenVerificationError(Exception):
    """The token is not valid for this API (gives 401).

    `reason` is a short fixed word for the logs; it never contains the
    token or any claim value.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class AuthServiceUnavailableError(Exception):
    """Supabase Auth could not be reached or failed (gives 503)."""


# --------------------------------------------------
# Token verification
# --------------------------------------------------

def create_verifier_client(config: SupabaseConfig) -> SyncGoTrueClient:
    """Build a new auth client for verifying ONE request's token.

    Its own HTTP client: a timeout, and follow_redirects=False so the
    token is never sent to another address. No background refresh and no
    stored session.
    """
    return SyncGoTrueClient(
        url=f"{config.url}/auth/v1",
        headers={"apikey": config.publishable_key},
        auto_refresh_token=False,
        persist_session=False,
        http_client=httpx.Client(
            timeout=AUTH_REQUEST_TIMEOUT_SECONDS,
            follow_redirects=False,
        ),
    )


# Tests replace this with a fake. The application never changes it.
auth_client_factory: Callable[[SupabaseConfig], Any] = create_verifier_client


def verify_access_token(access_token: str, config: SupabaseConfig) -> VerifiedUser:
    """Verify a Supabase access token and return the verified user.

    Raises TokenVerificationError (401) or AuthServiceUnavailableError (503).
    """
    if not isinstance(access_token, str) or not access_token.strip():
        raise TokenVerificationError("missing_token")

    client = auth_client_factory(config)
    try:
        # Checks the signature and expiry. Raises if either is wrong.
        response = client.get_claims(access_token)

    except AuthRetryableError:
        raise AuthServiceUnavailableError() from None

    except AuthApiError as error:
        # 429 (rate limit) and 5xx are Supabase problems, not bad tokens.
        error_status = getattr(error, "status", None)
        if isinstance(error_status, int) and (error_status == 429 or error_status >= 500):
            raise AuthServiceUnavailableError() from None
        raise TokenVerificationError("rejected_by_supabase") from None

    except httpx.HTTPError:
        raise AuthServiceUnavailableError() from None

    except Exception:
        # Malformed token, bad signature, expired, unknown signing key...
        # `from None`: library messages are never passed on.
        raise TokenVerificationError("invalid_token") from None

    finally:
        try:
            client.close()
        except Exception:
            pass

    if not response:
        raise TokenVerificationError("invalid_token")

    claims = response.get("claims") or {}
    return VerifiedUser(
        user_id=_check_claims(claims, config),
        access_token=access_token,
        config=config,
    )


def _check_claims(claims: dict, config: SupabaseConfig) -> str:
    """Check iss, aud, role and sub. Return the user ID in standard form."""
    if claims.get("iss") != f"{config.url}/auth/v1":
        raise TokenVerificationError("wrong_issuer")

    audience = claims.get("aud")
    audiences = audience if isinstance(audience, list) else [audience]
    if EXPECTED_AUDIENCE not in audiences:
        raise TokenVerificationError("wrong_audience")

    if claims.get("role") != EXPECTED_ROLE:
        raise TokenVerificationError("wrong_role")

    subject = claims.get("sub")
    if not isinstance(subject, str):
        raise TokenVerificationError("invalid_subject")
    try:
        user_id = str(uuid.UUID(subject))
    except ValueError:
        raise TokenVerificationError("invalid_subject") from None
    # Only the standard written form (no braces, "urn:uuid:" etc.).
    if user_id != subject.lower():
        raise TokenVerificationError("invalid_subject")

    return user_id


# --------------------------------------------------
# FastAPI dependency
# --------------------------------------------------

# auto_error=False: we raise our own 401 (with WWW-Authenticate) instead of
# relying on the library's default, which has changed between versions.
_bearer_scheme = HTTPBearer(auto_error=False)


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=MSG_INVALID_TOKEN,
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_verified_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> VerifiedUser:
    """FastAPI dependency: the verified caller, or an HTTP error.

    A plain `def` (not async): FastAPI runs it in a worker thread, so the
    network call to Supabase does not block other requests.
    """
    if credentials is None:
        logger.info("api auth: request refused (reason=missing_or_malformed_header)")
        raise _unauthorized()

    try:
        config = load_supabase_config(secrets={})   # no Streamlit secrets here
    except SupabaseConfigError:
        logger.error("api auth: unavailable (configuration error)")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=MSG_CONFIG_ERROR,
        ) from None

    try:
        return verify_access_token(credentials.credentials, config)

    except TokenVerificationError as error:
        logger.info("api auth: token refused (reason=%s)", error.reason)
        raise _unauthorized() from None

    except AuthServiceUnavailableError:
        logger.warning("api auth: Supabase Auth unavailable")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=MSG_AUTH_UNAVAILABLE,
        ) from None
