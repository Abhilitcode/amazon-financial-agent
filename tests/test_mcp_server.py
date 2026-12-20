"""Tests for src/engine/mcp_server.py: the per-user MCP server.

Every test calls the tools through a real in-process MCP Client, the same
way the application does. Only in-memory repositories are used: no
OpenAI, no Supabase, no network. All financial values are fictional.
"""

import asyncio
import json
import re
import sys
from dataclasses import asdict
from pathlib import Path

import pytest

ENGINE_PATH = Path(__file__).resolve().parents[1] / "src" / "engine"
sys.path.insert(0, str(ENGINE_PATH))

from mcp import Client  # noqa: E402

import mcp_server  # noqa: E402
from comparison import compare_multiple_scenarios  # noqa: E402
from find_limit import find_max_affordable_commitment  # noqa: E402
from mcp_server import create_mcp_server  # noqa: E402
from models import FinancialEvent, FinancialProfile, FinancialScenario  # noqa: E402
from repository import InMemoryRepository, empty_profile  # noqa: E402
from simulation import simulate_scenario  # noqa: E402
from supabase_repository import (  # noqa: E402
    RepositoryAuthError,
    RepositoryError,
    RepositoryPermissionError,
    RepositoryUnavailableError,
)


# --------------------------------------------------
# Helpers
# --------------------------------------------------

def run_tool(server, name, arguments=None):
    """Call one tool through a real MCP Client and return the raw result."""

    async def call():
        async with Client(server) as client:
            return await client.call_tool(name, arguments=arguments or {})

    return asyncio.run(call())


def tool_data(result):
    """The tool's return value: structured content, or the JSON text."""
    assert not result.is_error, result.content
    if result.structured_content is not None:
        return result.structured_content.get("result", result.structured_content)
    return json.loads(result.content[0].text)


def error_text(result):
    """The text the AI model receives for a failed tool call."""
    assert result.is_error
    return " ".join(item.text for item in result.content)


def list_tools(server):
    async def call():
        async with Client(server) as client:
            return (await client.list_tools()).tools

    return asyncio.run(call())


def alice_profile():
    return FinancialProfile(
        monthly_salary=60000,
        other_income=2000,
        current_savings=200000,
        fixed_expenses={"rent": 15000},
        essential_expenses={"groceries": 6000},
        flexible_expenses={"dining": 2500},
        monthly_savings_goal=10000,
        minimum_buffer=50000,
    )


def bob_profile():
    return FinancialProfile(
        monthly_salary=45000,
        other_income=0,
        current_savings=90000,
        fixed_expenses={"loan": 9000},
        essential_expenses={"transport": 3000},
        monthly_savings_goal=5000,
        minimum_buffer=20000,
    )


CAR_EVENT = {
    "event_name": "Car EMI",
    "event_type": "recurring_expense",
    "amount": 8000,
    "start_month": 2,
    "duration_months": 6,
}

TRIP_EVENT = {
    "event_name": "Trip",
    "event_type": "one_time_expense",
    "amount": 40000,
    "start_month": 3,
}


def event_from_tool_args(arguments):
    args = dict(arguments)
    return FinancialEvent(name=args.pop("event_name"), **args)


@pytest.fixture
def repo():
    repository = InMemoryRepository()
    repository.replace_profile(alice_profile())
    return repository


@pytest.fixture
def server(repo):
    return create_mcp_server(repo)


# --------------------------------------------------
# 1. Tool list and schemas
# --------------------------------------------------

# Parameter names and required parameters, exactly as before Step C.
EXPECTED_TOOLS = {
    "get_profile": (set(), set()),
    "set_profile": (
        {
            "monthly_salary", "other_income", "current_savings",
            "fixed_expenses", "essential_expenses", "flexible_expenses",
            "other_expenses", "monthly_savings_goal", "minimum_buffer",
        },
        {"monthly_salary", "other_income", "current_savings"},
    ),
    "add_expense": ({"name", "amount", "category"}, {"name", "amount", "category"}),
    "add_event": (
        {
            "event_name", "event_type", "amount", "start_month",
            "duration_months", "percentage", "target_expense",
        },
        {"event_name", "event_type"},
    ),
    "update_event": (
        {
            "event_name", "updated_event_name", "event_type", "amount",
            "start_month", "duration_months", "percentage", "target_expense",
        },
        {"event_name", "updated_event_name", "event_type"},
    ),
    "remove_event": ({"event_name"}, {"event_name"}),
    "simulate_current_scenario": ({"months"}, set()),
    "simulate": (
        {
            "event_name", "event_type", "amount", "start_month",
            "duration_months", "percentage", "target_expense", "months",
        },
        {"event_name", "event_type"},
    ),
    "compare": ({"scenarios", "months"}, {"scenarios"}),
    "find_limit": ({"months", "events"}, set()),
}


class TestToolSchemas:
    def test_exactly_the_ten_existing_tools(self, server):
        names = [tool.name for tool in list_tools(server)]
        assert sorted(names) == sorted(EXPECTED_TOOLS)
        assert len(names) == 10

    def test_parameters_unchanged(self, server):
        for tool in list_tools(server):
            properties, required = EXPECTED_TOOLS[tool.name]
            schema = tool.input_schema
            assert set(schema.get("properties", {})) == properties, tool.name
            assert set(schema.get("required", [])) == required, tool.name

    def test_no_tool_exposes_a_user_id(self, server):
        for tool in list_tools(server):
            schema_text = json.dumps(tool.input_schema).lower()
            description = (tool.description or "").lower()

            assert not re.search(r"user[\s_-]?id", schema_text), tool.name
            assert not re.search(r"user[\s_-]?id", description), tool.name
            for name in tool.input_schema.get("properties", {}):
                assert "user" not in name.lower(), tool.name
                assert "owner" not in name.lower(), tool.name

    def test_unknown_user_id_argument_is_not_used(self, server, repo):
        # Even if the model sends a user_id, it cannot pick another user:
        # the tool has no such parameter and still uses its own repository.
        result = run_tool(server, "get_profile", {"user_id": "someone-else"})
        if not result.is_error:
            assert tool_data(result) == asdict(repo.get_profile())


# --------------------------------------------------
# 2. Each tool loads and saves through the repository
# --------------------------------------------------

class TestToolsUseRepository:
    def test_get_profile(self, server, repo):
        assert tool_data(run_tool(server, "get_profile")) == asdict(repo.get_profile())

    def test_new_user_gets_empty_profile(self):
        server = create_mcp_server(InMemoryRepository())
        assert tool_data(run_tool(server, "get_profile")) == asdict(empty_profile())

    def test_set_profile_replaces_and_saves(self, server, repo):
        arguments = {**asdict(bob_profile())}
        data = tool_data(run_tool(server, "set_profile", arguments))

        assert data == asdict(bob_profile())
        assert repo.get_profile() == bob_profile()

    def test_set_profile_missing_expense_groups_become_empty(self, server, repo):
        tool_data(run_tool(server, "set_profile", {
            "monthly_salary": 1000, "other_income": 0, "current_savings": 500,
        }))
        saved = repo.get_profile()
        assert saved.fixed_expenses == {} and saved.other_expenses == {}
        assert saved.monthly_savings_goal == 0 and saved.minimum_buffer == 0

    def test_add_expense_saves(self, server, repo):
        data = tool_data(run_tool(server, "add_expense", {
            "name": "internet", "amount": 999, "category": "Essential Expenses",
        }))
        assert data["essential_expenses"]["internet"] == 999
        assert repo.get_profile().essential_expenses["internet"] == 999

    def test_add_expense_same_name_same_category_updates(self, server, repo):
        tool_data(run_tool(server, "add_expense", {
            "name": "rent", "amount": 16000, "category": "fixed",
        }))
        assert repo.get_profile().fixed_expenses == {"rent": 16000}

    def test_add_event_saves(self, server, repo):
        data = tool_data(run_tool(server, "add_event", CAR_EVENT))
        assert [event["name"] for event in data["events"]] == ["Car EMI"]
        assert repo.get_scenario().events == [event_from_tool_args(CAR_EVENT)]

    def test_update_event_keeps_position(self, server, repo):
        run_tool(server, "add_event", CAR_EVENT)
        run_tool(server, "add_event", TRIP_EVENT)

        data = tool_data(run_tool(server, "update_event", {
            **CAR_EVENT, "updated_event_name": "Bike EMI", "amount": 3000,
        }))

        assert [event["name"] for event in data["events"]] == ["Bike EMI", "Trip"]
        assert repo.get_scenario().events[0].amount == 3000

    def test_remove_event(self, server, repo):
        run_tool(server, "add_event", CAR_EVENT)
        run_tool(server, "add_event", TRIP_EVENT)

        data = tool_data(run_tool(server, "remove_event", {"event_name": "car emi"}))

        assert data["message"] == "Removed event 'Car EMI'."
        assert [event["name"] for event in data["scenario"]["events"]] == ["Trip"]
        assert [event.name for event in repo.get_scenario().events] == ["Trip"]

    def test_read_only_tools_do_not_change_saved_data(self, server, repo):
        run_tool(server, "add_event", CAR_EVENT)
        profile_before = repo.get_profile()
        scenario_before = repo.get_scenario()

        tool_data(run_tool(server, "simulate_current_scenario", {"months": 6}))
        tool_data(run_tool(server, "simulate", {**TRIP_EVENT, "months": 6}))
        tool_data(run_tool(server, "compare", {
            "scenarios": [{"name": "With trip", "events": [TRIP_EVENT]}],
            "months": 6,
        }))
        tool_data(run_tool(server, "find_limit", {"months": 6, "events": [TRIP_EVENT]}))

        assert repo.get_profile() == profile_before
        assert repo.get_scenario() == scenario_before


# --------------------------------------------------
# 3. Financial calculations are unchanged
# --------------------------------------------------

def json_round_trip(value):
    return json.loads(json.dumps(value))


class TestCalculationsUnchanged:
    """Tool results must equal calling the engine directly."""

    @pytest.fixture
    def saved_plan(self, server):
        run_tool(server, "add_event", CAR_EVENT)
        return FinancialScenario(
            name="My Financial Plan", events=[event_from_tool_args(CAR_EVENT)]
        )

    def test_simulate_current_scenario(self, server, saved_plan):
        expected = simulate_scenario(alice_profile(), saved_plan, 12)
        data = tool_data(run_tool(server, "simulate_current_scenario", {"months": 12}))
        assert data == json_round_trip([asdict(result) for result in expected])

    def test_simulate(self, server, saved_plan):
        scenario = FinancialScenario(
            name="Hypothetical: Trip",
            events=saved_plan.events + [event_from_tool_args(TRIP_EVENT)],
        )
        expected = simulate_scenario(alice_profile(), scenario, 12)
        data = tool_data(run_tool(server, "simulate", {**TRIP_EVENT, "months": 12}))
        assert data == json_round_trip([asdict(result) for result in expected])

    def test_compare(self, server, saved_plan):
        # Note: the ScenarioInput schema allows only "name" and "events", so
        # the saved plan is always included (unchanged pre-Step C behaviour).
        trip = event_from_tool_args(TRIP_EVENT)
        expected = compare_multiple_scenarios(
            alice_profile(),
            [
                FinancialScenario(name="Plan only", events=list(saved_plan.events)),
                FinancialScenario(name="Plan + trip", events=saved_plan.events + [trip]),
            ],
            12,
        )
        data = tool_data(run_tool(server, "compare", {
            "scenarios": [
                {"name": "Plan only", "events": []},
                {"name": "Plan + trip", "events": [TRIP_EVENT]},
            ],
            "months": 12,
        }))
        assert data == json_round_trip(expected)

    def test_find_limit_safe(self, server, saved_plan):
        expected = find_max_affordable_commitment(alice_profile(), saved_plan, 24)
        data = tool_data(run_tool(server, "find_limit", {"months": 24}))

        assert expected is not None and expected > 0
        assert data["status"] == "safe"
        assert data["maximum_commitment"] == expected

    def test_find_limit_unsafe(self, server):
        data = tool_data(run_tool(server, "find_limit", {
            "months": 12,
            "events": [{**TRIP_EVENT, "amount": 500000}],
        }))
        assert data["status"] == "unsafe"
        assert data["maximum_commitment"] is None


# --------------------------------------------------
# 4. Alice and Bob stay separate
# --------------------------------------------------

class TestUserIsolation:
    @pytest.fixture
    def users(self):
        alice_repo, bob_repo = InMemoryRepository(), InMemoryRepository()
        alice_repo.replace_profile(alice_profile())
        bob_repo.replace_profile(bob_profile())
        bob_repo.add_event(event_from_tool_args(TRIP_EVENT))
        return (
            alice_repo, create_mcp_server(alice_repo),
            bob_repo, create_mcp_server(bob_repo),
        )

    def test_each_user_sees_only_their_own_profile(self, users):
        alice_repo, alice_server, bob_repo, bob_server = users
        assert tool_data(run_tool(alice_server, "get_profile")) == asdict(alice_profile())
        assert tool_data(run_tool(bob_server, "get_profile")) == asdict(bob_profile())

    def test_alice_changes_never_reach_bob(self, users):
        alice_repo, alice_server, bob_repo, bob_server = users
        bob_profile_before = bob_repo.get_profile()
        bob_scenario_before = bob_repo.get_scenario()

        run_tool(alice_server, "set_profile", {
            "monthly_salary": 1, "other_income": 1, "current_savings": 1,
        })
        run_tool(alice_server, "add_expense", {
            "name": "gym", "amount": 700, "category": "flexible",
        })
        run_tool(alice_server, "add_event", CAR_EVENT)
        run_tool(alice_server, "update_event", {**CAR_EVENT, "updated_event_name": "Van"})
        run_tool(alice_server, "remove_event", {"event_name": "Van"})

        assert bob_repo.get_profile() == bob_profile_before
        assert bob_repo.get_scenario() == bob_scenario_before
        assert tool_data(run_tool(bob_server, "get_profile")) == asdict(bob_profile())

    def test_alice_cannot_touch_bobs_event_by_name(self, users):
        alice_repo, alice_server, bob_repo, bob_server = users

        removed = run_tool(alice_server, "remove_event", {"event_name": "Trip"})
        updated = run_tool(alice_server, "update_event", {
            **TRIP_EVENT, "updated_event_name": "Hacked",
        })

        assert "not found" in error_text(removed)
        assert "not found" in error_text(updated)
        assert [event.name for event in bob_repo.get_scenario().events] == ["Trip"]

    def test_simulations_use_only_own_data(self, users):
        alice_repo, alice_server, bob_repo, bob_server = users
        expected = simulate_scenario(
            alice_profile(), FinancialScenario(name="My Financial Plan"), 6
        )
        data = tool_data(run_tool(alice_server, "simulate_current_scenario", {"months": 6}))
        assert data == json_round_trip([asdict(result) for result in expected])

    def test_servers_from_the_same_repository_share_data(self, repo):
        first, second = create_mcp_server(repo), create_mcp_server(repo)
        run_tool(first, "add_event", CAR_EVENT)
        data = tool_data(run_tool(second, "simulate_current_scenario", {"months": 1}))
        assert data  # second server sees the event saved through the first
        assert [event.name for event in repo.get_scenario().events] == ["Car EMI"]

    def test_each_call_builds_a_new_server(self, repo):
        assert create_mcp_server(repo) is not create_mcp_server(repo)


# --------------------------------------------------
# 5. Repository errors reach the model only as safe messages
# --------------------------------------------------

class FailingRepository(InMemoryRepository):
    """Raises the given error from every repository operation."""

    def __init__(self, error):
        super().__init__()
        self.error = error

    def _fail(self, *args, **kwargs):
        raise self.error

    get_profile = replace_profile = add_expense = _fail
    get_scenario = add_event = update_event = remove_event = _fail


# One valid call per tool.
VALID_CALLS = {
    "get_profile": {},
    "set_profile": {"monthly_salary": 1000, "other_income": 0, "current_savings": 0},
    "add_expense": {"name": "phone", "amount": 500, "category": "other"},
    "add_event": CAR_EVENT,
    "update_event": {**CAR_EVENT, "updated_event_name": "Car EMI"},
    "remove_event": {"event_name": "Car EMI"},
    "simulate_current_scenario": {"months": 3},
    "simulate": {**TRIP_EVENT, "months": 3},
    "compare": {"scenarios": [{"name": "A", "events": []}], "months": 3},
    "find_limit": {"months": 3},
}

SECRET_PARTS = [
    "eyJhbGciOiJIUzI1NiJ9.fake-token",
    "11111111-2222-3333-4444-555555555555",
    "select * from financial_profiles",
    "sb_secret_fake",
]


class TestSafeErrors:
    def test_valid_calls_cover_all_tools(self):
        assert set(VALID_CALLS) == set(EXPECTED_TOOLS)

    @pytest.mark.parametrize("tool_name", sorted(VALID_CALLS))
    @pytest.mark.parametrize("error_class", [
        RepositoryAuthError,
        RepositoryPermissionError,
        RepositoryUnavailableError,
        RepositoryError,
    ])
    def test_repository_error_gives_its_safe_message(self, tool_name, error_class):
        server = create_mcp_server(FailingRepository(error_class()))
        text = error_text(run_tool(server, tool_name, VALID_CALLS[tool_name]))
        assert error_class.default_message in text

    @pytest.mark.parametrize("tool_name", sorted(VALID_CALLS))
    def test_permission_error_is_not_reported_as_expired_session(self, tool_name):
        server = create_mcp_server(FailingRepository(RepositoryPermissionError()))
        text = error_text(run_tool(server, tool_name, VALID_CALLS[tool_name])).lower()
        assert "log in" not in text
        assert "session" not in text
        assert "not permitted" in text

    @pytest.mark.parametrize("tool_name", sorted(VALID_CALLS))
    def test_unexpected_error_leaks_nothing(self, tool_name):
        secret_error = RuntimeError(" | ".join(SECRET_PARTS))
        server = create_mcp_server(FailingRepository(secret_error))
        text = error_text(run_tool(server, tool_name, VALID_CALLS[tool_name]))

        assert text == f"Error executing tool {tool_name}"
        for part in SECRET_PARTS:
            assert part not in text


# --------------------------------------------------
# 6. Input validation still works, and failures change nothing
# --------------------------------------------------

class TestValidation:
    @pytest.mark.parametrize("tool_name, arguments, expected", [
        ("add_expense", {"name": "x", "amount": 5, "category": "healthcare"},
         "Invalid category"),
        ("add_expense", {"name": "x", "amount": -5, "category": "fixed"},
         "Expense amount cannot be negative."),
        ("add_expense", {"name": "Rent", "amount": 5, "category": "flexible"},
         "already exists"),
        ("add_expense", {"name": "   ", "amount": 5, "category": "fixed"},
         "cannot be empty"),
        ("set_profile", {"monthly_salary": -1, "other_income": 0, "current_savings": 0},
         "cannot be negative"),
        ("remove_event", {"event_name": "Missing"}, "was not found"),
        ("update_event", {**CAR_EVENT, "event_name": "Missing",
                          "updated_event_name": "New"}, "was not found"),
        ("add_event", {**TRIP_EVENT, "start_month": 0}, "Start month"),
        ("add_event", {"event_name": "Raise", "event_type": "income_percentage_change"},
         "requires a finite percentage"),
        ("simulate", {"event_name": "Cut", "event_type": "expense_percentage_change",
                      "percentage": -10}, "requires a target expense"),
    ])
    def test_invalid_input_gives_readable_error(self, server, repo, tool_name, arguments, expected):
        profile_before = repo.get_profile()
        scenario_before = repo.get_scenario()

        text = error_text(run_tool(server, tool_name, arguments))

        assert text.startswith(f"Error executing tool {tool_name}: ")
        assert expected in text
        assert repo.get_profile() == profile_before
        assert repo.get_scenario() == scenario_before

    def test_duplicate_event_is_refused(self, server, repo):
        run_tool(server, "add_event", CAR_EVENT)
        text = error_text(run_tool(server, "add_event", {**CAR_EVENT, "event_name": "car emi"}))
        assert "already exists" in text
        assert len(repo.get_scenario().events) == 1

    def test_wrong_argument_type_is_still_rejected_by_schema(self, server):
        result = run_tool(server, "add_expense", {"name": "x", "amount": "lots", "category": "fixed"})
        assert result.is_error


# --------------------------------------------------
# 7. No shared state in the module (temporary default removed in Step F)
# --------------------------------------------------

class TestNoSharedState:
    def test_module_has_no_old_global_state(self):
        assert not hasattr(mcp_server, "profile")
        assert not hasattr(mcp_server, "current_scenario")

    def test_temporary_default_server_is_gone(self):
        assert not hasattr(mcp_server, "default_repository")
        assert not hasattr(mcp_server, "mcp")

    def test_module_holds_no_repository_or_server(self):
        from mcp.server import MCPServer
        from repository import FinancialRepository

        for name, value in vars(mcp_server).items():
            assert not isinstance(value, (FinancialRepository, MCPServer)), name
