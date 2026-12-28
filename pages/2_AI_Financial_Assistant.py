
import streamlit as st
import asyncio
import base64
import sys
import logging
import uuid
from pathlib import Path

# -------------------------------
# Make the backend folder available
# -------------------------------

ENGINE_PATH = Path(__file__).resolve().parent.parent / "src" / "engine"
sys.path.insert(0, str(ENGINE_PATH))


# -------------------------------
# Import the existing financial agent
# -------------------------------

from llm_agent import chat
from supabase_config import SupabaseConfigError
from supabase_repository import RepositoryError


# -------------------------------
# Import the existing voice input and output functions
# -------------------------------

from speech import (
    VOICE_LANGUAGES,
    speech_cache_key,
    synthesize_speech,
    transcribe_audio,
)
from speech_player import speech_player


# -------------------------------
# Require a signed-in user
# -------------------------------

from streamlit_auth import (
    handle_repository_error,
    open_user_repository,
    require_login,
)

require_login()


# -------------------------------
# 1. Speech output (Sarvam Bulbul)
# -------------------------------

# A fragment reruns alone, without the rest of the page. Clicking Listen
# therefore cannot interrupt a reply that is still being prepared.
@st.fragment
def render_listen_button(position, message, language):
    """Show the speech buttons for one assistant answer.

    The audio is kept inside its own message, one copy per language and
    voice settings:
        message["audio"] = {"Hindi|bulbul...": b"..."}
    So it can never belong to another message, and it disappears with the
    chat when the user clicks Clear Chat or logs out.
    """

    saved_audio = message.setdefault("audio", {})
    speech_id = message.setdefault("speech_id", uuid.uuid4().hex)
    cache_key = speech_cache_key(language)
    error = None

    # Runs only when the user clicks Listen and there is no audio yet.
    def request_audio():
        message["requested_audio"] = cache_key

    requested = message.pop("requested_audio", None) == cache_key

    if requested and cache_key not in saved_audio:

        # The buttons stop waiting when they see a new attempt number.
        message["speech_attempts"] = message.get("speech_attempts", 0) + 1

        try:

            # Saved straight away, so paid audio is never lost.
            saved_audio[cache_key] = synthesize_speech(
                message["content"],
                language,
            )

        # Expected problems: the message is written for the user.
        except ValueError as exc:

            error = str(exc)

        # Anything else must not break the chat or show internal details.
        except Exception as exc:

            logging.getLogger("financial_agent").error(
                "LISTEN FAILED | error=%s",
                type(exc).__name__,
            )

            error = (
                "Audio is unavailable right now. "
                "You can still read the answer."
            )

    audio = saved_audio.get(cache_key)

    speech_player(
        key=f"listen_{position}",
        data={
            "clip": f"{speech_id}|{cache_key}",
            "audio": base64.b64encode(audio).decode() if audio else None,
            "attempts": message.get("speech_attempts", 0),
        },
        on_listen_change=request_audio,
    )

    if error:

        st.error(error)


# -------------------------------
# 2. Page configuration
# -------------------------------

st.title("🤖 AI Financial Assistant")

st.caption(
    "Ask questions about your finances, "
    "simulate financial decisions, and manage your financial plan."
)


# -------------------------------
# 3. Initialize chat memory
# -------------------------------

if "chat_messages" not in st.session_state:
    st.session_state.chat_messages = []

# The conversation ID itself is saved in the user's repository.
# "conversation_started" is missing after every login (logging in clears
# the session state) and after Clear Chat, so the next message starts a
# NEW conversation even if an older ID is still saved.


# -------------------------------
# 4. Sidebar
# -------------------------------

with st.sidebar:

    st.header("AI Financial Assistant")

    st.write(
        "Your assistant can analyse your financial profile, "
        "run simulations, and manage saved financial events."
    )

    st.divider()

    # Streamlit forgets a widget's value when the user visits another
    # page, so the choice is also kept under "voice_language".
    if "voice_language_select" not in st.session_state:
        st.session_state.voice_language_select = (
            st.session_state.get("voice_language", "English")
        )

    voice_language = st.selectbox(
        "Voice language",
        list(VOICE_LANGUAGES),
        key="voice_language_select",
        help="Choose the language you will speak in.",
    )

    st.session_state.voice_language = voice_language

    if st.button("Clear Chat", width="stretch"):

        st.session_state.chat_messages = []

        # The next message starts a new conversation.
        st.session_state.pop("conversation_started", None)

        # Discard a voice transcript that is still waiting for review.
        st.session_state.pop("pending_transcript", None)

        st.rerun()


# -------------------------------
# 5. Display previous messages
# -------------------------------

for position, message in enumerate(st.session_state.chat_messages):

    with st.chat_message(message["role"]):

        st.markdown(message["content"])

        if message["role"] == "assistant":

            render_listen_button(position, message, voice_language)


# -------------------------------
# 6. Accept text or voice input
# -------------------------------

prompt = st.chat_input(
    "Type a message or record a voice message...",
    accept_audio=True,
    audio_sample_rate=16000,
    key="financial_chat_input",
    submit_mode="disable",
)

user_message = None

MAX_AUDIO_SIZE = 5 * 1024 * 1024  # 5 MB


if prompt is not None:

    # Do not process text and audio together in this first version.
    if prompt.audio is not None and (prompt.text or "").strip():

        st.warning(
            "Please send either a typed message or a voice recording."
        )

    # Process a voice recording.
    elif prompt.audio is not None:

        if prompt.audio.size > MAX_AUDIO_SIZE:

            st.error(
                "Recording is too large. Please record a shorter message."
            )

        else:

            try:

                with st.spinner("Transcribing your voice..."):

                    # Not sent yet: the user reviews it first (below).
                    st.session_state.pending_transcript = transcribe_audio(
                        prompt.audio,
                        voice_language,
                    )

            # Expected problems: the message is written for the user.
            except ValueError as exc:

                st.error(str(exc))

            except Exception as exc:

                st.error(
                    f"Voice transcription failed: "
                    f"{type(exc).__name__}: {exc}"
                )

    # Process an ordinary typed message.
    else:

        user_message = (prompt.text or "").strip()


# Review a voice transcript. Only "Send" passes it on to the agent.
if "pending_transcript" in st.session_state:

    review = st.empty()

    with review.form("voice_review"):

        edited_text = st.text_area(
            "Check your message before sending",
            value=st.session_state.pending_transcript,
        )

        send = st.form_submit_button("Send")
        cancel = st.form_submit_button("Cancel")

    if cancel:

        del st.session_state.pending_transcript

        st.rerun()

    if send and not edited_text.strip():

        st.warning("The message is empty. Edit it or cancel.")

    elif send:

        user_message = edited_text.strip()

        # Delete it before calling the agent, so it is sent only once.
        del st.session_state.pending_transcript

        review.empty()


# -------------------------------
# 7. Send the message to the agent
# -------------------------------

if user_message:

    # Display and store the user's message.
    st.session_state.chat_messages.append({
        "role": "user",
        "content": user_message,
    })

    with st.chat_message("user"):

        st.markdown(user_message)

    # Generate the AI response.
    with st.chat_message("assistant"):

        with st.spinner("Analysing your financial information..."):

            # The tools may change the saved profile during this message
            # (even if the reply later fails), so the dashboard compares it
            # with its own copy on the next visit.
            st.session_state.profile_check_needed = True

            try:

                # The signed-in user's own repository, closed by `with`.
                with open_user_repository() as repository:

                    # First message after login or Clear Chat: new
                    # conversation. Later messages: continue the saved one.
                    if st.session_state.get("conversation_started"):
                        previous_response_id = (
                            repository.get_previous_response_id()
                        )
                    else:
                        previous_response_id = None

                    answer, response_id = asyncio.run(
                        chat(
                            user_message,
                            repository,
                            previous_response_id,
                        )
                    )

                    # Save the conversation ID for the next message.
                    repository.set_previous_response_id(response_id)

            except (RepositoryError, SupabaseConfigError) as error:

                handle_repository_error(error)

            except Exception as exc:

                st.error(
                    f"Something went wrong: "
                    f"{type(exc).__name__}: {exc}"
                )

            else:

                # Only now: the answer arrived and its ID was saved.
                st.session_state.conversation_started = True

                st.markdown(answer)

                # Store the assistant's response.
                st.session_state.chat_messages.append({
                    "role": "assistant",
                    "content": answer,
                })

                render_listen_button(
                    len(st.session_state.chat_messages) - 1,
                    st.session_state.chat_messages[-1],
                    voice_language,
                )
