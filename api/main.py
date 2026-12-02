
import sys
import logging
from pathlib import Path

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field


# --------------------------------------------------
# 1. Configure logging
# --------------------------------------------------

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# --------------------------------------------------
# 2. Make the existing financial engine importable
# --------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENGINE_PATH = PROJECT_ROOT / "src" / "engine"

sys.path.insert(0, str(ENGINE_PATH))

from llm_agent import chat as agent_chat


# --------------------------------------------------
# 3. Create FastAPI application
# --------------------------------------------------

app = FastAPI(
    title="Amazon Financial Agent API",
    description="REST API for the AI-powered financial assistant",
    version="1.0.0"
)


# --------------------------------------------------
# 4. Define request and response models
# --------------------------------------------------

class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1)
    previous_response_id: str | None = None


class ChatResponse(BaseModel):
    answer: str
    response_id: str | None = None


# --------------------------------------------------
# 5. Health-check endpoint
# --------------------------------------------------

@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "message": "Financial Agent API is running"
    }


# --------------------------------------------------
# 6. Chat endpoint with error handling
# --------------------------------------------------

@app.post("/chat", response_model=ChatResponse)
async def send_chat_message(request: ChatRequest):

    try:
        answer, response_id = await agent_chat(
            request.message,
            request.previous_response_id
        )

        return ChatResponse(
            answer=answer,
            response_id=response_id
        )

    except Exception:
        logger.exception("Financial Agent API chat request failed")

        raise HTTPException(
            status_code=500,
            detail="Something went wrong while processing your message."
        )
