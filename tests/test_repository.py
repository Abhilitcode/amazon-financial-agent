"""Tests for src/engine/repository.py.

All financial values are fictional. Only the in-memory repository and the
conversion helpers are tested here; no network or database is used.
"""

import re
import sys
from dataclasses import asdict
from pathlib import Path

import pytest

# Same import style as the other engine tests.
ENGINE_PATH = Path(__file__).resolve().parents[1] / "src" / "engine"
sys.path.insert(0, str(ENGINE_PATH))

import repository as repo_module  # noqa: E402
from find_limit import find_max_affordable_commitment  # noqa: E402
from models import FinancialEvent, FinancialProfile, FinancialScenario  # noqa: E402
from repository import (  # noqa: E402
    PLAN_NAME,
    DuplicateEventError,
    DuplicateExpenseError,
    EventNotFoundError,
    FinancialRepository,
    InMemoryRepository,
    RepositoryValueError,
    clean_money,
    clean_percentage,
    clean_response_id,
    empty_profile,
    event_to_row,
    name_key,
    normalize_category,
    profile_to_expense_rows,
    profile_to_row,
    row_to_event,
    rows_to_profile,
    rows_to_scenario,
)
from simulation import simulate_scenario  # noqa: E402


SCHEMA_FILE = Path(__file__).resolve().parents[1] / "supabase" / "schema.sql"


def sample_profile():
    return FinancialProfile(
        monthly_salary=80000,
        other_income=5000,
        current_savings=150000,
        fixed_expenses={"Rent": 20000, "Loan EMI": 15000},
        essential_expenses={"Groceries": 8000},
        flexible_expenses={"Dining": 4000},
        other_expenses={"Gym": 1500},
        monthly_savings_goal=15000,
        minimum_buffer=30000,
    )


def sample_events():
    return [
        FinancialEvent("Car loan", "recurring_expense", 12000, 3, 36),
        FinancialEvent("Laptop", "one_time_expense", 60000, 2),
        FinancialEvent("Pay cut", "income_change", -5000, 1, 6),
        FinancialEvent("Raise", "income_percentage_change", 0, 12, None, 10),
        FinancialEvent("Cheaper groceries", "expense_percentage_change", 0, 1, None, -10, "Groceries"),
    ]


@pytest.fixture
def repo():
    return InMemoryRepository()


@pytest.fixture
def filled_repo():
    repository = InMemoryRepository()
    repository.replace_profile(sample_profile())
    for event in sample_events():
        repository.add_event(event)
    return repository


# --------------------------------------------------
# Interface
# --------------------------------------------------

class TestInterface:

    def test_in_memory_repository_implements_the_interface(self, repo):
        assert isinstance(repo, FinancialRepository)

    def test_interface_cannot_be_used_directly(self):
        with pytest.raises(TypeError):
            FinancialRepository()

    def test_incomplete_repository_is_refused(self):
        class Incomplete(FinancialRepository):
            def get_profile(self):
                return empty_profile()

        with pytest.raises(TypeError):
            Incomplete()

    def test_no_method_accepts_a_user_id(self):
        # Identity is fixed when the repository is created, by the backend.
        import inspect

        for name, member in inspect.getmembers(FinancialRepository, inspect.isfunction):
            parameters = inspect.signature(member).parameters
            assert not any("user" in p.lower() for p in parameters), name

    def test_all_errors_are_value_errors(self):
        for error in (RepositoryValueError, DuplicateExpenseError,
                      DuplicateEventError, EventNotFoundError):
            assert issubclass(error, ValueError)


# --------------------------------------------------
# Financial profile
# --------------------------------------------------

class TestProfile:

    def test_new_user_gets_an_empty_profile(self, repo):
        profile = repo.get_profile()

        assert profile == empty_profile()
        assert profile.monthly_salary == 0
        assert profile.fixed_expenses == {}
        assert profile.other_expenses == {}

    def test_replace_and_read_back(self, repo):
        saved = repo.replace_profile(sample_profile())

        assert saved == sample_profile()
        assert repo.get_profile() == sample_profile()

    def test_replace_removes_old_expenses(self, filled_repo):
        new_profile = FinancialProfile(1000, 0, 500, fixed_expenses={"Rent": 300})

        filled_repo.replace_profile(new_profile)

        profile = filled_repo.get_profile()
        assert profile.fixed_expenses == {"Rent": 300}
        assert profile.essential_expenses == {}
        assert profile.other_expenses == {}
        assert profile.monthly_salary == 1000

    def test_replace_does_not_touch_events_or_chat(self, filled_repo):
        filled_repo.set_previous_response_id("resp_FAKE_1")

        filled_repo.replace_profile(empty_profile())

        assert len(filled_repo.get_scenario().events) == 5
        assert filled_repo.get_previous_response_id() == "resp_FAKE_1"

    def test_money_is_rounded_to_cents_like_the_database(self, repo):
        profile = FinancialProfile(10.555, 0.004, 0.005, fixed_expenses={"Rent": 2.675})

        saved = repo.replace_profile(profile)

        # PostgreSQL NUMERIC(14,2) rounds half away from zero.
        assert saved.monthly_salary == 10.56
        assert saved.other_income == 0.0
        assert saved.current_savings == 0.01
        assert saved.fixed_expenses == {"Rent": 2.68}

    def test_expense_names_are_trimmed(self, repo):
        repo.replace_profile(FinancialProfile(0, 0, 0, fixed_expenses={"  Rent  ": 10}))

        assert repo.get_profile().fixed_expenses == {"Rent": 10}

    @pytest.mark.parametrize("field_name", [
        "monthly_salary", "other_income", "current_savings",
        "monthly_savings_goal", "minimum_buffer",
    ])
    @pytest.mark.parametrize("bad_value", [
        -1, -0.01, float("nan"), float("inf"), float("-inf"),
        1_000_000_000_000, True, "100", None,
    ])
    def test_invalid_profile_money_is_rejected(self, repo, field_name, bad_value):
        profile = sample_profile()
        setattr(profile, field_name, bad_value)

        with pytest.raises(RepositoryValueError):
            repo.replace_profile(profile)

    @pytest.mark.parametrize("expenses, error", [
        ({"Rent": -1}, RepositoryValueError),
        ({"Rent": float("nan")}, RepositoryValueError),
        ({"Rent": "20000"}, RepositoryValueError),
        ({"   ": 10}, RepositoryValueError),
        ({"x" * 101: 10}, RepositoryValueError),
        ({"Rent": 1, "RENT": 2}, DuplicateExpenseError),
        ({"Rent": 1, " rent ": 2}, DuplicateExpenseError),
    ])
    def test_invalid_expenses_are_rejected(self, repo, expenses, error):
        profile = FinancialProfile(0, 0, 0, fixed_expenses=expenses)

        with pytest.raises(error):
            repo.replace_profile(profile)

    def test_same_name_in_two_categories_is_rejected(self, repo):
        profile = FinancialProfile(
            0, 0, 0,
            fixed_expenses={"Rent": 1},
            other_expenses={"rent": 2},
        )

        with pytest.raises(DuplicateExpenseError, match="only once"):
            repo.replace_profile(profile)

    def test_failed_replace_changes_nothing(self, filled_repo):
        before = filled_repo.get_profile()
        bad = sample_profile()
        bad.monthly_salary = 1          # valid, and different from what is stored
        bad.fixed_expenses = {"New": 1}  # valid
        bad.flexible_expenses = {"Dining": 4000, "Bad": -5}   # invalid at the END

        with pytest.raises(RepositoryValueError):
            filled_repo.replace_profile(bad)

        assert filled_repo.get_profile() == before

    def test_maximum_and_zero_values_are_accepted(self, repo):
        profile = FinancialProfile(
            999_999_999_999.99, 0, 0, fixed_expenses={"Big": 999_999_999_999.99}
        )

        saved = repo.replace_profile(profile)

        assert saved.monthly_salary == 999_999_999_999.99
        assert saved.other_income == 0


# --------------------------------------------------
# add_expense
# --------------------------------------------------

class TestAddExpense:

    def test_add_new_expense(self, filled_repo):
        profile = filled_repo.add_expense("Netflix", 649, "flexible")

        assert profile.flexible_expenses == {"Dining": 4000, "Netflix": 649}
        assert filled_repo.get_profile() == profile

    @pytest.mark.parametrize("spelling", ["Rent", "rent", "  RENT  "])
    def test_same_name_same_category_updates_amount(self, filled_repo, spelling):
        profile = filled_repo.add_expense(spelling, 21000, "fixed")

        # Updated in place; the original spelling and order are kept.
        assert profile.fixed_expenses == {"Rent": 21000, "Loan EMI": 15000}

    def test_same_name_other_category_gives_friendly_error(self, filled_repo):
        with pytest.raises(DuplicateExpenseError) as error:
            filled_repo.add_expense("rent", 500, "other")

        message = str(error.value)
        assert "'Rent' already exists" in message
        assert "fixed" in message
        assert filled_repo.get_profile() == sample_profile()   # unchanged

    @pytest.mark.parametrize("spelling, field_name", [
        ("fixed", "fixed_expenses"),
        ("Fixed Expenses", "fixed_expenses"),
        ("essential_expense", "essential_expenses"),
        ("flexible-expenses", "flexible_expenses"),
        ("OTHER", "other_expenses"),
    ])
    def test_category_spellings_accepted_by_the_existing_tool(self, repo, spelling, field_name):
        profile = repo.add_expense("Thing", 10, spelling)

        assert getattr(profile, field_name) == {"Thing": 10}

    @pytest.mark.parametrize("bad_category", ["luxury", "", "   ", None, 3])
    def test_invalid_category(self, repo, bad_category):
        with pytest.raises(RepositoryValueError):
            repo.add_expense("Thing", 10, bad_category)

    @pytest.mark.parametrize("name, amount", [
        ("Thing", -1), ("Thing", float("nan")), ("Thing", True),
        ("", 10), ("   ", 10), ("x" * 101, 10), (None, 10),
    ])
    def test_invalid_name_or_amount(self, repo, name, amount):
        with pytest.raises(RepositoryValueError):
            repo.add_expense(name, amount, "fixed")

        assert repo.get_profile() == empty_profile()

    def test_add_expense_for_new_user_keeps_amounts_at_zero(self, repo):
        profile = repo.add_expense("Rent", 100, "fixed")

        assert profile.monthly_salary == 0
        assert profile.fixed_expenses == {"Rent": 100}

    def test_add_expense_does_not_change_income_fields(self, filled_repo):
        profile = filled_repo.add_expense("Netflix", 649, "flexible")

        assert profile.monthly_salary == 80000
        assert profile.minimum_buffer == 30000


# --------------------------------------------------
# Saved plan (scenario events)
# --------------------------------------------------

class TestScenario:

    def test_new_user_has_an_empty_plan(self, repo):
        scenario = repo.get_scenario()

        assert scenario.name == PLAN_NAME
        assert scenario.events == []

    def test_all_event_types_round_trip_in_order(self, filled_repo):
        scenario = filled_repo.get_scenario()

        assert [asdict(e) for e in scenario.events] == [asdict(e) for e in sample_events()]

    def test_duplicate_event_name_rejected(self, filled_repo):
        with pytest.raises(DuplicateEventError, match="already exists"):
            filled_repo.add_event(FinancialEvent(" CAR LOAN ", "one_time_expense", 1))

        assert len(filled_repo.get_scenario().events) == 5

    def test_update_keeps_position(self, filled_repo):
        updated = FinancialEvent("Car loan (refinanced)", "recurring_expense", 9000, 3, 48)

        scenario = filled_repo.update_event("car loan", updated)

        assert scenario.events[0] == updated
        assert [e.name for e in scenario.events][1:] == [
            "Laptop", "Pay cut", "Raise", "Cheaper groceries",
        ]

    def test_update_to_its_own_name_is_allowed(self, filled_repo):
        updated = FinancialEvent("Laptop", "one_time_expense", 55000, 2)

        scenario = filled_repo.update_event("Laptop", updated)

        assert scenario.events[1].amount == 55000

    def test_update_to_another_events_name_is_rejected(self, filled_repo):
        clash = FinancialEvent("laptop", "recurring_expense", 1)

        with pytest.raises(DuplicateEventError):
            filled_repo.update_event("Car loan", clash)

        assert filled_repo.get_scenario().events[0].name == "Car loan"

    def test_update_missing_event(self, filled_repo):
        with pytest.raises(EventNotFoundError, match="was not found"):
            filled_repo.update_event("Holiday", FinancialEvent("Holiday", "one_time_expense", 1))

    def test_remove_event(self, filled_repo):
        removed = filled_repo.remove_event("  LAPTOP ")

        assert removed == sample_events()[1]
        assert "Laptop" not in [e.name for e in filled_repo.get_scenario().events]

    def test_remove_missing_event(self, filled_repo):
        with pytest.raises(EventNotFoundError):
            filled_repo.remove_event("Holiday")

        assert len(filled_repo.get_scenario().events) == 5

    def test_event_changed_after_creation_is_rechecked(self, repo):
        event = FinancialEvent("Car loan", "recurring_expense", 1000)
        event.amount = -1000             # FinancialEvent would refuse this

        with pytest.raises(ValueError):
            repo.add_event(event)

        assert repo.get_scenario().events == []

    @pytest.mark.parametrize("event_fields", [
        {"name": "x" * 101, "event_type": "one_time_expense", "amount": 1},
        {"name": "Big", "event_type": "income_change", "amount": 1_000_000_000_000},
        {"name": "Huge start", "event_type": "one_time_expense", "amount": 1,
         "start_month": 2_147_483_648},
        {"name": "Huge pct", "event_type": "income_percentage_change",
         "percentage": 100_000},
        {"name": "Long target", "event_type": "expense_percentage_change",
         "percentage": 5, "target_expense": "t" * 101},
    ])
    def test_values_beyond_database_limits_are_rejected(self, repo, event_fields):
        with pytest.raises(RepositoryValueError):
            repo.add_event(FinancialEvent(**event_fields))

    def test_not_a_financial_event(self, repo):
        with pytest.raises(RepositoryValueError):
            repo.add_event({"name": "Car loan"})

    def test_percentage_and_amount_rounding(self, repo):
        repo.add_event(FinancialEvent("Raise", "income_percentage_change", 0, 1, None, 3.33335))
        repo.add_event(FinancialEvent("Bonus", "income_change", 100.005))

        events = repo.get_scenario().events
        assert events[0].percentage == 3.3334
        assert events[1].amount == 100.01


# --------------------------------------------------
# Conversation state
# --------------------------------------------------

class TestConversationState:

    def test_new_user_has_no_conversation(self, repo):
        assert repo.get_previous_response_id() is None

    def test_save_and_reset(self, repo):
        repo.set_previous_response_id("resp_FAKE_abc")
        assert repo.get_previous_response_id() == "resp_FAKE_abc"

        repo.set_previous_response_id(None)
        assert repo.get_previous_response_id() is None

    @pytest.mark.parametrize("bad", ["", "   ", "r" * 201, 123, True])
    def test_invalid_response_id_rejected(self, repo, bad):
        repo.set_previous_response_id("resp_FAKE_keep")

        with pytest.raises(RepositoryValueError):
            repo.set_previous_response_id(bad)

        assert repo.get_previous_response_id() == "resp_FAKE_keep"


# --------------------------------------------------
# Returned objects are copies
# --------------------------------------------------

class TestCopies:

    def test_changing_a_returned_profile_does_not_change_storage(self, filled_repo):
        profile = filled_repo.get_profile()
        profile.monthly_salary = 1
        profile.fixed_expenses["Rent"] = 1
        profile.fixed_expenses["Injected"] = 1

        assert filled_repo.get_profile() == sample_profile()

    def test_changing_a_returned_scenario_does_not_change_storage(self, filled_repo):
        scenario = filled_repo.get_scenario()
        scenario.events[0].amount = 1
        scenario.events.clear()

        assert filled_repo.get_scenario().events[0].amount == 12000

    def test_changing_the_saved_input_object_does_not_change_storage(self, repo):
        profile = sample_profile()
        repo.replace_profile(profile)
        profile.fixed_expenses["Rent"] = 1

        event = FinancialEvent("Car loan", "recurring_expense", 12000)
        repo.add_event(event)
        event.amount = 1

        assert repo.get_profile().fixed_expenses["Rent"] == 20000
        assert repo.get_scenario().events[0].amount == 12000


# --------------------------------------------------
# Isolation between users (one repository per user)
# --------------------------------------------------

class TestIsolation:

    def test_two_repositories_share_nothing(self):
        alice, bob = InMemoryRepository(), InMemoryRepository()

        alice.replace_profile(sample_profile())
        alice.add_event(sample_events()[0])
        alice.set_previous_response_id("resp_FAKE_alice")

        assert bob.get_profile() == empty_profile()
        assert bob.get_scenario().events == []
        assert bob.get_previous_response_id() is None

        bob.add_expense("Rent", 9000, "fixed")       # same name as Alice: allowed
        bob.add_event(FinancialEvent("Car loan", "one_time_expense", 1))
        bob.remove_event("Car loan")

        assert alice.get_profile().fixed_expenses["Rent"] == 20000
        assert [e.name for e in alice.get_scenario().events] == ["Car loan"]
        assert alice.get_previous_response_id() == "resp_FAKE_alice"

    def test_module_holds_no_user_data(self):
        for value in vars(repo_module).values():
            assert not isinstance(
                value, (InMemoryRepository, FinancialProfile, FinancialScenario, FinancialEvent)
            )


# --------------------------------------------------
# Conversion helpers
# --------------------------------------------------

class TestConversion:

    def test_profile_to_row(self):
        assert profile_to_row(sample_profile()) == {
            "monthly_salary": 80000.0,
            "other_income": 5000.0,
            "current_savings": 150000.0,
            "monthly_savings_goal": 15000.0,
            "minimum_buffer": 30000.0,
        }

    def test_profile_to_expense_rows_uses_database_categories(self):
        assert profile_to_expense_rows(sample_profile()) == [
            {"category": "fixed", "name": "Rent", "amount": 20000.0},
            {"category": "fixed", "name": "Loan EMI", "amount": 15000.0},
            {"category": "essential", "name": "Groceries", "amount": 8000.0},
            {"category": "flexible", "name": "Dining", "amount": 4000.0},
            {"category": "other", "name": "Gym", "amount": 1500.0},
        ]

    def test_rows_never_contain_a_user_id(self):
        # The Supabase repository adds user_id from the verified session.
        assert "user_id" not in profile_to_row(sample_profile())
        assert all("user_id" not in r for r in profile_to_expense_rows(sample_profile()))
        assert "user_id" not in event_to_row(sample_events()[0])

    def test_rows_to_profile_without_a_saved_profile(self):
        assert rows_to_profile(None, []) == empty_profile()

    def test_rows_to_profile_accepts_database_number_formats(self):
        # The database API may return NUMERIC values as numbers or strings.
        row = {name: "100.50" for name in (
            "monthly_salary", "other_income", "current_savings",
            "monthly_savings_goal", "minimum_buffer")}
        expenses = [{"id": 7, "category": "fixed", "name": "Rent", "amount": "20000.00",
                     "user_id": "ignored", "created_at": "ignored"}]

        profile = rows_to_profile(row, expenses)

        assert profile.monthly_salary == 100.5
        assert profile.fixed_expenses == {"Rent": 20000.0}

    @pytest.mark.parametrize("event", sample_events())
    def test_event_round_trip(self, event):
        assert row_to_event(event_to_row(event)) == event

    def test_row_to_event_ignores_extra_database_columns(self):
        row = {**event_to_row(sample_events()[0]), "id": 3, "user_id": "x",
               "created_at": "2026-01-01", "updated_at": "2026-01-01"}

        assert row_to_event(row) == sample_events()[0]

    def test_rows_to_scenario(self):
        rows = [event_to_row(e) for e in sample_events()]

        scenario = rows_to_scenario(rows)

        assert scenario.name == PLAN_NAME
        assert scenario.events == sample_events()

    @pytest.mark.parametrize("value, expected", [
        (0, 0.0), (1, 1.0), (2.675, 2.68), (2.665, 2.67), (-2.675, -2.68),
    ])
    def test_clean_money_rounds_half_away_from_zero(self, value, expected):
        assert clean_money(value, "Amount", allow_negative=True) == expected

    def test_clean_percentage(self):
        assert clean_percentage(None) is None
        assert clean_percentage(12.34565) == 12.3457
        with pytest.raises(RepositoryValueError):
            clean_percentage(float("inf"))

    def test_clean_response_id(self):
        assert clean_response_id(None) is None
        assert clean_response_id("resp_1") == "resp_1"

    def test_name_key_matches_database_rule(self):
        assert name_key("  Rent ") == name_key("RENT") == "rent"

    def test_normalize_category(self):
        assert normalize_category("Fixed Expenses") == "fixed"


# --------------------------------------------------
# Existing calculations work unchanged with repository data
# --------------------------------------------------

class TestExistingCalculations:

    def test_simulation_gives_identical_results(self, filled_repo):
        direct = simulate_scenario(
            sample_profile(), FinancialScenario(PLAN_NAME, sample_events()), 24
        )
        from_repo = simulate_scenario(
            filled_repo.get_profile(), filled_repo.get_scenario(), 24
        )

        assert from_repo == direct

    def test_find_limit_gives_identical_result(self, filled_repo):
        direct = find_max_affordable_commitment(
            sample_profile(), FinancialScenario(PLAN_NAME, sample_events()), 24
        )
        from_repo = find_max_affordable_commitment(
            filled_repo.get_profile(), filled_repo.get_scenario(), 24
        )

        assert from_repo == direct

    def test_empty_profile_can_be_simulated(self, repo):
        results = simulate_scenario(repo.get_profile(), repo.get_scenario(), 3)

        assert [r.ending_savings for r in results] == [0, 0, 0]


# --------------------------------------------------
# Limits match supabase/schema.sql
# --------------------------------------------------

@pytest.fixture
def schema():
    return SCHEMA_FILE.read_text(encoding="utf-8")


class TestMatchesSchema:

    def test_money_limit(self, schema):
        assert "between 0 and 999999999999.99" in schema
        assert str(repo_module.MAX_MONEY) == "999999999999.99"

    def test_percentage_limit(self, schema):
        assert "between -99999.9999 and 99999.9999" in schema
        assert str(repo_module.MAX_PERCENTAGE) == "99999.9999"

    def test_name_and_response_id_lengths(self, schema):
        assert "char_length(name) <= 100" in schema
        assert "char_length(previous_response_id) <= 200" in schema
        assert repo_module.MAX_NAME_LENGTH == 100
        assert repo_module.MAX_RESPONSE_ID_LENGTH == 200

    def test_categories(self, schema):
        match = re.search(r"category in \(([^)]*)\)", schema)
        schema_categories = set(re.findall(r"'(\w+)'", match.group(1)))

        assert schema_categories == set(repo_module.CATEGORY_TO_FIELD)

    def test_unique_name_rule(self, schema):
        assert "lower(btrim(name))" in schema
