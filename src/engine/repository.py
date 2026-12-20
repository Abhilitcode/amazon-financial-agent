"""Per-user storage for financial data: the repository layer.

A "repository" is the one place that knows how to load and save ONE user's
data. The rest of the application (MCP tools, Streamlit, FastAPI) asks the
repository for data instead of using global variables.

This file contains:
    1. FinancialRepository   the interface: the list of operations every
                             repository must provide.
    2. Conversion helpers    turn our Python models into database rows and
                             back, and check values against the same rules
                             as supabase/schema.sql.
    3. InMemoryRepository    a repository that keeps data in memory. It is
                             for TESTS and local experiments only. Each
                             instance holds exactly one user's data; there
                             is no shared global state.

The Supabase-backed repository is added in a later step and will reuse the
same conversion helpers, so both behave the same way.

Identity
    A repository object always belongs to ONE already-identified user. No
    method takes a user ID: the caller (backend code) decides which user's
    repository to create, from a verified Supabase session. The AI model
    never sees or supplies a user ID.

Database rules mirrored here (see supabase/schema.sql)
    * money: NUMERIC(14,2), 0 .. 999,999,999,999.99 (event amounts may be
      negative); rounded to cents the same way PostgreSQL rounds;
    * percentage: NUMERIC(9,4);
    * names: not blank, at most 100 characters;
    * expense names unique per user ACROSS categories, and event names
      unique per user, compared with lower(btrim(name));
    * start_month >= 1, duration_months NULL or >= 1;
    * previous_response_id: NULL or 1..200 characters, not blank.
    The database still enforces these rules; checking them here gives the
    user a clear message before any request is sent.
"""

from abc import ABC, abstractmethod
from dataclasses import asdict
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from math import isfinite
from typing import Any

from models import FinancialEvent, FinancialProfile, FinancialScenario


# --------------------------------------------------
# Constants that mirror supabase/schema.sql
# --------------------------------------------------

PLAN_NAME = "My Financial Plan"

MAX_MONEY = Decimal("999999999999.99")
MAX_PERCENTAGE = Decimal("99999.9999")
MAX_NAME_LENGTH = 100
MAX_RESPONSE_ID_LENGTH = 200
MAX_INTEGER = 2_147_483_647  # PostgreSQL "integer"

CENTS = Decimal("0.01")
PERCENT_PLACES = Decimal("0.0001")

PROFILE_MONEY_FIELDS = (
    "monthly_salary",
    "other_income",
    "current_savings",
    "monthly_savings_goal",
    "minimum_buffer",
)

# Database category  <->  FinancialProfile field
CATEGORY_TO_FIELD = {
    "fixed": "fixed_expenses",
    "essential": "essential_expenses",
    "flexible": "flexible_expenses",
    "other": "other_expenses",
}
FIELD_TO_CATEGORY = {field: category for category, field in CATEGORY_TO_FIELD.items()}

# Every spelling the existing add_expense MCP tool accepts.
CATEGORY_ALIASES = {
    "fixed": "fixed",
    "fixed_expense": "fixed",
    "fixed_expenses": "fixed",
    "essential": "essential",
    "essential_expense": "essential",
    "essential_expenses": "essential",
    "flexible": "flexible",
    "flexible_expense": "flexible",
    "flexible_expenses": "flexible",
    "other": "other",
    "other_expense": "other",
    "other_expenses": "other",
}


# --------------------------------------------------
# Errors
# --------------------------------------------------
# All are ValueError subclasses: the existing MCP tools already raise
# ValueError for bad input, so callers need no new error handling.

class RepositoryValueError(ValueError):
    """A value breaks one of the storage rules (negative money, blank name...)."""


class DuplicateExpenseError(RepositoryValueError):
    """An expense with this name already exists in a different category."""


class DuplicateEventError(RepositoryValueError):
    """An event with this name already exists in the plan."""


class EventNotFoundError(RepositoryValueError):
    """No event with this name exists in the plan."""


# --------------------------------------------------
# 1. The repository interface
# --------------------------------------------------

class FinancialRepository(ABC):
    """Operations for loading and saving ONE user's financial data.

    Every method returns NEW objects. Changing a returned object does not
    change stored data; call a repository method to save a change.
    """

    # Financial profile ------------------------------------------------

    @abstractmethod
    def get_profile(self) -> FinancialProfile:
        """Return the user's profile, or an EMPTY profile if none is saved."""

    @abstractmethod
    def replace_profile(self, profile: FinancialProfile) -> FinancialProfile:
        """Replace the whole profile, including all expenses, all-or-nothing."""

    @abstractmethod
    def add_expense(self, name: str, amount: float, category: str) -> FinancialProfile:
        """Add a monthly expense, or update its amount.

        * Same name (ignoring case and surrounding spaces) in the SAME
          category: the amount is updated (existing tool behaviour).
        * Same name in a DIFFERENT category: DuplicateExpenseError.
        """

    # Saved plan (scenario events) --------------------------------------

    @abstractmethod
    def get_scenario(self) -> FinancialScenario:
        """Return the user's saved plan, events in the order they were added."""

    @abstractmethod
    def add_event(self, event: FinancialEvent) -> FinancialScenario:
        """Add an event. DuplicateEventError if the name is already used."""

    @abstractmethod
    def update_event(self, event_name: str, updated_event: FinancialEvent) -> FinancialScenario:
        """Replace an event, keeping its position in the plan.

        EventNotFoundError if `event_name` does not exist;
        DuplicateEventError if the new name belongs to a different event.
        """

    @abstractmethod
    def remove_event(self, event_name: str) -> FinancialEvent:
        """Remove and return an event. EventNotFoundError if it does not exist."""

    # Conversation state ------------------------------------------------

    @abstractmethod
    def get_previous_response_id(self) -> str | None:
        """Return the latest OpenAI response ID, or None for a new conversation."""

    @abstractmethod
    def set_previous_response_id(self, response_id: str | None) -> None:
        """Save the latest OpenAI response ID. None starts a new conversation."""


# --------------------------------------------------
# 2. Value checks and conversion helpers
# --------------------------------------------------

def name_key(name: str) -> str:
    """The comparison key the database uses: lower(btrim(name))."""
    return name.strip().lower()


def empty_profile() -> FinancialProfile:
    """A new user's profile: every amount 0 and no expenses."""
    return FinancialProfile(monthly_salary=0.0, other_income=0.0, current_savings=0.0)


def normalize_category(category: str) -> str:
    """Turn any accepted category spelling into the database value.

    "Fixed", "fixed expenses", "fixed_expenses" -> "fixed".
    """
    if not isinstance(category, str):
        raise RepositoryValueError("Expense category must be text.")

    key = category.strip().lower().replace(" ", "_").replace("-", "_")
    database_category = CATEGORY_ALIASES.get(key)

    if database_category is None:
        raise RepositoryValueError(
            "Invalid category. Use fixed_expenses, essential_expenses, "
            "flexible_expenses, or other_expenses."
        )
    return database_category


def _to_decimal(value: Any, label: str) -> Decimal:
    """Convert a number to Decimal, rejecting booleans, text, NaN and infinity."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise RepositoryValueError(f"{label} must be a number.")

    if isinstance(value, float) and not isfinite(value):
        raise RepositoryValueError(f"{label} must be a finite number.")

    try:
        # str() first, so 10.555 becomes Decimal("10.555") rather than the
        # slightly smaller binary value Python stores for it.
        number = Decimal(str(value)) if isinstance(value, float) else Decimal(value)
    except InvalidOperation:
        raise RepositoryValueError(f"{label} must be a number.") from None

    if not number.is_finite():
        raise RepositoryValueError(f"{label} must be a finite number.")
    return number


def clean_money(value: Any, label: str, allow_negative: bool = False) -> float:
    """Check a money value and round it to cents, like NUMERIC(14,2) does."""
    number = _to_decimal(value, label).quantize(CENTS, rounding=ROUND_HALF_UP)
    lowest = -MAX_MONEY if allow_negative else Decimal("0")

    if number < lowest:
        raise RepositoryValueError(f"{label} cannot be negative.")
    if number > MAX_MONEY or number < -MAX_MONEY:
        raise RepositoryValueError(f"{label} is too large.")
    return float(number)


def clean_percentage(value: Any) -> float | None:
    """Check a percentage and round it to 4 decimal places, like NUMERIC(9,4)."""
    if value is None:
        return None

    number = _to_decimal(value, "Percentage").quantize(
        PERCENT_PLACES, rounding=ROUND_HALF_UP
    )
    if abs(number) > MAX_PERCENTAGE:
        raise RepositoryValueError("Percentage is too large.")
    return float(number)


def clean_name(name: Any, label: str) -> str:
    """Trim a name and check it is not blank and not too long."""
    if not isinstance(name, str):
        raise RepositoryValueError(f"{label} must be text.")

    name = name.strip()
    if not name:
        raise RepositoryValueError(f"{label} cannot be empty.")
    if len(name) > MAX_NAME_LENGTH:
        raise RepositoryValueError(
            f"{label} must be at most {MAX_NAME_LENGTH} characters."
        )
    return name


def _clean_month_count(value: Any, label: str, allow_none: bool) -> int | None:
    if value is None and allow_none:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise RepositoryValueError(f"{label} must be a positive whole number.")
    if value > MAX_INTEGER:
        raise RepositoryValueError(f"{label} is too large.")
    return value


def clean_response_id(response_id: Any) -> str | None:
    """Check an OpenAI response ID before it is saved."""
    if response_id is None:
        return None
    if not isinstance(response_id, str) or not response_id.strip():
        raise RepositoryValueError("Response ID must be non-empty text.")
    if len(response_id) > MAX_RESPONSE_ID_LENGTH:
        raise RepositoryValueError("Response ID is too long.")
    return response_id


# Profile <-> rows ------------------------------------------------------

def profile_to_row(profile: FinancialProfile) -> dict:
    """The financial_profiles row (without user_id) for a profile."""
    return {
        field_name: clean_money(
            getattr(profile, field_name), field_name.replace("_", " ").capitalize()
        )
        for field_name in PROFILE_MONEY_FIELDS
    }


def profile_to_expense_rows(profile: FinancialProfile) -> list[dict]:
    """The profile_expenses rows (without user_id) for a profile.

    Raises DuplicateExpenseError if the same name appears twice, in the
    same or different categories (the database would reject it too).
    """
    rows = []
    seen = {}

    for field_name, category in FIELD_TO_CATEGORY.items():
        expenses = getattr(profile, field_name) or {}

        if not isinstance(expenses, dict):
            raise RepositoryValueError(f"{field_name} must be a dictionary.")

        for raw_name, raw_amount in expenses.items():
            name = clean_name(raw_name, "Expense name")
            amount = clean_money(raw_amount, f"Expense '{name}' amount")

            key = name_key(name)
            if key in seen:
                raise DuplicateExpenseError(
                    f"Expense '{name}' appears more than once "
                    f"(also in {seen[key]} expenses). "
                    "Each expense name can be used only once."
                )
            seen[key] = category

            rows.append({"category": category, "name": name, "amount": amount})

    return rows


def rows_to_profile(profile_row: dict | None, expense_rows: list[dict]) -> FinancialProfile:
    """Build a FinancialProfile from database rows.

    `profile_row` None means the user has not saved a profile yet: an empty
    profile is returned. Expense rows are used in the order given.
    """
    profile = empty_profile()

    if profile_row is not None:
        for field_name in PROFILE_MONEY_FIELDS:
            setattr(profile, field_name, float(profile_row[field_name]))

    for row in expense_rows:
        field_name = CATEGORY_TO_FIELD[row["category"]]
        getattr(profile, field_name)[row["name"]] = float(row["amount"])

    return profile


# Event <-> row ----------------------------------------------------------

def event_to_row(event: FinancialEvent) -> dict:
    """The scenario_events row (without user_id) for an event."""
    if not isinstance(event, FinancialEvent):
        raise RepositoryValueError("Event must be a FinancialEvent object.")

    # FinancialEvent objects can be changed after creation, so rebuild it:
    # this re-runs FinancialEvent's own checks (event type, negative
    # expense amounts, required percentage/target...).
    event = FinancialEvent(**asdict(event))

    target = event.target_expense
    if target is not None:
        if not isinstance(target, str):
            raise RepositoryValueError("Target expense must be text.")
        if len(target) > MAX_NAME_LENGTH:
            raise RepositoryValueError(
                f"Target expense must be at most {MAX_NAME_LENGTH} characters."
            )

    return {
        "name": clean_name(event.name, "Event name"),
        "event_type": event.event_type,
        "amount": clean_money(event.amount, "Event amount", allow_negative=True),
        "start_month": _clean_month_count(event.start_month, "Start month", allow_none=False),
        "duration_months": _clean_month_count(
            event.duration_months, "Duration", allow_none=True
        ),
        "percentage": clean_percentage(event.percentage),
        "target_expense": target,
    }


def row_to_event(row: dict) -> FinancialEvent:
    """Build a FinancialEvent from a scenario_events row.

    FinancialEvent checks the values again when it is created.
    """
    percentage = row.get("percentage")
    return FinancialEvent(
        name=row["name"],
        event_type=row["event_type"],
        amount=float(row["amount"]),
        start_month=int(row["start_month"]),
        duration_months=(
            int(row["duration_months"]) if row.get("duration_months") is not None else None
        ),
        percentage=float(percentage) if percentage is not None else None,
        target_expense=row.get("target_expense"),
    )


def rows_to_scenario(event_rows: list[dict]) -> FinancialScenario:
    """Build the user's plan from scenario_events rows (already in order)."""
    return FinancialScenario(
        name=PLAN_NAME,
        events=[row_to_event(row) for row in event_rows],
    )


# --------------------------------------------------
# 3. In-memory repository (tests and local experiments only)
# --------------------------------------------------

class InMemoryRepository(FinancialRepository):
    """Keeps ONE user's data in this object's memory.

    Not for the real application: data disappears when the object does.
    It stores database-style rows and uses the same conversion helpers as
    the Supabase repository, so tests exercise the same rules.
    Two instances never share anything.
    """

    def __init__(self) -> None:
        self._profile_row: dict | None = None
        self._expense_rows: list[dict] = []   # in insertion order
        self._event_rows: list[dict] = []     # in insertion order
        self._previous_response_id: str | None = None
        self._next_id = 1

    def _new_id(self) -> int:
        new_id = self._next_id
        self._next_id += 1
        return new_id

    # Financial profile ------------------------------------------------

    def get_profile(self) -> FinancialProfile:
        return rows_to_profile(
            dict(self._profile_row) if self._profile_row else None,
            [dict(row) for row in self._expense_rows],
        )

    def replace_profile(self, profile: FinancialProfile) -> FinancialProfile:
        # Convert and check EVERYTHING first; only then swap the stored data.
        # If any value is invalid, nothing changes (all-or-nothing).
        profile_row = profile_to_row(profile)
        expense_rows = profile_to_expense_rows(profile)

        self._profile_row = profile_row
        self._expense_rows = [{"id": self._new_id(), **row} for row in expense_rows]
        return self.get_profile()

    def add_expense(self, name: str, amount: float, category: str) -> FinancialProfile:
        name = clean_name(name, "Expense name")
        amount = clean_money(amount, f"Expense '{name}' amount")
        category = normalize_category(category)

        for row in self._expense_rows:
            if name_key(row["name"]) != name_key(name):
                continue

            if row["category"] != category:
                raise DuplicateExpenseError(
                    f"An expense named '{row['name']}' already exists in your "
                    f"{row['category']} expenses. Use a different name, or "
                    f"update it in the {row['category']} category."
                )

            row["amount"] = amount   # same name, same category: update
            self._ensure_profile_row()
            return self.get_profile()

        self._expense_rows.append(
            {"id": self._new_id(), "category": category, "name": name, "amount": amount}
        )
        self._ensure_profile_row()
        return self.get_profile()

    def _ensure_profile_row(self) -> None:
        # Adding an expense to a user with no saved profile creates an empty
        # profile row, as the Supabase repository will.
        if self._profile_row is None:
            self._profile_row = profile_to_row(empty_profile())

    # Saved plan --------------------------------------------------------

    def get_scenario(self) -> FinancialScenario:
        return rows_to_scenario([dict(row) for row in self._event_rows])

    def _find_event_index(self, event_name: str) -> int | None:
        if not isinstance(event_name, str):
            return None
        for index, row in enumerate(self._event_rows):
            if name_key(row["name"]) == name_key(event_name):
                return index
        return None

    def add_event(self, event: FinancialEvent) -> FinancialScenario:
        row = event_to_row(event)

        if self._find_event_index(row["name"]) is not None:
            raise DuplicateEventError(
                f"Event '{row['name']}' already exists in this scenario."
            )

        self._event_rows.append({"id": self._new_id(), **row})
        return self.get_scenario()

    def update_event(self, event_name: str, updated_event: FinancialEvent) -> FinancialScenario:
        row = event_to_row(updated_event)

        index = self._find_event_index(event_name)
        if index is None:
            raise EventNotFoundError(f"Event '{event_name}' was not found.")

        other = self._find_event_index(row["name"])
        if other is not None and other != index:
            raise DuplicateEventError(f"Event '{row['name']}' already exists.")

        # Keep the id, so the event keeps its place in the plan.
        self._event_rows[index] = {"id": self._event_rows[index]["id"], **row}
        return self.get_scenario()

    def remove_event(self, event_name: str) -> FinancialEvent:
        index = self._find_event_index(event_name)
        if index is None:
            raise EventNotFoundError(f"Event '{event_name}' was not found.")

        return row_to_event(self._event_rows.pop(index))

    # Conversation state ------------------------------------------------

    def get_previous_response_id(self) -> str | None:
        return self._previous_response_id

    def set_previous_response_id(self, response_id: str | None) -> None:
        self._previous_response_id = clean_response_id(response_id)


__all__ = [
    "PLAN_NAME",
    "FinancialRepository",
    "InMemoryRepository",
    "RepositoryValueError",
    "DuplicateExpenseError",
    "DuplicateEventError",
    "EventNotFoundError",
    "name_key",
    "empty_profile",
    "normalize_category",
    "clean_money",
    "clean_percentage",
    "clean_name",
    "clean_response_id",
    "profile_to_row",
    "profile_to_expense_rows",
    "rows_to_profile",
    "event_to_row",
    "row_to_event",
    "rows_to_scenario",
]
