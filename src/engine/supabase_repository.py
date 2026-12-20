"""Supabase (PostgreSQL) storage for ONE signed-in user's financial data.

SupabaseRepository implements the FinancialRepository interface from
repository.py. It saves data in the four tables of supabase/schema.sql,
through Supabase's REST API (PostgREST), using the `postgrest` package.

Identity and security
    * One SupabaseRepository object belongs to ONE already-authenticated
      user. The backend creates it from a VERIFIED Supabase session:
        - user_id       the verified user's ID (Streamlit: the signed-in
                        session; FastAPI: the verified token's `sub`);
        - access_token  that same user's Supabase access token.
      No method takes a user ID, so the AI model can never choose one.
    * Every request carries the PUBLISHABLE key (`apikey` header) and the
      USER'S OWN access token (`Authorization: Bearer ...`). PostgreSQL
      therefore runs as the `authenticated` role with auth.uid() equal to
      that user, and Row Level Security only allows that user's rows.
    * The service-role / secret key is never used. SupabaseConfig already
      refuses such keys.
    * `user_id` is written into rows this class inserts, because the RLS
      policies require user_id = auth.uid(). If the two ever disagreed,
      the database would REFUSE the write (RepositoryPermissionError);
      it can never write into another user's rows.
    * Nothing here is global or shared: each object has its own HTTP
      client. Create one per request (or per Streamlit session) and close
      it when finished.
    * Error messages and log lines never contain tokens, keys, user IDs,
      or the database's own error text (which can include row values).

Ordering
    Rows are always read with an explicit `ORDER BY id`. PostgreSQL does
    not promise any row order without ORDER BY. The id is an identity
    column: each new row gets a higher id than rows inserted before it by
    the same session, and updates keep the id. So "order by id" means
    "the order the rows were added", and an updated event keeps its place.
    replace_profile inserts expenses one by one in a database function,
    so their ids follow the order of the profile's dictionaries.
"""

import logging
import uuid
from typing import Any

import httpx
from postgrest import APIError, SyncPostgrestClient
from postgrest.types import ReturnMethod

from models import FinancialEvent, FinancialProfile, FinancialScenario
from repository import (
    PROFILE_MONEY_FIELDS,
    DuplicateEventError,
    DuplicateExpenseError,
    EventNotFoundError,
    FinancialRepository,
    RepositoryValueError,
    clean_money,
    clean_name,
    clean_response_id,
    event_to_row,
    name_key,
    normalize_category,
    profile_to_expense_rows,
    profile_to_row,
    row_to_event,
    rows_to_profile,
    rows_to_scenario,
)
from supabase_config import SupabaseConfig

logger = logging.getLogger(__name__)


# --------------------------------------------------
# Settings
# --------------------------------------------------

REQUEST_TIMEOUT_SECONDS = 15.0

# add_expense re-reads and tries again when another request changed the
# same expense at the same moment. This limits how often.
MAX_EXPENSE_ATTEMPTS = 3

PROFILE_TABLE = "financial_profiles"
EXPENSE_TABLE = "profile_expenses"
EVENT_TABLE = "scenario_events"
CHAT_TABLE = "chat_sessions"
REPLACE_PROFILE_FUNCTION = "replace_financial_profile"

PROFILE_COLUMNS = PROFILE_MONEY_FIELDS
EXPENSE_COLUMNS = ("id", "category", "name", "amount")
EVENT_COLUMNS = (
    "id", "name", "event_type", "amount", "start_month",
    "duration_months", "percentage", "target_expense",
)

# PostgreSQL / PostgREST error codes ---------------------------------------
UNIQUE_VIOLATION = "23505"
# The access token is missing, invalid or expired (PostgREST), or the
# database function found no signed-in user (28000).
TOKEN_ERROR_CODES = frozenset({"PGRST301", "PGRST302", "PGRST303", "28000"})
# The token is fine, but the database refused the action (privileges or
# Row Level Security).
PERMISSION_ERROR_CODES = frozenset({"42501"})
# PostgREST could not reach the database, or a gateway error.
UNAVAILABLE_ERROR_CODES = frozenset(
    {"PGRST000", "PGRST001", "PGRST002", "502", "503", "504", "520"}
)


# --------------------------------------------------
# Errors
# --------------------------------------------------
# Messages are safe to show to the user and to the AI model.

class RepositoryError(Exception):
    """Loading or saving failed for a reason other than invalid input."""

    default_message = "Your financial data could not be loaded or saved. Please try again."

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.default_message)


class RepositoryAuthError(RepositoryError):
    """The access token is missing, invalid or expired: sign in again."""

    default_message = "Your session is no longer valid. Please log in again."


class RepositoryPermissionError(RepositoryError):
    """The token is valid, but the database refused this action (RLS/privileges)."""

    default_message = "This action is not permitted for your account."


class RepositoryUnavailableError(RepositoryError):
    """The database could not be reached, or did not answer in time."""

    default_message = "The database could not be reached. Please try again in a moment."


class _UniqueViolation(RepositoryError):
    """Internal: a unique rule was broken (error 23505).

    Each method turns this into the right friendly error for its context.
    """


# --------------------------------------------------
# Repository
# --------------------------------------------------

def _clean_user_id(user_id: Any) -> str:
    """Return the user ID in standard UUID form. The value is never echoed."""
    if isinstance(user_id, (str, uuid.UUID)):
        try:
            return str(uuid.UUID(str(user_id)))
        except ValueError:
            pass
    raise ValueError("user_id must be a valid user ID.")


class SupabaseRepository(FinancialRepository):
    """Stores ONE authenticated user's data in Supabase PostgreSQL."""

    def __init__(
        self,
        config: SupabaseConfig,
        access_token: str,
        user_id: str,
        *,
        http_client: httpx.Client | None = None,
    ) -> None:
        """
        config        validated settings (URL + publishable key).
        access_token  the signed-in user's Supabase access token.
        user_id       that user's ID, from the VERIFIED session/token.
        http_client   optional; tests pass a client with a fake server.
                      Do not share one client between repositories.
        """
        if not isinstance(config, SupabaseConfig):
            raise TypeError("config must be a SupabaseConfig.")
        if not isinstance(access_token, str) or not access_token.strip():
            raise RepositoryAuthError("You are not signed in. Please log in.")

        self._user_id = _clean_user_id(user_id)
        self._last_status: int | None = None

        self._owns_http_client = http_client is None
        self._http = http_client or httpx.Client(
            timeout=REQUEST_TIMEOUT_SECONDS,
            follow_redirects=False,   # never send the token to another address
            http2=True,
        )
        # Remember each response's HTTP status: the postgrest error object
        # does not keep it, and we need it to tell 401 from 403.
        hooks = dict(self._http.event_hooks)
        hooks["response"] = [*hooks.get("response", []), self._remember_status]
        self._http.event_hooks = hooks

        self._client = SyncPostgrestClient(
            f"{config.url}/rest/v1",
            headers={"apikey": config.publishable_key},
            http_client=self._http,
        )
        self._client.auth(access_token)

    def __repr__(self) -> str:
        # Never show the token or the user ID.
        return "SupabaseRepository(<authenticated user>)"

    # Closing ---------------------------------------------------------------

    def close(self) -> None:
        """Close the network connections (only the ones this object opened)."""
        if self._owns_http_client:
            self._http.close()

    def __enter__(self) -> "SupabaseRepository":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

    # Low-level helpers -----------------------------------------------------

    def _remember_status(self, response: httpx.Response) -> None:
        self._last_status = response.status_code

    def _table(self, table: str):
        return self._client.from_(table)

    def _execute(self, request: Any, operation: str) -> list[dict]:
        """Send one request and return its rows, or raise a friendly error."""
        self._last_status = None
        try:
            response = request.execute()
        except APIError as error:
            # `from None`: the original error text can contain row values
            # (for example the user ID in a unique-violation message).
            raise self._translate(error, operation) from None
        except httpx.HTTPError as error:
            logger.warning(
                "Supabase %s failed: network error (%s)", operation, type(error).__name__
            )
            raise RepositoryUnavailableError() from None

        data = response.data
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            return [data]
        return []   # e.g. a function that returns nothing

    def _translate(self, error: APIError, operation: str) -> RepositoryError:
        code = str(error.code or "")
        status = self._last_status

        # Log only the operation, status and code: never messages or details.
        logger.warning("Supabase %s failed: status=%s code=%s", operation, status, code or "-")

        if code == UNIQUE_VIOLATION:
            return _UniqueViolation()
        if code in TOKEN_ERROR_CODES:
            return RepositoryAuthError()
        if code in PERMISSION_ERROR_CODES:
            return RepositoryPermissionError()
        if status == 401:
            return RepositoryAuthError()
        if status == 403:
            return RepositoryPermissionError()
        if code[:2] in ("22", "23"):
            # Data exception or constraint violation: the database rejected
            # a value (the Python checks normally catch these first).
            return RepositoryValueError(
                "The database did not accept one of the values. "
                "Please check the names and amounts and try again."
            )
        if code in UNAVAILABLE_ERROR_CODES or status in (502, 503, 504, 520):
            return RepositoryUnavailableError()
        return RepositoryError()

    # Reading rows (always this user, always explicitly ordered) ------------

    def _read_profile_row(self) -> dict | None:
        rows = self._execute(
            self._table(PROFILE_TABLE)
            .select(*PROFILE_COLUMNS)
            .eq("user_id", self._user_id),
            "read profile",
        )
        return rows[0] if rows else None

    def _read_expense_rows(self) -> list[dict]:
        return self._execute(
            self._table(EXPENSE_TABLE)
            .select(*EXPENSE_COLUMNS)
            .eq("user_id", self._user_id)
            .order("id"),
            "read expenses",
        )

    def _read_event_rows(self) -> list[dict]:
        return self._execute(
            self._table(EVENT_TABLE)
            .select(*EVENT_COLUMNS)
            .eq("user_id", self._user_id)
            .order("id"),
            "read events",
        )

    @staticmethod
    def _find_by_name(rows: list[dict], name: Any) -> dict | None:
        if not isinstance(name, str):
            return None
        key = name_key(name)
        return next((row for row in rows if name_key(row["name"]) == key), None)

    # Financial profile -----------------------------------------------------

    def get_profile(self) -> FinancialProfile:
        return rows_to_profile(self._read_profile_row(), self._read_expense_rows())

    def replace_profile(self, profile: FinancialProfile) -> FinancialProfile:
        # Check and convert EVERYTHING before sending anything. If a value is
        # invalid, no request is made and nothing changes.
        profile_row = profile_to_row(profile)
        expense_rows = profile_to_expense_rows(profile)

        # One database function call = one transaction: all or nothing.
        # The user comes from auth.uid() inside the function; no user ID is sent.
        try:
            self._execute(
                self._client.rpc(
                    REPLACE_PROFILE_FUNCTION,
                    {"p_profile": profile_row, "p_expenses": expense_rows},
                ),
                "replace profile",
            )
        except _UniqueViolation:
            raise DuplicateExpenseError(
                "Each expense name can be used only once."
            ) from None

        return self.get_profile()

    def add_expense(self, name: str, amount: float, category: str) -> FinancialProfile:
        name = clean_name(name, "Expense name")
        amount = clean_money(amount, f"Expense '{name}' amount")
        category = normalize_category(category)

        # Two requests can try to add the same expense at the same moment.
        # The database's unique rule (one name per user) decides who wins;
        # the loser re-reads and then behaves as if it had come second:
        #   same category  -> update the amount;
        #   other category -> DuplicateExpenseError.
        for _attempt in range(MAX_EXPENSE_ATTEMPTS):
            existing = self._find_by_name(self._read_expense_rows(), name)

            if existing is not None:
                if existing["category"] != category:
                    raise DuplicateExpenseError(
                        f"An expense named '{existing['name']}' already exists in your "
                        f"{existing['category']} expenses. Use a different name, or "
                        f"update it in the {existing['category']} category."
                    )

                # Update by id, and only if it is still in this category.
                updated = self._execute(
                    self._table(EXPENSE_TABLE)
                    .update({"amount": amount})
                    .eq("user_id", self._user_id)
                    .eq("id", existing["id"])
                    .eq("category", category),
                    "update expense",
                )
                if updated:
                    return self.get_profile()
                continue   # it was deleted or changed meanwhile: look again

            self._ensure_profile_row()
            try:
                self._execute(
                    self._table(EXPENSE_TABLE).insert(
                        {
                            "user_id": self._user_id,
                            "category": category,
                            "name": name,
                            "amount": amount,
                        },
                        returning=ReturnMethod.minimal,
                    ),
                    "add expense",
                )
            except _UniqueViolation:
                continue   # added by another request meanwhile: look again
            return self.get_profile()

        raise RepositoryError(
            "The expense could not be saved because it was being changed at "
            "the same time. Please try again."
        )

    def _ensure_profile_row(self) -> None:
        # A user with no saved profile gets an empty one (all amounts 0) when
        # their first expense is added. "Ignore duplicates" means an existing
        # profile is left exactly as it is.
        self._execute(
            self._table(PROFILE_TABLE).upsert(
                {"user_id": self._user_id},
                on_conflict="user_id",
                ignore_duplicates=True,
                returning=ReturnMethod.minimal,
            ),
            "create profile",
        )

    # Saved plan ------------------------------------------------------------

    def get_scenario(self) -> FinancialScenario:
        return rows_to_scenario(self._read_event_rows())

    def add_event(self, event: FinancialEvent) -> FinancialScenario:
        row = event_to_row(event)

        # The database's unique rule catches duplicates, even if two
        # requests add the same name at the same moment.
        try:
            self._execute(
                self._table(EVENT_TABLE).insert(
                    {"user_id": self._user_id, **row},
                    returning=ReturnMethod.minimal,
                ),
                "add event",
            )
        except _UniqueViolation:
            raise DuplicateEventError(
                f"Event '{row['name']}' already exists in this scenario."
            ) from None

        return self.get_scenario()

    def update_event(self, event_name: str, updated_event: FinancialEvent) -> FinancialScenario:
        row = event_to_row(updated_event)

        rows = self._read_event_rows()
        target = self._find_by_name(rows, event_name)
        if target is None:
            raise EventNotFoundError(f"Event '{event_name}' was not found.")

        other = self._find_by_name(rows, row["name"])
        if other is not None and other["id"] != target["id"]:
            raise DuplicateEventError(f"Event '{row['name']}' already exists.")

        # Update by id: the event keeps its id, so it keeps its place.
        try:
            updated = self._execute(
                self._table(EVENT_TABLE)
                .update(row)
                .eq("user_id", self._user_id)
                .eq("id", target["id"]),
                "update event",
            )
        except _UniqueViolation:
            raise DuplicateEventError(f"Event '{row['name']}' already exists.") from None

        if not updated:   # deleted by another request meanwhile
            raise EventNotFoundError(f"Event '{event_name}' was not found.")
        return self.get_scenario()

    def remove_event(self, event_name: str) -> FinancialEvent:
        target = self._find_by_name(self._read_event_rows(), event_name)
        if target is None:
            raise EventNotFoundError(f"Event '{event_name}' was not found.")

        deleted = self._execute(
            self._table(EVENT_TABLE)
            .delete()
            .eq("user_id", self._user_id)
            .eq("id", target["id"]),
            "remove event",
        )
        if not deleted:   # deleted by another request meanwhile
            raise EventNotFoundError(f"Event '{event_name}' was not found.")
        return row_to_event(deleted[0])

    # Conversation state ----------------------------------------------------

    def get_previous_response_id(self) -> str | None:
        rows = self._execute(
            self._table(CHAT_TABLE)
            .select("previous_response_id")
            .eq("user_id", self._user_id),
            "read chat session",
        )
        return rows[0]["previous_response_id"] if rows else None

    def set_previous_response_id(self, response_id: str | None) -> None:
        response_id = clean_response_id(response_id)

        self._execute(
            self._table(CHAT_TABLE).upsert(
                {"user_id": self._user_id, "previous_response_id": response_id},
                on_conflict="user_id",
                returning=ReturnMethod.minimal,
            ),
            "save chat session",
        )


__all__ = [
    "REQUEST_TIMEOUT_SECONDS",
    "SupabaseRepository",
    "RepositoryError",
    "RepositoryAuthError",
    "RepositoryPermissionError",
    "RepositoryUnavailableError",
]
