
import asyncio
import json
import sys
from pathlib import Path
from dataclasses import asdict

# Make the engine folder available for imports.
ENGINE_PATH = Path(__file__).resolve().parent / "src" / "engine"
sys.path.insert(0, str(ENGINE_PATH))

import llm_agent as agent
from models import FinancialProfile
from repository import InMemoryRepository


PROJECT_ROOT = Path(__file__).resolve().parent
DATASET_PATH = PROJECT_ROOT / "tests" / "evaluation_cases_30.json"
TRACE_PATH = PROJECT_ROOT / "evaluation_traces.jsonl"


def sample_profile():
    """The fictional sample profile every evaluation case starts from."""
    return FinancialProfile(
        monthly_salary=80000,
        other_income=5000,
        current_savings=150000,
        fixed_expenses={
            "rent": 20000,
            "loan_emi": 15000,
            "insurance": 3000,
        },
        essential_expenses={
            "groceries": 8000,
            "transport": 4000,
            "utilities": 3000,
        },
        flexible_expenses={
            "shopping": 3000,
            "dining": 4000,
            "entertainment": 2000,
        },
        monthly_savings_goal=15000,
        minimum_buffer=30000,
    )


async def capture_evaluations():
    cases = json.loads(
        DATASET_PATH.read_text(encoding="utf-8")
    )

    all_traces = []

    # Keep the original MCP Client class.
    real_client_class = agent.Client

    for case in cases:
        print(f"\nRunning: {case['case_id']}")

        recorded_tool_calls = []

        # Each case gets its own fresh repository: the sample profile and
        # an empty plan. No case can affect another.
        repository = InMemoryRepository()
        repository.replace_profile(sample_profile())

        # Save the starting financial state.
        profile_before = repository.get_profile()
        scenario_before = repository.get_scenario()

        #Its purpose is to act like your original MCP client, but with one extra ability:
        #It records the tool calls made by the agent.
        
        class RecordingClient:
            def __init__(self, mcp_server):
                self.inner = real_client_class(mcp_server)

            async def __aenter__(self):
                self.client = await self.inner.__aenter__()
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return await self.inner.__aexit__(
                    exc_type, exc, tb
                )

            async def list_tools(self):
                return await self.client.list_tools()

            async def call_tool(self, name, arguments):
                recorded_tool_calls.append({
                    "name": name,
                    "arguments": arguments,
                })

                return await self.client.call_tool(
                    name,
                    arguments=arguments,
                )

        # Temporarily use the recording MCP client.
        agent.Client = RecordingClient

        try:
            # Start a fresh conversation for this case.
            answer, response_id = await agent.chat(
                case["prompt"],
                repository,
                previous_response_id=None,
            )

            # Check whether financial state changed.
            profile_after = repository.get_profile()
            scenario_after = repository.get_scenario()

            state_changed = (
                asdict(profile_before) != asdict(profile_after)
                or asdict(scenario_before) != asdict(scenario_after)
            )

            # A clarification should be a question without a tool call.
            clarification_asked = (
                case.get("must_clarify", False)
                and not recorded_tool_calls
                and "?" in answer
            )

            trace = {
                "case_id": case["case_id"],
                "tool_calls": recorded_tool_calls,
                "clarification_asked": clarification_asked,
                "state_changed": state_changed,
            }

            all_traces.append(trace)

            print("Tools called:", [
                call["name"] for call in recorded_tool_calls
            ])
            print("Clarification detected:", clarification_asked)
            print("State changed:", state_changed)
            print("Agent answer:", answer)

        finally:
            # Restore the original MCP Client class.
            agent.Client = real_client_class

    # Save one JSON object per line.
    TRACE_PATH.write_text(
        "\n".join(
            json.dumps(trace, ensure_ascii=False)
            for trace in all_traces
        ),
        encoding="utf-8",
    )

    print(f"\nSaved {len(all_traces)} traces to:")
    print(TRACE_PATH)


if __name__ == "__main__":
    asyncio.run(capture_evaluations())
