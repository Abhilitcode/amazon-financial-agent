"""Tests for Sarvam voice input and output. No network: httpx.post is replaced."""

import base64
import io
import logging
import sys
import wave
from pathlib import Path

import httpx
import pytest

ENGINE_PATH = Path(__file__).resolve().parents[1] / "src" / "engine"
sys.path.insert(0, str(ENGINE_PATH))

import speech


FAKE_KEY = "FAKE-sarvam-key"


def make_recording(seconds=1):
    """A silent WAV recording like the ones Streamlit produces."""
    audio = io.BytesIO()
    with wave.open(audio, "wb") as recording:
        recording.setnchannels(1)
        recording.setsampwidth(2)
        recording.setframerate(16000)
        recording.writeframes(b"\x00\x00" * int(16000 * seconds))
    return io.BytesIO(audio.getvalue())


@pytest.fixture
def sarvam(monkeypatch):
    """Fake Sarvam. Set `reply` to a Response or an exception."""

    class FakeSarvam:
        reply = httpx.Response(200, json={"transcript": " hello "})
        requests = []

    fake = FakeSarvam()
    fake.requests = []

    def fake_post(url, **kwargs):
        fake.requests.append({"url": url, **kwargs})
        if isinstance(fake.reply, Exception):
            raise fake.reply
        fake.reply.request = httpx.Request("POST", url)
        return fake.reply

    monkeypatch.setattr(speech.httpx, "post", fake_post)
    monkeypatch.setenv("SARVAM_API_KEY", FAKE_KEY)
    return fake


@pytest.mark.parametrize("language, code, mode", [
    ("English", "en-IN", "transcribe"),
    ("Hindi", "hi-IN", "transcribe"),
    ("Hinglish", "hi-IN", "codemix"),
    ("Marathi", "mr-IN", "transcribe"),
    ("Gujarati", "gu-IN", "transcribe"),
    ("Odia", "od-IN", "transcribe"),
    ("Kannada", "kn-IN", "transcribe"),
])
def test_each_language_sends_the_right_settings(sarvam, language, code, mode):
    recording = make_recording()

    assert speech.transcribe_audio(recording, language) == "hello"

    request = sarvam.requests[0]
    assert request["url"] == "https://api.sarvam.ai/speech-to-text"
    assert request["headers"] == {"api-subscription-key": FAKE_KEY}
    assert request["data"] == {
        "model": "saaras:v4", "language_code": code, "mode": mode,
    }
    assert request["files"]["file"][1] == recording.getvalue()


def test_exactly_30_seconds_is_accepted(sarvam):
    assert speech.transcribe_audio(make_recording(30), "English") == "hello"


@pytest.mark.parametrize("recording, message", [
    (make_recording(30.5), "keep it under 30 seconds"),
    (io.BytesIO(b""), "empty"),
    (io.BytesIO(b"not a wav file"), "could not be read"),
])
def test_bad_recordings_are_never_sent(sarvam, recording, message):
    with pytest.raises(ValueError, match=message):
        speech.transcribe_audio(recording, "English")

    assert sarvam.requests == []


@pytest.mark.parametrize("key", [None, "", "   "])
def test_missing_key_sends_nothing(sarvam, monkeypatch, key):
    if key is None:
        monkeypatch.delenv("SARVAM_API_KEY")
    else:
        monkeypatch.setenv("SARVAM_API_KEY", key)

    with pytest.raises(ValueError, match="still type"):
        speech.transcribe_audio(make_recording(), "English")

    assert sarvam.requests == []


@pytest.mark.parametrize("reply", [
    httpx.Response(403, json={"error": {"message": "SECRET detail"}}),
    httpx.Response(429, json={}),
    httpx.Response(500, text="SECRET detail"),
    httpx.Response(200, text="not json"),
    httpx.Response(200, json={}),
    httpx.ConnectError("SECRET detail"),
    httpx.ReadTimeout("SECRET detail"),
])
def test_sarvam_failures_give_a_simple_message(sarvam, caplog, reply):
    sarvam.reply = reply

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(ValueError) as error:
            speech.transcribe_audio(make_recording(), "English")

    assert str(error.value) == (
        "Voice input is unavailable right now. "
        "You can still type your message."
    )
    assert "SARVAM STT FAILED" in caplog.text
    assert FAKE_KEY not in caplog.text
    assert "SECRET" not in caplog.text


@pytest.mark.parametrize("transcript", ["", "   ", None])
def test_silence_is_reported(sarvam, transcript):
    sarvam.reply = httpx.Response(200, json={"transcript": transcript})

    with pytest.raises(ValueError, match="No speech was detected"):
        speech.transcribe_audio(make_recording(), "English")


# -------------------------------
# Text-to-speech (Bulbul)
# -------------------------------

WAV_BYTES = make_recording().getvalue()
WAV_BASE64 = base64.b64encode(WAV_BYTES).decode()


def audio_reply(*audios):
    return httpx.Response(200, json={"request_id": "1", "audios": audios})


@pytest.mark.parametrize("language, code, speaker, pace", [
    ("English", "en-IN", "aparna_en_companion", 1.2),
    ("Hindi", "hi-IN", "aparna_hi_customer", 1.0),
    ("Hinglish", "hi-IN", "simran_enhi_customer", 1.0),
    ("Marathi", "mr-IN", "neha_mr_narration", 1.0),
    ("Gujarati", "gu-IN", "pooja_gu_customer", 1.0),
    ("Odia", "od-IN", "ipsita_or_customer", 1.0),
    ("Kannada", "kn-IN", "sahana_kn_customer", 1.0),
])
def test_speech_uses_the_right_voice_and_returns_wav(
    sarvam, language, code, speaker, pace
):
    sarvam.reply = audio_reply(WAV_BASE64)

    assert speech.synthesize_speech("  Hello  ", language) == WAV_BYTES

    assert len(sarvam.requests) == 1
    request = sarvam.requests[0]
    assert request["url"] == "https://api.sarvam.ai/text-to-speech"
    assert request["headers"] == {"api-subscription-key": FAKE_KEY}
    assert request["timeout"] == 60
    assert request["json"] == {
        "text": "Hello",
        "model": "bulbul:v4-flash",
        "language_code": code,
        "speaker": speaker,
        "pace": pace,
        "output_audio_codec": "wav",
        "enable_preprocessing": True,
    }


def test_every_language_and_setting_has_its_own_cache_key(monkeypatch):
    keys = {speech.speech_cache_key(name) for name in speech.SPEECH_VOICES}
    assert len(keys) == len(speech.SPEECH_VOICES)

    english = speech.SPEECH_VOICES["English"]
    for change in ({"pace": 1.0}, {"speaker": "other"}):
        with monkeypatch.context() as patch:
            patch.setitem(speech.SPEECH_VOICES, "English", {**english, **change})
            assert speech.speech_cache_key("English") not in keys

    monkeypatch.setattr(speech, "SARVAM_TTS_MODEL", "other-model")
    assert speech.speech_cache_key("English") not in keys


def test_longest_allowed_text_is_accepted(sarvam):
    sarvam.reply = audio_reply(WAV_BASE64)

    assert speech.synthesize_speech("a" * 2500, "English") == WAV_BYTES


@pytest.mark.parametrize("text, language, message", [
    ("", "English", "no text"),
    ("  \n ", "English", "no text"),
    (None, "English", "no text"),
    ("a" * 2501, "English", "too long"),
    ("Hello", "Klingon", "not available for this language"),
])
def test_bad_speech_requests_are_never_sent(sarvam, text, language, message):
    with pytest.raises(ValueError, match=message):
        speech.synthesize_speech(text, language)

    assert sarvam.requests == []


@pytest.mark.parametrize("key", [None, "", "   "])
def test_speech_without_a_key_sends_nothing(sarvam, monkeypatch, key):
    if key is None:
        monkeypatch.delenv("SARVAM_API_KEY")
    else:
        monkeypatch.setenv("SARVAM_API_KEY", key)

    with pytest.raises(ValueError, match="still read"):
        speech.synthesize_speech("Hello", "English")

    assert sarvam.requests == []


@pytest.mark.parametrize("reply, status", [
    # Sarvam refuses or fails.
    (httpx.Response(400, json={"error": {"message": "SECRET detail"}}), 400),
    (httpx.Response(402, json={}), 402),
    (httpx.Response(403, json={"error": {"message": "SECRET detail"}}), 403),
    (httpx.Response(429, json={}), 429),
    (httpx.Response(500, text="SECRET detail"), 500),
    # The network fails.
    (httpx.ConnectError("SECRET detail"), None),
    (httpx.ReadTimeout("SECRET detail"), None),
    # The reply is not the JSON we expect.
    (httpx.Response(200, content=b""), None),
    (httpx.Response(200, text="SECRET, not json"), None),
    (httpx.Response(200, json=["SECRET"]), None),
    (httpx.Response(200, json={}), None),
    (httpx.Response(200, json={"audios": None}), None),
    # The audio is missing, broken or incomplete.
    (audio_reply(), None),
    (audio_reply(None), None),
    (audio_reply(""), None),
    (audio_reply("SECRET, not base64!"), None),
    (audio_reply(base64.b64encode(b"SECRET, not a wav").decode()), None),
    (audio_reply(WAV_BASE64, WAV_BASE64), None),
])
def test_speech_failures_give_a_simple_message(sarvam, caplog, reply, status):
    sarvam.reply = reply

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(ValueError) as error:
            speech.synthesize_speech("PRIVATE salary", "English")

    assert str(error.value) == (
        "Audio is unavailable right now. You can still read the answer."
    )
    assert "SARVAM TTS FAILED" in caplog.text
    assert f"status={status}" in caplog.text
    assert FAKE_KEY not in caplog.text
    assert "SECRET" not in caplog.text
    assert "PRIVATE" not in caplog.text
