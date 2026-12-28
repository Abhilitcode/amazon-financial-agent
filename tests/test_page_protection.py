"""Page-protection tests for the REAL Streamlit pages.

These run app.py and pages/2_AI_Financial_Assistant.py with Streamlit's
AppTest. No real credentials, database or network are used:
  * Supabase Auth is replaced by FakeAuthClient;
  * each user's SupabaseRepository is replaced by their own in-memory
    FakeUserRepository (Alice and Bob never share one);
  * OpenAI is replaced by FakeOpenAI. The real llm_agent.chat() and the
    real MCP tools still run.
All names, emails, tokens and amounts are fictional.

Note: the assistant page imports llm_agent, which needs OPENAI_API_KEY to
be present in .env (as the existing agent tests already do).
"""

import base64
import json
import time
from types import SimpleNamespace

import httpx
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest
from streamlit.testing.v1.element_tree import Success, Tab
from supabase_auth.errors import AuthApiError
from supabase_auth.types import Session, User

import streamlit_auth as auth

import llm_agent  # noqa: E402  (engine folder added by streamlit_auth)
import speech  # noqa: E402
import speech_player  # noqa: E402
from models import FinancialEvent, FinancialProfile  # noqa: E402
from repository import InMemoryRepository  # noqa: E402
from supabase_repository import (  # noqa: E402
    RepositoryAuthError,
    RepositoryPermissionError,
    RepositoryUnavailableError,
)


APP_FILE = "../app.py"                                  # relative to this file
ASSISTANT_FILE = "../pages/2_AI_Financial_Assistant.py"
ASSISTANT_PAGE = "pages/2_AI_Financial_Assistant.py"    # relative to app.py

ALICE_ID = "11111111-1111-1111-1111-111111111111"
ALICE_EMAIL = "alice@example.test"
BOB_ID = "22222222-2222-2222-2222-222222222222"
BOB_EMAIL = "bob@example.test"
USER_IDS = {ALICE_EMAIL: ALICE_ID, BOB_EMAIL: BOB_ID}
PASSWORD = "FAKE-password-for-tests-1"

TIMEOUT = 30  # seconds; the first run imports pandas, MCP and OpenAI code


def make_session(expires_in=3600, tag="1", email=ALICE_EMAIL):
    user_id = USER_IDS[email]
    return Session(
        access_token=f"FAKE_ACCESS_{user_id[:4]}_{tag}",
        refresh_token=f"FAKE_REFRESH_{user_id[:4]}_{tag}",
        expires_in=expires_in,
        expires_at=int(time.time()) + expires_in,
        token_type="bearer",
        user=User(
            id=user_id,
            email=email,
            app_metadata={},
            user_metadata={},
            aud="authenticated",
            created_at="2026-01-01T00:00:00Z",
        ),
    )


class FakeAuthClient:
    """Minimal stand-in for SyncGoTrueClient. Records every call."""

    sign_in_session_expires_in = 3600
    refresh_error = None
    all_calls = []

    def sign_in_with_password(self, credentials):
        FakeAuthClient.all_calls.append("sign_in_with_password")
        self.email = credentials["email"]
        session = make_session(FakeAuthClient.sign_in_session_expires_in, email=self.email)
        return type("Response", (), {"session": session, "user": session.user})()

    def refresh_session(self, refresh_token=None):
        FakeAuthClient.all_calls.append("refresh_session")
        if FakeAuthClient.refresh_error is not None:
            raise FakeAuthClient.refresh_error
        session = make_session(tag="2", email=self.email)
        return type("Response", (), {"session": session, "user": session.user})()

    def sign_out(self, options=None):
        FakeAuthClient.all_calls.append(("sign_out", options))

    def close(self):
        pass


@pytest.fixture(autouse=True)
def fake_supabase(monkeypatch):
    FakeAuthClient.sign_in_session_expires_in = 3600
    FakeAuthClient.refresh_error = None
    FakeAuthClient.all_calls = []
    monkeypatch.setattr(auth, "client_factory", FakeAuthClient)
    monkeypatch.setattr(auth, "clock", time.time)


class FakeUserRepository(InMemoryRepository):
    """One user's data, in memory. Supports `with` like SupabaseRepository.

    `fail_on` maps a method name to an error that method should raise.
    """

    def __init__(self):
        super().__init__()
        self.opened = 0
        self.closed = 0
        self.fail_on = {}

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.closed += 1

    def _check(self, name):
        if name in self.fail_on:
            raise self.fail_on[name]

    def get_profile(self):
        self._check("get_profile")
        return super().get_profile()

    def replace_profile(self, profile):
        self._check("replace_profile")
        return super().replace_profile(profile)

    def get_previous_response_id(self):
        self._check("get_previous_response_id")
        return super().get_previous_response_id()

    def set_previous_response_id(self, response_id):
        self._check("set_previous_response_id")
        super().set_previous_response_id(response_id)


@pytest.fixture(autouse=True)
def fake_repositories(monkeypatch):
    """A separate fake repository per user, chosen by the VERIFIED user ID.

    After each test: every repository that was opened was also closed.
    """
    repositories = {ALICE_ID: FakeUserRepository(), BOB_ID: FakeUserRepository()}
    opened_with = []

    def factory(config, access_token, user_id):
        opened_with.append({"token": access_token, "user_id": user_id})
        repository = repositories[user_id]
        repository.opened += 1
        return repository

    monkeypatch.setattr(auth, "repository_factory", factory)
    monkeypatch.setattr(auth, "load_supabase_config", lambda: "FAKE_CONFIG")

    yield SimpleNamespace(
        alice=repositories[ALICE_ID],
        bob=repositories[BOB_ID],
        opened_with=opened_with,
    )

    for repository in repositories.values():
        assert repository.opened == repository.closed


class FakeOpenAI:
    """Replaces llm_agent.create_openai_response. Records each request.

    A message containing "gym" makes the fake model call add_expense once.
    """

    def __init__(self):
        self.requests = []
        self.count = 0

    def __call__(self, openai_client, request_id, **kwargs):
        self.requests.append(kwargs)
        self.count += 1
        response_id = f"resp_FAKE_{self.count}"

        if isinstance(kwargs["input"], str) and "gym" in kwargs["input"]:
            call = SimpleNamespace(
                type="function_call",
                name="add_expense",
                arguments=json.dumps({"name": "gym", "amount": 1500, "category": "flexible"}),
                call_id="call_1",
            )
            return SimpleNamespace(output=[call], id=response_id)

        return SimpleNamespace(output=[], output_text="Fake answer.", id=response_id)

    def user_requests(self):
        """Requests that carried a user message (not tool results)."""
        return [r for r in self.requests if isinstance(r["input"], str)]


@pytest.fixture(autouse=True)
def fake_openai(monkeypatch):
    fake = FakeOpenAI()
    monkeypatch.setattr(llm_agent, "create_openai_response", fake)
    return fake


def all_text(at):
    """Every piece of visible text the page produced."""
    parts = []
    for kind in ("title", "header", "subheader", "markdown", "caption",
                 "info", "error", "success"):
        parts.extend(str(element.value) for element in getattr(at, kind))
    return "\n".join(parts)


def button_labels(at):
    return [button.label for button in at.button]


def assert_login_screen(at):
    assert not at.exception
    assert [tab.label for tab in at.tabs] == ["Log in", "Create account"]
    assert button_labels(at) == ["Log in", "Create account"]


def log_in(at, email=ALICE_EMAIL):
    at.text_input(key="login_email").input(email)
    at.text_input(key="login_password").input(PASSWORD)
    at.button[0].click().run()


def send_message(at, text):
    at.chat_input(key="financial_chat_input").set_value(text).run()


# --------------------------------------------------
# Signed-out visitors
# --------------------------------------------------

def test_signed_out_dashboard_shows_only_login():
    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()

    assert_login_screen(at)
    text = all_text(at)
    assert "Financial Setup" not in text
    assert "Income Details" not in text
    assert "Submit Financial Profile" not in button_labels(at)
    assert len(at.number_input) == 0
    assert "profile_form_initialized" not in at.session_state


def test_signed_out_assistant_shows_only_login():
    at = AppTest.from_file(ASSISTANT_FILE, default_timeout=TIMEOUT).run()

    assert_login_screen(at)
    assert "AI Financial Assistant" not in all_text(at)
    assert "Clear Chat" not in button_labels(at)
    assert len(at.chat_input) == 0
    assert "chat_messages" not in at.session_state


# --------------------------------------------------
# Signed-in users and navigation
# --------------------------------------------------

def test_login_on_dashboard_then_assistant_needs_no_second_login():
    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)

    # Dashboard is now visible, unchanged.
    assert not at.exception
    assert "Financial Setup" in all_text(at)
    assert "Submit Financial Profile" in button_labels(at)
    assert at.number_input(key="monthly_salary").value == 0.0   # new user: empty

    # Move to the assistant page in the SAME browser session.
    at.switch_page(ASSISTANT_PAGE).run()

    assert not at.exception
    assert "AI Financial Assistant" in all_text(at)
    assert "Clear Chat" in button_labels(at)
    assert len(at.chat_input) == 1
    assert [tab.label for tab in at.tabs] == []          # no login form
    assert FakeAuthClient.all_calls.count("sign_in_with_password") == 1

    # And back again: still signed in.
    at.switch_page("app.py").run()
    assert "Financial Setup" in all_text(at)
    assert FakeAuthClient.all_calls.count("sign_in_with_password") == 1


def test_logout_on_assistant_locks_it_and_clears_chat():
    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)
    at.switch_page(ASSISTANT_PAGE).run()

    at.session_state["chat_messages"] = [
        {"role": "user", "content": "fictional question"},
    ]
    at.session_state["previous_response_id"] = "resp_FAKE_1"

    at.button(key="auth_logout_button").click().run()

    assert_login_screen(at)
    assert ("sign_out", {"scope": "local"}) in FakeAuthClient.all_calls
    assert "chat_messages" not in at.session_state
    assert "previous_response_id" not in at.session_state
    assert "monthly_salary" not in at.session_state
    assert auth.MSG_LOGGED_OUT in all_text(at)


def test_session_that_cannot_be_refreshed_locks_the_page():
    # The token expires in 10 s, so the very next page run must refresh it;
    # Supabase rejects the refresh token.
    FakeAuthClient.sign_in_session_expires_in = 10
    FakeAuthClient.refresh_error = AuthApiError(
        "Invalid Refresh Token", 400, "refresh_token_not_found"
    )

    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)

    assert "refresh_session" in FakeAuthClient.all_calls
    assert_login_screen(at)
    assert "Financial Setup" not in all_text(at)
    assert auth.MSG_SESSION_EXPIRED in all_text(at)


# --------------------------------------------------
# Step E: each user's own data on the dashboard
# --------------------------------------------------

def sample_profile(salary):
    return FinancialProfile(
        monthly_salary=salary,
        other_income=1000.5,
        current_savings=90000,
        fixed_expenses={"Rent": 12000},
        flexible_expenses={"Dining": 2500.75},
        monthly_savings_goal=8000,
        minimum_buffer=25000,
    )


def click(at, label):
    next(button for button in at.button if button.label == label).click().run()


CATEGORIES = ("fixed_expenses", "essential_expenses",
              "flexible_expenses", "other_expenses")


def expense_ids(at, category):
    return list(at.session_state[f"expense_ids_{category}"])


def expense_rows(at, category):
    """(name, amount) for each row, as shown in the widgets, in order."""
    return [
        (at.text_input(key=f"expense_name_{category}_{row_id}").value,
         at.number_input(key=f"expense_amount_{category}_{row_id}").value)
        for row_id in expense_ids(at, category)
    ]


def add_row(at, category, name=None, amount=None):
    """Click '+ Add Expense', then type into the new row like a user."""
    at.button(key=f"expense_add_{category}").click().run()
    row_id = expense_ids(at, category)[-1]
    if name is not None:
        at.text_input(key=f"expense_name_{category}_{row_id}").input(name).run()
    if amount is not None:
        at.number_input(key=f"expense_amount_{category}_{row_id}").set_value(amount).run()
    return row_id


def test_new_user_sees_empty_dashboard(fake_repositories):
    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)

    assert not at.exception
    for key in ("monthly_salary", "other_income", "current_savings",
                "monthly_savings_goal", "minimum_buffer"):
        assert at.number_input(key=key).value == 0.0
    for category in CATEGORIES:
        assert expense_ids(at, category) == []
    # No empty rows: the only text inputs are none at all (login form is gone).
    assert len(at.text_input) == 0
    assert button_labels(at).count("+ Add Expense") == 4
    assert "No fixed expenses yet." in all_text(at)
    assert "None" not in all_text(at)


def test_returning_user_sees_saved_values_including_paise(fake_repositories):
    fake_repositories.alice.replace_profile(sample_profile(61234.56))

    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)

    assert not at.exception
    assert at.number_input(key="monthly_salary").value == 61234.56
    assert at.number_input(key="other_income").value == 1000.5
    assert expense_rows(at, "fixed_expenses") == [("Rent", 12000.0)]
    assert expense_rows(at, "flexible_expenses") == [("Dining", 2500.75)]
    assert expense_rows(at, "essential_expenses") == []


def test_saved_expense_order_is_kept(fake_repositories):
    profile = sample_profile(50000)
    profile.fixed_expenses = {"Rent": 12000, "Internet": 999, "Insurance": 1500}
    fake_repositories.alice.replace_profile(profile)

    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)

    assert [name for name, _ in expense_rows(at, "fixed_expenses")] == [
        "Rent", "Internet", "Insurance",
    ]


def test_submit_saves_only_the_signed_in_users_profile(fake_repositories):
    fake_repositories.bob.replace_profile(sample_profile(43000))
    bob_before = fake_repositories.bob.get_profile()

    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)
    at.number_input(key="monthly_salary").set_value(55555.55).run()
    click(at, "Submit Financial Profile")

    assert not at.exception
    assert fake_repositories.alice.get_profile().monthly_salary == 55555.55
    assert fake_repositories.bob.get_profile() == bob_before
    assert {call["user_id"] for call in fake_repositories.opened_with} == {ALICE_ID}


def test_duplicate_expense_names_show_error_and_save_nothing(fake_repositories):
    # Same name in two different groups: the repository's existing check.
    fake_repositories.alice.replace_profile(sample_profile(50000))
    before = fake_repositories.alice.get_profile()

    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)
    add_row(at, "essential_expenses", "rent", 500.0)
    click(at, "Submit Financial Profile")

    assert not at.exception
    assert any("appears more than once" in str(e.value) for e in at.error)
    assert fake_repositories.alice.get_profile() == before
    assert "Submit Financial Profile" in button_labels(at)   # still logged in


# --------------------------------------------------
# Row-based expense inputs
# --------------------------------------------------
    assert on_dashboard(at)


def on_assistant_page(at):
    return len(at.chat_input) == 1 and "Submit Financial Profile" not in button_labels(at)


def on_dashboard(at):
    return len(at.chat_input) == 0 and "Submit Financial Profile" in button_labels(at)


def test_add_expense_rows_and_save_opens_the_assistant(fake_repositories):
    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)
    add_row(at, "fixed_expenses", "Rent", 12000.5)
    add_row(at, "flexible_expenses", "Gym", 1500.0)
    click(at, "Submit Financial Profile")

    assert not at.exception
    saved = fake_repositories.alice.get_profile()
    assert saved.fixed_expenses == {"Rent": 12000.5}
    assert saved.flexible_expenses == {"Gym": 1500.0}
    assert saved.essential_expenses == {} and saved.other_expenses == {}
    # Saved first, then moved to the AI Financial Assistant.
    assert on_assistant_page(at)

    # Coming back shows the saved values.
    at.switch_page("app.py").run()
    assert on_dashboard(at)
    assert expense_rows(at, "fixed_expenses") == [("Rent", 12000.5)]


def test_each_group_has_its_own_example_placeholder(fake_repositories):
    expected = {
        "fixed_expenses": "e.g. Rent, Internet, Loan EMI",
        "essential_expenses": "e.g. Groceries, Electricity, Medicines",
        "flexible_expenses": "e.g. Entertainment, Gym, Dining Out",
        "other_expenses": "e.g. Donations, Gifts, Miscellaneous",
    }
    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)

    for category in CATEGORIES:
        assert expense_ids(at, category) == []        # still no rows for a new user
    for category, placeholder in expected.items():
        row_id = add_row(at, category)
        name_input = at.text_input(key=f"expense_name_{category}_{row_id}")
        assert name_input.placeholder == placeholder
        assert name_input.value == ""                 # example text only, not a value

    # Placeholders are never saved: the four empty rows are ignored.
    click(at, "Submit Financial Profile")
    saved = fake_repositories.alice.get_profile()
    for category in CATEGORIES:
        assert getattr(saved, category) == {}


def test_new_row_starts_empty_not_zero(fake_repositories):
    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)
    add_row(at, "other_expenses")

    assert expense_rows(at, "other_expenses") == [("", None)]


def test_removing_one_row_keeps_the_others(fake_repositories):
    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)
    add_row(at, "fixed_expenses", "Rent", 12000.0)
    middle = add_row(at, "fixed_expenses", "Phone", 499.0)
    add_row(at, "fixed_expenses", "Internet", 999.0)
    add_row(at, "essential_expenses", "Groceries", 6000.0)

    at.button(key=f"expense_remove_fixed_expenses_{middle}").click().run()

    assert expense_rows(at, "fixed_expenses") == [("Rent", 12000.0), ("Internet", 999.0)]
    assert expense_rows(at, "essential_expenses") == [("Groceries", 6000.0)]
    assert f"expense_name_fixed_expenses_{middle}" not in at.session_state

    click(at, "Submit Financial Profile")
    saved = fake_repositories.alice.get_profile()
    assert list(saved.fixed_expenses.items()) == [("Rent", 12000.0), ("Internet", 999.0)]
    assert saved.essential_expenses == {"Groceries": 6000.0}


def test_new_rows_never_reuse_an_old_id(fake_repositories):
    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)
    first = add_row(at, "fixed_expenses", "Old", 1.0)
    at.button(key=f"expense_remove_fixed_expenses_{first}").click().run()
    second = add_row(at, "fixed_expenses")

    assert second != first
    assert expense_rows(at, "fixed_expenses") == [("", None)]   # nothing left over


def test_editing_an_existing_row_changes_only_that_row(fake_repositories):
    fake_repositories.alice.replace_profile(sample_profile(50000))

    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)
    rent_id = expense_ids(at, "fixed_expenses")[0]
    at.number_input(key=f"expense_amount_fixed_expenses_{rent_id}").set_value(13000.25).run()
    at.text_input(key=f"expense_name_fixed_expenses_{rent_id}").input("Flat rent").run()
    click(at, "Submit Financial Profile")

    saved = fake_repositories.alice.get_profile()
    assert saved.fixed_expenses == {"Flat rent": 13000.25}
    assert saved.flexible_expenses == {"Dining": 2500.75}
    assert saved.monthly_salary == 50000


@pytest.mark.parametrize("name, amount, expected", [
    ("Phone", None, "enter a monthly amount for 'Phone'"),
    ("", 499.0, "enter a name for the ₹499.00 expense"),
    ("   ", 499.0, "enter a name for the ₹499.00 expense"),
])
def test_incomplete_row_blocks_saving(fake_repositories, name, amount, expected):
    fake_repositories.alice.replace_profile(sample_profile(50000))
    before = fake_repositories.alice.get_profile()

    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)
    at.number_input(key="monthly_salary").set_value(1.0).run()   # would overwrite
    add_row(at, "flexible_expenses", name, amount)
    opened_before = fake_repositories.alice.opened
    click(at, "Submit Financial Profile")

    assert not at.exception
    errors = [str(e.value) for e in at.error]
    assert any(expected in e and e.startswith("Flexible Expenses") for e in errors)
    assert fake_repositories.alice.get_profile() == before      # nothing saved
    assert fake_repositories.alice.opened == opened_before      # not even opened
    assert on_dashboard(at)                                     # stayed
    assert expense_rows(at, "flexible_expenses")[-1] == (name, amount)  # input kept


def test_completely_blank_row_is_ignored(fake_repositories):
    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)
    add_row(at, "fixed_expenses", "Rent", 12000.0)
    add_row(at, "fixed_expenses")
    click(at, "Submit Financial Profile")

    assert not at.error
    assert fake_repositories.alice.get_profile().fixed_expenses == {"Rent": 12000.0}


@pytest.mark.parametrize("second_name", ["Rent", " rent ", "RENT"])
def test_duplicate_name_in_the_same_group_is_rejected(fake_repositories, second_name):
    fake_repositories.alice.replace_profile(sample_profile(50000))
    before = fake_repositories.alice.get_profile()

    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)
    add_row(at, "fixed_expenses", second_name, 100.0)   # "Rent" is already there
    click(at, "Submit Financial Profile")

    assert not at.exception
    assert any(
        str(e.value).startswith("Fixed Expenses") and "appears more than once" in str(e.value)
        for e in at.error
    )
    assert fake_repositories.alice.get_profile() == before


def test_expense_name_length_matches_the_database_limit(fake_repositories):
    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)
    row_id = add_row(at, "fixed_expenses")

    assert at.text_input(key=f"expense_name_fixed_expenses_{row_id}").max_chars == 100


def test_unsaved_input_survives_a_visit_to_the_assistant(fake_repositories):
    """Regression: values used to reset to 0 after visiting another page."""
    fake_repositories.alice.replace_profile(sample_profile(50000))
    before = fake_repositories.alice.get_profile()

    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)
    at.number_input(key="monthly_salary").set_value(65000.0).run()
    at.number_input(key="minimum_buffer").set_value(30000.0).run()
    rent_id = expense_ids(at, "fixed_expenses")[0]
    at.number_input(key=f"expense_amount_fixed_expenses_{rent_id}").set_value(12500.0).run()
    add_row(at, "other_expenses", "Phone", 499.0)
    add_row(at, "essential_expenses", "Half done")

    at.switch_page(ASSISTANT_PAGE).run()
    at.run()                                   # a second run on the other page
    at.switch_page("app.py").run()

    assert not at.exception
    assert at.number_input(key="monthly_salary").value == 65000.0
    assert at.number_input(key="other_income").value == 1000.5
    assert at.number_input(key="current_savings").value == 90000
    assert at.number_input(key="monthly_savings_goal").value == 8000
    assert at.number_input(key="minimum_buffer").value == 30000.0
    assert expense_rows(at, "fixed_expenses") == [("Rent", 12500.0)]
    assert expense_rows(at, "flexible_expenses") == [("Dining", 2500.75)]
    assert expense_rows(at, "other_expenses") == [("Phone", 499.0)]
    assert expense_rows(at, "essential_expenses") == [("Half done", None)]
    assert fake_repositories.alice.get_profile() == before   # nothing saved yet

    # And it can still be saved afterwards.
    at.button(key=f"expense_remove_essential_expenses_{expense_ids(at, 'essential_expenses')[0]}").click().run()
    click(at, "Submit Financial Profile")
    saved = fake_repositories.alice.get_profile()
    assert saved.monthly_salary == 65000.0
    assert saved.other_expenses == {"Phone": 499.0}
    assert saved.fixed_expenses == {"Rent": 12500.0}


def test_logout_then_bob_sees_none_of_alices_unsaved_input(fake_repositories):
    fake_repositories.alice.replace_profile(sample_profile(50000))
    alice_before = fake_repositories.alice.get_profile()

    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)
    at.number_input(key="monthly_salary").set_value(77777.0).run()
    add_row(at, "fixed_expenses", "Alice secret", 321.0)
    at.button(key="auth_logout_button").click().run()
    log_in(at, BOB_EMAIL)

    assert not at.exception
    assert at.number_input(key="monthly_salary").value == 0.0
    for category in CATEGORIES:
        assert expense_rows(at, category) == []
    assert "Alice secret" not in all_text(at)
    assert "Alice secret" not in at.session_state.to_dict().values()
    assert 77777.0 not in at.session_state.to_dict().values()
    assert fake_repositories.alice.get_profile() == alice_before
    assert fake_repositories.bob.get_profile().fixed_expenses == {}


def test_auth_error_while_loading_shows_session_expired(fake_repositories):
    fake_repositories.alice.fail_on["get_profile"] = RepositoryAuthError()

    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)

    assert_login_screen(at)
    assert auth.MSG_SESSION_EXPIRED in all_text(at)
    assert "monthly_salary" not in at.session_state


def test_permission_error_while_loading_keeps_user_logged_in(fake_repositories):
    fake_repositories.alice.fail_on["get_profile"] = RepositoryPermissionError()

    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)

    assert not at.exception
    assert RepositoryPermissionError.default_message in all_text(at)
    assert "Log out" in button_labels(at)
    # No empty form that could overwrite the saved profile.
    assert "Submit Financial Profile" not in button_labels(at)
    assert auth.MSG_SESSION_EXPIRED not in all_text(at)


def test_auth_error_while_saving_shows_session_expired(fake_repositories):
    fake_repositories.alice.fail_on["replace_profile"] = RepositoryAuthError()

    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)
    click(at, "Submit Financial Profile")

    assert_login_screen(at)
    assert auth.MSG_SESSION_EXPIRED in all_text(at)


def test_unavailable_database_while_saving_shows_safe_message(fake_repositories):
    fake_repositories.alice.fail_on["replace_profile"] = RepositoryUnavailableError()

    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)
    click(at, "Submit Financial Profile")

    assert not at.exception
    assert RepositoryUnavailableError.default_message in all_text(at)
    assert "Log out" in button_labels(at)
    assert on_dashboard(at)


def test_planted_user_id_in_session_state_is_ignored(fake_repositories):
    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)
    at.session_state["user_id"] = BOB_ID
    click(at, "Submit Financial Profile")

    assert {call["user_id"] for call in fake_repositories.opened_with} == {ALICE_ID}
    assert fake_repositories.bob.opened == 0


# --------------------------------------------------
# Step E: the assistant and conversation continuity
# --------------------------------------------------

def open_assistant(email=ALICE_EMAIL):
    """Log in on the dashboard, then move to the assistant page."""
    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at, email)
    at.switch_page(ASSISTANT_PAGE).run()
    assert not at.exception
    return at


def test_first_message_after_login_starts_new_conversation(fake_repositories, fake_openai):
    fake_repositories.alice.set_previous_response_id("resp_OLD_conversation")

    at = open_assistant()
    send_message(at, "hello")

    first = fake_openai.user_requests()[0]
    assert "previous_response_id" not in first                 # new conversation
    assert fake_repositories.alice.get_previous_response_id() == "resp_FAKE_1"
    assert at.session_state["conversation_started"] is True
    assert "Fake answer." in all_text(at)


def test_later_messages_continue_the_saved_conversation(fake_repositories, fake_openai):
    at = open_assistant()
    send_message(at, "hello")
    send_message(at, "and again")

    second = fake_openai.user_requests()[1]
    assert second["previous_response_id"] == "resp_FAKE_1"
    assert fake_repositories.alice.get_previous_response_id() == "resp_FAKE_2"


def test_clear_chat_starts_a_new_conversation(fake_repositories, fake_openai):
    at = open_assistant()
    send_message(at, "hello")
    click(at, "Clear Chat")
    send_message(at, "fresh start")

    assert "previous_response_id" not in fake_openai.user_requests()[1]
    assert fake_repositories.alice.get_previous_response_id() == "resp_FAKE_2"


def test_voice_language_choice_survives_visiting_the_dashboard():
    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)
    at.switch_page(ASSISTANT_PAGE).run()

    selector = at.selectbox(key="voice_language_select")
    assert selector.options == [
        "English", "Hindi", "Hinglish", "Marathi", "Gujarati", "Odia",
        "Kannada",
    ]
    assert selector.value == "English"

    selector.set_value("Marathi").run()
    at.switch_page("app.py").run()
    at.switch_page(ASSISTANT_PAGE).run()

    assert not at.exception
    assert at.selectbox(key="voice_language_select").value == "Marathi"


def test_typed_chat_works_without_a_sarvam_key(monkeypatch, fake_openai):
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    at = open_assistant()
    send_message(at, "hello")

    assert not at.exception
    assert "Fake answer." in all_text(at)
    assert len(fake_openai.user_requests()) == 1


def record_voice(at, monkeypatch, transcript):
    """Act as if the user recorded a message that Sarvam heard as `transcript`."""
    recording = SimpleNamespace(audio=SimpleNamespace(size=1000), text="")
    with monkeypatch.context() as patch:
        patch.setattr(st, "chat_input", lambda *args, **kwargs: recording)
        patch.setattr(speech, "transcribe_audio", lambda audio, language: transcript)
        at.run()
    at.run()    # the real chat box is back; also a plain page rerun
    assert not at.exception


def sent_messages(fake_openai):
    return [request["input"] for request in fake_openai.user_requests()]


def test_voice_transcript_waits_for_review(monkeypatch, fake_openai):
    at = open_assistant()
    record_voice(at, monkeypatch, "add 15000 for gym")

    assert at.text_area[0].value == "add 15000 for gym"
    assert {"Send", "Cancel"} <= set(button_labels(at))
    assert fake_openai.requests == []


def test_only_the_reviewed_text_is_sent_and_only_once(monkeypatch, fake_openai):
    at = open_assistant()
    record_voice(at, monkeypatch, "spend 15000")

    # An empty message is refused and the transcript keeps waiting.
    at.text_area[0].set_value("   ")
    click(at, "Send")
    assert fake_openai.requests == []
    assert "empty" in at.warning[0].value

    at.text_area[0].set_value("spend 1500")
    click(at, "Send")
    assert not at.exception
    assert sent_messages(fake_openai) == ["spend 1500"]
    assert len(at.text_area) == 0

    at.run()
    assert sent_messages(fake_openai) == ["spend 1500"]


@pytest.mark.parametrize("button", ["Cancel", "Clear Chat"])
def test_discarded_transcript_is_never_sent(monkeypatch, fake_openai, button):
    at = open_assistant()
    record_voice(at, monkeypatch, "add 15000 for gym")
    click(at, button)
    at.run()

    assert not at.exception
    assert len(at.text_area) == 0
    assert "pending_transcript" not in at.session_state
    assert fake_openai.requests == []


def test_typed_message_works_while_a_transcript_waits(monkeypatch, fake_openai):
    at = open_assistant()
    record_voice(at, monkeypatch, "voice words")
    send_message(at, "typed words")

    assert not at.exception
    assert sent_messages(fake_openai) == ["typed words"]
    assert at.text_area[0].value == "voice words"


# --------------------------------------------------
# Listen button: Bulbul audio for assistant answers
# --------------------------------------------------

def fake_wav(text, language_code):
    """Audio that says which text and language it was made from."""
    return b"RIFF" + f"{language_code}:{text}".encode()


@pytest.fixture
def bulbul(monkeypatch):
    """Fake Sarvam server. The real synthesize_speech() still runs.

    Set `error` to make every request fail. `requests` counts API calls.
    """
    fake = SimpleNamespace(requests=[], error=None)

    def fake_post(url, **kwargs):
        assert url == speech.SARVAM_TTS_URL
        fake.requests.append(kwargs["json"])
        if fake.error:
            raise fake.error
        audio = fake_wav(kwargs["json"]["text"], kwargs["json"]["language_code"])
        return httpx.Response(
            200,
            json={"audios": [base64.b64encode(audio).decode()]},
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(speech.httpx, "post", fake_post)
    monkeypatch.setenv("SARVAM_API_KEY", "FAKE-sarvam-key")
    return fake


@pytest.fixture
def players(monkeypatch):
    """Replace the browser buttons with an ordinary Streamlit button.

    AppTest has no browser. Pause, Resume and Stop run only there and are
    tested in test_speech_player.py. This fixture returns the latest data
    sent to each answer's buttons. Unlike the real button, this one calls
    Python on EVERY click, so it also proves that Python never pays twice.
    """
    shown = {}

    def fake_player(*, key, data, on_listen_change):
        shown[key] = data
        st.button("Listen", key=f"fake_{key}", on_click=on_listen_change)

    monkeypatch.setattr(speech_player, "speech_player", fake_player)
    return shown


def audio_of(players, position):
    """The audio the buttons of one answer would play, or None."""
    audio = players[f"listen_{position}"]["audio"]
    return audio and base64.b64decode(audio)


def open_chat_with_two_answers():
    at = open_assistant()
    at.session_state["chat_messages"] = [
        {"role": "user", "content": "question one"},
        {"role": "assistant", "content": "Answer one."},
        {"role": "user", "content": "question two"},
        {"role": "assistant", "content": "Answer two."},
    ]
    at.run()
    assert not at.exception
    return at


def listen(at, position):
    at.button(key=f"fake_listen_{position}").click().run()
    assert not at.exception


def choose_language(at, language):
    at.selectbox(key="voice_language_select").set_value(language).run()


def test_real_speech_buttons_replace_the_old_browser_voice():
    at = open_assistant()
    send_message(at, "hello")
    at.run()

    assert not at.exception
    assert len(at.get("bidi_component")) == 1
    assert len(at.get("iframe")) == 0
    assert len(at.get("audio")) == 0


def test_listen_makes_audio_only_when_clicked(bulbul, players):
    at = open_assistant()
    send_message(at, "hello")
    at.run()

    # Buttons for the one answer, none for the user's message.
    assert list(players) == ["listen_1"]
    assert audio_of(players, 1) is None
    assert bulbul.requests == []

    listen(at, 1)

    assert [request["text"] for request in bulbul.requests] == ["Fake answer."]
    assert bulbul.requests[0]["pace"] == 1.2
    assert audio_of(players, 1) == fake_wav("Fake answer.", "en-IN")


def test_listen_works_right_after_the_answer_appears(bulbul, players):
    at = open_assistant()
    send_message(at, "hello")
    listen(at, 1)      # no page rerun in between

    assert audio_of(players, 1) == fake_wav("Fake answer.", "en-IN")


def test_repeated_clicks_reuse_the_saved_audio(bulbul, players):
    at = open_chat_with_two_answers()
    listen(at, 1)
    clip = players["listen_1"]["clip"]
    listen(at, 1)
    at.run()
    send_message(at, "another question")
    listen(at, 1)

    assert len(bulbul.requests) == 1
    assert audio_of(players, 1) == fake_wav("Answer one.", "en-IN")
    # Same ID, so the browser knows it is still the same recording.
    assert players["listen_1"]["clip"] == clip


def test_interrupted_run_keeps_the_audio(bulbul, players, monkeypatch):
    """The run can be stopped as soon as the paid audio has arrived."""
    at = open_chat_with_two_answers()

    def interrupted_player(*, key, data, on_listen_change):
        if data["audio"]:
            st.stop()
        st.button("Listen", key=f"fake_{key}", on_click=on_listen_change)

    with monkeypatch.context() as patch:
        patch.setattr(speech_player, "speech_player", interrupted_player)
        at.run()
        listen(at, 1)
    assert audio_of(players, 1) is None

    at.run()

    assert len(bulbul.requests) == 1
    assert audio_of(players, 1) == fake_wav("Answer one.", "en-IN")


def test_each_answer_has_its_own_audio(bulbul, players):
    at = open_chat_with_two_answers()

    listen(at, 3)
    assert audio_of(players, 1) is None
    assert audio_of(players, 3) == fake_wav("Answer two.", "en-IN")

    listen(at, 1)
    assert audio_of(players, 1) == fake_wav("Answer one.", "en-IN")
    assert audio_of(players, 3) == fake_wav("Answer two.", "en-IN")
    assert players["listen_1"]["clip"] != players["listen_3"]["clip"]


def test_changing_language_never_plays_the_old_language(bulbul, players):
    at = open_chat_with_two_answers()
    listen(at, 1)
    english_clip = players["listen_1"]["clip"]

    choose_language(at, "Hindi")
    assert audio_of(players, 1) is None
    assert players["listen_1"]["clip"] != english_clip
    assert len(bulbul.requests) == 1

    listen(at, 1)
    assert audio_of(players, 1) == fake_wav("Answer one.", "hi-IN")
    assert bulbul.requests[1]["pace"] == 1.0

    # Going back to English reuses the first audio.
    choose_language(at, "English")
    assert audio_of(players, 1) == fake_wav("Answer one.", "en-IN")
    assert players["listen_1"]["clip"] == english_clip
    assert len(bulbul.requests) == 2


def test_changed_voice_settings_never_reuse_old_audio(bulbul, players, monkeypatch):
    at = open_chat_with_two_answers()
    listen(at, 1)

    monkeypatch.setitem(
        speech.SPEECH_VOICES, "English",
        {**speech.SPEECH_VOICES["English"], "pace": 1.4},
    )
    at.run()
    assert audio_of(players, 1) is None

    listen(at, 1)
    assert [request["pace"] for request in bulbul.requests] == [1.2, 1.4]


@pytest.mark.parametrize("error", [
    httpx.ReadTimeout("SECRET detail"),
    RuntimeError("SECRET detail"),      # not expected by speech.py
])
def test_listen_failure_keeps_the_chat_working(bulbul, players, error):
    at = open_chat_with_two_answers()
    bulbul.error = error
    attempts = players["listen_1"]["attempts"]
    listen(at, 1)

    assert [message.value for message in at.error] == [
        "Audio is unavailable right now. You can still read the answer."
    ]
    assert audio_of(players, 1) is None
    # The changed number tells the button to stop saying "Preparing audio...".
    assert players["listen_1"]["attempts"] == attempts + 1

    at.run()
    assert len(bulbul.requests) == 1    # no automatic retry
    assert "Answer one." in all_text(at) and "Answer two." in all_text(at)
    assert "SECRET" not in all_text(at)

    send_message(at, "still working?")
    assert not at.exception
    assert "Fake answer." in all_text(at)

    # The failure was not saved: the user can try again.
    bulbul.error = None
    listen(at, 1)
    assert audio_of(players, 1) == fake_wav("Answer one.", "en-IN")


def test_clear_chat_removes_saved_audio(bulbul, players):
    at = open_assistant()
    send_message(at, "hello")
    listen(at, 1)
    old_clip = players["listen_1"]["clip"]

    click(at, "Clear Chat")
    assert at.session_state["chat_messages"] == []

    # The next answer has the same position but starts without audio.
    send_message(at, "hello again")
    assert audio_of(players, 1) is None
    assert players["listen_1"]["clip"] != old_clip
    listen(at, 1)
    assert len(bulbul.requests) == 2


def test_logout_removes_saved_audio(bulbul, players):
    at = open_assistant()
    send_message(at, "hello")
    listen(at, 1)
    assert list(at.session_state["chat_messages"][1]["audio"].values()) == [
        fake_wav("Fake answer.", "en-IN"),
    ]

    at.button(key="auth_logout_button").click().run()

    assert_login_screen(at)
    assert "chat_messages" not in at.session_state


def test_logout_and_login_again_starts_a_new_conversation(fake_repositories, fake_openai):
    at = open_assistant()
    send_message(at, "hello")
    at.button(key="auth_logout_button").click().run()
    log_in(at)
    send_message(at, "back again")

    assert "previous_response_id" not in fake_openai.user_requests()[1]


def test_tool_calls_change_only_the_signed_in_users_data(fake_repositories):
    fake_repositories.bob.replace_profile(sample_profile(43000))
    bob_before = fake_repositories.bob.get_profile()

    at = open_assistant()
    send_message(at, "add my gym expense")

    assert fake_repositories.alice.get_profile().flexible_expenses == {"gym": 1500}
    assert fake_repositories.bob.get_profile() == bob_before


def test_alice_then_bob_on_the_same_browser_session(fake_repositories, fake_openai):
    fake_repositories.alice.replace_profile(sample_profile(61000))
    fake_repositories.alice.add_event(
        FinancialEvent(name="Alice trip", event_type="one_time_expense", amount=9000)
    )
    fake_repositories.bob.set_previous_response_id("resp_BOB_old")

    at = open_assistant(ALICE_EMAIL)
    send_message(at, "hello")
    at.button(key="auth_logout_button").click().run()

    log_in(at, BOB_EMAIL)
    send_message(at, "hi, I am the next user")

    bob_request = fake_openai.user_requests()[1]
    assert "previous_response_id" not in bob_request          # not Alice's, not old
    assert fake_repositories.bob.get_previous_response_id() == "resp_FAKE_2"
    assert fake_repositories.alice.get_previous_response_id() == "resp_FAKE_1"
    assert fake_repositories.bob.get_scenario().events == []
    assert at.session_state["chat_messages"][0]["content"] == "hi, I am the next user"

    at.switch_page("app.py").run()
    assert at.number_input(key="monthly_salary").value == 0.0  # Bob, not Alice


def test_auth_error_during_chat_shows_session_expired(fake_repositories):
    fake_repositories.alice.fail_on["set_previous_response_id"] = RepositoryAuthError()

    at = open_assistant()
    send_message(at, "hello")

    assert_login_screen(at)
    assert auth.MSG_SESSION_EXPIRED in all_text(at)
    assert "conversation_started" not in at.session_state


def test_permission_error_during_chat_keeps_user_logged_in(fake_repositories):
    fake_repositories.alice.fail_on["set_previous_response_id"] = RepositoryPermissionError()

    at = open_assistant()
    send_message(at, "hello")

    assert not at.exception
    assert RepositoryPermissionError.default_message in all_text(at)
    assert "Log out" in button_labels(at)
    assert auth.MSG_SESSION_EXPIRED not in all_text(at)
    # The ID was not saved, so the conversation is not marked as started.
    assert "conversation_started" not in at.session_state


def test_auth_error_reading_conversation_id_shows_session_expired(fake_repositories, fake_openai):
    at = open_assistant()
    send_message(at, "hello")
    fake_repositories.alice.fail_on["get_previous_response_id"] = RepositoryAuthError()
    send_message(at, "second")

    assert_login_screen(at)
    assert auth.MSG_SESSION_EXPIRED in all_text(at)
    assert len(fake_openai.user_requests()) == 1    # no OpenAI call after the failure


def test_assistant_page_uses_only_the_signed_in_users_repository(fake_repositories):
    import mcp_server

    # The temporary shared default was removed in Step F.
    assert not hasattr(mcp_server, "default_repository")

    at = open_assistant()
    send_message(at, "add my gym expense")

    assert "gym" in fake_repositories.alice.get_profile().flexible_expenses


def test_tokens_and_user_ids_never_appear_on_the_page(fake_repositories):
    at = open_assistant()
    send_message(at, "hello")
    at.switch_page("app.py").run()

    text = all_text(at)
    for secret in ("FAKE_ACCESS", "FAKE_REFRESH", ALICE_ID):
        assert secret not in text


# --------------------------------------------------
# Account switching and sign-up (regression tests)
# --------------------------------------------------

CAROL_ID = "33333333-3333-3333-3333-333333333333"
CAROL_EMAIL = "carol@example.test"


def test_logout_on_assistant_then_bob_then_carol_each_start_clean(fake_repositories, monkeypatch):
    """Unsaved, page-persisted dashboard input must not survive any logout,
    including a logout from the Assistant page while the dashboard is hidden."""
    monkeypatch.setitem(USER_IDS, CAROL_EMAIL, CAROL_ID)
    carol = FakeUserRepository()
    factory = auth.repository_factory

    def factory_with_carol(config, access_token, user_id):
        if user_id == CAROL_ID:
            carol.opened += 1
            return carol
        return factory(config, access_token, user_id)

    monkeypatch.setattr(auth, "repository_factory", factory_with_carol)
    fake_repositories.alice.replace_profile(sample_profile(80000))
    alice_before = fake_repositories.alice.get_profile()

    def assert_clean_dashboard(at):
        assert not at.exception
        for key in ("monthly_salary", "other_income", "current_savings",
                    "monthly_savings_goal", "minimum_buffer"):
            assert at.number_input(key=key).value == 0.0
        for category in CATEGORIES:
            assert expense_rows(at, category) == []
        assert button_labels(at).count("+ Add Expense") == 4
        state_values = list(at.session_state.to_dict().values())
        for leftover in ("Rent", "Dining", "Alice unsaved", "Bob unsaved",
                         77777.0, 80000, 12000.0):
            assert leftover not in state_values

    # Alice: unsaved changes on the dashboard, then log out on the Assistant.
    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)
    at.number_input(key="monthly_salary").set_value(77777.0).run()
    add_row(at, "essential_expenses", "Alice unsaved", 8000.0)
    at.switch_page(ASSISTANT_PAGE).run()
    at.button(key="auth_logout_button").click().run()
    assert_login_screen(at)

    # Bob logs in on the Assistant page, then opens the dashboard.
    log_in(at, BOB_EMAIL)
    at.switch_page("app.py").run()
    assert_clean_dashboard(at)
    add_row(at, "fixed_expenses", "Bob unsaved", 1.0)
    at.button(key="auth_logout_button").click().run()

    # A third, brand-new account.
    log_in(at, CAROL_EMAIL)
    assert_clean_dashboard(at)
    assert "Bob unsaved" not in all_text(at)

    # Nothing was saved for anyone along the way.
    assert fake_repositories.alice.get_profile() == alice_before
    assert fake_repositories.bob.get_profile().fixed_expenses == {}
    assert carol.get_profile().fixed_expenses == {}
    assert carol.opened == carol.closed


def test_signup_with_email_confirmation_shows_check_email_message(monkeypatch):
    def sign_up(self, credentials):
        FakeAuthClient.all_calls.append("sign_up")
        # Email confirmation ON: Supabase returns a user but no session.
        return SimpleNamespace(session=None, user=SimpleNamespace(id=CAROL_ID))

    monkeypatch.setattr(FakeAuthClient, "sign_up", sign_up, raising=False)

    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    at.text_input(key="signup_email").input(CAROL_EMAIL)
    at.text_input(key="signup_password").input(PASSWORD)
    next(b for b in at.button if b.label == "Create account").click().run()

    assert not at.exception
    assert FakeAuthClient.all_calls == ["sign_up"]
    assert [s.value for s in at.success] == [auth.MSG_CHECK_EMAIL]
    assert not at.error

    # The message is shown ABOVE the tabs (not inside a tab), so it is
    # visible whichever tab the browser has open.
    def contains(node, element_class):
        if isinstance(node, element_class):
            return True
        return any(contains(child, element_class)
                   for child in getattr(node, "children", {}).values())

    top_level = list(at.main.children.values())
    message_position = next(i for i, node in enumerate(top_level) if contains(node, Success))
    tabs_position = next(i for i, node in enumerate(top_level) if contains(node, Tab))
    assert message_position < tabs_position
    # Not logged in yet: still the login screen, no dashboard.
    assert_login_screen(at)
    assert auth.SESSION_KEY not in at.session_state


# --------------------------------------------------
# Assistant-to-Dashboard synchronisation
# --------------------------------------------------

def fake_tool_model(monkeypatch, tool_name, arguments):
    """A fake model that calls ONE real MCP tool for each user message."""
    def fake(openai_client, request_id, **kwargs):
        if isinstance(kwargs["input"], str):
            call = SimpleNamespace(
                type="function_call", name=tool_name,
                arguments=json.dumps(arguments), call_id="call_1",
            )
            return SimpleNamespace(output=[call], id="resp_FAKE_tool")
        return SimpleNamespace(output=[], output_text="Done.", id="resp_FAKE_done")

    monkeypatch.setattr(llm_agent, "create_openai_response", fake)


def set_profile_arguments(**changes):
    """set_profile arguments for sample_profile(50000) with some changes."""
    arguments = {
        "monthly_salary": 50000, "other_income": 1000.5, "current_savings": 90000,
        "fixed_expenses": {"Rent": 12000}, "essential_expenses": {},
        "flexible_expenses": {"Dining": 2500.75}, "other_expenses": {},
        "monthly_savings_goal": 8000, "minimum_buffer": 25000,
    }
    arguments.update(changes)
    return arguments


def dashboard_then_assistant(fake_repositories):
    """Alice (saved sample profile) opens the dashboard, then the assistant."""
    fake_repositories.alice.replace_profile(sample_profile(50000))
    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)
    assert expense_rows(at, "fixed_expenses") == [("Rent", 12000.0)]   # loaded
    at.switch_page(ASSISTANT_PAGE).run()
    return at


def back_to_dashboard(at):
    at.switch_page("app.py").run()
    assert not at.exception
    assert on_dashboard(at)


def test_assistant_added_expense_appears_and_is_not_removed_by_submit(fake_repositories):
    at = dashboard_then_assistant(fake_repositories)
    send_message(at, "add my gym expense")             # FakeOpenAI: add_expense gym 1500
    assert "gym" in fake_repositories.alice.get_profile().flexible_expenses

    back_to_dashboard(at)
    assert expense_rows(at, "flexible_expenses") == [("Dining", 2500.75), ("gym", 1500.0)]
    assert "latest changes saved by the AI Financial Assistant" in all_text(at)

    click(at, "Submit Financial Profile")
    assert on_assistant_page(at)
    assert fake_repositories.alice.get_profile().flexible_expenses == {
        "Dining": 2500.75, "gym": 1500.0,
    }


def test_assistant_updated_expense_and_income_appear_on_dashboard(fake_repositories, monkeypatch):
    at = dashboard_then_assistant(fake_repositories)
    fake_tool_model(monkeypatch, "set_profile", set_profile_arguments(
        monthly_salary=70000, fixed_expenses={"Rent": 15000},
    ))
    send_message(at, "my rent is now 15000 and salary 70000")

    back_to_dashboard(at)
    assert at.number_input(key="monthly_salary").value == 70000.0
    assert expense_rows(at, "fixed_expenses") == [("Rent", 15000.0)]
    assert expense_rows(at, "flexible_expenses") == [("Dining", 2500.75)]


def test_assistant_deleted_expense_disappears_from_dashboard(fake_repositories, monkeypatch):
    at = dashboard_then_assistant(fake_repositories)
    fake_tool_model(monkeypatch, "set_profile", set_profile_arguments(flexible_expenses={}))
    send_message(at, "remove dining")

    back_to_dashboard(at)
    assert expense_rows(at, "flexible_expenses") == []
    click(at, "Submit Financial Profile")
    assert fake_repositories.alice.get_profile().flexible_expenses == {}


def test_change_saved_before_a_failed_reply_still_appears(fake_repositories):
    at = dashboard_then_assistant(fake_repositories)
    fake_repositories.alice.fail_on["set_previous_response_id"] = RepositoryPermissionError()
    send_message(at, "add my gym expense")             # tool saved gym, then reply failed
    fake_repositories.alice.fail_on.clear()

    back_to_dashboard(at)
    assert ("gym", 1500.0) in expense_rows(at, "flexible_expenses")


def test_unsaved_edits_are_kept_but_cannot_overwrite_assistant_changes(fake_repositories):
    fake_repositories.alice.replace_profile(sample_profile(50000))
    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)
    at.number_input(key="monthly_salary").set_value(99999.0).run()      # unsaved edit
    at.switch_page(ASSISTANT_PAGE).run()
    send_message(at, "add my gym expense")
    saved_after_assistant = fake_repositories.alice.get_profile()

    back_to_dashboard(at)
    # The unsaved edit is still there and the user is warned.
    assert at.number_input(key="monthly_salary").value == 99999.0
    assert any("changed in the AI Financial Assistant" in str(w.value) for w in at.warning)
    assert "Load latest saved profile" in button_labels(at)

    # Submitting would overwrite the gym expense, so nothing is saved.
    click(at, "Submit Financial Profile")
    assert on_dashboard(at)
    assert any("Nothing was saved" in str(e.value) for e in at.error)
    assert fake_repositories.alice.get_profile() == saved_after_assistant

    # Loading the latest profile shows the Assistant's change; then saving works.
    at.button(key="reload_profile_button").click().run()
    assert not at.warning
    assert at.number_input(key="monthly_salary").value == 50000.0
    assert ("gym", 1500.0) in expense_rows(at, "flexible_expenses")
    at.number_input(key="monthly_salary").set_value(60000.0).run()
    click(at, "Submit Financial Profile")
    assert on_assistant_page(at)
    saved = fake_repositories.alice.get_profile()
    assert saved.monthly_salary == 60000.0
    assert saved.flexible_expenses == {"Dining": 2500.75, "gym": 1500.0}


def test_chat_without_profile_change_keeps_unsaved_edits_saveable(fake_repositories):
    fake_repositories.alice.replace_profile(sample_profile(50000))
    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)
    at.number_input(key="monthly_salary").set_value(65000.0).run()
    add_row(at, "other_expenses", "Gifts", 700.0)
    at.switch_page(ASSISTANT_PAGE).run()
    send_message(at, "hello")                          # no tool call

    back_to_dashboard(at)
    assert not at.warning
    assert at.number_input(key="monthly_salary").value == 65000.0
    assert expense_rows(at, "other_expenses") == [("Gifts", 700.0)]
    click(at, "Submit Financial Profile")
    assert on_assistant_page(at)
    saved = fake_repositories.alice.get_profile()
    assert saved.monthly_salary == 65000.0 and saved.other_expenses == {"Gifts": 700.0}


def test_submit_refuses_a_profile_changed_elsewhere(fake_repositories):
    # For example a change through the API or another browser tab.
    fake_repositories.alice.replace_profile(sample_profile(50000))
    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)
    fake_repositories.alice.add_expense("Phone", 499, "other")
    changed = fake_repositories.alice.get_profile()

    click(at, "Submit Financial Profile")

    assert on_dashboard(at)
    assert any("Nothing was saved" in str(e.value) for e in at.error)
    assert fake_repositories.alice.get_profile() == changed


def test_assistant_change_then_logout_does_not_reach_the_next_user(fake_repositories):
    at = dashboard_then_assistant(fake_repositories)
    send_message(at, "add my gym expense")
    at.button(key="auth_logout_button").click().run()
    log_in(at, BOB_EMAIL)
    back_to_dashboard(at)

    assert at.number_input(key="monthly_salary").value == 0.0
    for category in CATEGORIES:
        assert expense_rows(at, category) == []
    assert not at.warning
    assert "latest changes saved by the AI Financial Assistant" not in all_text(at)
    assert "profile_check_needed" not in at.session_state
    assert "gym" not in fake_repositories.bob.get_profile().flexible_expenses


# --------------------------------------------------
# Password guidance on the sign-up form
# --------------------------------------------------

def test_signup_form_explains_minimum_password_length(monkeypatch):
    def sign_up(self, credentials):
        FakeAuthClient.all_calls.append("sign_up")
        return SimpleNamespace(session=None, user=None)

    monkeypatch.setattr(FakeAuthClient, "sign_up", sign_up, raising=False)
    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    assert "Password must be at least 8 characters long." in all_text(at)  # hint

    at.text_input(key="signup_email").input(CAROL_EMAIL)
    at.text_input(key="signup_password").input("short7!")
    next(b for b in at.button if b.label == "Create account").click().run()

    assert [str(e.value) for e in at.error] == ["Password must be at least 8 characters long."]
    assert FakeAuthClient.all_calls == []          # Supabase was not contacted
    assert_login_screen(at)


# --------------------------------------------------
# Profile updates
# --------------------------------------------------

def test_updating_income_and_savings_persists(fake_repositories):
    fake_repositories.alice.replace_profile(sample_profile(50000))
    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)
    for key, value in (("monthly_salary", 52000.5), ("other_income", 0.0),
                       ("current_savings", 120000.0), ("monthly_savings_goal", 9000.0),
                       ("minimum_buffer", 30000.25)):
        at.number_input(key=key).set_value(value).run()
    click(at, "Submit Financial Profile")

    assert on_assistant_page(at)
    saved = fake_repositories.alice.get_profile()
    assert (saved.monthly_salary, saved.other_income, saved.current_savings,
            saved.monthly_savings_goal, saved.minimum_buffer) == (
        52000.5, 0.0, 120000.0, 9000.0, 30000.25)
    assert saved.fixed_expenses == {"Rent": 12000.0}

    back_to_dashboard(at)                              # latest values shown
    assert at.number_input(key="minimum_buffer").value == 30000.25


def test_first_time_user_can_submit_an_empty_zero_profile(fake_repositories):
    at = AppTest.from_file(APP_FILE, default_timeout=TIMEOUT).run()
    log_in(at)
    click(at, "Submit Financial Profile")

    assert not at.exception
    assert on_assistant_page(at)
    saved = fake_repositories.alice.get_profile()
    assert saved.monthly_salary == 0.0
    for category in CATEGORIES:
        assert getattr(saved, category) == {}
