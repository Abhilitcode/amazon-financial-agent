"""Tests for Sarvam voice input. No network: httpx.post is replaced."""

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
