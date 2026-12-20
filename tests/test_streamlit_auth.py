"""Tests for streamlit_auth.py.

No real Supabase project, credentials or network are used:
  * most tests use FakeAuthClient, a stand-in for SyncGoTrueClient;
  * TestRealLibraryOffline uses the REAL supabase_auth client, but every
    HTTP request is answered by a local fake server (httpx.MockTransport),
    which checks our assumptions about the installed library;
  * TestStreamlitPages runs a tiny Streamlit page with Streamlit's AppTest.

All emails, passwords and tokens below are fictional.
"""

import json
import logging
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from supabase_auth import SyncGoTrueClient
from supabase_auth.errors import (
    AuthApiError,
    AuthRetryableError,
    AuthWeakPasswordError,
)
from supabase_auth.types import Session, User

import streamlit_auth as auth
from streamlit_auth import (
    CLIENT_KEY,
    NOTICE_KEY,
    SESSION_KEY,
    AuthUser,
    StoredSession,
)


NOW = 1_800_000_000  # fixed fake "current time" (seconds)

ALICE = {"id": "11111111-1111-1111-1111-111111111111", "email": "alice@example.test"}
BOB = {"id": "22222222-2222-2222-2222-222222222222", "email": "bob@example.test"}

PASSWORD = "FAKE-password-for-tests-1"


# --------------------------------------------------
# Fakes
# --------------------------------------------------

def make_user(person):
    return User(
        id=person["id"],
        email=person["email"],
        app_metadata={},
        user_metadata={},
        aud="authenticated",
        created_at="2026-01-01T00:00:00Z",
    )


def make_session(person, tag="1", expires_in=3600, now=NOW):
    return Session(
        access_token=f"FAKE_ACCESS_{person['id'][:4]}_{tag}",
        refresh_token=f"FAKE_REFRESH_{person['id'][:4]}_{tag}",
        expires_in=expires_in,
        expires_at=now + expires_in,
        token_type="bearer",
        user=make_user(person),
    )


def auth_response(session=None, user=None):
    if session is not None and user is None:
        user = session.user
    return SimpleNamespace(session=session, user=user)


def api_error(code, status=400):
    return AuthApiError("server message that must never be shown", status, code)


class FakeAuthClient:
    """Imitates the SyncGoTrueClient methods that streamlit_auth uses.

    Set `next_*` to a response or an exception for the next call.
    """

    instances = []

    def __init__(self):
        self.calls = []
        self.closed = False
        self.next_sign_up = None
        self.next_sign_in = None
        self.next_refresh = None
        self.next_sign_out = None
        FakeAuthClient.instances.append(self)

    def _answer(self, value):
        if isinstance(value, BaseException):
            raise value
        return value

    def sign_up(self, credentials):
        self.calls.append(("sign_up", credentials))
        return self._answer(self.next_sign_up)

    def sign_in_with_password(self, credentials):
        self.calls.append(("sign_in_with_password", credentials))
        return self._answer(self.next_sign_in)

    def refresh_session(self, refresh_token=None):
        self.calls.append(("refresh_session", refresh_token))
        return self._answer(self.next_refresh)

    def sign_out(self, options=None):
        self.calls.append(("sign_out", options))
        return self._answer(self.next_sign_out)

    def close(self):
        self.closed = True

    def call_names(self):
        return [name for name, _ in self.calls]


@pytest.fixture(autouse=True)
def fake_environment(monkeypatch):
    """Every test: fake client factory and a fixed clock."""
    FakeAuthClient.instances = []
    monkeypatch.setattr(auth, "client_factory", FakeAuthClient)
    monkeypatch.setattr(auth, "clock", lambda: NOW)


def signed_in_state(person=ALICE, expires_in=3600):
    """Return a state dict in which `person` has just logged in."""
    state = {}
    client = auth.get_auth_client(state)
    client.next_sign_in = auth_response(make_session(person, expires_in=expires_in))
    assert auth.sign_in(person["email"], PASSWORD, state).ok
    return state


def add_app_data(state):
    """Simulate chat history and financial form values in the session."""
    state["chat_messages"] = [{"role": "user", "content": "secret question"}]
    state["previous_response_id"] = "resp_FAKE_123"
    state["monthly_salary"] = 80000
    state["fixed_expenses_editor"] = {"edited_rows": {}}
    state["profile_form_initialized"] = True


# --------------------------------------------------
# Log in
# --------------------------------------------------

class TestLogin:

    def test_successful_login_stores_session(self):
        state = signed_in_state(ALICE)

        stored = state[SESSION_KEY]
        assert isinstance(stored, StoredSession)
        assert stored.user_id == ALICE["id"]
        assert stored.email == ALICE["email"]
        assert stored.access_token == "FAKE_ACCESS_1111_1"
        assert stored.refresh_token == "FAKE_REFRESH_1111_1"
        assert stored.expires_at == NOW + 3600
        assert auth.get_current_user(state) == AuthUser(ALICE["id"], ALICE["email"])

    def test_credentials_are_sent_to_supabase_and_email_trimmed(self):
        state = {}
        client = auth.get_auth_client(state)
        client.next_sign_in = auth_response(make_session(ALICE))

        auth.sign_in("  alice@example.test  ", PASSWORD, state)

        assert client.calls == [(
            "sign_in_with_password",
            {"email": "alice@example.test", "password": PASSWORD},
        )]

    def test_password_is_not_stored_anywhere(self):
        state = signed_in_state(ALICE)

        everything = repr(state) + repr(vars(state[SESSION_KEY]))
        assert PASSWORD not in everything

    def test_invalid_credentials(self):
        state = {}
        client = auth.get_auth_client(state)
        client.next_sign_in = api_error("invalid_credentials")

        result = auth.sign_in(ALICE["email"], "wrong-password", state)

        assert not result.ok
        assert result.message == auth.MSG_INVALID_LOGIN
        assert SESSION_KEY not in state
        assert auth.get_current_user(state) is None

    def test_email_not_confirmed(self):
        state = {}
        auth.get_auth_client(state).next_sign_in = api_error("email_not_confirmed")

        result = auth.sign_in(ALICE["email"], PASSWORD, state)

        assert not result.ok
        assert result.message == auth.MSG_EMAIL_NOT_CONFIRMED
        assert SESSION_KEY not in state

    @pytest.mark.parametrize("error, expected", [
        (api_error("over_request_rate_limit", 429), auth.MSG_RATE_LIMITED),
        (api_error("some_unknown_code"), auth.MSG_INVALID_LOGIN),
        (api_error(None), auth.MSG_INVALID_LOGIN),
        (AuthRetryableError("connection refused", 0), auth.MSG_SERVICE_UNAVAILABLE),
        (RuntimeError("unexpected"), auth.MSG_LOGIN_FAILED),
    ])
    def test_other_login_failures_show_safe_messages(self, error, expected):
        state = {}
        auth.get_auth_client(state).next_sign_in = error

        result = auth.sign_in(ALICE["email"], PASSWORD, state)

        assert not result.ok
        assert result.message == expected
        assert "server message" not in result.message
        assert SESSION_KEY not in state

    def test_login_without_session_in_response_fails(self):
        state = {}
        auth.get_auth_client(state).next_sign_in = auth_response(
            session=None, user=make_user(ALICE)
        )

        result = auth.sign_in(ALICE["email"], PASSWORD, state)

        assert not result.ok
        assert SESSION_KEY not in state

    @pytest.mark.parametrize("email, password", [
        ("", PASSWORD), ("   ", PASSWORD), (ALICE["email"], ""), (None, None),
    ])
    def test_missing_fields_do_not_contact_supabase(self, email, password):
        state = {}

        result = auth.sign_in(email, password, state)

        assert not result.ok
        assert result.message == auth.MSG_MISSING_FIELDS
        assert FakeAuthClient.instances == []

    def test_configuration_error_is_reported_safely(self, monkeypatch):
        def broken_factory():
            raise auth.SupabaseConfigError("SUPABASE_URL is missing")

        monkeypatch.setattr(auth, "client_factory", broken_factory)

        result = auth.sign_in(ALICE["email"], PASSWORD, {})

        assert not result.ok
        assert result.message == auth.MSG_CONFIG_ERROR

    def test_login_starts_with_clean_app_state(self):
        state = {}
        add_app_data(state)
        client = auth.get_auth_client(state)
        client.next_sign_in = auth_response(make_session(ALICE))

        auth.sign_in(ALICE["email"], PASSWORD, state)

        assert set(state) == {CLIENT_KEY, SESSION_KEY}
        assert state[CLIENT_KEY] is client


# --------------------------------------------------
# Sign up and email confirmation
# --------------------------------------------------

class TestSignUp:

    def test_email_confirmation_required(self):
        state = {}
        client = auth.get_auth_client(state)
        client.next_sign_up = auth_response(session=None, user=make_user(ALICE))

        result = auth.sign_up(ALICE["email"], PASSWORD, state)

        assert result.ok
        assert result.needs_email_confirmation
        assert result.message == auth.MSG_CHECK_EMAIL
        assert SESSION_KEY not in state  # not logged in until confirmed
        assert client.calls == [(
            "sign_up", {"email": ALICE["email"], "password": PASSWORD}
        )]

    def test_existing_email_with_confirmation_gives_same_message(self):
        # With confirmation ON, Supabase answers a repeat sign-up with a
        # user that has no identities and no session. The user sees the
        # same text as a new sign-up, so accounts cannot be discovered.
        state = {}
        repeat_user = make_user(ALICE)
        repeat_user.identities = []
        auth.get_auth_client(state).next_sign_up = auth_response(
            session=None, user=repeat_user
        )

        result = auth.sign_up(ALICE["email"], PASSWORD, state)

        assert result.message == auth.MSG_CHECK_EMAIL

    def test_email_confirmation_disabled_logs_in_immediately(self):
        state = {}
        add_app_data(state)
        auth.get_auth_client(state).next_sign_up = auth_response(make_session(ALICE))

        result = auth.sign_up(ALICE["email"], PASSWORD, state)

        assert result.ok
        assert not result.needs_email_confirmation
        assert auth.get_current_user(state).user_id == ALICE["id"]
        assert "chat_messages" not in state

    @pytest.mark.parametrize("error, expected", [
        (AuthWeakPasswordError("weak", 422, ["length"]), auth.MSG_WEAK_PASSWORD),
        (api_error("weak_password", 422), auth.MSG_WEAK_PASSWORD),
        (api_error("email_address_invalid"), auth.MSG_INVALID_EMAIL),
        (api_error("validation_failed"), auth.MSG_INVALID_EMAIL),
        (api_error("user_already_exists", 422), auth.MSG_ACCOUNT_EXISTS),
        (api_error("email_exists", 422), auth.MSG_ACCOUNT_EXISTS),
        (api_error("signup_disabled", 422), auth.MSG_SIGNUP_DISABLED),
        (api_error("over_email_send_rate_limit", 429), auth.MSG_RATE_LIMITED),
        (api_error("something_else"), auth.MSG_SIGNUP_FAILED),
        (AuthRetryableError("timeout", 0), auth.MSG_SERVICE_UNAVAILABLE),
        (ValueError("unexpected"), auth.MSG_SIGNUP_FAILED),
    ])
    def test_sign_up_failures_show_safe_messages(self, error, expected):
        state = {}
        auth.get_auth_client(state).next_sign_up = error

        result = auth.sign_up(ALICE["email"], PASSWORD, state)

        assert not result.ok
        assert result.message == expected
        assert SESSION_KEY not in state

    def test_sign_up_missing_fields(self):
        result = auth.sign_up("", "", {})

        assert not result.ok
        assert result.message == auth.MSG_MISSING_FIELDS
        assert FakeAuthClient.instances == []

    @pytest.mark.parametrize("password", ["a", "Short-7", "       ", "ab12345"])
    def test_password_shorter_than_8_gets_clear_message_and_no_request(self, password):
        assert len(password) < 8
        state = {}

        result = auth.sign_up(ALICE["email"], password, state)

        assert not result.ok
        assert result.message == "Password must be at least 8 characters long."
        assert result.message == auth.MSG_PASSWORD_TOO_SHORT
        assert FakeAuthClient.instances == []      # Supabase was not contacted
        assert SESSION_KEY not in state

    @pytest.mark.parametrize("password", ["Exactly8", "a-much-longer-password"])
    def test_password_of_8_or_more_is_sent_to_supabase(self, password):
        state = {}
        client = auth.get_auth_client(state)
        client.next_sign_up = auth_response(session=None, user=make_user(ALICE))

        result = auth.sign_up(ALICE["email"], password, state)

        assert result.ok
        assert result.message == auth.MSG_CHECK_EMAIL
        assert client.calls == [(
            "sign_up", {"email": ALICE["email"], "password": password}
        )]

    def test_minimum_password_length_is_8(self):
        # Must match the Supabase Auth setting; 8 is a minimum, not a maximum.
        assert auth.MIN_PASSWORD_LENGTH == 8
        assert "at least 8" in auth.MSG_PASSWORD_TOO_SHORT


# --------------------------------------------------
# Token refresh
# --------------------------------------------------

class TestTokenRefresh:

    def test_no_refresh_while_token_has_plenty_of_time(self):
        state = signed_in_state(ALICE, expires_in=3600)
        client = state[CLIENT_KEY]

        assert auth.get_current_user(state).user_id == ALICE["id"]
        assert "refresh_session" not in client.call_names()

    @pytest.mark.parametrize("seconds_left", [60, 30, 1, 0, -100])
    def test_refresh_when_close_to_or_past_expiry(self, seconds_left):
        state = signed_in_state(ALICE, expires_in=seconds_left)
        client = state[CLIENT_KEY]
        client.next_refresh = auth_response(make_session(ALICE, tag="2"))

        user = auth.get_current_user(state)

        assert user.user_id == ALICE["id"]
        assert ("refresh_session", "FAKE_REFRESH_1111_1") in client.calls
        stored = state[SESSION_KEY]
        assert stored.access_token == "FAKE_ACCESS_1111_2"
        assert stored.refresh_token == "FAKE_REFRESH_1111_2"
        assert stored.expires_at == NOW + 3600

    def test_expires_at_missing_is_calculated_from_expires_in(self):
        state = signed_in_state(ALICE, expires_in=5)
        session = make_session(ALICE, tag="2")
        session.expires_at = None
        state[CLIENT_KEY].next_refresh = auth_response(session)

        auth.get_current_user(state)

        assert state[SESSION_KEY].expires_at == NOW + 3600

    @pytest.mark.parametrize("error", [
        api_error("refresh_token_not_found"),
        api_error("refresh_token_already_used"),
        api_error("session_not_found", 403),
        RuntimeError("unexpected"),
    ])
    def test_rejected_refresh_logs_the_user_out(self, error):
        state = signed_in_state(ALICE, expires_in=10)
        add_app_data(state)
        client = state[CLIENT_KEY]
        client.next_refresh = error

        assert auth.get_current_user(state) is None

        assert SESSION_KEY not in state
        assert CLIENT_KEY not in state
        assert "chat_messages" not in state
        assert "monthly_salary" not in state
        assert client.closed
        assert state[NOTICE_KEY] == auth.MSG_SESSION_EXPIRED
        assert auth.get_access_token(state) is None

    def test_network_error_keeps_a_still_valid_session(self):
        state = signed_in_state(ALICE, expires_in=30)  # still valid for 30 s
        state[CLIENT_KEY].next_refresh = AuthRetryableError("timeout", 0)

        user = auth.get_current_user(state)

        assert user.user_id == ALICE["id"]
        assert state[SESSION_KEY].access_token == "FAKE_ACCESS_1111_1"

    def test_network_error_after_expiry_logs_the_user_out(self):
        state = signed_in_state(ALICE, expires_in=-1)  # already expired
        state[CLIENT_KEY].next_refresh = AuthRetryableError("timeout", 0)

        assert auth.get_current_user(state) is None
        assert SESSION_KEY not in state
        assert state[NOTICE_KEY] == auth.MSG_SESSION_EXPIRED

    def test_refresh_returning_another_user_is_refused(self):
        state = signed_in_state(ALICE, expires_in=10)
        state[CLIENT_KEY].next_refresh = auth_response(make_session(BOB))

        assert auth.get_current_user(state) is None
        assert SESSION_KEY not in state

    def test_refresh_returning_no_session_is_refused(self):
        state = signed_in_state(ALICE, expires_in=10)
        state[CLIENT_KEY].next_refresh = auth_response(session=None)

        assert auth.get_current_user(state) is None
        assert SESSION_KEY not in state

    def test_get_access_token_returns_the_refreshed_token(self):
        state = signed_in_state(ALICE, expires_in=10)
        state[CLIENT_KEY].next_refresh = auth_response(make_session(ALICE, tag="2"))

        assert auth.get_access_token(state) == "FAKE_ACCESS_1111_2"

    def test_not_signed_in(self):
        assert auth.get_current_user({}) is None
        assert auth.get_access_token({}) is None

    def test_tampered_session_value_is_ignored(self):
        # Only a StoredSession created by this module counts as signed in.
        state = {SESSION_KEY: {"user_id": BOB["id"], "access_token": "x"}}

        assert auth.get_current_user(state) is None


# --------------------------------------------------
# Log out
# --------------------------------------------------

class TestLogout:

    def test_logout_revokes_this_session_and_clears_everything(self):
        state = signed_in_state(ALICE)
        add_app_data(state)
        client = state[CLIENT_KEY]

        auth.sign_out(state)

        assert ("sign_out", {"scope": "local"}) in client.calls
        assert client.closed
        assert state == {NOTICE_KEY: auth.MSG_LOGGED_OUT}
        assert auth.get_current_user(state) is None

    def test_logout_clears_local_data_even_if_supabase_fails(self):
        state = signed_in_state(ALICE)
        add_app_data(state)
        state[CLIENT_KEY].next_sign_out = AuthRetryableError("timeout", 0)

        auth.sign_out(state)

        assert state == {NOTICE_KEY: auth.MSG_LOGGED_OUT}

    def test_logout_when_not_signed_in_does_not_contact_supabase(self):
        state = {}
        add_app_data(state)

        auth.sign_out(state)

        assert FakeAuthClient.instances == []
        assert state == {NOTICE_KEY: auth.MSG_LOGGED_OUT}

    def test_notice_is_shown_only_once(self):
        state = signed_in_state(ALICE)
        auth.sign_out(state)

        assert auth.pop_auth_notice(state) == auth.MSG_LOGGED_OUT
        assert auth.pop_auth_notice(state) is None


# --------------------------------------------------
# Isolation between browser sessions
# --------------------------------------------------

class TestSessionIsolation:

    def test_each_browser_session_gets_its_own_client(self):
        state_a, state_b = {}, {}

        client_a = auth.get_auth_client(state_a)
        client_b = auth.get_auth_client(state_b)

        assert client_a is not client_b
        assert auth.get_auth_client(state_a) is client_a  # reused within a session

    def test_two_users_stay_separate(self):
        state_a = signed_in_state(ALICE)
        state_b = signed_in_state(BOB)

        assert auth.get_current_user(state_a).user_id == ALICE["id"]
        assert auth.get_current_user(state_b).user_id == BOB["id"]
        assert state_a[SESSION_KEY].access_token != state_b[SESSION_KEY].access_token

        auth.sign_out(state_a)

        assert auth.get_current_user(state_a) is None
        assert auth.get_current_user(state_b).user_id == BOB["id"]
        assert not state_b[CLIENT_KEY].closed

    def test_refresh_in_one_session_does_not_touch_the_other(self):
        state_a = signed_in_state(ALICE, expires_in=10)
        state_b = signed_in_state(BOB, expires_in=10)
        state_a[CLIENT_KEY].next_refresh = auth_response(make_session(ALICE, tag="2"))
        state_b[CLIENT_KEY].next_refresh = api_error("refresh_token_not_found")

        assert auth.get_current_user(state_a).user_id == ALICE["id"]
        assert auth.get_current_user(state_b) is None
        assert state_a[SESSION_KEY].access_token == "FAKE_ACCESS_1111_2"

    def test_module_keeps_no_client_or_session_globally(self):
        signed_in_state(ALICE)
        signed_in_state(BOB)

        module_values = list(vars(auth).values())
        assert not any(isinstance(v, (FakeAuthClient, StoredSession)) for v in module_values)

    def test_no_shared_streamlit_cache_is_used(self):
        source = Path(auth.__file__).read_text(encoding="utf-8")

        assert "@st.cache_resource" not in source
        assert "@st.cache_data" not in source
        assert "st.cache_resource(" not in source


# --------------------------------------------------
# Secrets never logged or printed
# --------------------------------------------------

class TestNoSecretLeaks:

    def test_stored_session_repr_hides_tokens(self):
        state = signed_in_state(ALICE)
        text = repr(state[SESSION_KEY]) + str(state[SESSION_KEY])

        assert "FAKE_ACCESS" not in text
        assert "FAKE_REFRESH" not in text
        assert ALICE["id"] in text

    def test_logs_never_contain_passwords_tokens_or_emails(self, caplog):
        with caplog.at_level(logging.DEBUG):
            state = signed_in_state(ALICE, expires_in=10)
            state[CLIENT_KEY].next_refresh = auth_response(make_session(ALICE, tag="2"))
            auth.get_current_user(state)
            auth.sign_out(state)

            failing = {}
            auth.get_auth_client(failing).next_sign_in = api_error("invalid_credentials")
            auth.sign_in(BOB["email"], PASSWORD, failing)

            refresh_fail = signed_in_state(BOB, expires_in=10)
            refresh_fail[CLIENT_KEY].next_refresh = api_error("refresh_token_not_found")
            auth.get_current_user(refresh_fail)

        log_text = "\n".join(record.getMessage() for record in caplog.records)
        assert caplog.records, "expected some log lines"
        for secret in [PASSWORD, "FAKE_ACCESS", "FAKE_REFRESH",
                       ALICE["email"], BOB["email"], "server message"]:
            assert secret not in log_text


# --------------------------------------------------
# httpx request logging (user IDs in database URLs)
# --------------------------------------------------
# Run in a FRESH Python process: other test files import api/main.py, which
# sets the same logger level, and that would hide a missing fix here.

HTTPX_LOG_SCRIPT = r"""
import logging, sys
from pathlib import Path

root = Path(sys.argv[1])
sys.path[:0] = [str(root), str(root / "src" / "engine")]

# Same logging setup as llm_agent.py (INFO for the whole process).
logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(name)s|%(message)s")

if sys.argv[2] == "with_streamlit_auth":
    import streamlit_auth  # noqa: F401

import httpx
from supabase_config import SupabaseConfig
from supabase_repository import SupabaseRepository

def handler(request):
    if request.method == "GET":
        return httpx.Response(200, json=[{"previous_response_id": "resp_FAKE"}])
    return httpx.Response(201)

repo = SupabaseRepository(
    SupabaseConfig("https://example-test-project.supabase.co", "sb_publishable_FAKE_KEY"),
    "FAKE_ACCESS_TOKEN_FOR_LOG_TEST",
    "11111111-1111-4111-8111-111111111111",
    http_client=httpx.Client(transport=httpx.MockTransport(handler)),
)
repo.get_previous_response_id()
repo.set_previous_response_id("resp_NEW")
repo.close()

logging.getLogger("streamlit_auth").warning("app warning still shown")
print("HTTPX_LEVEL=" + str(logging.getLogger("httpx").getEffectiveLevel()))
"""


def run_httpx_log_script(mode):
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "-c", HTTPX_LOG_SCRIPT, str(root), mode],
        capture_output=True, text=True, timeout=120, cwd=root,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout + result.stderr


class TestHttpxLogging:

    def test_without_the_fix_httpx_logs_the_user_id(self):
        # Control: proves the check below can see the leak.
        output = run_httpx_log_script("without_streamlit_auth")
        assert "HTTP Request" in output
        assert "11111111-1111-4111-8111-111111111111" in output

    def test_importing_streamlit_auth_stops_httpx_request_logging(self):
        output = run_httpx_log_script("with_streamlit_auth")

        for secret in ["11111111-1111-4111-8111-111111111111",
                       "FAKE_ACCESS_TOKEN_FOR_LOG_TEST", "sb_publishable_FAKE_KEY",
                       "user_id=eq.", "/rest/v1/", "HTTP Request"]:
            assert secret not in output

    def test_httpx_warnings_and_app_logs_are_still_shown(self):
        output = run_httpx_log_script("with_streamlit_auth")

        assert f"HTTPX_LEVEL={logging.WARNING}" in output      # not switched off
        assert "streamlit_auth|app warning still shown" in output


# --------------------------------------------------
# Real supabase_auth library, offline
# --------------------------------------------------

class FakeSupabaseServer:
    """Answers Supabase Auth HTTP requests locally. Records every request."""

    def __init__(self):
        self.requests = []
        self.now = int(time.time())

    def session_json(self, person, tag):
        return {
            "access_token": f"FAKE_ACCESS_{tag}",
            "refresh_token": f"FAKE_REFRESH_{tag}",
            "token_type": "bearer",
            "expires_in": 3600,
            "expires_at": self.now + 3600,
            "user": {
                "id": person["id"], "email": person["email"], "aud": "authenticated",
                "app_metadata": {}, "user_metadata": {},
                "created_at": "2026-01-01T00:00:00Z",
            },
        }

    def handler(self, request):
        body = json.loads(request.content) if request.content else {}
        self.requests.append((request.method, request.url.path,
                              dict(request.url.params), request.headers, body))
        path, grant = request.url.path, request.url.params.get("grant_type")

        if path == "/auth/v1/token" and grant == "password":
            if body.get("password") != PASSWORD:
                return httpx.Response(400, json={
                    "error_code": "invalid_credentials",
                    "msg": "Invalid login credentials"})
            return httpx.Response(200, json=self.session_json(ALICE, "1"))

        if path == "/auth/v1/token" and grant == "refresh_token":
            if body.get("refresh_token") != "FAKE_REFRESH_1":
                return httpx.Response(400, json={
                    "error_code": "refresh_token_not_found",
                    "msg": "Invalid Refresh Token"})
            return httpx.Response(200, json=self.session_json(ALICE, "2"))

        if path == "/auth/v1/signup":
            # Email confirmation ON: a user, but no session.
            return httpx.Response(200, json=self.session_json(ALICE, "x")["user"])

        if path == "/auth/v1/logout":
            return httpx.Response(204)

        return httpx.Response(404, json={"msg": "not found"})


@pytest.fixture
def real_client_factory(monkeypatch):
    server = FakeSupabaseServer()
    created = []

    def factory():
        client = SyncGoTrueClient(
            url="https://fake-project.supabase.co/auth/v1",
            headers={"apikey": "sb_publishable_FAKE"},
            auto_refresh_token=False,
            persist_session=False,
            flow_type="pkce",
            http_client=httpx.Client(transport=httpx.MockTransport(server.handler)),
        )
        created.append(client)
        return client

    monkeypatch.setattr(auth, "client_factory", factory)
    monkeypatch.setattr(auth, "clock", time.time)
    return server, created


class TestRealLibraryOffline:

    def test_login_refresh_logout_with_real_client(self, real_client_factory):
        server, created = real_client_factory
        state = {}

        assert auth.sign_in(ALICE["email"], PASSWORD, state).ok
        assert auth.get_current_user(state).user_id == ALICE["id"]
        client = created[0]
        # No background refresh thread was started.
        assert client._refresh_token_timer is None

        # Force a refresh by pretending the token is about to expire.
        stored = state[SESSION_KEY]
        state[SESSION_KEY] = StoredSession(
            stored.user_id, stored.email, int(time.time()) + 5,
            stored.access_token, stored.refresh_token,
        )
        assert auth.get_access_token(state) == "FAKE_ACCESS_2"
        assert client._refresh_token_timer is None

        auth.sign_out(state)

        logout = [r for r in server.requests if r[1] == "/auth/v1/logout"]
        assert len(logout) == 1
        _, _, params, headers, _ = logout[0]
        assert params == {"scope": "local"}
        assert headers["authorization"] == "Bearer FAKE_ACCESS_2"
        assert state == {NOTICE_KEY: auth.MSG_LOGGED_OUT}

    def test_every_request_carries_the_publishable_key(self, real_client_factory):
        server, _ = real_client_factory
        state = {}
        auth.sign_in(ALICE["email"], PASSWORD, state)
        auth.sign_out(state)

        assert server.requests
        assert all(r[3]["apikey"] == "sb_publishable_FAKE" for r in server.requests)

    def test_wrong_password_with_real_client(self, real_client_factory):
        result = auth.sign_in(ALICE["email"], "wrong", {})

        assert result.message == auth.MSG_INVALID_LOGIN

    def test_invalid_refresh_token_with_real_client(self, real_client_factory):
        state = {}
        auth.sign_in(ALICE["email"], PASSWORD, state)
        stored = state[SESSION_KEY]
        state[SESSION_KEY] = StoredSession(
            stored.user_id, stored.email, int(time.time()) + 5,
            stored.access_token, "FAKE_REFRESH_revoked",
        )

        assert auth.get_current_user(state) is None
        assert state[NOTICE_KEY] == auth.MSG_SESSION_EXPIRED

    def test_sign_up_with_confirmation_with_real_client(self, real_client_factory):
        server, _ = real_client_factory
        state = {}

        result = auth.sign_up(ALICE["email"], PASSWORD, state)

        assert result.needs_email_confirmation
        assert SESSION_KEY not in state
        signup_body = [r for r in server.requests if r[1] == "/auth/v1/signup"][0][4]
        # PKCE flow: a code challenge is sent, so the emailed link will carry
        # a one-time code instead of tokens.
        assert signup_body.get("code_challenge")


class TestCreateAuthClient:

    def test_client_settings(self, monkeypatch):
        fake_config = SimpleNamespace(
            url="https://fake-project.supabase.co",
            publishable_key="sb_publishable_FAKE",
        )
        monkeypatch.setattr(auth, "load_supabase_config", lambda: fake_config)

        client_a = auth.create_auth_client()
        client_b = auth.create_auth_client()
        try:
            assert client_a is not client_b
            assert client_a._url == "https://fake-project.supabase.co/auth/v1"
            assert client_a._headers["apikey"] == "sb_publishable_FAKE"
            assert client_a._auto_refresh_token is False
            assert client_a._persist_session is False
            assert client_a._flow_type == "pkce"
        finally:
            client_a.close()
            client_b.close()


# --------------------------------------------------
# Streamlit page behaviour (AppTest)
# --------------------------------------------------

def protected_page():
    import streamlit as st

    import streamlit_auth

    user = streamlit_auth.require_login()
    st.markdown(f"PROTECTED CONTENT for {user.user_id}")


def page_text(at):
    return " ".join(str(element.value) for element in at.markdown)


class TestStreamlitPages:

    @pytest.fixture
    def app(self, monkeypatch):
        from streamlit.testing.v1 import AppTest

        def factory():
            client = FakeAuthClient()
            client.next_sign_in = auth_response(make_session(ALICE))
            return client

        monkeypatch.setattr(auth, "client_factory", factory)
        monkeypatch.setattr(auth, "clock", time.time)
        return AppTest.from_function(protected_page, default_timeout=10)

    def test_signed_out_visitor_sees_only_login_forms(self, app):
        app.run()

        assert not app.exception
        assert "PROTECTED CONTENT" not in page_text(app)
        assert [t.label for t in app.tabs] == ["Log in", "Create account"]
        assert [b.label for b in app.button] == ["Log in", "Create account"]

    def test_login_then_logout(self, app):
        app.run()
        app.text_input(key="login_email").input(ALICE["email"])
        app.text_input(key="login_password").input(PASSWORD)
        app.button[0].click().run()

        assert not app.exception
        assert f"PROTECTED CONTENT for {ALICE['id']}" in page_text(app)
        assert app.session_state[SESSION_KEY].user_id == ALICE["id"]

        app.button(key="auth_logout_button").click().run()

        assert "PROTECTED CONTENT" not in page_text(app)
        assert SESSION_KEY not in app.session_state
        assert any(auth.MSG_LOGGED_OUT in str(i.value) for i in app.info)

    def test_wrong_password_shows_error_and_stays_locked(self, app, monkeypatch):
        def factory():
            client = FakeAuthClient()
            client.next_sign_in = api_error("invalid_credentials")
            return client

        monkeypatch.setattr(auth, "client_factory", factory)

        app.run()
        app.text_input(key="login_email").input(ALICE["email"])
        app.text_input(key="login_password").input("wrong")
        app.button[0].click().run()

        assert "PROTECTED CONTENT" not in page_text(app)
        assert [e.value for e in app.error] == [auth.MSG_INVALID_LOGIN]


# --------------------------------------------------
# The signed-in user's repository (Step E)
# --------------------------------------------------

from repository import InMemoryRepository  # noqa: E402
from supabase_repository import RepositoryAuthError, SupabaseRepository  # noqa: E402


class ClosableRepository(InMemoryRepository):
    """In-memory repository that supports `with`, like SupabaseRepository."""

    closed = False

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.closed = True


class RecordingRepositoryFactory:
    """Stand-in for SupabaseRepository: records what it was built with."""

    def __init__(self):
        self.calls = []

    def __call__(self, config, access_token, user_id):
        self.calls.append({"config": config, "token": access_token, "user_id": user_id})
        return ClosableRepository()


class TestUserRepository:

    @pytest.fixture
    def factory(self, monkeypatch):
        factory = RecordingRepositoryFactory()
        monkeypatch.setattr(auth, "repository_factory", factory)
        monkeypatch.setattr(auth, "load_supabase_config", lambda: "FAKE_CONFIG")
        return factory

    def test_not_signed_in_raises_auth_error(self, factory):
        with pytest.raises(RepositoryAuthError):
            auth.open_user_repository({})
        assert factory.calls == []

    def test_uses_verified_session_user_and_token(self, factory):
        state = signed_in_state(ALICE)

        auth.open_user_repository(state)

        assert factory.calls == [{
            "config": "FAKE_CONFIG",
            "token": state[SESSION_KEY].access_token,
            "user_id": ALICE["id"],
        }]

    def test_planted_user_id_in_session_state_is_ignored(self, factory):
        state = signed_in_state(ALICE)
        state["user_id"] = BOB["id"]
        state["_user_id"] = BOB["id"]

        auth.open_user_repository(state)

        assert factory.calls[0]["user_id"] == ALICE["id"]

    def test_expiring_token_is_refreshed_first(self, factory):
        state = signed_in_state(ALICE, expires_in=10)
        state[CLIENT_KEY].next_refresh = auth_response(make_session(ALICE, tag="2"))

        auth.open_user_repository(state)

        assert factory.calls[0]["token"] == f"FAKE_ACCESS_{ALICE['id'][:4]}_2"

    def test_rejected_refresh_raises_auth_error_and_clears_session(self, factory):
        state = signed_in_state(ALICE, expires_in=10)
        state[CLIENT_KEY].next_refresh = api_error("refresh_token_not_found")

        with pytest.raises(RepositoryAuthError):
            auth.open_user_repository(state)

        assert factory.calls == []
        assert SESSION_KEY not in state
        assert state[NOTICE_KEY] == auth.MSG_SESSION_EXPIRED

    def test_each_call_opens_a_new_repository(self, factory):
        state = signed_in_state(ALICE)
        assert auth.open_user_repository(state) is not auth.open_user_repository(state)

    def test_real_repository_uses_publishable_key_and_closes(self, monkeypatch):
        # Fictional settings; constructing the repository makes no request.
        monkeypatch.setenv("SUPABASE_URL", "https://fake-project.supabase.co")
        monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "sb_publishable_FAKE_key_for_tests")
        state = signed_in_state(ALICE)

        with auth.open_user_repository(state) as repository:
            assert isinstance(repository, SupabaseRepository)
            http_client = repository._http
            text = repr(repository) + str(repository)
            assert "FAKE_ACCESS" not in text
            assert ALICE["id"] not in text

        assert http_client.is_closed

    def test_real_repository_is_closed_even_after_an_error(self, monkeypatch):
        monkeypatch.setenv("SUPABASE_URL", "https://fake-project.supabase.co")
        monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "sb_publishable_FAKE_key_for_tests")
        state = signed_in_state(ALICE)

        with pytest.raises(RuntimeError):
            with auth.open_user_repository(state) as repository:
                http_client = repository._http
                raise RuntimeError("simulated failure")

        assert http_client.is_closed

    def test_service_role_key_is_refused(self, monkeypatch):
        monkeypatch.setenv("SUPABASE_URL", "https://fake-project.supabase.co")
        monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "sb_secret_FAKE_key_for_tests")
        state = signed_in_state(ALICE)

        with pytest.raises(auth.SupabaseConfigError):
            auth.open_user_repository(state)

    def test_repository_is_never_stored_in_session_state(self, factory):
        state = signed_in_state(ALICE)
        keys_before = set(state)

        with auth.open_user_repository(state):
            pass

        assert set(state) == keys_before
        assert not any(isinstance(value, InMemoryRepository) for value in state.values())


class TestExpireSession:

    def test_clears_everything_and_shows_notice(self):
        state = signed_in_state(ALICE)
        add_app_data(state)
        client = state[CLIENT_KEY]

        auth.expire_session(state)

        assert state == {NOTICE_KEY: auth.MSG_SESSION_EXPIRED}
        assert client.closed
        assert "sign_out" not in client.call_names()   # token is already invalid
        assert auth.get_current_user(state) is None
