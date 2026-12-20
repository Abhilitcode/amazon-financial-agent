"""Offline tests for src/engine/supabase_repository.py.

No real Supabase project is contacted. Every HTTP request made by the REAL
`postgrest` library is answered by FakeSupabase below, a small in-memory
imitation of Supabase's REST API (PostgREST) that:

    * accepts only the publishable test key and the fake users' tokens;
    * imitates Row Level Security: a request only sees and changes rows
      whose user_id is the token's user, and cannot insert rows for
      another user (error 42501);
    * imitates the unique name rules (error 23505), CHECK rules (23514)
      and the all-or-nothing replace_financial_profile function;
    * returns rows in REVERSE order when the request has no ORDER BY, so
      code that forgets explicit ordering fails;
    * rejects any request shape it does not expect;
    * records every request, so tests can check headers and bodies.

Real PostgreSQL behaviour (real RLS, the real function) is tested
separately against a PostgreSQL container and, later, a development
Supabase project (Step G). This file tests the PYTHON side.

All users, tokens and amounts are fictional.
"""

import copy
import json
import logging
import sys
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

ENGINE_PATH = Path(__file__).resolve().parents[1] / "src" / "engine"
sys.path.insert(0, str(ENGINE_PATH))

import postgrest._sync.request_builder as postgrest_request_builder  # noqa: E402

import supabase_repository as supabase_repo_module  # noqa: E402
import test_repository as base  # noqa: E402  (shared behaviour tests)
from models import FinancialEvent, FinancialProfile  # noqa: E402
from repository import (  # noqa: E402
    DuplicateEventError,
    DuplicateExpenseError,
    EventNotFoundError,
    FinancialRepository,
    RepositoryValueError,
    empty_profile,
    name_key,
)
from supabase_config import SupabaseConfig  # noqa: E402
from supabase_repository import (  # noqa: E402
    MAX_EXPENSE_ATTEMPTS,
    REQUEST_TIMEOUT_SECONDS,
    RepositoryAuthError,
    RepositoryError,
    RepositoryPermissionError,
    RepositoryUnavailableError,
    SupabaseRepository,
)


# --------------------------------------------------
# Fictional test identities
# --------------------------------------------------

URL = "https://fake-project.supabase.co"
PUBLISHABLE_KEY = "sb_publishable_FAKE_test_key"
CONFIG = SupabaseConfig(url=URL, publishable_key=PUBLISHABLE_KEY)

ALICE_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
BOB_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
ALICE_TOKEN = "fake-access-token-ALICE"
BOB_TOKEN = "fake-access-token-BOB"
EXPIRED_TOKEN = "fake-access-token-EXPIRED"
FORGED_TOKEN = "fake-access-token-FORGED"

MAX_MONEY = 999_999_999_999.99
DETAIL_MARKER = "SERVER-DETAIL-MUST-NOT-LEAK"


# --------------------------------------------------
# Fake Supabase REST API
# --------------------------------------------------

def error_response(status: int, code: str | None, message: str, details: str | None = None):
    body = {"message": message, "details": details, "hint": None}
    if code is not None:
        body["code"] = code
    return httpx.Response(status, json=body)


MONEY_FIELDS = (
    "monthly_salary", "other_income", "current_savings",
    "monthly_savings_goal", "minimum_buffer",
)
EVENT_TYPES = {
    "recurring_expense", "one_time_expense", "income_change",
    "income_percentage_change", "expense_percentage_change",
}

TABLES = {
    "financial_profiles": {
        "columns": {"user_id", *MONEY_FIELDS},
        "key": "user_id",
        "unique_name": False,
        "defaults": {field: 0.0 for field in MONEY_FIELDS},
    },
    "profile_expenses": {
        "columns": {"id", "user_id", "category", "name", "amount"},
        "key": "id",
        "unique_name": True,
        "defaults": {},
    },
    "scenario_events": {
        "columns": {
            "id", "user_id", "name", "event_type", "amount", "start_month",
            "duration_months", "percentage", "target_expense",
        },
        "key": "id",
        "unique_name": True,
        "defaults": {
            "amount": 0.0, "start_month": 1, "duration_months": None,
            "percentage": None, "target_expense": None,
        },
    },
    "chat_sessions": {
        "columns": {"user_id", "previous_response_id"},
        "key": "user_id",
        "unique_name": False,
        "defaults": {"previous_response_id": None},
    },
}


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def check_constraints(table: str, row: dict) -> str | None:
    """Return a PostgreSQL error code if `row` breaks a schema.sql rule."""
    def money(value, allow_negative=False):
        if value is None:
            return "23502"
        if not _is_number(value) or value != value:
            return "23514"
        low = -MAX_MONEY if allow_negative else 0
        return None if low <= value <= MAX_MONEY else "23514"

    def text_name(value):
        if value is None:
            return "23502"
        return None if isinstance(value, str) and value.strip() and len(value) <= 100 else "23514"

    if table == "financial_profiles":
        for field in MONEY_FIELDS:
            if (code := money(row.get(field))):
                return code
    elif table == "profile_expenses":
        if row.get("category") not in {"fixed", "essential", "flexible", "other"}:
            return "23514"
        return text_name(row.get("name")) or money(row.get("amount"))
    elif table == "scenario_events":
        if (code := text_name(row.get("name"))):
            return code
        if row.get("event_type") not in EVENT_TYPES:
            return "23514"
        if (code := money(row.get("amount"), allow_negative=True)):
            return code
        if not isinstance(row.get("start_month"), int) or row["start_month"] < 1:
            return "23514"
        duration = row.get("duration_months")
        if duration is not None and (not isinstance(duration, int) or duration < 1):
            return "23514"
        if row["event_type"] in {"recurring_expense", "one_time_expense"} and row["amount"] < 0:
            return "23514"
        if "percentage" in row["event_type"] and row.get("percentage") is None:
            return "23514"
        target = row.get("target_expense")
        if row["event_type"] == "expense_percentage_change" and (not target or not target.strip()):
            return "23514"
    elif table == "chat_sessions":
        value = row.get("previous_response_id")
        if value is not None and (not value.strip() or len(value) > 200):
            return "23514"
    return None


class FakeSupabase:
    """An in-memory imitation of Supabase's REST API. See the module docstring."""

    def __init__(self):
        self.tokens = {ALICE_TOKEN: ALICE_ID, BOB_TOKEN: BOB_ID}
        self.tables = {name: [] for name in TABLES}
        self.next_id = 1
        self.requests: list[SimpleNamespace] = []
        # Functions called with each request before normal handling. One may
        # change the stored data (imitating another request) or return a
        # response of its own.
        self.interceptors = []
        # Make replace_financial_profile fail just before inserting the
        # expense with this index (imitates a failure half-way through).
        self.rpc_fail_at_expense: int | None = None

    # Test helpers ----------------------------------------------------

    def rows(self, table, user_id=None):
        rows = self.tables[table]
        return [dict(r) for r in rows if user_id is None or r["user_id"] == user_id]

    def add_row(self, table, row):
        """Store a row directly, as if another request had saved it."""
        row = {**TABLES[table]["defaults"], **row}
        if TABLES[table]["key"] == "id":
            row["id"] = self._new_id()
        self.tables[table].append(row)
        return row

    def _new_id(self):
        new_id = self.next_id
        self.next_id += 1
        return new_id

    def snapshot(self):
        return copy.deepcopy(self.tables)

    # HTTP handling -----------------------------------------------------

    def handler(self, request: httpx.Request) -> httpx.Response:
        body_text = request.content.decode() if request.content else ""
        self.requests.append(SimpleNamespace(
            method=request.method,
            path=request.url.path,
            params=list(request.url.params.multi_items()),
            headers=dict(request.headers),
            body=body_text,
        ))

        for interceptor in list(self.interceptors):
            response = interceptor(request)
            if response is not None:
                return response

        if request.url.host != "fake-project.supabase.co" or not request.url.path.startswith("/rest/v1/"):
            return error_response(404, None, "Not found")

        # The API gateway checks the project key first.
        if request.headers.get("apikey") != PUBLISHABLE_KEY:
            return error_response(401, None, "Invalid API key")

        authorization = request.headers.get("authorization", "")
        if not authorization.startswith("Bearer "):
            # Signed-out (anon) role: no table privileges at all.
            return error_response(401, "42501", "permission denied")
        token = authorization[len("Bearer "):]
        if token == EXPIRED_TOKEN:
            return error_response(401, "PGRST303", "JWT expired")
        if token not in self.tokens:
            return error_response(401, "PGRST301", "JWSError (CompactDecodeError Invalid number of parts)")
        user_id = self.tokens[token]

        body = json.loads(body_text) if body_text else None
        name = request.url.path[len("/rest/v1/"):]

        if name == "rpc/replace_financial_profile":
            if request.method != "POST":
                return error_response(405, "PGRST101", "Method not allowed")
            return self._replace_profile(user_id, body)
        if name not in TABLES:
            return error_response(404, "PGRST205", "Table not found")

        parsed = self._parse_params(name, request)
        if isinstance(parsed, httpx.Response):
            return parsed
        filters, select, order, on_conflict = parsed

        prefer = request.headers.get("prefer", "")
        representation = "return=representation" in prefer

        if request.method == "GET":
            return self._select(name, user_id, filters, select, order)
        if request.method == "POST":
            return self._insert(name, user_id, body, prefer, on_conflict, representation)
        if request.method == "PATCH":
            return self._update(name, user_id, filters, body, representation)
        if request.method == "DELETE":
            return self._delete(name, user_id, filters, representation)
        return error_response(405, "PGRST101", "Method not allowed")

    def _parse_params(self, table, request):
        filters, select, order, on_conflict = {}, None, None, None
        columns = TABLES[table]["columns"]
        for key, value in request.url.params.multi_items():
            if key == "select":
                select = value.split(",")
                if not set(select) <= columns:
                    return error_response(400, "42703", "column does not exist")
            elif key == "order":
                if value != "id.asc":
                    return error_response(400, "PGRST100", "unexpected order")
                order = value
            elif key == "on_conflict":
                on_conflict = value
            elif key in columns and value.startswith("eq."):
                filters[key] = value[3:]
            else:
                return error_response(400, "PGRST100", "unexpected query parameter")
        return filters, select, order, on_conflict

    @staticmethod
    def _matches(row, filters):
        return all(str(row.get(column)) == value for column, value in filters.items())

    def _visible(self, table, user_id, filters):
        # Row Level Security: only the token user's rows exist for this request.
        return [r for r in self.tables[table]
                if r["user_id"] == user_id and self._matches(r, filters)]

    def _select(self, table, user_id, filters, select, order):
        rows = self._visible(table, user_id, filters)
        if order == "id.asc":
            rows = sorted(rows, key=lambda r: r["id"])
        else:
            rows = list(reversed(rows))   # no ORDER BY: no promised order
        if select:
            rows = [{c: r.get(c) for c in select} for r in rows]
        return httpx.Response(200, json=[dict(r) for r in rows])

    def _name_clash(self, table, rows, user_id, name, ignore_id=None):
        if not TABLES[table]["unique_name"]:
            return False
        return any(
            r["user_id"] == user_id and name_key(r["name"]) == name_key(name)
            and r.get("id") != ignore_id
            for r in rows
        )

    def _unique_error(self, user_id):
        # Real PostgreSQL details include the user ID and the name: the
        # repository must never pass these on.
        return error_response(
            409, "23505", "duplicate key value violates unique constraint",
            f"Key (user_id)=({user_id}) already exists. {DETAIL_MARKER}",
        )

    def _insert(self, table, user_id, body, prefer, on_conflict, representation):
        new_rows = body if isinstance(body, list) else [body]
        spec = TABLES[table]
        work = copy.deepcopy(self.tables[table])   # one statement: all or nothing
        created = []

        for raw in new_rows:
            if not isinstance(raw, dict) or not set(raw) <= spec["columns"]:
                return error_response(400, "PGRST204", "unknown column")
            if "id" in raw:
                return error_response(400, "428C9", "cannot insert into identity column")
            if raw.get("user_id") != user_id:
                return error_response(403, "42501", "new row violates row-level security policy")

            row = {**spec["defaults"], **raw}
            if (code := check_constraints(table, row)):
                return error_response(400, code, "constraint violated", DETAIL_MARKER)

            existing = None
            if spec["key"] == "user_id":
                existing = next((r for r in work if r["user_id"] == user_id), None)
            clash = existing is not None or self._name_clash(table, work, user_id, row.get("name"))

            if clash:
                if on_conflict == spec["key"] == "user_id" and existing is not None:
                    if "resolution=ignore-duplicates" in prefer:
                        continue
                    if "resolution=merge-duplicates" in prefer:
                        existing.update(raw)
                        created.append(dict(existing))
                        continue
                return self._unique_error(user_id)

            if spec["key"] == "id":
                row["id"] = self._new_id()
            work.append(row)
            created.append(dict(row))

        self.tables[table] = work
        if representation:
            return httpx.Response(201, json=created)
        return httpx.Response(201)

    def _update(self, table, user_id, filters, body, representation):
        spec = TABLES[table]
        if not isinstance(body, dict) or not set(body) <= spec["columns"] or "id" in body:
            return error_response(400, "PGRST204", "unknown column")
        if "user_id" in body and body["user_id"] != user_id:
            return error_response(403, "42501", "new row violates row-level security policy")

        work = copy.deepcopy(self.tables[table])
        updated = []
        for row in work:
            if row["user_id"] != user_id or not self._matches(row, filters):
                continue
            row.update(body)
            if (code := check_constraints(table, row)):
                return error_response(400, code, "constraint violated", DETAIL_MARKER)
            if "name" in body and self._name_clash(table, work, user_id, row["name"], row["id"]):
                return self._unique_error(user_id)
            updated.append(dict(row))

        self.tables[table] = work
        if representation:
            return httpx.Response(200, json=updated)
        return httpx.Response(204)

    def _delete(self, table, user_id, filters, representation):
        doomed = self._visible(table, user_id, filters)
        self.tables[table] = [r for r in self.tables[table] if r not in doomed]
        if representation:
            return httpx.Response(200, json=[dict(r) for r in doomed])
        return httpx.Response(204)

    def _replace_profile(self, user_id, body):
        """Imitates public.replace_financial_profile: one transaction."""
        if not isinstance(body, dict) or set(body) != {"p_profile", "p_expenses"}:
            return error_response(404, "PGRST202", "Could not find the function with these parameters")
        profile, expenses = body["p_profile"], body["p_expenses"]
        if not isinstance(profile, dict) or not isinstance(expenses, list):
            return error_response(400, "22023", "invalid parameter value")

        # Work on copies; keep them only if everything succeeds.
        profiles = copy.deepcopy(self.tables["financial_profiles"])
        expense_rows = copy.deepcopy(self.tables["profile_expenses"])

        profile_row = {"user_id": user_id, **{f: profile.get(f) for f in MONEY_FIELDS}}
        if (code := check_constraints("financial_profiles", profile_row)):
            return error_response(400, code, "constraint violated", DETAIL_MARKER)
        profiles = [r for r in profiles if r["user_id"] != user_id] + [profile_row]

        expense_rows = [r for r in expense_rows if r["user_id"] != user_id]
        next_id = self.next_id
        for index, expense in enumerate(expenses):
            if self.rpc_fail_at_expense == index:
                return error_response(500, "XX000", "internal error", DETAIL_MARKER)
            if not isinstance(expense, dict):
                return error_response(400, "22023", "invalid parameter value")
            row = {
                "id": next_id, "user_id": user_id,   # user from the token, never the body
                "category": expense.get("category"),
                "name": expense.get("name"),
                "amount": expense.get("amount"),
            }
            if (code := check_constraints("profile_expenses", row)):
                return error_response(400, code, "constraint violated", DETAIL_MARKER)
            if self._name_clash("profile_expenses", expense_rows, user_id, row["name"]):
                return self._unique_error(user_id)
            expense_rows.append(row)
            next_id += 1

        self.tables["financial_profiles"] = profiles
        self.tables["profile_expenses"] = expense_rows
        self.next_id = next_id
        return httpx.Response(204)


# --------------------------------------------------
# Fixtures
# --------------------------------------------------

@pytest.fixture
def server():
    fake = FakeSupabase()
    yield fake
    # After EVERY test in this file (including the shared behaviour tests):
    # check that every request was safe.
    assert_requests_are_safe(fake)


@pytest.fixture
def make_repo(server):
    clients = []

    def make(token=ALICE_TOKEN, user_id=ALICE_ID, handler=None):
        client = httpx.Client(transport=httpx.MockTransport(handler or server.handler))
        clients.append(client)
        return SupabaseRepository(CONFIG, token, user_id, http_client=client)

    yield make
    for client in clients:
        client.close()


@pytest.fixture
def no_retry_wait(monkeypatch):
    """Replace the library's retry pause with an instant one, and record it."""
    waits = []
    monkeypatch.setattr(
        postgrest_request_builder, "time", SimpleNamespace(sleep=waits.append)
    )
    return waits


# Names used by the shared behaviour tests in test_repository.py.
@pytest.fixture
def repo(make_repo):
    return make_repo()


@pytest.fixture
def filled_repo(make_repo):
    repository = make_repo()
    repository.replace_profile(base.sample_profile())
    for event in base.sample_events():
        repository.add_event(event)
    return repository


def assert_requests_are_safe(server: FakeSupabase):
    for request in server.requests:
        everything = json.dumps(request.headers) + request.body + request.path
        assert "sb_secret_" not in everything
        assert "service_role" not in everything
        assert request.path.startswith("/rest/v1/")
        assert request.headers.get("apikey") == PUBLISHABLE_KEY
        assert request.headers.get("authorization", "").startswith("Bearer ")
        if request.path.endswith("/rpc/replace_financial_profile"):
            assert "user_id" not in request.body


def requests_to(server, table):
    return [r for r in server.requests if r.path == f"/rest/v1/{table}"]


# --------------------------------------------------
# 1. The same behaviour as InMemoryRepository
# --------------------------------------------------
# These classes inherit EVERY test from test_repository.py. The fixtures
# `repo` and `filled_repo` above make them run against SupabaseRepository
# and the fake server, so both repositories must behave identically.

class TestProfileOnSupabase(base.TestProfile):
    pass


class TestAddExpenseOnSupabase(base.TestAddExpense):
    pass


class TestScenarioOnSupabase(base.TestScenario):
    pass


class TestConversationStateOnSupabase(base.TestConversationState):
    pass


class TestCopiesOnSupabase(base.TestCopies):
    pass


# --------------------------------------------------
# 2. Creating a repository
# --------------------------------------------------

class TestConstruction:

    def test_implements_the_interface(self, repo):
        assert isinstance(repo, FinancialRepository)

    def test_methods_take_no_user_id(self):
        import inspect

        for name in ("get_profile", "replace_profile", "add_expense", "get_scenario",
                     "add_event", "update_event", "remove_event",
                     "get_previous_response_id", "set_previous_response_id"):
            parameters = inspect.signature(getattr(SupabaseRepository, name)).parameters
            assert not any("user" in p.lower() for p in parameters), name

    @pytest.mark.parametrize("bad_config", [None, {"url": URL, "publishable_key": PUBLISHABLE_KEY}, URL])
    def test_config_must_be_a_supabase_config(self, bad_config):
        with pytest.raises(TypeError):
            SupabaseRepository(bad_config, ALICE_TOKEN, ALICE_ID)

    @pytest.mark.parametrize("bad_token", [None, "", "   ", 123, b"token"])
    def test_missing_token_is_refused(self, bad_token, server):
        with pytest.raises(RepositoryAuthError):
            SupabaseRepository(CONFIG, bad_token, ALICE_ID)
        assert server.requests == []

    @pytest.mark.parametrize("bad_user_id", [
        None, "", "   ", "alice", "12345", 42, "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa",
        "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa; drop table x",
    ])
    def test_invalid_user_id_is_refused_without_echoing_it(self, bad_user_id):
        with pytest.raises(ValueError) as error:
            SupabaseRepository(CONFIG, ALICE_TOKEN, bad_user_id)
        assert str(error.value) == "user_id must be a valid user ID."

    def test_user_id_is_normalised(self, make_repo, server):
        repository = make_repo(user_id=ALICE_ID.upper())
        repository.get_scenario()

        assert ("user_id", f"eq.{ALICE_ID}") in server.requests[-1].params

    def test_repr_hides_token_and_user_id(self, repo):
        text = repr(repo) + str(repo)
        assert ALICE_TOKEN not in text
        assert ALICE_ID not in text
        assert PUBLISHABLE_KEY not in text

    def test_creating_a_repository_sends_no_request(self, make_repo, server):
        make_repo()
        assert server.requests == []

    def test_own_client_uses_15_second_timeout_and_no_redirects(self):
        repository = SupabaseRepository(CONFIG, ALICE_TOKEN, ALICE_ID)
        try:
            assert REQUEST_TIMEOUT_SECONDS == 15.0
            assert repository._http.timeout == httpx.Timeout(15.0)
            assert repository._http.follow_redirects is False
        finally:
            repository.close()
        assert repository._http.is_closed

    def test_context_manager_closes_own_client(self):
        with SupabaseRepository(CONFIG, ALICE_TOKEN, ALICE_ID) as repository:
            assert not repository._http.is_closed
        assert repository._http.is_closed

    def test_a_client_passed_in_is_not_closed_by_the_repository(self, server):
        client = httpx.Client(transport=httpx.MockTransport(server.handler))
        with SupabaseRepository(CONFIG, ALICE_TOKEN, ALICE_ID, http_client=client):
            pass
        assert not client.is_closed
        client.close()

    def test_module_holds_no_user_data_or_clients(self):
        for value in vars(supabase_repo_module).values():
            assert not isinstance(value, (SupabaseRepository, httpx.Client, FinancialProfile))


# --------------------------------------------------
# 3. Authentication context of every request
# --------------------------------------------------

def full_workflow(repository):
    repository.get_profile()
    repository.replace_profile(base.sample_profile())
    repository.add_expense("Netflix", 649, "flexible")
    repository.add_expense("Rent", 21000, "fixed")
    for event in base.sample_events():
        repository.add_event(event)
    repository.update_event("Laptop", FinancialEvent("Laptop", "one_time_expense", 1, 2))
    repository.remove_event("Pay cut")
    repository.set_previous_response_id("resp_FAKE_1")
    repository.get_previous_response_id()
    repository.set_previous_response_id(None)


class TestRequestAuthentication:

    def test_every_request_carries_publishable_key_and_users_token(self, repo, server):
        full_workflow(repo)

        assert len(server.requests) > 20
        for request in server.requests:
            assert request.headers["apikey"] == PUBLISHABLE_KEY
            assert request.headers["authorization"] == f"Bearer {ALICE_TOKEN}"

    def test_every_table_read_is_limited_to_the_verified_user(self, repo, server):
        full_workflow(repo)

        reads = [r for r in server.requests if r.method in ("GET", "PATCH", "DELETE")]
        assert reads
        for request in reads:
            assert ("user_id", f"eq.{ALICE_ID}") in request.params

    def test_list_reads_are_explicitly_ordered_by_id(self, repo, server):
        full_workflow(repo)

        for table in ("profile_expenses", "scenario_events"):
            reads = [r for r in requests_to(server, table) if r.method == "GET"]
            assert reads
            for request in reads:
                assert ("order", "id.asc") in request.params

    def test_inserted_rows_carry_the_verified_user_id(self, repo, server):
        full_workflow(repo)

        posts = [r for r in server.requests if r.method == "POST" and "/rpc/" not in r.path]
        assert posts
        for request in posts:
            assert json.loads(request.body)["user_id"] == ALICE_ID

    def test_replace_profile_sends_no_user_id(self, repo, server):
        repo.replace_profile(base.sample_profile())

        rpc = [r for r in server.requests if r.path == "/rest/v1/rpc/replace_financial_profile"]
        assert len(rpc) == 1
        body = json.loads(rpc[0].body)
        assert set(body) == {"p_profile", "p_expenses"}
        assert "user_id" not in rpc[0].body
        assert ALICE_ID not in rpc[0].body

    def test_two_repositories_never_mix_tokens(self, make_repo, server):
        alice, bob = make_repo(), make_repo(BOB_TOKEN, BOB_ID)

        alice.add_expense("Rent", 1, "fixed")
        bob.add_expense("Rent", 2, "fixed")
        alice.get_profile()
        bob.get_profile()

        for request in server.requests:
            token = request.headers["authorization"]
            user_filter = dict(request.params).get("user_id") or json.loads(request.body or "{}").get("user_id")
            if token == f"Bearer {ALICE_TOKEN}":
                assert user_filter == f"eq.{ALICE_ID}" or user_filter == ALICE_ID
            else:
                assert token == f"Bearer {BOB_TOKEN}"
                assert user_filter == f"eq.{BOB_ID}" or user_filter == BOB_ID

    @pytest.mark.parametrize("action", [
        lambda r: r.replace_profile(FinancialProfile(-1, 0, 0)),
        lambda r: r.replace_profile(FinancialProfile(0, 0, 0, fixed_expenses={"A": 1, "a": 2})),
        lambda r: r.add_expense("", 1, "fixed"),
        lambda r: r.add_expense("Rent", -1, "fixed"),
        lambda r: r.add_expense("Rent", 1, "luxury"),
        lambda r: r.add_event({"name": "x"}),
        lambda r: r.update_event("x", "not an event"),
        lambda r: r.set_previous_response_id("   "),
    ])
    def test_invalid_input_sends_no_request(self, repo, server, action):
        with pytest.raises(ValueError):
            action(repo)
        assert server.requests == []


# --------------------------------------------------
# 4. Ordering
# --------------------------------------------------

class TestOrdering:

    def test_fake_server_really_scrambles_unordered_reads(self, server, make_repo):
        # Proves the ordering tests below are meaningful.
        make_repo().replace_profile(FinancialProfile(0, 0, 0, fixed_expenses={"A": 1, "B": 2}))
        client = httpx.Client(transport=httpx.MockTransport(server.handler))
        response = client.get(
            f"{URL}/rest/v1/profile_expenses",
            params={"select": "name", "user_id": f"eq.{ALICE_ID}"},
            headers={"apikey": PUBLISHABLE_KEY, "authorization": f"Bearer {ALICE_TOKEN}"},
        )
        client.close()
        assert [r["name"] for r in response.json()] == ["B", "A"]

    def test_expenses_keep_the_order_they_were_given(self, repo):
        profile = FinancialProfile(
            0, 0, 0,
            fixed_expenses={"Zebra": 1, "Apple": 2, "Mango": 3},
            other_expenses={"Yak": 4, "Bee": 5},
        )
        saved = repo.replace_profile(profile)

        assert list(saved.fixed_expenses) == ["Zebra", "Apple", "Mango"]
        assert list(saved.other_expenses) == ["Yak", "Bee"]

    def test_new_expense_is_added_last_and_update_keeps_place(self, filled_repo):
        filled_repo.add_expense("Insurance", 900, "fixed")
        profile = filled_repo.add_expense("rent", 1, "fixed")

        assert list(profile.fixed_expenses) == ["Rent", "Loan EMI", "Insurance"]

    def test_events_keep_order_through_changes(self, repo):
        for name in ("A", "B", "C"):
            repo.add_event(FinancialEvent(name, "one_time_expense", 1))

        repo.update_event("B", FinancialEvent("B2", "one_time_expense", 2))
        repo.remove_event("A")
        scenario = repo.add_event(FinancialEvent("D", "one_time_expense", 3))

        assert [e.name for e in scenario.events] == ["B2", "C", "D"]


# --------------------------------------------------
# 5. Replacing the profile (all or nothing)
# --------------------------------------------------

class TestReplaceProfile:

    def test_uses_one_database_function_call(self, repo, server):
        repo.replace_profile(base.sample_profile())

        writes = [r for r in server.requests if r.method != "GET"]
        assert [(w.method, w.path) for w in writes] == [
            ("POST", "/rest/v1/rpc/replace_financial_profile")
        ]

    def test_sends_cleaned_database_rows(self, repo, server):
        repo.replace_profile(FinancialProfile(10.555, 0, 0, other_expenses={"  Gym ": 1.005}))

        body = json.loads(server.requests[0].body)
        assert body["p_profile"]["monthly_salary"] == 10.56
        assert body["p_expenses"] == [{"category": "other", "name": "Gym", "amount": 1.01}]

    def test_server_failure_half_way_changes_nothing(self, filled_repo, server):
        before = server.snapshot()
        server.rpc_fail_at_expense = 2

        with pytest.raises(RepositoryError):
            filled_repo.replace_profile(FinancialProfile(1, 1, 1, fixed_expenses={"A": 1, "B": 2, "C": 3}))

        assert server.snapshot() == before
        assert filled_repo.get_profile() == base.sample_profile()

    def test_database_duplicate_becomes_friendly_error(self, filled_repo, server):
        def clash(request):
            if request.url.path.endswith("/rpc/replace_financial_profile"):
                return server._unique_error(ALICE_ID)
            return None
        server.interceptors.append(clash)

        with pytest.raises(DuplicateExpenseError, match="only once") as error:
            filled_repo.replace_profile(base.sample_profile())
        assert ALICE_ID not in str(error.value)

    def test_does_not_touch_another_users_data(self, make_repo, server):
        bob = make_repo(BOB_TOKEN, BOB_ID)
        bob.replace_profile(FinancialProfile(1, 2, 3, fixed_expenses={"Rent": 4}))
        bob_rows = (server.rows("financial_profiles", BOB_ID), server.rows("profile_expenses", BOB_ID))

        make_repo().replace_profile(base.sample_profile())

        assert (server.rows("financial_profiles", BOB_ID), server.rows("profile_expenses", BOB_ID)) == bob_rows


# --------------------------------------------------
# 6. add_expense when two requests collide
# --------------------------------------------------

def collide_on_first_insert(server, competing_row):
    """Just before our insert, 'another request' saves `competing_row`."""
    state = {"done": False}

    def interceptor(request):
        if (not state["done"] and request.method == "POST"
                and request.url.path == "/rest/v1/profile_expenses"):
            state["done"] = True
            server.add_row("profile_expenses", competing_row)
        return None

    server.interceptors.append(interceptor)
    return state


class TestAddExpenseConcurrency:

    def test_same_name_same_category_added_meanwhile_is_updated(self, repo, server):
        state = collide_on_first_insert(
            server, {"user_id": ALICE_ID, "category": "flexible", "name": "netflix", "amount": 100.0}
        )

        profile = repo.add_expense("Netflix", 649, "flexible")

        assert state["done"]
        assert profile.flexible_expenses == {"netflix": 649}
        rows = server.rows("profile_expenses", ALICE_ID)
        assert len([r for r in rows if name_key(r["name"]) == "netflix"]) == 1

    def test_same_name_other_category_added_meanwhile_gives_friendly_error(self, repo, server):
        collide_on_first_insert(
            server, {"user_id": ALICE_ID, "category": "other", "name": "Netflix", "amount": 100.0}
        )

        with pytest.raises(DuplicateExpenseError) as error:
            repo.add_expense("Netflix", 649, "flexible")

        assert "'Netflix' already exists in your other expenses" in str(error.value)
        assert server.rows("profile_expenses", ALICE_ID)[0]["amount"] == 100.0
        assert len(server.rows("profile_expenses", ALICE_ID)) == 1

    def test_expense_deleted_between_read_and_update_is_added_again(self, filled_repo, server):
        def delete_rent_first(request):
            if request.method == "PATCH" and request.url.path == "/rest/v1/profile_expenses":
                server.tables["profile_expenses"] = [
                    r for r in server.tables["profile_expenses"] if r["name"] != "Rent"
                ]
                server.interceptors.remove(delete_rent_first)
            return None
        server.interceptors.append(delete_rent_first)

        profile = filled_repo.add_expense("Rent", 21000, "fixed")

        assert profile.fixed_expenses == {"Loan EMI": 15000, "Rent": 21000}

    def test_expense_moved_to_another_category_meanwhile_gives_friendly_error(self, filled_repo, server):
        def move_rent_first(request):
            if request.method == "PATCH" and request.url.path == "/rest/v1/profile_expenses":
                for row in server.tables["profile_expenses"]:
                    if row["name"] == "Rent":
                        row["category"] = "other"
                server.interceptors.remove(move_rent_first)
            return None
        server.interceptors.append(move_rent_first)

        with pytest.raises(DuplicateExpenseError, match="other expenses"):
            filled_repo.add_expense("Rent", 21000, "fixed")

        rent = [r for r in server.rows("profile_expenses", ALICE_ID) if r["name"] == "Rent"]
        assert rent[0]["amount"] == 20000

    def test_endless_collisions_stop_after_a_few_attempts(self, repo, server):
        def always_clash(request):
            if request.method == "POST" and request.url.path == "/rest/v1/profile_expenses":
                return server._unique_error(ALICE_ID)
            return None
        server.interceptors.append(always_clash)

        with pytest.raises(RepositoryError, match="at the same time") as error:
            repo.add_expense("Netflix", 649, "flexible")

        assert type(error.value) is RepositoryError
        inserts = [r for r in requests_to(server, "profile_expenses") if r.method == "POST"]
        assert len(inserts) == MAX_EXPENSE_ATTEMPTS == 3
        assert server.rows("profile_expenses") == []

    def test_existing_profile_values_are_never_overwritten(self, filled_repo, server):
        filled_repo.add_expense("Netflix", 649, "flexible")

        create = [r for r in requests_to(server, "financial_profiles") if r.method == "POST"]
        assert "resolution=ignore-duplicates" in create[-1].headers["prefer"]
        assert server.rows("financial_profiles", ALICE_ID)[0]["monthly_salary"] == 80000


# --------------------------------------------------
# 7. Events and chat session: edge cases
# --------------------------------------------------

class TestEventsAndChatEdgeCases:

    def test_event_added_meanwhile_by_another_request(self, repo, server):
        server.add_row("scenario_events", {
            "user_id": ALICE_ID, "name": "car loan", "event_type": "one_time_expense", "amount": 5.0,
        })

        with pytest.raises(DuplicateEventError):
            repo.add_event(FinancialEvent("Car loan", "one_time_expense", 1))

    def test_update_of_event_deleted_meanwhile(self, filled_repo, server):
        def delete_all_first(request):
            if request.method == "PATCH":
                server.tables["scenario_events"] = []
            return None
        server.interceptors.append(delete_all_first)

        with pytest.raises(EventNotFoundError):
            filled_repo.update_event("Laptop", FinancialEvent("Laptop", "one_time_expense", 1))

    def test_rename_clash_detected_by_database(self, filled_repo, server):
        def other_request_takes_the_name(request):
            if request.method == "PATCH":
                server.add_row("scenario_events", {
                    "user_id": ALICE_ID, "name": "Holiday", "event_type": "one_time_expense", "amount": 1.0,
                })
                server.interceptors.remove(other_request_takes_the_name)
            return None
        server.interceptors.append(other_request_takes_the_name)

        with pytest.raises(DuplicateEventError):
            filled_repo.update_event("Laptop", FinancialEvent("Holiday", "one_time_expense", 1))

    def test_remove_of_event_deleted_meanwhile(self, filled_repo, server):
        def delete_all_first(request):
            if request.method == "DELETE":
                server.tables["scenario_events"] = []
            return None
        server.interceptors.append(delete_all_first)

        with pytest.raises(EventNotFoundError):
            filled_repo.remove_event("Laptop")

    def test_update_clears_optional_fields(self, repo, server):
        repo.add_event(FinancialEvent("Gym", "recurring_expense", 100, 1, 12))

        repo.update_event("Gym", FinancialEvent("Gym", "recurring_expense", 100, 1, None))

        assert server.rows("scenario_events", ALICE_ID)[0]["duration_months"] is None

    def test_chat_session_is_one_row_per_user(self, repo, server):
        repo.set_previous_response_id("resp_FAKE_1")
        repo.set_previous_response_id("resp_FAKE_2")
        repo.set_previous_response_id(None)

        assert server.rows("chat_sessions") == [
            {"user_id": ALICE_ID, "previous_response_id": None}
        ]


# --------------------------------------------------
# 8. Isolation between users
# --------------------------------------------------

def alice_and_bob(make_repo):
    alice, bob = make_repo(), make_repo(BOB_TOKEN, BOB_ID)
    alice.replace_profile(base.sample_profile())
    for event in base.sample_events():
        alice.add_event(event)
    alice.set_previous_response_id("resp_FAKE_alice")
    return alice, bob


class TestIsolation:

    def test_each_user_sees_only_their_own_data(self, make_repo):
        alice, bob = alice_and_bob(make_repo)

        assert bob.get_profile() == empty_profile()
        assert bob.get_scenario().events == []
        assert bob.get_previous_response_id() is None

        bob.replace_profile(FinancialProfile(1, 0, 0, fixed_expenses={"Rent": 9000}))
        bob.add_expense("Gym", 10, "other")            # same names as Alice: allowed
        bob.add_event(FinancialEvent("Car loan", "one_time_expense", 1))
        bob.remove_event("Car loan")
        bob.set_previous_response_id("resp_FAKE_bob")

        assert alice.get_profile() == base.sample_profile()
        assert [asdict(e) for e in alice.get_scenario().events] == [
            asdict(e) for e in base.sample_events()
        ]
        assert alice.get_previous_response_id() == "resp_FAKE_alice"
        assert bob.get_profile().fixed_expenses == {"Rent": 9000}
        assert bob.get_previous_response_id() == "resp_FAKE_bob"

    def test_every_stored_row_belongs_to_the_token_user_who_wrote_it(self, make_repo, server):
        alice, bob = alice_and_bob(make_repo)
        bob.add_expense("Rent", 1, "fixed")
        bob.add_event(FinancialEvent("Trip", "one_time_expense", 1))

        for table in ("profile_expenses", "scenario_events"):
            owners = {r["user_id"] for r in server.rows(table)}
            assert owners <= {ALICE_ID, BOB_ID}
        assert [r["name"] for r in server.rows("profile_expenses", BOB_ID)] == ["Rent"]

    # A backend bug gives Bob's token together with Alice's user ID.
    # Row Level Security must still protect Alice completely.

    def test_wrong_user_id_with_bobs_token_cannot_read_alice(self, make_repo):
        alice_and_bob(make_repo)
        confused = make_repo(BOB_TOKEN, ALICE_ID)

        assert confused.get_profile() == empty_profile()
        assert confused.get_scenario().events == []
        assert confused.get_previous_response_id() is None

    @pytest.mark.parametrize("action", [
        lambda r: r.add_expense("Rent", 1, "fixed"),
        lambda r: r.add_event(FinancialEvent("Hack", "one_time_expense", 1)),
        lambda r: r.set_previous_response_id("resp_FAKE_hack"),
    ])
    def test_wrong_user_id_with_bobs_token_cannot_write_for_alice(self, make_repo, server, action):
        alice_and_bob(make_repo)
        before = server.snapshot()
        confused = make_repo(BOB_TOKEN, ALICE_ID)

        with pytest.raises(RepositoryPermissionError):
            action(confused)

        assert server.snapshot() == before

    def test_wrong_user_id_with_bobs_token_cannot_change_alices_events(self, make_repo, server):
        alice_and_bob(make_repo)
        before = server.snapshot()
        confused = make_repo(BOB_TOKEN, ALICE_ID)

        with pytest.raises(EventNotFoundError):
            confused.remove_event("Car loan")
        with pytest.raises(EventNotFoundError):
            confused.update_event("Car loan", FinancialEvent("Car loan", "one_time_expense", 1))

        assert server.snapshot() == before

    def test_replace_profile_writes_only_for_the_token_user(self, make_repo, server):
        alice_and_bob(make_repo)
        alice_rows = (server.rows("financial_profiles", ALICE_ID), server.rows("profile_expenses", ALICE_ID))
        confused = make_repo(BOB_TOKEN, ALICE_ID)

        confused.replace_profile(FinancialProfile(7, 0, 0, fixed_expenses={"Bob rent": 1}))

        assert (server.rows("financial_profiles", ALICE_ID), server.rows("profile_expenses", ALICE_ID)) == alice_rows
        assert server.rows("profile_expenses", BOB_ID)[0]["name"] == "Bob rent"


# --------------------------------------------------
# 9. Errors: auth vs permission vs other, and no leaks
# --------------------------------------------------

def respond_always(status, code, message="fake failure"):
    def handler(request):
        return error_response(status, code, message, DETAIL_MARKER)
    return handler


class TestErrors:

    def test_error_class_hierarchy(self):
        for error in (RepositoryAuthError, RepositoryPermissionError, RepositoryUnavailableError):
            assert issubclass(error, RepositoryError)
        assert not issubclass(RepositoryPermissionError, RepositoryAuthError)
        assert not issubclass(RepositoryAuthError, RepositoryPermissionError)
        assert not issubclass(RepositoryError, ValueError)

    @pytest.mark.parametrize("token", [EXPIRED_TOKEN, FORGED_TOKEN])
    def test_expired_or_forged_token_is_an_auth_error(self, make_repo, token):
        repository = make_repo(token=token)

        for action in (repository.get_profile, lambda: repository.add_expense("Rent", 1, "fixed"),
                       lambda: repository.replace_profile(empty_profile())):
            with pytest.raises(RepositoryAuthError, match="log in again"):
                action()

    @pytest.mark.parametrize("status, code", [
        (401, "PGRST301"), (401, "PGRST302"), (401, "PGRST303"), (401, None),
        (403, "28000"), (400, "28000"),
    ])
    def test_token_problems_become_auth_errors(self, make_repo, status, code):
        repository = make_repo(handler=respond_always(status, code))

        with pytest.raises(RepositoryAuthError):
            repository.get_scenario()

    @pytest.mark.parametrize("status, code", [(403, "42501"), (401, "42501"), (403, None)])
    def test_permission_refusals_are_not_reported_as_expired_sessions(self, make_repo, status, code):
        repository = make_repo(handler=respond_always(status, code))

        with pytest.raises(RepositoryPermissionError) as error:
            repository.set_previous_response_id("resp_FAKE_1")

        assert type(error.value) is RepositoryPermissionError
        assert "log in" not in str(error.value).lower()
        assert "session" not in str(error.value).lower()

    @pytest.mark.parametrize("code", ["23514", "23502", "22P02", "22003", "22023"])
    def test_database_value_rejections_become_value_errors(self, make_repo, code):
        repository = make_repo(handler=respond_always(400, code))

        with pytest.raises(RepositoryValueError, match="did not accept"):
            repository.add_event(FinancialEvent("Car loan", "one_time_expense", 1))

    @pytest.mark.parametrize("status, code", [(500, "XX000"), (500, None), (404, "PGRST205"), (400, "PGRST100")])
    def test_other_errors_become_general_repository_errors(self, make_repo, status, code):
        repository = make_repo(handler=respond_always(status, code))

        with pytest.raises(RepositoryError) as error:
            repository.get_profile()

        assert type(error.value) is RepositoryError

    @pytest.mark.parametrize("status, code", [(503, "PGRST001"), (502, None), (504, None), (503, None)])
    def test_database_down_becomes_unavailable(self, make_repo, no_retry_wait, status, code):
        repository = make_repo(handler=respond_always(status, code))

        with pytest.raises(RepositoryUnavailableError):
            repository.add_expense("Rent", 1, "fixed")

    @pytest.mark.parametrize("exception", [
        httpx.ConnectError("connection refused"),
        httpx.ReadTimeout("timed out"),
        httpx.RemoteProtocolError("connection closed"),
    ])
    def test_network_failures_become_unavailable(self, make_repo, no_retry_wait, exception):
        def broken(request):
            raise exception
        repository = make_repo(handler=broken)

        with pytest.raises(RepositoryUnavailableError, match="could not be reached"):
            repository.get_profile()

    def test_reads_are_retried_but_writes_are_not(self, make_repo, server, no_retry_wait):
        calls = []

        def flaky(request):
            calls.append(request.method)
            if len(calls) == 1:
                return error_response(503, None, "busy")
            return server.handler(request)
        repository = make_repo(handler=flaky)

        assert repository.get_scenario().events == []
        assert calls == ["GET", "GET"]
        assert no_retry_wait == [1]

        writes = []

        def busy_for_writes(request):
            writes.append(request.method)
            return error_response(503, None, "busy")
        failing_post = make_repo(handler=busy_for_writes)

        with pytest.raises(RepositoryUnavailableError):
            failing_post.set_previous_response_id("resp_FAKE_1")
        assert writes == ["POST"]          # sent once, never repeated
        assert no_retry_wait == [1]        # no extra pause for the write

    def test_errors_hide_server_details_and_never_leak_secrets(self, make_repo, server, caplog):
        caplog.set_level(logging.DEBUG)
        repository = make_repo(handler=respond_always(409, "23505", f"user {ALICE_ID}"))

        with pytest.raises(DuplicateEventError) as error:
            repository.add_event(FinancialEvent("Car loan", "one_time_expense", 1))

        assert error.value.__cause__ is None and error.value.__suppress_context__
        text = str(error.value) + caplog.text
        for secret in (ALICE_TOKEN, ALICE_ID, PUBLISHABLE_KEY, DETAIL_MARKER):
            assert secret not in text

    @pytest.mark.parametrize("status, code, expected", [
        (401, "PGRST303", RepositoryAuthError),
        (403, "42501", RepositoryPermissionError),
        (400, "23514", RepositoryValueError),
        (500, "XX000", RepositoryError),
    ])
    def test_full_traceback_contains_no_server_details(self, make_repo, status, code, expected):
        import traceback

        repository = make_repo(handler=respond_always(status, code, f"row of {ALICE_ID}"))

        with pytest.raises(expected) as error:
            repository.add_event(FinancialEvent("Car loan", "one_time_expense", 1))

        printed = "".join(traceback.format_exception(error.value))
        assert DETAIL_MARKER not in printed
        assert ALICE_ID not in printed
        assert error.value.__cause__ is None

    def test_logs_contain_only_operation_and_code(self, make_repo, caplog):
        caplog.set_level(logging.DEBUG, logger="supabase_repository")
        repository = make_repo(token=EXPIRED_TOKEN)

        with pytest.raises(RepositoryAuthError):
            repository.get_profile()

        messages = [r.getMessage() for r in caplog.records if r.name == "supabase_repository"]
        assert messages == ["Supabase read profile failed: status=401 code=PGRST303"]

    def test_successful_work_logs_nothing(self, repo, caplog):
        caplog.set_level(logging.DEBUG, logger="supabase_repository")
        full_workflow(repo)
        assert [r for r in caplog.records if r.name == "supabase_repository"] == []


# --------------------------------------------------
# 10. The fake server's own rules (so the tests above can be trusted)
# --------------------------------------------------

class TestFakeServerRules:

    def _raw(self, server, method, path, token=ALICE_TOKEN, apikey=PUBLISHABLE_KEY, **kwargs):
        client = httpx.Client(transport=httpx.MockTransport(server.handler))
        try:
            headers = {"apikey": apikey}
            if token:
                headers["authorization"] = f"Bearer {token}"
            return client.request(method, f"{URL}/rest/v1/{path}", headers=headers, **kwargs)
        finally:
            client.close()

    def test_rejects_secret_key_and_missing_token(self, server):
        assert self._raw(server, "GET", "chat_sessions", apikey="sb_secret_FAKE").status_code == 401
        assert self._raw(server, "GET", "chat_sessions", token=None).status_code == 401
        server.requests.clear()   # these deliberately unsafe requests are not the repository's

    def test_rls_blocks_inserting_for_another_user(self, server):
        response = self._raw(server, "POST", "chat_sessions",
                             json={"user_id": BOB_ID, "previous_response_id": None})
        assert response.status_code == 403
        assert response.json()["code"] == "42501"
        assert server.rows("chat_sessions") == []

    def test_unique_names_across_categories(self, server):
        server.add_row("profile_expenses", {"user_id": ALICE_ID, "category": "fixed", "name": "Rent", "amount": 1.0})
        response = self._raw(server, "POST", "profile_expenses",
                             json={"user_id": ALICE_ID, "category": "other", "name": " rent ", "amount": 1.0})
        assert response.json()["code"] == "23505"

    def test_unexpected_query_is_rejected(self, server):
        assert self._raw(server, "GET", "profile_expenses", params={"order": "name.asc"}).status_code == 400
        assert self._raw(server, "GET", "profile_expenses", params={"name": "ilike.*"}).status_code == 400

    def test_rpc_with_user_id_parameter_is_rejected(self, server):
        response = self._raw(server, "POST", "rpc/replace_financial_profile",
                             json={"p_profile": {}, "p_expenses": [], "user_id": BOB_ID})
        assert response.status_code == 404
        server.requests.clear()   # this deliberately unsafe request is not the repository's

    def test_money_check_matches_schema_limits(self):
        assert check_constraints("profile_expenses",
                                 {"category": "fixed", "name": "A", "amount": MAX_MONEY}) is None
        assert check_constraints("profile_expenses",
                                 {"category": "fixed", "name": "A", "amount": float(Decimal("1e12"))}) == "23514"
