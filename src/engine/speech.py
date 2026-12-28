import base64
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
    "Odia": {"language_code": "od-IN", "mode": "transcribe"},
    "Kannada": {"language_code": "kn-IN", "mode": "transcribe"},
}

SARVAM_TTS_URL = "https://api.sarvam.ai/text-to-speech"
SARVAM_TTS_MODEL = "bulbul:v4-flash"
MAX_SPEECH_CHARACTERS = 2500  # Sarvam's limit for one request

# Language of the text -> settings sent to Bulbul.
# Kept apart from VOICE_LANGUAGES because speaking and transcribing are
# separate Sarvam services: support in one does not prove it in the other.
# "pace" is the speaking speed: 1.0 is normal, allowed range 0.5 to 2.0.
SPEECH_VOICES = {
    "English": {
        "language_code": "en-IN",
        "speaker": "aparna_en_companion",
        "pace": 1.2,
    },
    "Hindi": {
        "language_code": "hi-IN",
        "speaker": "aparna_hi_customer",
        "pace": 1.0,
    },
    "Hinglish": {
        "language_code": "hi-IN",
        "speaker": "simran_enhi_customer",
        "pace": 1.0,
    },
    "Marathi": {
        "language_code": "mr-IN",
        "speaker": "neha_mr_narration",
        "pace": 1.0,
    },
    "Gujarati": {
        "language_code": "gu-IN",
        "speaker": "pooja_gu_customer",
        "pace": 1.0,
    },
    "Odia": {
        "language_code": "od-IN",
        "speaker": "ipsita_or_customer",
        "pace": 1.0,
    },
    "Kannada": {
        "language_code": "kn-IN",
        "speaker": "sahana_kn_customer",
        "pace": 1.0,
    },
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


def speech_cache_key(language):
    """
    Name the exact voice settings used for a language.

    Saved audio is stored under this name, so audio made with an old
    voice, speed or model is never reused after the settings change.
    """

    settings = SPEECH_VOICES.get(language, {})

    return "|".join(
        [language, SARVAM_TTS_MODEL, *map(str, settings.values())]
    )


def synthesize_speech(text, language):
    """
    Convert text into spoken audio using Sarvam AI.

    `language` is one of the names in SPEECH_VOICES.
    Returns the bytes of a WAV file, ready for st.audio.
    Every expected problem raises ValueError with a message that is
    safe to show to the user.
    """

    text = (text or "").strip()

    if not text:
        raise ValueError("There is no text to read aloud.")

    if language not in SPEECH_VOICES:
        raise ValueError("Audio is not available for this language yet.")

    # Refuse long text instead of silently reading only part of it.
    if len(text) > MAX_SPEECH_CHARACTERS:
        raise ValueError("This answer is too long to read aloud.")

    api_key = os.getenv("SARVAM_API_KEY", "").strip()

    if not api_key:
        raise ValueError(
            "Audio is not set up. You can still read the answer."
        )

    try:
        response = httpx.post(
            SARVAM_TTS_URL,
            headers={"api-subscription-key": api_key},
            json={
                "text": text,
                "model": SARVAM_TTS_MODEL,
                "output_audio_codec": "wav",
                # Helps Bulbul read numbers, dates and currency.
                "enable_preprocessing": True,
                **SPEECH_VOICES[language],
            },
            timeout=60,
        )
        response.raise_for_status()

        # One text gives one audio item. Any other count is an error, so
        # part of an answer can never go missing unnoticed.
        [encoded_audio] = response.json()["audios"]
        audio_bytes = base64.b64decode(encoded_audio, validate=True)

        # Every WAV file starts with "RIFF".
        if not audio_bytes.startswith(b"RIFF"):
            raise ValueError("The reply is not WAV audio.")

    except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
        # Log only the error type and HTTP status: never the key,
        # the text or the audio.
        status = getattr(getattr(error, "response", None), "status_code", None)
        logger.warning(
            "SARVAM TTS FAILED | error=%s | status=%s",
            type(error).__name__,
            status,
        )

        raise ValueError(
            "Audio is unavailable right now. You can still read the answer."
        ) from None

    return audio_bytes
