
import sys
from pathlib import Path

from fastapi import FastAPI
from pydantic import BaseModel, Field


# --------------------------------------------------
# 1. Make the existing financial engine importable
# --------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENGINE_PATH = PROJECT_ROOT / "src" / "engine"

sys.path.insert(0, str(ENGINE_PATH))

#Existing AI logic
from llm_agent import chat as agent_chat


# --------------------------------------------------
# 2. Create FastAPI application
# --------------------------------------------------

app = FastAPI(
    title="Amazon Financial Agent API",
    description="REST API for the AI-powered financial assistant",
    version="1.0.0"
)


# --------------------------------------------------
# 3. Define request and response models
# --------------------------------------------------

#intoduction to data validation
class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1)
    previous_response_id: str | None = None


class ChatResponse(BaseModel):
    answer: str
    response_id: str | None = None


# --------------------------------------------------
# 4. Health-check endpoint
# --------------------------------------------------

@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "message": "Financial Agent API is running"
    }


# --------------------------------------------------
# 5. Chat endpoint
# --------------------------------------------------

@app.post("/chat", response_model=ChatResponse)
async def send_chat_message(request: ChatRequest):

    answer, response_id = await agent_chat(
        request.message,
        request.previous_response_id
    )

    return ChatResponse(
        answer=answer,
        response_id=response_id
    )
