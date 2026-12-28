
import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


# Make the engine folder available for imports.
ENGINE_PATH = Path(__file__).resolve().parents[1] / "src" / "engine"
sys.path.insert(0, str(ENGINE_PATH))

# Use a dummy key because this test will not call OpenAI.
os.environ.setdefault("OPENAI_API_KEY", "test-key-not-used")

import llm_agent as agent
from repository import InMemoryRepository


@pytest.mark.parametrize("tool_name", ["add_expense"])
def test_chat_dispatches_tool_and_returns_result(tool_name, monkeypatch):
    # Fake MCP tool information.
    fake_tool = SimpleNamespace(
        name=tool_name,
        description="Add a monthly expense",
        input_schema={},
    )

    # Fake MCP client.
    class FakeMCPClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            pass

        async def list_tools(self):
            return SimpleNamespace(tools=[fake_tool])

        async def call_tool(self, name, arguments):
            self.called_tool = name
            self.called_arguments = arguments

            return SimpleNamespace(
                content=[SimpleNamespace(text="Expense added successfully")],
                is_error=False,
                structuredContent={},
            )

    fake_mcp_client = FakeMCPClient()

    # Replace the real MCP connection with our fake client.
    monkeypatch.setattr(
        agent,
        "Client",
        lambda server: fake_mcp_client,
    )

    # Simulate the LLM requesting an MCP tool.
    fake_function_call = SimpleNamespace(
        type="function_call",
        name=tool_name,
        arguments=json.dumps({
            "name": "gym",
            "amount": 5000,
            "category": "flexible",
        }),
        call_id="call_123",
    )

    first_response = SimpleNamespace(
        output=[fake_function_call],
        id="response_1",
    )

    # Simulate the LLM's final answer after receiving the tool result.
    second_response = SimpleNamespace(
        output=[],
        output_text="Your gym expense was added.",
        id="response_2",
    )

    fake_responses = [first_response, second_response]
    captured_requests = []

    def fake_create_openai_response(
        openai_client,
        request_id,
        **kwargs,
    ):
        captured_requests.append(kwargs)
        return fake_responses.pop(0)

    # Replace the real OpenAI API call with our simulated responses.
    monkeypatch.setattr(
        agent,
        "create_openai_response",
        fake_create_openai_response,
    )

    # Run the actual chat() function.
    answer, response_id = asyncio.run(
        agent.chat("Add a ₹5,000 gym expense", InMemoryRepository())
    )

    # Check that the agent called the correct MCP tool.
    assert fake_mcp_client.called_tool == "add_expense"

    # Check that the arguments were passed correctly.
    assert fake_mcp_client.called_arguments == {
        "name": "gym",
        "amount": 5000,
        "category": "flexible",
    }

    # Check that the MCP result was sent back to the LLM.
    tool_output = captured_requests[1]["input"][0]

    assert tool_output["type"] == "function_call_output"
    assert tool_output["call_id"] == "call_123"
    assert tool_output["output"] == "Expense added successfully"

    # Check the final answer returned by chat().
    assert answer == "Your gym expense was added."
    assert response_id == "response_2"


def test_chat_returns_clarification_without_calling_tool(monkeypatch):
    # Create a fake MCP tool.
    fake_tool = SimpleNamespace(
        name="add_expense",
        description="Add a monthly expense",
        input_schema={},
    )

    class FakeMCPClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            pass

        async def list_tools(self):
            return SimpleNamespace(tools=[fake_tool])

        async def call_tool(self, name, arguments):
            pytest.fail("MCP tool should not be called for clarification")

    fake_mcp_client = FakeMCPClient()

    # Replace the real MCP client with our fake client.
    monkeypatch.setattr(
        agent,
        "Client",
        lambda server: fake_mcp_client,
    )

    # Simulate the LLM asking the user a question.
    fake_response = SimpleNamespace(
        output=[],
        output_text="Which expense category should I use?",
        id="response_clarification",
    )

    def fake_create_openai_response(
        openai_client,
        request_id,
        **kwargs,
    ):
        return fake_response

    # Replace the real OpenAI response function.
    monkeypatch.setattr(
        agent,
        "create_openai_response",
        fake_create_openai_response,
    )

    answer, response_id = asyncio.run(
        agent.chat(
            "Add an expense but don't specify the category",
            InMemoryRepository(),
        )
    )

    # Verify that the clarification is returned.
    assert answer == "Which expense category should I use?"
    assert response_id == "response_clarification"

# --------------------------------------------------
# Step D: chat() uses the repository it is given
# --------------------------------------------------
# These use the REAL MCP server and client; only OpenAI is faked.
# All financial values are fictional.

from dataclasses import asdict  # noqa: E402

from models import FinancialProfile  # noqa: E402


def make_repository(salary, rent):
    repository = InMemoryRepository()
    repository.replace_profile(FinancialProfile(
        monthly_salary=salary,
        other_income=0,
        current_savings=50000,
        fixed_expenses={"rent": rent},
    ))
    return repository


def fake_model_calls_tool(monkeypatch, tool_name, arguments):
    """Fake OpenAI: request one tool call, then answer.

    Returns the list of requests sent to the fake OpenAI.
    """
    responses = [
        SimpleNamespace(
            output=[SimpleNamespace(
                type="function_call",
                name=tool_name,
                arguments=json.dumps(arguments),
                call_id="call_1",
            )],
            id="response_1",
        ),
        SimpleNamespace(output=[], output_text="Done.", id="response_2"),
    ]
    captured_requests = []

    def fake_create_openai_response(openai_client, request_id, **kwargs):
        captured_requests.append(kwargs)
        return responses.pop(0)

    monkeypatch.setattr(agent, "create_openai_response", fake_create_openai_response)
    return captured_requests


def tool_output(captured_requests):
    """The tool result chat() sent back to the model."""
    return captured_requests[1]["input"][0]["output"]


def test_chat_requires_a_repository():
    with pytest.raises(TypeError):
        asyncio.run(agent.chat("Show my profile"))


def test_tools_read_the_given_users_profile(monkeypatch):
    alice = make_repository(salary=61000, rent=17000)
    bob = make_repository(salary=43000, rent=9000)

    alice_requests = fake_model_calls_tool(monkeypatch, "get_profile", {})
    asyncio.run(agent.chat("Show my profile", alice))

    bob_requests = fake_model_calls_tool(monkeypatch, "get_profile", {})
    asyncio.run(agent.chat("Show my profile", bob))

    assert json.loads(tool_output(alice_requests)) == asdict(alice.get_profile())
    assert json.loads(tool_output(bob_requests)) == asdict(bob.get_profile())
    assert "61000" in tool_output(alice_requests)
    assert "61000" not in tool_output(bob_requests)


def test_tool_changes_only_the_given_users_data(monkeypatch):
    alice = make_repository(salary=61000, rent=17000)
    bob = make_repository(salary=43000, rent=9000)
    bob_profile_before = bob.get_profile()
    bob_scenario_before = bob.get_scenario()

    fake_model_calls_tool(monkeypatch, "add_expense", {
        "name": "gym", "amount": 1200, "category": "flexible",
    })
    answer, response_id = asyncio.run(agent.chat("Add a gym expense", alice))

    assert (answer, response_id) == ("Done.", "response_2")
    assert alice.get_profile().flexible_expenses == {"gym": 1200}
    assert bob.get_profile() == bob_profile_before
    assert bob.get_scenario() == bob_scenario_before


def test_tools_sent_to_openai_have_no_user_id(monkeypatch):
    captured_requests = fake_model_calls_tool(monkeypatch, "get_profile", {})
    asyncio.run(agent.chat("Show my profile", InMemoryRepository()))

    tools = captured_requests[0]["tools"]
    assert len(tools) == 10
    tools_text = json.dumps(tools).lower()
    assert "user_id" not in tools_text
    assert "userid" not in tools_text


def test_chat_does_not_store_the_conversation_id(monkeypatch):
    # Option A: the caller (Streamlit / FastAPI) keeps the conversation ID.
    repository = InMemoryRepository()
    fake_model_calls_tool(monkeypatch, "get_profile", {})

    answer, response_id = asyncio.run(
        agent.chat("Show my profile", repository, "previous_1")
    )

    assert response_id == "response_2"
    assert repository.get_previous_response_id() is None


# -------------------------------
# Response language (OpenAI is fake: this checks the instructions we send,
# not how the real model writes)
# -------------------------------

def test_hinglish_rules_are_sent_with_every_openai_call(monkeypatch):
    requests = fake_model_calls_tool(monkeypatch, "get_profile", {})
    asyncio.run(
        agent.chat("मेरी income कितनी है?", InMemoryRepository(), "previous_1", "Hinglish")
    )

    assert len(requests) == 2  # the question, then the tool result
    for request in requests:
        # The financial rules are all still there, with Hinglish added after.
        assert request["instructions"] == agent.INSTRUCTIONS + agent.HINGLISH_INSTRUCTIONS
    assert "Devanagari" in agent.HINGLISH_INSTRUCTIONS
    assert "Latin script" in agent.HINGLISH_INSTRUCTIONS


@pytest.mark.parametrize(
    "language", [None, "English", "Hindi", "Marathi", "Gujarati", "Odia", "Kannada"]
)
def test_other_languages_send_the_same_requests_as_before(monkeypatch, language):
    requests = fake_model_calls_tool(monkeypatch, "get_profile", {})
    asyncio.run(agent.chat("Hi", InMemoryRepository(), "previous_1", language))

    assert len(requests) == 2
    for request in requests:
        assert request["instructions"] == agent.INSTRUCTIONS
        assert "language" not in request
