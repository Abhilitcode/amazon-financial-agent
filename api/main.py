
import sys
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field


# --------------------------------------------------
# 1. Configure logging
# --------------------------------------------------

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# The httpx library logs every request URL at INFO level. Database URLs
# contain the user's ID (user_id=eq.<id>), so only its warnings are kept.
logging.getLogger("httpx").setLevel(logging.WARNING)


# --------------------------------------------------
# 2. Make the existing financial engine importable
# --------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENGINE_PATH = PROJECT_ROOT / "src" / "engine"

sys.path.insert(0, str(ENGINE_PATH))

from llm_agent import chat as agent_chat
from supabase_repository import (
    RepositoryAuthError,
    RepositoryPermissionError,
    RepositoryUnavailableError,
    SupabaseRepository,
)

from api.auth import VerifiedUser, get_verified_user


# Tests replace this with a fake. The application never changes it.
repository_factory: Callable[..., Any] = SupabaseRepository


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
    # extra="forbid": unknown fields (for example the old
    # previous_response_id, or a user_id) are rejected with 422.
    # The conversation and the user are chosen by the server.
    model_config = ConfigDict(extra="forbid")

    message: str = Field(..., min_length=1)
    # True: ignore the saved conversation and start a new one.
    new_conversation: bool = Field(default=False, strict=True)


class ChatResponse(BaseModel):
    answer: str
    response_id: str | None = None


MSG_CHAT_FAILED = "Something went wrong while processing your message."


# --------------------------------------------------
# 5. Health-check endpoint (public)
# --------------------------------------------------

@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "message": "Financial Agent API is running"
    }


# --------------------------------------------------
# 6. Chat endpoint (signed-in users only)
# --------------------------------------------------

@app.post("/chat", response_model=ChatResponse)
async def send_chat_message(
    request: ChatRequest,
    user: VerifiedUser = Depends(get_verified_user),
):
    # `user` exists only if Supabase verified the bearer token; otherwise
    # get_verified_user already answered 401/503/500 and we never get here.

    try:
        # One repository per request, for the verified user only, using
        # that user's own token (so Row Level Security applies).
        # `with` closes it on success AND on failure.
        with repository_factory(
            user.config, user.access_token, user.user_id
        ) as repository:

            if request.new_conversation:
                previous_response_id = None
            else:
                previous_response_id = repository.get_previous_response_id()

            answer, response_id = await agent_chat(
                request.message,
                repository,
                previous_response_id,
            )

            # Saved only after the agent answered successfully. If the chat
            # fails, the previously saved conversation ID is kept.
            repository.set_previous_response_id(response_id)

    except RepositoryAuthError as error:
        logger.info("chat refused: database rejected the session")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(error),
            headers={"WWW-Authenticate": "Bearer"},
        ) from None

    except RepositoryPermissionError as error:
        logger.warning("chat refused: database permission denied")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(error),
        ) from None

    except RepositoryUnavailableError as error:
        logger.warning("chat failed: database unavailable")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from None

    except Exception as error:
        # Only the error type is logged: never tokens, user IDs or messages.
        logger.error(
            "Financial Agent API chat request failed (%s)",
            type(error).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=MSG_CHAT_FAILED,
        ) from None

    return ChatResponse(
        answer=answer,
        response_id=response_id
    )
