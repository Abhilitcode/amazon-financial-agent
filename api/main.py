
import asyncio
import io
import sys
import logging
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, field_validator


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
from models import FinancialProfile
from speech import VOICE_LANGUAGES, synthesize_speech, transcribe_audio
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
    # The language selected on the page. Optional: older clients omit it.
    language: str | None = None

    @field_validator("language")
    @classmethod
    def language_must_be_known(cls, value: str | None) -> str | None:
        if value is not None and value not in VOICE_LANGUAGES:
            raise ValueError("Unknown language.")
        return value


class ChatResponse(BaseModel):
    answer: str
    response_id: str | None = None


class ProfileData(BaseModel):
    """The same fields as FinancialProfile. The repository checks the values."""

    model_config = ConfigDict(extra="forbid")

    monthly_salary: float
    other_income: float
    current_savings: float
    fixed_expenses: dict[str, float]
    essential_expenses: dict[str, float]
    flexible_expenses: dict[str, float]
    other_expenses: dict[str, float]
    monthly_savings_goal: float
    minimum_buffer: float

    def to_profile(self) -> FinancialProfile:
        return FinancialProfile(**self.model_dump())


class SaveProfileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile: ProfileData
    # The saved profile the form was loaded from. If the database now holds
    # something else (the assistant changed it), nothing is overwritten.
    loaded_profile: ProfileData


class SpeakRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    language: str


MSG_CHAT_FAILED = "Something went wrong while processing your message."
MSG_PROFILE_FAILED = "Something went wrong with your financial profile. Please try again."
MSG_PROFILE_CHANGED = (
    "Nothing was saved: your saved profile changed after this page was loaded."
)
MSG_SPEECH_FAILED = "Voice is unavailable right now. You can still type and read."
MSG_AUDIO_TOO_LARGE = "Recording is too large. Please record a shorter message."

MAX_AUDIO_BYTES = 5 * 1024 * 1024  # 5 MB, the same limit as the Streamlit page


@contextmanager
def safe_errors(action: str, failed_message: str):
    """Turn errors into HTTP answers that never contain internal details."""
    try:
        yield

    except HTTPException:
        raise

    except RepositoryAuthError as error:
        logger.info("%s refused: database rejected the session", action)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(error),
            headers={"WWW-Authenticate": "Bearer"},
        ) from None

    except RepositoryPermissionError as error:
        logger.warning("%s refused: database permission denied", action)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(error),
        ) from None

    except RepositoryUnavailableError as error:
        logger.warning("%s failed: database unavailable", action)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from None

    except Exception as error:
        # Only the error type is logged: never tokens, user IDs or messages.
        logger.error(
            "Financial Agent API %s request failed (%s)",
            action,
            type(error).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=failed_message,
        ) from None


def invalid_input(error: ValueError) -> HTTPException:
    """422 with the message our own code wrote for the user."""
    return HTTPException(status_code=422, detail=str(error))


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

# A plain `def`: FastAPI runs it in a worker thread. The agent waits for
# OpenAI in a blocking way, so an `async def` here would freeze the API for
# every other user until the answer arrives.
@app.post("/chat", response_model=ChatResponse)
def send_chat_message(
    request: ChatRequest,
    user: VerifiedUser = Depends(get_verified_user),
):
    # `user` exists only if Supabase verified the bearer token; otherwise
    # get_verified_user already answered 401/503/500 and we never get here.

    with safe_errors("chat", MSG_CHAT_FAILED):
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

            answer, response_id = asyncio.run(
                agent_chat(
                    request.message,
                    repository,
                    previous_response_id,
                    request.language,
                )
            )

            # Saved only after the agent answered successfully. If the chat
            # fails, the previously saved conversation ID is kept.
            repository.set_previous_response_id(response_id)

    return ChatResponse(
        answer=answer,
        response_id=response_id
    )


# --------------------------------------------------
# 7. Financial profile (signed-in users only)
# --------------------------------------------------

@app.get("/profile", response_model=ProfileData)
def read_profile(user: VerifiedUser = Depends(get_verified_user)):
    with safe_errors("profile", MSG_PROFILE_FAILED):
        with repository_factory(
            user.config, user.access_token, user.user_id
        ) as repository:
            return asdict(repository.get_profile())


@app.put("/profile", response_model=ProfileData)
def save_profile(
    request: SaveProfileRequest,
    user: VerifiedUser = Depends(get_verified_user),
):
    with safe_errors("profile", MSG_PROFILE_FAILED):
        with repository_factory(
            user.config, user.access_token, user.user_id
        ) as repository:
            if repository.get_profile() != request.loaded_profile.to_profile():
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=MSG_PROFILE_CHANGED,
                )
            try:
                return asdict(
                    repository.replace_profile(request.profile.to_profile())
                )
            except ValueError as error:
                raise invalid_input(error) from None


# --------------------------------------------------
# 8. Voice (Sarvam). Signed-in users only, because it costs money.
# --------------------------------------------------

@app.get("/speech/languages")
def list_voice_languages() -> list[str]:
    """The language names (public: the same for everyone)."""
    return list(VOICE_LANGUAGES)


@app.post("/speech/transcribe")
async def transcribe_recording(
    language: str,
    request: Request,
    user: VerifiedUser = Depends(get_verified_user),
):
    """Turn a WAV recording (the raw request body) into text."""
    if language not in VOICE_LANGUAGES:
        raise HTTPException(status_code=422, detail="Unknown voice language.")

    # Stop reading as soon as the recording is over the limit.
    audio = bytearray()
    async for chunk in request.stream():
        audio.extend(chunk)
        if len(audio) > MAX_AUDIO_BYTES:
            raise HTTPException(status_code=413, detail=MSG_AUDIO_TOO_LARGE)

    with safe_errors("transcribe", MSG_SPEECH_FAILED):
        try:
            # In a worker thread, so waiting for Sarvam blocks nobody else.
            text = await run_in_threadpool(
                transcribe_audio, io.BytesIO(bytes(audio)), language
            )
        except ValueError as error:
            raise invalid_input(error) from None

    return {"text": text}


@app.post("/speech/speak")
def speak_text(
    request: SpeakRequest,
    user: VerifiedUser = Depends(get_verified_user),
):
    """Turn text into a WAV file."""
    with safe_errors("speak", MSG_SPEECH_FAILED):
        try:
            audio = synthesize_speech(request.text, request.language)
        except ValueError as error:
            raise invalid_input(error) from None

    return Response(content=audio, media_type="audio/wav")
