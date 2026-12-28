"""Tests for the endpoints used by the React frontend: profile and voice.

Offline. Tokens are really signed and really verified (see test_api.py,
whose fake Supabase server and users are reused). Sarvam is never called.
"""

import io
import threading
import wave

import pytest

import api.main as main
from repository import RepositoryValueError  # noqa: F401  (path set by api.main)
from supabase_repository import RepositoryPermissionError, RepositoryUnavailableError
from tests.test_api import (  # noqa: F401  (fixtures are used by name)
    ALICE_TOKEN,
    BOB_TOKEN,
    agent,
    assert_401,
    bearer,
    client,
    make_token,
    post_chat,
    repositories,
    supabase,
    supabase_settings,
)

EMPTY = {
    "monthly_salary": 0, "other_income": 0, "current_savings": 0,
    "fixed_expenses": {}, "essential_expenses": {},
    "flexible_expenses": {}, "other_expenses": {},
    "monthly_savings_goal": 0, "minimum_buffer": 0,
}
ALICE_PROFILE = {
    **EMPTY, "monthly_salary": 60000.5, "fixed_expenses": {"Rent": 15000},
}


def save(token, profile, loaded=EMPTY):
    return client.put(
        "/profile",
        json={"profile": profile, "loaded_profile": loaded},
        headers=bearer(token),
    )


def load(token):
    return client.get("/profile", headers=bearer(token))


def wav(seconds=1):
    audio = io.BytesIO()
    with wave.open(audio, "wb") as recording:
        recording.setnchannels(1)
        recording.setsampwidth(2)
        recording.setframerate(16000)
        recording.writeframes(b"\0\0" * 16000 * seconds)
    return audio.getvalue()


# -------------------------------
# Login is required
# -------------------------------

PROTECTED = [
    ("GET", "/profile", {}),
    ("PUT", "/profile", {"json": {"profile": EMPTY, "loaded_profile": EMPTY}}),
    ("POST", "/speech/transcribe?language=Marathi", {"content": wav()}),
    ("POST", "/speech/speak", {"json": {"text": "Hello", "language": "Marathi"}}),
]


@pytest.mark.parametrize("method, path, body", PROTECTED)
@pytest.mark.parametrize("token", [None, "not-a-token", make_token(exp=1)])
def test_a_valid_login_is_required(
    supabase, repositories, monkeypatch, method, path, body, token
):
    def must_not_run(*args):
        raise AssertionError("paid voice call without a login")

    monkeypatch.setattr(main, "transcribe_audio", must_not_run)
    monkeypatch.setattr(main, "synthesize_speech", must_not_run)

    headers = bearer(token) if token else {}
    assert_401(client.request(method, path, headers=headers, **body))
    assert repositories.opened_with == []


# -------------------------------
# Profile
# -------------------------------

def test_new_user_has_an_empty_profile(supabase, repositories):
    assert load(ALICE_TOKEN).json() == EMPTY


def test_save_then_load(supabase, repositories):
    assert save(ALICE_TOKEN, ALICE_PROFILE).json() == ALICE_PROFILE
    assert load(ALICE_TOKEN).json() == ALICE_PROFILE


def test_users_never_see_or_change_each_others_profile(supabase, repositories):
    save(ALICE_TOKEN, ALICE_PROFILE)
    assert load(BOB_TOKEN).json() == EMPTY

    bobs = {**EMPTY, "monthly_salary": 100}
    assert save(BOB_TOKEN, bobs).status_code == 200
    assert load(ALICE_TOKEN).json() == ALICE_PROFILE
    assert load(BOB_TOKEN).json() == bobs


def test_a_user_id_in_the_request_is_refused(supabase, repositories):
    response = client.put(
        "/profile",
        json={"profile": EMPTY, "loaded_profile": EMPTY, "user_id": "someone"},
        headers=bearer(ALICE_TOKEN),
    )
    assert response.status_code == 422


def test_an_outdated_form_never_overwrites_a_newer_profile(supabase, repositories):
    save(ALICE_TOKEN, ALICE_PROFILE)
    repositories.alice.add_expense("gym", 1500, "flexible")   # by the assistant

    response = save(ALICE_TOKEN, {**ALICE_PROFILE, "monthly_salary": 1}, ALICE_PROFILE)

    assert response.status_code == 409
    assert load(ALICE_TOKEN).json()["flexible_expenses"] == {"gym": 1500}
    assert load(ALICE_TOKEN).json()["monthly_salary"] == 60000.5


@pytest.mark.parametrize("change, words", [
    ({"monthly_salary": -1}, "cannot be negative"),
    ({"fixed_expenses": {" ": 5}}, "cannot be empty"),
    ({"fixed_expenses": {"Rent": 5}, "other_expenses": {"rent": 5}}, "more than once"),
])
def test_invalid_values_are_refused_with_a_clear_message(
    supabase, repositories, change, words
):
    response = save(ALICE_TOKEN, {**EMPTY, **change})
    assert response.status_code == 422
    assert words in response.json()["detail"]
    assert load(ALICE_TOKEN).json() == EMPTY


@pytest.mark.parametrize("error, code", [
    (RepositoryPermissionError(), 403),
    (RepositoryUnavailableError(), 503),
    (RuntimeError("secret detail"), 500),
])
def test_database_errors_are_safe(supabase, repositories, error, code):
    repositories.factory_error["error"] = error
    for response in (load(ALICE_TOKEN), save(ALICE_TOKEN, EMPTY)):
        assert response.status_code == code
        assert "secret detail" not in response.text


# -------------------------------
# Voice
# -------------------------------

def test_languages_are_the_supported_ones():
    assert client.get("/speech/languages").json() == [
        "English", "Hindi", "Hinglish", "Marathi", "Gujarati", "Odia",
        "Kannada",
    ]


def transcribe(content, language="Marathi"):
    return client.post(
        "/speech/transcribe", params={"language": language},
        content=content, headers=bearer(ALICE_TOKEN),
    )


def test_transcribe_passes_on_the_recording_and_language(supabase, monkeypatch):
    calls = []

    def fake(audio_file, language):
        calls.append((audio_file.getvalue(), language))
        return "नमस्कार"

    monkeypatch.setattr(main, "transcribe_audio", fake)

    assert transcribe(wav()).json() == {"text": "नमस्कार"}
    assert calls == [(wav(), "Marathi")]


def test_transcribe_refuses_bad_recordings_before_calling_sarvam(supabase, monkeypatch):
    import speech

    def must_not_run(*args, **kwargs):
        raise AssertionError("Sarvam was called")

    monkeypatch.setattr(speech.httpx, "post", must_not_run)

    assert "too long" in transcribe(wav(31)).json()["detail"]
    assert "could not be read" in transcribe(b"not audio").json()["detail"]
    assert transcribe(b"0" * (main.MAX_AUDIO_BYTES + 1)).status_code == 413
    assert transcribe(wav(), "Klingon").status_code == 422


def speak(language="Marathi"):
    return client.post(
        "/speech/speak", json={"text": "Hello", "language": language},
        headers=bearer(ALICE_TOKEN),
    )


def test_speak_returns_wav_audio(supabase, monkeypatch):
    monkeypatch.setattr(main, "synthesize_speech", lambda text, language: b"RIFF" + text.encode())
    response = speak()
    assert response.headers["content-type"] == "audio/wav"
    assert response.content == b"RIFFHello"


def test_speak_errors(supabase, monkeypatch):
    assert "not available" in speak("Klingon").json()["detail"]

    def crash(text, language):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(main, "synthesize_speech", crash)
    assert speak().status_code == 500
    assert "secret detail" not in speak().text


# -------------------------------
# One slow chat must not block other users
# -------------------------------

def test_other_requests_work_while_a_chat_is_waiting(supabase, repositories, monkeypatch):
    chat_started, health_answered = threading.Event(), threading.Event()

    async def slow_agent(message, repository, previous_response_id=None, language=None):
        chat_started.set()
        # Blocks its thread, as the real OpenAI call does.
        assert health_answered.wait(timeout=5), "the API was frozen"
        return "Done", "resp_1"

    monkeypatch.setattr(main, "agent_chat", slow_agent)

    result = []
    with client:   # one shared event loop, like the real server
        chat = threading.Thread(target=lambda: result.append(post_chat()))
        chat.start()
        assert chat_started.wait(timeout=5)
        assert client.get("/health").status_code == 200
        health_answered.set()
        chat.join()

    assert result[0].status_code == 200
