import io
import logging
import os
import wave

import httpx


logger = logging.getLogger("financial_agent")

SARVAM_STT_URL = "https://api.sarvam.ai/speech-to-text"
SARVAM_STT_MODEL = "saaras:v4"
MAX_RECORDING_SECONDS = 30  # Sarvam's limit for one request

# Name shown in the sidebar -> settings sent to Sarvam.
# "codemix" keeps English words in English letters inside Hindi text.
VOICE_LANGUAGES = {
    "English": {"language_code": "en-IN", "mode": "transcribe"},
    "Hindi": {"language_code": "hi-IN", "mode": "transcribe"},
    "Hinglish": {"language_code": "hi-IN", "mode": "codemix"},
    "Marathi": {"language_code": "mr-IN", "mode": "transcribe"},
    "Gujarati": {"language_code": "gu-IN", "mode": "transcribe"},
}


def get_recording_seconds(audio_bytes):
    """Return the length of a WAV recording in seconds."""

    try:
        with wave.open(io.BytesIO(audio_bytes)) as recording:
            return recording.getnframes() / recording.getframerate()

    except (wave.Error, EOFError, ZeroDivisionError):
        raise ValueError(
            "The recording could not be read. Please try again."
        ) from None


def transcribe_audio(audio_file, language):
    """
    Convert a recorded voice message into text using Sarvam AI.

    `language` is one of the names in VOICE_LANGUAGES.
    Every expected problem raises ValueError with a message that is
    safe to show to the user.
    """

    audio_bytes = audio_file.getvalue()

    if not audio_bytes:
        raise ValueError("The recorded audio is empty.")

    # Check the length before sending anything to Sarvam.
    if get_recording_seconds(audio_bytes) > MAX_RECORDING_SECONDS:
        raise ValueError(
            "Your recording is too long. "
            f"Please keep it under {MAX_RECORDING_SECONDS} seconds."
        )

    api_key = os.getenv("SARVAM_API_KEY", "").strip()

    if not api_key:
        raise ValueError(
            "Voice input is not set up. You can still type your message."
        )

    try:
        response = httpx.post(
            SARVAM_STT_URL,
            headers={"api-subscription-key": api_key},
            data={"model": SARVAM_STT_MODEL, **VOICE_LANGUAGES[language]},
            files={"file": ("voice-message.wav", audio_bytes, "audio/wav")},
            timeout=30,
        )
        response.raise_for_status()
        transcript = response.json()["transcript"]

    except (httpx.HTTPError, ValueError, KeyError) as error:
        # Log only the error type and HTTP status: never the key,
        # the audio or the text.
        status = getattr(getattr(error, "response", None), "status_code", None)
        logger.warning(
            "SARVAM STT FAILED | error=%s | status=%s",
            type(error).__name__,
            status,
        )

        raise ValueError(
            "Voice input is unavailable right now. "
            "You can still type your message."
        ) from None

    transcribed_text = (transcript or "").strip()

    if not transcribed_text:
        raise ValueError("No speech was detected. Please try again.")

    return transcribed_text
