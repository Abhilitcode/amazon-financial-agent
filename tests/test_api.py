
from fastapi.testclient import TestClient

from api.main import app

# creates a testing client connected to our FastAPI application.
client = TestClient(app)


# Test 1: Health-check endpoint
def test_health_check():

    response = client.get("/health")

    assert response.status_code == 200

    assert response.json() == {
        "status": "healthy",
        "message": "Financial Agent API is running"
    }


# Test 2: Successful chat request
def test_chat_success(monkeypatch):

    async def mock_agent_chat(message, previous_response_id=None):
        return "Your financial profile is healthy.", "resp_test123"

    # "api.main.agent_chat" identifies the real function we want to replace.
    # mock_agent_chat is the replacement function.
    monkeypatch.setattr("api.main.agent_chat", mock_agent_chat)

    response = client.post(
        "/chat",
        json={
            "message": "Show my financial profile",
            "previous_response_id": None
        }
    )

    assert response.status_code == 200

    assert response.json() == {
        "answer": "Your financial profile is healthy.",
        "response_id": "resp_test123"
    }


# Test 3: Invalid request
def test_chat_invalid_request():

    response = client.post(
        "/chat",
        json={
            "message": "",
            "previous_response_id": None
        }
    )

    assert response.status_code == 422


# Test 4: Financial agent failure
def test_chat_agent_failure(monkeypatch):

    async def mock_agent_chat(message, previous_response_id=None):
        raise RuntimeError("Simulated agent failure")

    monkeypatch.setattr("api.main.agent_chat", mock_agent_chat)

    response = client.post(
        "/chat",
        json={
            "message": "Show my financial profile",
            "previous_response_id": None
        }
    )

    assert response.status_code == 500

    assert response.json() == {
        "detail": "Something went wrong while processing your message."
    }
