"""Live tests against the REAL Supabase project (L1-L13). OPT-IN ONLY.

They run only when BOTH are true:
  * the environment variable RUN_LIVE_SUPABASE_TESTS is set to 1, and
  * the file .env.test exists in the project root (created by the owner).
Otherwise every test here is skipped and nothing contacts the network.

Real:  Supabase Auth (sign-in, refresh, logout), the database (Row Level
       Security, the replace_financial_profile function), api/auth.py token
       checks, SupabaseRepository and the FastAPI app.
Fake:  OpenAI. The model is replaced; the real MCP tools still run.
No accounts are created and no emails are sent.

Data safety
  * Only the two accounts named in .env.test are used. Their IDs come from
    tokens verified by Supabase. Every SupabaseRepository is created by
    LiveHarness.repository(), which refuses any other user ID.
  * Before ANY write, both accounts' data are saved to
    .live_test_snapshot.json (ignored by Git and Docker, access limited to
    the current user). The file is read back and compared, and the database
    is read again and compared, before the first test runs.
  * At the end (also after failures), both accounts are restored from the
    snapshot and read back. The snapshot is deleted only when BOTH restores
    are verified. Otherwise it is kept.
  * If a snapshot is left over from an interrupted run, the tests refuse to
    start. Restore it first with LIVE_SUPABASE_RESTORE_ONLY=1.

Nothing secret is printed: checks fail with fixed labels only (never
values), library errors are reduced to their type name, and httpx request
logging (whose URLs contain user IDs) is limited to warnings.
"""

import hashlib
import json
import logging
import os
import subprocess
import uuid
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

import httpx
import jwt
import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient
from postgrest import APIError, SyncPostgrestClient
from supabase_auth import SyncGoTrueClient
from supabase_auth.errors import AuthApiError

import api.auth as api_auth
import api.main as main
import llm_agent  # noqa: E402  (importable once api.main has run)
from models import FinancialEvent, FinancialProfile  # noqa: E402
from repository import (  # noqa: E402
    PROFILE_MONEY_FIELDS,
    DuplicateExpenseError,
    empty_profile,
)
from supabase_config import load_supabase_config  # noqa: E402
from supabase_repository import (  # noqa: E402
    REPLACE_PROFILE_FUNCTION,
    SupabaseRepository,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENV_TEST_FILE = PROJECT_ROOT / ".env.test"
SNAPSHOT_FILE = PROJECT_ROOT / ".live_test_snapshot.json"
# Written first, renamed to SNAPSHOT_FILE only when complete and verified.
SNAPSHOT_PARTIAL_FILE = PROJECT_ROOT / ".live_test_snapshot.json.partial"

RUN_LIVE = os.environ.get("RUN_LIVE_SUPABASE_TESTS") == "1"
RESTORE_ONLY = os.environ.get("LIVE_SUPABASE_RESTORE_ONLY") == "1"

pytestmark = pytest.mark.skipif(
    not (RUN_LIVE and ENV_TEST_FILE.is_file()),
    reason="Live Supabase tests are opt-in: set RUN_LIVE_SUPABASE_TESTS=1 "
           "and create .env.test.",
)

# URLs of Supabase database requests contain user IDs: never log them.
logging.getLogger("httpx").setLevel(logging.WARNING)

LABELS = ("alice", "bob")
EXPENSE_FIELDS = ("fixed_expenses", "essential_expenses",
                  "flexible_expenses", "other_expenses")
TABLES = ("financial_profiles", "profile_expenses",
          "scenario_events", "chat_sessions")
HTTP_TIMEOUT_SECONDS = 15.0


# --------------------------------------------------
# Safe failure helpers (no values in any message)
# --------------------------------------------------

def check(condition, label):
    """Fail with a fixed label only. Never put values in the label."""
    if not condition:
        raise AssertionError(label)


@contextmanager
def step(label):
    """Turn an unexpected library error into 'label: ErrorType' only.

    Library messages can contain URLs with user IDs, so they are dropped.
    """
    try:
        yield
    except AssertionError:
        raise
    except Exception as error:
        raise AssertionError(f"{label}: unexpected {type(error).__name__}") from None


# --------------------------------------------------
# Clients
# --------------------------------------------------

def new_auth_client(config):
    """A fresh auth client: publishable key only, no stored or shared session."""
    return SyncGoTrueClient(
        url=f"{config.url}/auth/v1",
        headers={"apikey": config.publishable_key},
        auto_refresh_token=False,
        persist_session=False,
        http_client=httpx.Client(timeout=HTTP_TIMEOUT_SECONDS, follow_redirects=False),
    )


def new_database_client(config, access_token=None):
    """A plain PostgREST client. Without a token it acts as a logged-out visitor."""
    http = httpx.Client(timeout=HTTP_TIMEOUT_SECONDS, follow_redirects=False)
    client = SyncPostgrestClient(
        f"{config.url}/rest/v1",
        headers={"apikey": config.publishable_key},
        http_client=http,
    )
    if access_token is not None:
        client.auth(access_token)
    return client, http


# --------------------------------------------------
# Reading, saving and comparing one user's data
# --------------------------------------------------

def profile_to_json(profile):
    """A profile as plain JSON. Expenses become [name, amount] lists so the
    ORDER is part of every comparison."""
    data = asdict(profile)
    for field_name in EXPENSE_FIELDS:
        data[field_name] = [[name, amount] for name, amount in data[field_name].items()]
    return data


def profile_from_json(data):
    data = dict(data)
    for field_name in EXPENSE_FIELDS:
        data[field_name] = {name: amount for name, amount in data[field_name]}
    return FinancialProfile(**data)


def read_user_data(repository):
    """Everything the tests can change for one user."""
    return {
        "profile": profile_to_json(repository.get_profile()),
        "events": [asdict(event) for event in repository.get_scenario().events],
        "previous_response_id": repository.get_previous_response_id(),
    }


# --------------------------------------------------
# Snapshot file
# --------------------------------------------------

def restrict_to_current_user(path):
    """Allow only the current user to read or write the file."""
    if os.name == "nt":
        user = os.environ.get("USERNAME")
        check(bool(user), "snapshot: cannot find the Windows user name")
        domain = os.environ.get("USERDOMAIN")
        account = f"{domain}\\{user}" if domain else user
        # Remove inherited permissions, then grant full control to this user only.
        subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r", f"{account}:F"],
            check=True, capture_output=True,
        )
    else:
        os.chmod(path, 0o600)
        check(path.stat().st_mode & 0o077 == 0, "snapshot: permissions are too open")


def snapshot_checksum(users):
    """SHA-256 of the users' data in a fixed form (detects a damaged or edited file)."""
    canonical = json.dumps(users, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def read_snapshot_file(path):
    """Read a snapshot and refuse it unless it is complete and unchanged."""
    try:
        with open(path, encoding="utf-8") as file:
            snapshot = json.load(file)
        valid = (
            snapshot.get("format") == 1
            and set(snapshot.get("users", {})) == set(LABELS)
            and snapshot.get("sha256") == snapshot_checksum(snapshot["users"])
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        valid = False
    check(valid, "snapshot: the file is incomplete or was changed, so it was not used")
    return snapshot


def write_snapshot(snapshot):
    """Write the snapshot ATOMICALLY: under its final name there is either a
    complete, verified file or no file at all.

    1. Write to SNAPSHOT_PARTIAL_FILE (exclusive create, access restricted
       before any data is written), flush it to disk and read it back.
    2. Only then rename it to SNAPSHOT_FILE (a rename on the same disk is
       atomic; on Windows it also refuses to replace an existing file).
    An interruption before step 2 leaves only the partial file, which is
    never used for a restore and is deleted by the next run. No Supabase
    write can have happened before step 2, because writes start only after
    the snapshot is verified.
    """
    check(not SNAPSHOT_FILE.exists(), "snapshot: a snapshot file already exists")
    SNAPSHOT_PARTIAL_FILE.unlink(missing_ok=True)

    descriptor = os.open(SNAPSHOT_PARTIAL_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(descriptor)
    try:
        with step("snapshot: restricting file access"):
            restrict_to_current_user(SNAPSHOT_PARTIAL_FILE)
        with open(SNAPSHOT_PARTIAL_FILE, "w", encoding="utf-8") as file:
            json.dump(snapshot, file, indent=2)
            file.flush()
            os.fsync(file.fileno())
        check(read_snapshot_file(SNAPSHOT_PARTIAL_FILE) == snapshot,
              "snapshot: the written file does not match what was read")
        os.rename(SNAPSHOT_PARTIAL_FILE, SNAPSHOT_FILE)
    except BaseException:
        SNAPSHOT_PARTIAL_FILE.unlink(missing_ok=True)
        raise


def load_snapshot():
    return read_snapshot_file(SNAPSHOT_FILE)


# --------------------------------------------------
# The harness: the ONLY place that signs in and opens repositories
# --------------------------------------------------

class LiveHarness:

    def __init__(self):
        with step("loading the Supabase settings from .env"):
            self.config = load_supabase_config(secrets={})

        settings = dotenv_values(ENV_TEST_FILE)   # not copied into os.environ
        self.credentials = {}
        for label in LABELS:
            prefix = f"TEST_{label.upper()}"
            email = (settings.get(f"{prefix}_EMAIL") or "").strip()
            password = settings.get(f"{prefix}_PASSWORD") or ""
            check(bool(email and password),
                  f".env.test: {prefix}_EMAIL and {prefix}_PASSWORD must both be set")
            self.credentials[label] = (email, password)
        check(self.credentials["alice"][0].lower() != self.credentials["bob"][0].lower(),
              ".env.test: the Alice and Bob emails must be different")

        self.auth_clients = []          # every session opened, signed out at the end
        try:
            self.users = {label: self.sign_in(label) for label in LABELS}
        except BaseException:
            self.sign_out_all()
            raise

        check(self.users["alice"].user_id != self.users["bob"].user_id,
              "Alice and Bob must be two different accounts")
        # The ONLY user IDs any repository may use in this whole run.
        self.allowed_user_ids = frozenset(user.user_id for user in self.users.values())

    def sign_in(self, label):
        """Sign in one test account and verify its token like the API does."""
        email, password = self.credentials[label]
        with step(f"signing in {label}"):
            client = new_auth_client(self.config)
            self.auth_clients.append(client)
            session = client.sign_in_with_password(
                {"email": email, "password": password}
            ).session
        check(session is not None and bool(session.access_token),
              f"{label}: sign-in returned no session")

        with step(f"verifying {label}'s token"):
            verified = api_auth.verify_access_token(session.access_token, self.config)
        check(verified.user_id == str(uuid.UUID(str(session.user.id))),
              f"{label}: the verified token belongs to a different user")

        if hasattr(self, "allowed_user_ids"):
            check(verified.user_id in self.allowed_user_ids,
                  f"{label}: signed in as an unexpected account")

        return SimpleNamespace(
            label=label,
            user_id=verified.user_id,
            token=session.access_token,
            refresh_token=session.refresh_token,
            client=client,
        )

    def repository(self, access_token, user_id):
        """Open a repository. Refuses every user ID except Alice's and Bob's."""
        check(user_id in self.allowed_user_ids,
              "refused: that user ID is not one of the two test accounts")
        return SupabaseRepository(self.config, access_token, user_id)

    def own_repository(self, label):
        user = self.users[label]
        return self.repository(user.token, user.user_id)

    def read(self, label):
        with step(f"reading {label}'s data"), self.own_repository(label) as repository:
            return read_user_data(repository)

    def sign_out_all(self):
        """End every session this run opened (scope 'local': only that session)."""
        for client in self.auth_clients:
            try:
                client.sign_out({"scope": "local"})
            except Exception:
                pass
            close = getattr(client, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass


# --------------------------------------------------
# Snapshot, verification, restore
# --------------------------------------------------

def take_snapshot(harness):
    users = {
        label: {"user_id": harness.users[label].user_id, "data": harness.read(label)}
        for label in LABELS
    }
    return {"format": 1, "users": users, "sha256": snapshot_checksum(users)}


def verify_snapshot_before_writes(harness, snapshot):
    check(load_snapshot() == snapshot,
          "snapshot: the file does not match what was read")
    for label in LABELS:
        check(harness.read(label) == snapshot["users"][label]["data"],
              f"snapshot: {label}'s data changed while the snapshot was taken")


def restore_user(harness, label, saved):
    """Put one account back exactly as saved, then read it back."""
    fresh = harness.sign_in(label)     # a new session: never an expired token
    check(fresh.user_id == saved["user_id"],
          f"restore: the snapshot belongs to a different {label} account")
    data = saved["data"]

    with step(f"restoring {label}"), harness.repository(fresh.token, fresh.user_id) as repo:
        repo.replace_profile(profile_from_json(data["profile"]))
        for event in repo.get_scenario().events:
            repo.remove_event(event.name)
        for event in data["events"]:
            repo.add_event(FinancialEvent(**event))
        repo.set_previous_response_id(data["previous_response_id"])
        restored = read_user_data(repo)

    check(restored == data, f"restore: {label}'s data does not match the snapshot")


def restore_both_and_delete(harness, snapshot):
    failed = []
    for label in LABELS:
        try:
            restore_user(harness, label, snapshot["users"][label])
        except AssertionError as error:
            failed.append(str(error))                # our own fixed labels only
        except Exception as error:
            failed.append(f"{label}: {type(error).__name__}")

    if failed:
        raise AssertionError(
            "RESTORE FAILED (" + "; ".join(failed) + "). The snapshot file was "
            "KEPT. Run the restore-only command from PROJECT_HANDOFF.md."
        )
    SNAPSHOT_FILE.unlink()


@pytest.fixture(scope="session")
def live():
    # A partial file means the final snapshot was never created, so no test
    # wrote anything in that run: it is safe to delete.
    SNAPSHOT_PARTIAL_FILE.unlink(missing_ok=True)

    harness = LiveHarness()
    try:
        if SNAPSHOT_FILE.exists():
            if not RESTORE_ONLY:
                pytest.fail(
                    "A snapshot from an earlier, interrupted run exists. Nothing "
                    "was changed. Restore it first with the restore-only command."
                )
            snapshot = load_snapshot()
            for label in LABELS:
                check(snapshot["users"][label]["user_id"] == harness.users[label].user_id,
                      f"restore-only: the snapshot belongs to a different {label} account")
            restore_both_and_delete(harness, snapshot)
            pytest.skip("Restore-only: both test accounts were restored and "
                        "verified; the snapshot was deleted.")

        if RESTORE_ONLY:
            pytest.skip("Restore-only: there is no snapshot file to restore.")

        # 1. Snapshot BEFORE any write; 2. verify the file and the database.
        snapshot = take_snapshot(harness)
        write_snapshot(snapshot)
        try:
            verify_snapshot_before_writes(harness, snapshot)
        except BaseException:
            # No test has run, so nothing was written: do not leave a
            # snapshot that would block the next run.
            SNAPSHOT_FILE.unlink(missing_ok=True)
            raise

        yield harness

        # 3. Runs after the last test, also when tests failed.
        restore_both_and_delete(harness, snapshot)
    finally:
        harness.sign_out_all()


# --------------------------------------------------
# Fictional test data (every name starts with "LIVE ")
# --------------------------------------------------

L3_PROFILE = FinancialProfile(
    monthly_salary=54321.75,
    other_income=1200.5,
    current_savings=88000.25,
    fixed_expenses={"LIVE Rent": 15000.5, "LIVE Internet": 999.99, "LIVE Loan EMI": 7000.0},
    essential_expenses={"LIVE Groceries": 6000.4},
    flexible_expenses={},
    other_expenses={},
    monthly_savings_goal=5000.0,
    minimum_buffer=20000.0,
)

L8_PROFILE = FinancialProfile(
    monthly_salary=11111.11, other_income=0.0, current_savings=2222.22,
    other_expenses={"LIVE L8 caller only": 33.33},
)

TRIP = FinancialEvent(name="LIVE Trip", event_type="one_time_expense",
                      amount=25000.0, start_month=2)
COURSE = FinancialEvent(name="LIVE Course", event_type="recurring_expense",
                        amount=3000.0, start_month=1, duration_months=6)
RAISE = FinancialEvent(name="LIVE Raise", event_type="income_change",
                       amount=5000.0, start_month=4)


# --------------------------------------------------
# L1-L2: real tokens and api/auth.py
# --------------------------------------------------

def test_01_L1_real_tokens_pass_the_api_checks(live):
    for label in LABELS:
        user = live.users[label]
        with step(f"L1 {label}"):
            verified = api_auth.verify_access_token(user.token, live.config)
        check(verified.user_id == user.user_id, f"L1 {label}: different user ID")

        # Recorded for the deployment notes only; never trusted.
        header = jwt.get_unverified_header(user.token)
        check(header.get("alg") == "ES256" and bool(header.get("kid")),
              f"L1 {label}: expected an ES256 token with a key ID (ECC P-256)")


def test_02_L2_tampered_token_is_rejected(live):
    header, payload, signature = live.users["alice"].token.split(".")
    middle = len(signature) // 2
    swapped = "A" if signature[middle] != "A" else "B"
    tampered = ".".join([header, payload, signature[:middle] + swapped + signature[middle + 1:]])

    with pytest.raises(api_auth.TokenVerificationError):
        api_auth.verify_access_token(tampered, live.config)


# --------------------------------------------------
# L9: a logged-out visitor (publishable key, no user token)
# --------------------------------------------------

def test_03_L9_logged_out_visitor_can_read_or_change_nothing(live):
    alice = live.users["alice"]
    before = live.read("alice")
    client, http = new_database_client(live.config)   # no access token

    def attempt(request):
        try:
            return "accepted", request.execute().data or []
        except APIError:
            return "refused", []

    try:
        for table in TABLES:
            _, rows = attempt(client.from_(table).select("*").limit(5))
            check(rows == [], f"L9: a logged-out visitor could read {table}")

        inserts = {
            "financial_profiles": {"user_id": alice.user_id,
                                   **{name: 1 for name in PROFILE_MONEY_FIELDS}},
            "profile_expenses": {"user_id": alice.user_id, "category": "other",
                                 "name": "LIVE L9 anonymous", "amount": 1},
            "scenario_events": {"user_id": alice.user_id, "name": "LIVE L9 anonymous",
                                "event_type": "one_time_expense", "amount": 1,
                                "start_month": 1},
            "chat_sessions": {"user_id": alice.user_id,
                              "previous_response_id": "resp_LIVE_L9_anonymous"},
        }
        for table, row in inserts.items():
            outcome, _ = attempt(client.from_(table).insert(row))
            check(outcome == "refused", f"L9: a logged-out visitor could insert into {table}")

        outcome, _ = attempt(client.rpc(REPLACE_PROFILE_FUNCTION, {
            "p_profile": {name: 1 for name in PROFILE_MONEY_FIELDS},
            "p_expenses": [],
        }))
        check(outcome == "refused", "L9: a logged-out visitor could call the profile function")
    finally:
        http.close()

    check(live.read("alice") == before, "L9: Alice's data changed")


# --------------------------------------------------
# L3-L6: Alice's own data, round trips
# --------------------------------------------------

def test_04_L3_replace_profile_round_trip(live):
    with step("L3"), live.own_repository("alice") as repo:
        repo.replace_profile(L3_PROFILE)
        read_back = repo.get_profile()

    check(read_back == L3_PROFILE, "L3: profile read back differs (values or paise)")
    check(list(read_back.fixed_expenses) == ["LIVE Rent", "LIVE Internet", "LIVE Loan EMI"],
          "L3: expense order was not kept")


def test_05_L4_add_expense_and_duplicate_rule(live):
    with step("L4"), live.own_repository("alice") as repo:
        repo.add_expense("LIVE Phone", 499.5, "other")          # new
        repo.add_expense("LIVE Internet", 1099.0, "fixed")      # same group: update
        after_adds = repo.get_profile()

        duplicate_refused = False
        try:
            repo.add_expense("LIVE Rent", 1.0, "flexible")      # other group: refused
        except DuplicateExpenseError:
            duplicate_refused = True
        after_duplicate = repo.get_profile()

    check(after_adds.other_expenses == {"LIVE Phone": 499.5}, "L4: new expense not saved")
    check(after_adds.fixed_expenses["LIVE Internet"] == 1099.0, "L4: amount not updated")
    check(list(after_adds.fixed_expenses) == ["LIVE Rent", "LIVE Internet", "LIVE Loan EMI"],
          "L4: updating an amount changed the order")
    check(duplicate_refused, "L4: a duplicate name in another group was accepted")
    check(after_duplicate == after_adds, "L4: the refused duplicate changed data")


def test_06_L5_events_add_update_remove_keep_order(live):
    with step("L5"), live.own_repository("alice") as repo:
        for event in repo.get_scenario().events:               # start from no events
            repo.remove_event(event.name)
        for event in (TRIP, COURSE, RAISE):
            repo.add_event(event)
        updated = FinancialEvent(name="LIVE Course", event_type="recurring_expense",
                                 amount=3500.0, start_month=1, duration_months=4)
        repo.update_event("LIVE Course", updated)
        repo.remove_event("LIVE Trip")
        events = repo.get_scenario().events

    check([event.name for event in events] == ["LIVE Course", "LIVE Raise"],
          "L5: wrong events or order after update and remove")
    check(events[0] == updated, "L5: the update was not saved")


def test_07_L6_conversation_id_round_trip(live):
    with step("L6"), live.own_repository("alice") as repo:
        repo.set_previous_response_id("resp_LIVE_TEST_1")
        first = repo.get_previous_response_id()
        repo.set_previous_response_id(None)
        cleared = repo.get_previous_response_id()
        repo.set_previous_response_id("resp_LIVE_TEST_2")      # left for L7/L8/L13
        last = repo.get_previous_response_id()

    check(first == "resp_LIVE_TEST_1", "L6: ID not saved")
    check(cleared is None, "L6: ID not cleared")
    check(last == "resp_LIVE_TEST_2", "L6: second ID not saved")


# --------------------------------------------------
# L7, L8, L10: isolation between Alice and Bob
# --------------------------------------------------

def test_08_L7_bob_sees_only_his_own_data(live):
    bob_data = live.read("bob")
    snapshot_bob = load_snapshot()["users"]["bob"]["data"]

    check(bob_data == snapshot_bob, "L7: Bob's data changed during Alice's tests")
    names = [name for field_name in EXPENSE_FIELDS for name, _ in bob_data["profile"][field_name]]
    check(not any(name.startswith("LIVE ") for name in names), "L7: Bob sees Alice's expenses")
    check(not any(event["name"].startswith("LIVE ") for event in bob_data["events"]),
          "L7: Bob sees Alice's events")
    check(bob_data["previous_response_id"] != "resp_LIVE_TEST_2",
          "L7: Bob sees Alice's conversation ID")


def test_09_L8_bobs_token_with_alices_user_id(live):
    alice, bob = live.users["alice"], live.users["bob"]
    alice_before = live.read("alice")
    bob_before = live.read("bob")

    with live.repository(bob.token, alice.user_id) as mixed:
        with step("L8 reads"):
            check(mixed.get_profile() == empty_profile(), "L8: Bob's token read Alice's profile")
            check(mixed.get_scenario().events == [], "L8: Bob's token read Alice's events")
            check(mixed.get_previous_response_id() is None,
                  "L8: Bob's token read Alice's conversation ID")

        # Each attempt may be refused in a different way (an error, "not
        # found", or 0 rows changed). What matters is checked afterwards:
        # Alice's data, read with HER OWN token, is unchanged.
        attempts = (
            lambda: mixed.add_expense("LIVE L8 cross-user", 1.0, "other"),
            lambda: mixed.update_event("LIVE Course", FinancialEvent(
                name="LIVE Course", event_type="recurring_expense",
                amount=1.0, start_month=1, duration_months=1)),
            lambda: mixed.remove_event("LIVE Raise"),
            lambda: mixed.set_previous_response_id("resp_LIVE_L8_cross_user"),
        )
        for attempt in attempts:
            try:
                attempt()
            except Exception:
                pass

        check(live.read("alice") == alice_before, "L8: Alice's data changed through Bob's token")
        check(live.read("bob") == bob_before, "L8: Bob's data changed by a cross-user attempt")

        # The profile function uses the SIGNED-IN user (auth.uid()), never the
        # repository's user ID: it changes Bob's own data, not Alice's.
        with step("L8 replace_profile"):
            mixed.replace_profile(L8_PROFILE)

    check(live.read("alice") == alice_before, "L8: the profile function changed Alice's data")
    check(profile_from_json(live.read("bob")["profile"]) == L8_PROFILE,
          "L8: the profile function did not write the caller's own data")


def test_10_L10_function_ignores_a_user_id_in_the_data(live):
    alice, bob = live.users["alice"], live.users["bob"]
    bob_before = live.read("bob")
    client, http = new_database_client(live.config, alice.token)
    try:
        with step("L10"):
            client.rpc(REPLACE_PROFILE_FUNCTION, {
                "p_profile": {**{name: 10 for name in PROFILE_MONEY_FIELDS},
                              "user_id": bob.user_id},
                "p_expenses": [{"category": "fixed", "name": "LIVE L10 expense",
                                "amount": 123.45, "user_id": bob.user_id}],
            }).execute()
    finally:
        http.close()

    alice_profile = profile_from_json(live.read("alice")["profile"])
    check(alice_profile.fixed_expenses == {"LIVE L10 expense": 123.45},
          "L10: the caller's own profile was not replaced")
    check(live.read("bob") == bob_before, "L10: the function wrote to the user ID in the data")


# --------------------------------------------------
# L11: refresh
# --------------------------------------------------

def test_11_L11_refresh_gives_a_working_token_for_the_same_user(live):
    alice = live.users["alice"]
    with step("L11 refresh"):
        session = alice.client.refresh_session(alice.refresh_token).session
    check(session is not None and session.access_token != alice.token,
          "L11: no new access token")

    with step("L11 verify"):
        verified = api_auth.verify_access_token(session.access_token, live.config)
    check(verified.user_id == alice.user_id, "L11: the new token is for a different user")

    with step("L11 database read"), live.repository(session.access_token, alice.user_id) as repo:
        repo.get_profile()

    alice.token, alice.refresh_token = session.access_token, session.refresh_token


# --------------------------------------------------
# L13: FastAPI with real tokens (fake model)
# --------------------------------------------------

class LiveFakeModel:
    """Replaces llm_agent.create_openai_response. No OpenAI call is made.
    A message containing "gym" makes the model call the real add_expense tool."""

    def __init__(self):
        self.user_requests = []
        self.count = 0

    def __call__(self, openai_client, request_id, **kwargs):
        self.count += 1
        response_id = f"resp_LIVE_FAKE_{self.count}"
        if isinstance(kwargs["input"], str):
            self.user_requests.append(kwargs)
            if "gym" in kwargs["input"]:
                call = SimpleNamespace(
                    type="function_call", name="add_expense", call_id="call_live_1",
                    arguments=json.dumps({"name": "LIVE gym", "amount": 1500,
                                          "category": "flexible"}),
                )
                return SimpleNamespace(output=[call], id=response_id)
        return SimpleNamespace(output=[], output_text="LIVE fake answer.", id=response_id)


def test_12_L13_fastapi_with_real_tokens(live, monkeypatch):
    model = LiveFakeModel()
    monkeypatch.setattr(llm_agent, "create_openai_response", model)
    monkeypatch.setattr(llm_agent, "openai_client", None)       # a real call would fail
    monkeypatch.setattr(main, "repository_factory",
                        lambda config, token, user_id: live.repository(token, user_id))

    alice, bob = live.users["alice"], live.users["bob"]
    client = TestClient(main.app)

    def chat(user, body):
        return client.post("/chat", json=body,
                           headers={"Authorization": f"Bearer {user.token}"})

    with step("L13 requests"):
        check(client.get("/health").status_code == 200, "L13: /health")
        check(client.post("/chat", json={"message": "hi"}).status_code == 401,
              "L13: no token was not refused")

        first = chat(alice, {"message": "hello"})
        check(first.status_code == 200, "L13: Alice's first message failed")
        check(model.user_requests[-1].get("previous_response_id") == "resp_LIVE_TEST_2",
              "L13: Alice's saved conversation was not continued")
        first_id = first.json()["response_id"]

        second = chat(alice, {"message": "and now?"})
        check(second.status_code == 200, "L13: Alice's second message failed")
        check(model.user_requests[-1].get("previous_response_id") == first_id,
              "L13: the conversation did not continue")

        fresh = chat(alice, {"message": "start again", "new_conversation": True})
        check(fresh.status_code == 200, "L13: new_conversation failed")
        check("previous_response_id" not in model.user_requests[-1],
              "L13: new_conversation still continued the old conversation")

        gym = chat(alice, {"message": "add my gym expense"})
        check(gym.status_code == 200, "L13: the tool message failed")

        bob_reply = chat(bob, {"message": "hello"})
        check(bob_reply.status_code == 200, "L13: Bob's message failed")
        bob_previous = model.user_requests[-1].get("previous_response_id")
        check(bob_previous is None or not str(bob_previous).startswith("resp_LIVE_"),
              "L13: Bob's request used Alice's conversation")

        header, payload, signature = alice.token.split(".")
        middle = len(signature) // 2
        swapped = "A" if signature[middle] != "A" else "B"
        tampered = ".".join([header, payload, signature[:middle] + swapped + signature[middle + 1:]])
        check(client.post("/chat", json={"message": "hi"},
                          headers={"Authorization": f"Bearer {tampered}"}).status_code == 401,
              "L13: a tampered token was not refused")

        check(chat(alice, {"message": "hi", "previous_response_id": "resp_x"}).status_code == 422,
              "L13: previous_response_id in the body was accepted")

    alice_data, bob_data = live.read("alice"), live.read("bob")
    alice_flexible = dict(map(tuple, alice_data["profile"]["flexible_expenses"]))
    bob_flexible = dict(map(tuple, bob_data["profile"]["flexible_expenses"]))
    check(alice_flexible.get("LIVE gym") == 1500.0, "L13: the tool did not change Alice's data")
    check("LIVE gym" not in bob_flexible, "L13: the tool changed Bob's data")
    check(bob_data["previous_response_id"] == bob_reply.json()["response_id"],
          "L13: Bob's conversation ID was not saved for Bob")


# --------------------------------------------------
# L12: logout revokes that session's refresh token (runs last)
# --------------------------------------------------

def test_13_L12_logout_revokes_only_that_session(live):
    extra = live.sign_in("alice")          # an EXTRA session; the main one stays
    old_refresh_token = extra.refresh_token

    with step("L12 sign out"):
        extra.client.sign_out({"scope": "local"})

    checker = new_auth_client(live.config)
    live.auth_clients.append(checker)       # closed at the end
    with pytest.raises(AuthApiError):
        checker.refresh_session(old_refresh_token)

    with step("L12 main session still works"), live.own_repository("alice") as repo:
        repo.get_profile()
