"""The MCP server: the 10 financial tools the AI assistant can call.

There is NO shared financial data in this file. Each call to
create_mcp_server(repository) builds a new server whose tools load and
save data only through the one repository they were given. The backend
creates that repository for the signed-in user, so:

    * no tool takes a user_id parameter;
    * the AI model never chooses whose data a tool uses.
"""

from contextlib import contextmanager
from dataclasses import asdict

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from models import FinancialProfile
from models import FinancialEvent, FinancialScenario
from simulation import simulate_scenario
from comparison import compare_multiple_scenarios
from find_limit import find_max_affordable_commitment
from repository import FinancialRepository
from supabase_repository import RepositoryError
from typing import Literal

from typing import TypedDict


class ScenarioInput(TypedDict):
    name: str
    events: list[dict]

EventType = Literal[
    "recurring_expense",
    "one_time_expense",
    "income_change",
    "income_percentage_change",
    "expense_percentage_change",
]


@contextmanager
def _safe_tool_errors():
    """Give the AI model a safe, readable message when a tool fails.

    * ValueError: invalid input (bad category, duplicate event name...),
      raised by our own models and repository.
    * RepositoryError and its subclasses: loading or saving failed
      (session expired, permission refused, database unreachable...).
      Each has its own safe message; a permission error is never
      reported as an expired session.

    These messages never contain tokens, user IDs or database details.
    MCP shows the text of a ToolError to the model. `from None` drops the
    original error so nothing else is attached.

    Any other exception is a real bug. MCP then shows only
    "Error executing tool <name>", so no internal detail leaks.
    """
    try:
        yield
    except (ValueError, RepositoryError) as exc:
        raise ToolError(str(exc)) from None


def create_mcp_server(repository: FinancialRepository) -> MCPServer:
    """Build an MCP server whose tools use ONE user's repository."""

    mcp = MCPServer("Amazon Financial Agent")

    @mcp.tool()
    def get_profile() -> dict:
        """Return the current financial profile."""
        with _safe_tool_errors():
            return asdict(repository.get_profile())

    @mcp.tool()
    def set_profile(
        monthly_salary: float,
        other_income: float,
        current_savings: float,
        fixed_expenses: dict[str, float] | None = None,
        essential_expenses: dict[str, float] | None = None,
        flexible_expenses: dict[str, float] | None = None,
        other_expenses: dict[str, float] | None = None,
        monthly_savings_goal: float = 0,
        minimum_buffer: float = 0,
    ) -> dict:
        """Replace the current financial profile with a user's own profile."""
        with _safe_tool_errors():
            profile = FinancialProfile(
                monthly_salary=monthly_salary,
                other_income=other_income,
                current_savings=current_savings,
                fixed_expenses=fixed_expenses or {},
                essential_expenses=essential_expenses or {},
                flexible_expenses=flexible_expenses or {},
                other_expenses=other_expenses or {},
                monthly_savings_goal=monthly_savings_goal,
                minimum_buffer=minimum_buffer,
            )

            return asdict(repository.replace_profile(profile))

    @mcp.tool()
    def add_expense(name: str, amount: float, category: str) -> dict:
        """Add a monthly expense to the requested expense category."""
        with _safe_tool_errors():
            if amount < 0:
                raise ValueError("Expense amount cannot be negative.")

            # The repository checks the category (same spellings as before)
            # and the name, then saves the expense.
            return asdict(repository.add_expense(name, amount, category))

    @mcp.tool()
    def add_event(
        event_name: str,
        event_type: EventType,
        amount: float = 0,
        start_month: int = 1,
        duration_months: int | None = None,
        percentage: float | None = None,
        target_expense: str | None = None,
    ) -> dict:
        """Add a financial event to the current scenario."""
        with _safe_tool_errors():
            event = FinancialEvent(
                name=event_name,
                event_type=event_type,
                amount=amount,
                start_month=start_month,
                duration_months=duration_months,
                percentage=percentage,
                target_expense=target_expense,
            )

            return asdict(repository.add_event(event))

    @mcp.tool()
    def update_event(
        event_name: str,
        updated_event_name: str,
        event_type: EventType,
        amount: float = 0,
        start_month: int = 1,
        duration_months: int | None = None,
        percentage: float | None = None,
        target_expense: str | None = None,
    ) -> dict:
        """Update an existing event in the current scenario."""
        with _safe_tool_errors():
            updated_event = FinancialEvent(
                name=updated_event_name,
                event_type=event_type,
                amount=amount,
                start_month=start_month,
                duration_months=duration_months,
                percentage=percentage,
                target_expense=target_expense,
            )

            return asdict(repository.update_event(event_name, updated_event))

    @mcp.tool()
    def remove_event(event_name: str) -> dict:
        """Remove an event from the current scenario."""
        with _safe_tool_errors():
            removed_event = repository.remove_event(event_name)

            return {
                "message": f"Removed event '{removed_event.name}'.",
                "scenario": asdict(repository.get_scenario()),
            }

    @mcp.tool()
    def simulate_current_scenario(months: int = 24) -> list[dict]:
        """Simulate all events in the current financial plan."""
        with _safe_tool_errors():
            profile = repository.get_profile()
            current_scenario = repository.get_scenario()

            results = simulate_scenario(
                profile,
                current_scenario,
                months,
            )

            return [asdict(result) for result in results]

    @mcp.tool()
    def simulate(
        event_name: str,
        event_type: EventType,
        amount: float = 0,
        start_month: int = 1,
        duration_months: int | None = None,
        percentage: float | None = None,
        target_expense: str | None = None,
        months: int = 24,
    ) -> list[dict]:
        """Simulate a hypothetical event on top of the saved plan."""
        with _safe_tool_errors():
            profile = repository.get_profile()
            current_scenario = repository.get_scenario()

            # Copy existing saved events; do not modify the original plan.
            events = [
                FinancialEvent(**asdict(event))
                for event in current_scenario.events
            ]

            # Add the hypothetical event to the copy.
            hypothetical_event = FinancialEvent(
                name=event_name,
                event_type=event_type,
                amount=amount,
                start_month=start_month,
                duration_months=duration_months,
                percentage=percentage,
                target_expense=target_expense,
            )

            events.append(hypothetical_event)

            scenario = FinancialScenario(
                name="Hypothetical: " + event_name,
                events=events,
            )

            results = simulate_scenario(profile, scenario, months)

            return [asdict(result) for result in results]

    @mcp.tool()
    def compare(
        scenarios: list[ScenarioInput],
        months: int = 24,
    ) -> dict:
        """Compare scenarios, optionally based on the current saved plan."""
        with _safe_tool_errors():
            profile = repository.get_profile()
            current_scenario = repository.get_scenario()

            scenario_objects = []

            for scenario_data in scenarios:
                # Copy saved events only; never modify the original plan.
                include_current_plan = scenario_data.get(
                    "include_current_plan", True
                )

                events = (
                    [
                        FinancialEvent(**asdict(event))
                        for event in current_scenario.events
                    ]
                    if include_current_plan
                    else []
                )

                # Add hypothetical events to this scenario's copy.
                for event_data in scenario_data.get("events", []):
                    event_data = dict(event_data)

                    if "event_name" in event_data and "name" not in event_data:
                        event_data["name"] = event_data.pop("event_name")
                    else:
                        event_data.pop("event_name", None)

                    events.append(FinancialEvent(**event_data))

                scenario = FinancialScenario(
                    name=scenario_data.get(
                        "name",
                        scenario_data.get("scenario_name", "Unnamed Scenario"),
                    ),
                    events= events,
                )

                scenario_objects.append(scenario)

            return compare_multiple_scenarios(
                profile,
                scenario_objects,
                months,
            )

    @mcp.tool()
    def find_limit(
        months: int = 24,
        events: list[dict] | None = None,
    ) -> dict:
        """Find the largest additional monthly commitment that maintains
        the minimum savings buffer and meets the monthly savings goal."""
        with _safe_tool_errors():
            profile = repository.get_profile()
            current_scenario = repository.get_scenario()

            event_objects = []

            for event_data in (events or []):
                event_data = dict(event_data)

                # Accept either "name" or "event_name" from the AI
                if "event_name" in event_data and "name" not in event_data:
                    event_data["name"] = event_data.pop("event_name")
                else:
                    event_data.pop("event_name", None)

                event = FinancialEvent(**event_data)
                event_objects.append(event)

            # Copy the saved plan's events without modifying the original.
            saved_events = [
                FinancialEvent(**asdict(event))
                for event in current_scenario.events
            ]

            # Include any additional hypothetical events supplied to the tool.
            base_scenario = FinancialScenario(
                name="Existing financial commitments",
                events=saved_events + event_objects,
            )

            amount = find_max_affordable_commitment(
                profile,
                base_scenario,
                months,
            )


            if amount is None:
                # Simulate the existing plan without adding a new commitment.
                baseline_results = simulate_scenario(
                    profile,
                    base_scenario,
                    months,
                )

                # Check whether the minimum savings buffer was breached.
                buffer_breached = any(
                    not result.buffer_safe
                    for result in baseline_results
                )

                # Check whether the monthly savings goal was missed.
                savings_goal_missed = any(
                    not result.savings_goal_met
                    for result in baseline_results
                )

                # Identify the exact reason the existing plan is unsafe.
                if buffer_breached and savings_goal_missed:
                    message = (
                        "Your existing financial plan breaches the minimum "
                        "savings buffer and misses the monthly savings goal."
                    )

                elif buffer_breached:
                    message = (
                        "Your existing financial plan breaches the minimum "
                        "savings buffer."
                    )

                else:
                    message = (
                        "Your existing financial plan misses the monthly "
                        "savings goal."
                    )

                return {
                    "status": "unsafe",
                    "message": message,
                    "maximum_commitment": None,
                }


            # Return the calculated result when the existing plan is safe.
            if amount == 0:
                message = (
                    f"Your existing financial plan is safe for {months} months, "
                    "but there is no additional monthly commitment available "
                    "while meeting both safety conditions."
                )
            else:
                message = (
                    f"You can afford an additional monthly commitment of "
                    f"{amount} for {months} months while maintaining your "
                    "minimum savings buffer and meeting your monthly savings goal."
                )

            return {
                "status": "safe",
                "message": message,
                "maximum_commitment": amount,
            }

    return mcp
