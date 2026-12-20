"""Supabase email-and-password authentication for the Streamlit app.

What this module does
    * sign up, log in and log out with Supabase Auth;
    * keeps the signed-in user's session on the SERVER, inside the current
      browser session's st.session_state (the browser never receives the
      tokens);
    * refreshes the access token shortly before it expires;
    * provides require_login() for pages to call before showing anything.

Isolation rules
    * Each browser session gets its OWN Supabase auth client, stored in
      st.session_state. Clients are never cached with st.cache_resource,
      because that cache is shared by every visitor.
    * The user ID always comes from the session Supabase returned after
      checking the password. Nothing typed by the user, sent by the browser
      or produced by the AI model is used as the user ID.

Secret handling
    * Passwords are passed straight to Supabase and are never stored.
    * Tokens are stored only in st.session_state and are hidden when the
      stored session object is printed.
    * Nothing secret is logged. Log lines contain only an event name and,
      on failure, Supabase's short error code (for example
      "invalid_credentials").
    * Messages shown to users are written here; raw library error text is
      never shown, because it could contain request details.
"""

import logging
import sys
import time
from collections.abc import Callable, MutableMapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import streamlit as st
from supabase_auth import SyncGoTrueClient

from supabase_auth.errors import (
    AuthApiError,
    AuthError,
    AuthRetryableError,
    AuthWeakPasswordError,
)

# Make the existing engine folder importable, as app.py does.
ENGINE_PATH = Path(__file__).resolve().parent / "src" / "engine"
if str(ENGINE_PATH) not in sys.path:
    sys.path.insert(0, str(ENGINE_PATH))

from supabase_config import SupabaseConfigError, load_supabase_config  # noqa: E402
from supabase_repository import (  # noqa: E402
    RepositoryAuthError,
    RepositoryError,
    SupabaseRepository,
)


logger = logging.getLogger("streamlit_auth")

# The httpx library (used by the Supabase auth client and SupabaseRepository)
# logs every request URL at INFO level. Database URLs contain the user's ID
# (user_id=eq.<id>), so only its warnings are kept. Same as api/main.py.
logging.getLogger("httpx").setLevel(logging.WARNING)


# Keys used in st.session_state.
SESSION_KEY = "_auth_session"
CLIENT_KEY = "_auth_client"
NOTICE_KEY = "_auth_notice"

# Refresh the access token when it has less than this many seconds left.
REFRESH_MARGIN_SECONDS = 60

# Messages shown to users. They never include library error text.
MSG_INVALID_LOGIN = "Invalid email or password."
MSG_EMAIL_NOT_CONFIRMED = (
    "Please confirm your email address first. "
    "Check your inbox for the confirmation link."
)
MSG_CHECK_EMAIL = (
    "Check your email for a confirmation link. "
    "After confirming, come back and log in."
)
MSG_SIGNED_UP_AND_IN = "Your account was created and you are now logged in."
MSG_MISSING_FIELDS = "Please enter both an email address and a password."
MSG_INVALID_EMAIL = "Please enter a valid email address."
# Must match "Minimum password length" in the Supabase Auth settings (8).
MIN_PASSWORD_LENGTH = 8
MSG_PASSWORD_TOO_SHORT = (
    f"Password must be at least {MIN_PASSWORD_LENGTH} characters long."
)
MSG_WEAK_PASSWORD = (
    "That password does not meet the password requirements. "
    "Please choose a longer or stronger password."
)
MSG_ACCOUNT_EXISTS = (
    "An account may already exist for this email address. "
    "Please try logging in instead."
)
MSG_SIGNUP_DISABLED = "New sign-ups are currently disabled."
MSG_RATE_LIMITED = "Too many attempts. Please wait a few minutes and try again."
MSG_SERVICE_UNAVAILABLE = (
    "The sign-in service could not be reached. Please try again shortly."
)
MSG_LOGIN_FAILED = "Login failed. Please try again."
MSG_SIGNUP_FAILED = "Sign-up failed. Please try again."
MSG_SESSION_EXPIRED = "Your session has expired. Please log in again."
MSG_LOGGED_OUT = "You have been logged out."
MSG_CONFIG_ERROR = (
    "Login is not available because the authentication settings are "
    "missing or invalid. Please contact the administrator."
)

# Supabase error codes (see supabase_auth/errors.py) mapped to messages.
LOGIN_ERROR_MESSAGES = {
    "invalid_credentials": MSG_INVALID_LOGIN,
    "email_not_confirmed": MSG_EMAIL_NOT_CONFIRMED,
    "over_request_rate_limit": MSG_RATE_LIMITED,
}
SIGNUP_ERROR_MESSAGES = {
    "email_address_invalid": MSG_INVALID_EMAIL,
    "validation_failed": MSG_INVALID_EMAIL,
    "weak_password": MSG_WEAK_PASSWORD,
    "user_already_exists": MSG_ACCOUNT_EXISTS,
    "email_exists": MSG_ACCOUNT_EXISTS,
    "signup_disabled": MSG_SIGNUP_DISABLED,
    "over_email_send_rate_limit": MSG_RATE_LIMITED,
    "over_request_rate_limit": MSG_RATE_LIMITED,
}


# --------------------------------------------------
# Data kept in st.session_state
# --------------------------------------------------

@dataclass(frozen=True)
class AuthUser:
    """The signed-in user, as verified by Supabase. Contains no secrets."""

    user_id: str
    email: str | None


@dataclass(frozen=True)
class StoredSession:
    """The signed-in user's tokens, kept server-side for one browser session.

    repr=False on the tokens: printing this object (for example with
    st.write(st.session_state) while debugging) never shows them.
    """

    user_id: str
    email: str | None
    expires_at: int
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)

    @property
    def user(self) -> AuthUser:
        return AuthUser(user_id=self.user_id, email=self.email)


@dataclass(frozen=True)
class AuthResult:
    """Outcome of a sign-up or log-in attempt, safe to show to the user."""

    ok: bool
    message: str
    needs_email_confirmation: bool = False


# --------------------------------------------------
# Client construction (one client per browser session)
# --------------------------------------------------

def create_auth_client() -> SyncGoTrueClient:
    """Build a new Supabase auth client using the publishable key.

    auto_refresh_token=False  no background timer threads; this module
                              refreshes tokens itself on the main thread.
    persist_session=False     the client keeps the session only in its own
                              memory, never in shared storage.
    flow_type="pkce"          confirmation links carry a one-time code,
                              not the tokens themselves.
    """
    config = load_supabase_config()

    return SyncGoTrueClient(
        url=f"{config.url}/auth/v1",
        headers={"apikey": config.publishable_key},
        auto_refresh_token=False,
        persist_session=False,
        flow_type="pkce",
    )


# Tests replace these with fakes. The application never changes them.
client_factory: Callable[[], Any] = create_auth_client
clock: Callable[[], float] = time.time
repository_factory: Callable[..., Any] = SupabaseRepository


def _state(state: MutableMapping | None) -> MutableMapping:
    """Return the given state, or this browser session's st.session_state."""
    return st.session_state if state is None else state


def get_auth_client(state: MutableMapping | None = None) -> Any:
    """Return THIS browser session's auth client, creating it if needed."""
    state = _state(state)

    client = state.get(CLIENT_KEY)
    if client is None:
        client = client_factory()
        state[CLIENT_KEY] = client

    return client


# --------------------------------------------------
# Session-state helpers
# --------------------------------------------------

def _store_session(state: MutableMapping, session: Any) -> StoredSession:
    """Copy the fields we need from a Supabase Session into session state."""
    expires_at = session.expires_at
    if not expires_at:
        expires_at = int(clock()) + int(session.expires_in)

    stored = StoredSession(
        user_id=session.user.id,
        email=session.user.email,
        expires_at=int(expires_at),
        access_token=session.access_token,
        refresh_token=session.refresh_token,
    )
    state[SESSION_KEY] = stored
    return stored


def _clear_state(state: MutableMapping, keep_client: bool = False) -> None:
    """Remove everything from this browser session's state.

    This deletes authentication data, chat history, previous_response_id
    and all financial form values in one go, so no key can be forgotten.
    """
    for key in list(state.keys()):
        if keep_client and key == CLIENT_KEY:
            continue
        del state[key]


def _close_client(client: Any) -> None:
    """Close the client's network connection, ignoring any error."""
    close = getattr(client, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            pass


def _end_session(state: MutableMapping, notice: str | None) -> None:
    """Forget the session locally (no network call) and leave a notice."""
    client = state.get(CLIENT_KEY)
    if client is not None:
        _close_client(client)

    _clear_state(state)

    if notice:
        state[NOTICE_KEY] = notice


def pop_auth_notice(state: MutableMapping | None = None) -> str | None:
    """Return and remove a one-time message such as "You have been logged out"."""
    return _state(state).pop(NOTICE_KEY, None)


def _error_code(error: Exception) -> str | None:
    code = getattr(error, "code", None)
    return code if isinstance(code, str) else None


# --------------------------------------------------
# Sign up, log in, log out
# --------------------------------------------------

def sign_up(
    email: str,
    password: str,
    state: MutableMapping | None = None,
) -> AuthResult:
    """Create an account.

    With email confirmation ON (recommended), Supabase returns no session:
    the user must click the emailed link and then log in.
    With email confirmation OFF, Supabase returns a session and the user is
    logged in straight away.
    """
    state = _state(state)
    email = (email or "").strip()

    if not email or not password:
        return AuthResult(ok=False, message=MSG_MISSING_FIELDS)

    # Checked here too, so the user gets a clear message without a request.
    # Supabase still enforces its own minimum.
    if len(password) < MIN_PASSWORD_LENGTH:
        return AuthResult(ok=False, message=MSG_PASSWORD_TOO_SHORT)

    try:
        client = get_auth_client(state)
        response = client.sign_up({"email": email, "password": password})

    except SupabaseConfigError:
        logger.error("auth: sign-up unavailable (configuration error)")
        return AuthResult(ok=False, message=MSG_CONFIG_ERROR)

    except AuthWeakPasswordError:
        logger.info("auth: sign-up rejected (code=weak_password)")
        return AuthResult(ok=False, message=MSG_WEAK_PASSWORD)

    except AuthRetryableError:
        logger.warning("auth: sign-up failed (service unreachable)")
        return AuthResult(ok=False, message=MSG_SERVICE_UNAVAILABLE)

    except AuthApiError as error:
        code = _error_code(error)
        logger.info("auth: sign-up rejected (code=%s)", code)
        return AuthResult(
            ok=False,
            message=SIGNUP_ERROR_MESSAGES.get(code, MSG_SIGNUP_FAILED),
        )

    except Exception as error:
        logger.warning("auth: sign-up failed (%s)", type(error).__name__)
        return AuthResult(ok=False, message=MSG_SIGNUP_FAILED)

    if response.session is None:
        # Email confirmation is required. The same message is shown whether
        # or not the address was already registered, so the form cannot be
        # used to discover which email addresses have accounts.
        logger.info("auth: sign-up accepted, email confirmation required")
        return AuthResult(
            ok=True,
            message=MSG_CHECK_EMAIL,
            needs_email_confirmation=True,
        )

    # Email confirmation is OFF: the user is signed in immediately.
    _clear_state(state, keep_client=True)
    _store_session(state, response.session)
    logger.info("auth: sign-up succeeded and signed in")
    return AuthResult(ok=True, message=MSG_SIGNED_UP_AND_IN)


def sign_in(
    email: str,
    password: str,
    state: MutableMapping | None = None,
) -> AuthResult:
    """Log in with email and password and store the session server-side."""
    state = _state(state)
    email = (email or "").strip()

    if not email or not password:
        return AuthResult(ok=False, message=MSG_MISSING_FIELDS)

    try:
        client = get_auth_client(state)
        response = client.sign_in_with_password(
            {"email": email, "password": password}
        )

    except SupabaseConfigError:
        logger.error("auth: login unavailable (configuration error)")
        return AuthResult(ok=False, message=MSG_CONFIG_ERROR)

    except AuthRetryableError:
        logger.warning("auth: login failed (service unreachable)")
        return AuthResult(ok=False, message=MSG_SERVICE_UNAVAILABLE)

    except AuthApiError as error:
        code = _error_code(error)
        logger.info("auth: login rejected (code=%s)", code)
        return AuthResult(
            ok=False,
            message=LOGIN_ERROR_MESSAGES.get(code, MSG_INVALID_LOGIN),
        )

    except Exception as error:
        logger.warning("auth: login failed (%s)", type(error).__name__)
        return AuthResult(ok=False, message=MSG_LOGIN_FAILED)

    if response.session is None:
        logger.warning("auth: login returned no session")
        return AuthResult(ok=False, message=MSG_LOGIN_FAILED)

    # Start from a clean slate: no chat, form values or session belonging
    # to whoever used this browser session before.
    _clear_state(state, keep_client=True)
    _store_session(state, response.session)
    logger.info("auth: login succeeded")
    return AuthResult(ok=True, message="Logged in.")


def sign_out(state: MutableMapping | None = None) -> None:
    """Log out: revoke this session at Supabase, then clear everything.

    scope="local" revokes only THIS browser's session. The default,
    "global", would also log the user out on every other device.
    Local data is cleared even if Supabase cannot be reached.
    """
    state = _state(state)

    client = state.get(CLIENT_KEY)
    if client is not None and state.get(SESSION_KEY) is not None:
        try:
            client.sign_out({"scope": "local"})
        except Exception as error:
            logger.warning(
                "auth: server-side logout failed (%s); "
                "local session cleared anyway",
                type(error).__name__,
            )

    _end_session(state, MSG_LOGGED_OUT)
    logger.info("auth: logged out")


# --------------------------------------------------
# Current user and token refresh
# --------------------------------------------------

def get_current_user(state: MutableMapping | None = None) -> AuthUser | None:
    """Return the signed-in user, refreshing the token if it is about to expire.

    Returns None (and clears the session) if the user is not signed in or
    the session can no longer be refreshed.
    """
    state = _state(state)

    stored = state.get(SESSION_KEY)
    if not isinstance(stored, StoredSession):
        return None

    now = clock()
    if stored.expires_at - now > REFRESH_MARGIN_SECONDS:
        return stored.user

    try:
        client = get_auth_client(state)
        response = client.refresh_session(stored.refresh_token)

    except AuthRetryableError:
        # Network problem. Keep the session if the access token is still
        # valid, so a short outage does not log the user out.
        if stored.expires_at > now:
            logger.warning("auth: token refresh postponed (service unreachable)")
            return stored.user

        logger.warning("auth: token refresh failed and token expired")
        _end_session(state, MSG_SESSION_EXPIRED)
        return None

    except AuthError as error:
        # Refresh token rejected (expired, revoked or already used).
        logger.info("auth: token refresh rejected (code=%s)", _error_code(error))
        _end_session(state, MSG_SESSION_EXPIRED)
        return None

    except Exception as error:
        logger.warning("auth: token refresh failed (%s)", type(error).__name__)
        _end_session(state, MSG_SESSION_EXPIRED)
        return None

    session = response.session
    if session is None or session.user is None or session.user.id != stored.user_id:
        # Should never happen. Refuse to continue as a different user.
        logger.warning("auth: token refresh returned an unusable session")
        _end_session(state, MSG_SESSION_EXPIRED)
        return None

    refreshed = _store_session(state, session)
    logger.info("auth: token refreshed")
    return refreshed.user


def get_access_token(state: MutableMapping | None = None) -> str | None:
    """Return a fresh access token for database calls, or None if signed out.

    For the later repository step: the database is called with THIS token
    so that Supabase Row Level Security applies to the signed-in user.
    """
    state = _state(state)

    if get_current_user(state) is None:
        return None

    return state[SESSION_KEY].access_token


# --------------------------------------------------
# The signed-in user's financial data
# --------------------------------------------------

def open_user_repository(state: MutableMapping | None = None) -> Any:
    """Open the signed-in user's repository. Use it in a `with` block.

        with open_user_repository() as repo:
            profile = repo.get_profile()

    The `with` block closes the repository's network connection, even if
    an error happens. Never keep the repository in st.session_state or
    st.cache_resource.

    Identity: the user ID comes ONLY from the session Supabase returned
    after checking the password (or after a token refresh). The access
    token is sent with every database call, so Supabase Row Level Security
    also limits the repository to this user's rows.

    Raises RepositoryAuthError if nobody is signed in or the session can
    no longer be refreshed, and SupabaseConfigError if the settings are
    missing.
    """
    state = _state(state)

    access_token = get_access_token(state)   # refreshes the token if needed
    if access_token is None:
        raise RepositoryAuthError()

    stored = state[SESSION_KEY]              # written only by Supabase replies
    return repository_factory(load_supabase_config(), access_token, stored.user_id)


def expire_session(state: MutableMapping | None = None) -> None:
    """Log out locally because the database rejected the session."""
    _end_session(_state(state), MSG_SESSION_EXPIRED)
    logger.info("auth: session expired (rejected by the database)")


def handle_repository_error(error: Exception) -> None:
    """Show a safe message for a failed load or save.

    * RepositoryAuthError: the session is no longer valid. Log out and
      show the login screen with "Your session has expired".
    * RepositoryPermissionError and every other RepositoryError, and
      ValueError (invalid input): show the error's own safe message.
      The user stays logged in.
    * SupabaseConfigError: the general configuration message.
    """
    if isinstance(error, RepositoryAuthError):
        expire_session()
        st.rerun()

    if isinstance(error, SupabaseConfigError):
        logger.error("auth: database unavailable (configuration error)")
        st.error(MSG_CONFIG_ERROR)
    elif isinstance(error, (RepositoryError, ValueError)):
        st.error(str(error))
    else:
        st.error("Something went wrong. Please try again.")


# --------------------------------------------------
# Streamlit user interface
# --------------------------------------------------

def render_auth_forms() -> None:
    """Show the log-in and sign-up forms."""
    notice = pop_auth_notice()
    if notice:
        st.info(notice)

    st.title("💰 Agentic Financial Planning & Simulation")
    st.caption("Please log in or create an account to continue.")

    # Filled after a successful sign-up, so the "check your email" message
    # is shown above the tabs, where it is visible whichever tab is open.
    message_area = st.empty()

    login_tab, signup_tab = st.tabs(["Log in", "Create account"])

    with login_tab:
        # clear_on_submit=True: the password is not kept in session state.
        with st.form("login_form", clear_on_submit=True):
            email = st.text_input("Email", key="login_email")
            password = st.text_input(
                "Password", type="password", key="login_password"
            )
            submitted = st.form_submit_button("Log in", type="primary")

        if submitted:
            with st.spinner("Logging in..."):
                result = sign_in(email, password)

            if result.ok:
                st.rerun()
            else:
                st.error(result.message)

    with signup_tab:
        with st.form("signup_form", clear_on_submit=True):
            email = st.text_input("Email", key="signup_email")
            password = st.text_input(
                "Password", type="password", key="signup_password"
            )
            st.caption(MSG_PASSWORD_TOO_SHORT)
            submitted = st.form_submit_button("Create account")

        if submitted:
            with st.spinner("Creating your account..."):
                result = sign_up(email, password)

            if not result.ok:
                st.error(result.message)
            elif result.needs_email_confirmation:
                message_area.success(result.message)
            else:
                st.rerun()


def render_account_sidebar(user: AuthUser) -> None:
    """Show who is signed in and a log-out button in the sidebar."""
    with st.sidebar:
        st.caption(f"Signed in as {user.email or 'your account'}")

        if st.button("Log out", key="auth_logout_button", width="stretch"):
            sign_out()
            st.rerun()

        st.divider()


def require_login() -> AuthUser:
    """Stop the page unless a user is signed in.

    Call this near the top of every protected page, before anything that
    reads or changes financial data. If nobody is signed in, the login
    forms are shown and st.stop() ends the page run on the server, so
    nothing below the call is executed.
    """
    user = get_current_user()

    if user is None:
        render_auth_forms()
        st.stop()

    render_account_sidebar(user)
    return user
