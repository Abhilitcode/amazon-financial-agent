"""Listen / Pause / Resume / Stop buttons for one assistant answer.

The buttons run in the browser. All answers on the page share ONE audio
player, so two answers can never play at the same time.

Python is asked for help only when an answer has no audio yet (the
"listen" trigger). Pause, Resume, Stop and replay never contact Python,
so they can never cost Sarvam credits.
"""

import streamlit as st


HTML = """
<div class="controls">
    <button class="main" type="button">Listen</button>
    <button class="stop" type="button">Stop</button>
</div>
"""

CSS = """
.controls {
    display: flex;
    gap: 8px;
}

button {
    padding: 4px 12px;
    border: 1px solid var(--st-border-color);
    border-radius: var(--st-button-radius);
    background: transparent;
    color: var(--st-text-color);
    font-family: var(--st-font);
    font-size: 14px;
    cursor: pointer;
}

button:hover:enabled {
    border-color: var(--st-primary-color);
    color: var(--st-primary-color);
}

button:disabled {
    opacity: 0.6;
    cursor: default;
}

button[hidden] {
    display: none;
}
"""

# A "clip" is the ID of one answer in one language and voice.
JS = """
// Everything up to "export default" exists once and is shared by all answers.
const audio = new Audio();

let current = null;       // the clip that is playing or paused
let waiting = null;       // the clip Python is making audio for
const views = new Map();  // the buttons on the page now

function redraw() {
    for (const view of views.values()) view.draw();
}

// Stop everything and go back to the start.
function stop() {
    current = null;
    waiting = null;
    audio.pause();
    audio.currentTime = 0;
    redraw();
}

function play(clip, base64) {
    stop();     // the previous answer stops first
    URL.revokeObjectURL(audio.src);

    const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
    audio.src = URL.createObjectURL(new Blob([bytes], { type: "audio/wav" }));

    current = clip;
    audio.play().catch((error) => {
        // The browser refused to play: show Listen again. "AbortError"
        // only means that another action replaced this one.
        if (current === clip && error.name !== "AbortError") stop();
    });
    redraw();
}

// Stop if the playing answer is really gone (Clear Chat, logout, another
// page or language). The short wait allows for it just being drawn again.
function stopIfGone() {
    setTimeout(() => {
        const clips = [...views.values()].map((view) => view.clip);
        if (current !== null && !clips.includes(current)) stop();
    }, 500);
}

audio.addEventListener("play", redraw);
audio.addEventListener("pause", redraw);
audio.addEventListener("ended", stop);
audio.addEventListener("error", () => { if (current) stop(); });

export default function ({ data, key, parentElement, setTriggerValue }) {
    const { clip, attempts } = data;
    const mainButton = parentElement.querySelector(".main");
    const stopButton = parentElement.querySelector(".stop");

    function draw() {
        const isCurrent = current === clip;
        const isWaiting = waiting !== null && waiting.clip === clip;

        if (isWaiting) mainButton.textContent = "Preparing audio...";
        else if (!isCurrent) mainButton.textContent = "Listen";
        else mainButton.textContent = audio.paused ? "Resume" : "Pause";

        mainButton.disabled = isWaiting;
        stopButton.hidden = !isCurrent && !isWaiting;
    }

    mainButton.onclick = () => {
        if (current === clip) {
            if (audio.paused) audio.play().catch(() => {});
            else audio.pause();
        } else if (data.audio) {
            play(clip, data.audio);
        } else {
            stop();
            waiting = { clip, attempts };
            // Touch the player during the click: some browsers only allow
            // sound later if the player was used in a real click.
            audio.removeAttribute("src");
            audio.load();
            redraw();
            setTriggerValue("listen", clip);
        }
    };

    stopButton.onclick = stop;

    const view = { clip, draw };
    views.set(key, view);

    if (waiting !== null && waiting.clip === clip) {
        if (data.audio) play(clip, data.audio);
        // Python tried and failed, so there is nothing to wait for.
        else if (attempts !== waiting.attempts) waiting = null;
    }
    redraw();
    stopIfGone();       // the language may have changed

    // Streamlit calls this when the buttons leave the page.
    return () => {
        if (views.get(key) === view) views.delete(key);
        stopIfGone();
    };
}
"""

speech_player = st.components.v2.component(
    "speech_player",
    html=HTML,
    css=CSS,
    js=JS,
)
