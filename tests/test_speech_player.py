"""Tests for the Listen / Pause / Resume / Stop buttons.

The real JavaScript runs in a hidden Chrome or Edge window. Sound and
Streamlit are replaced by small fakes, and no network is used. The tests
are skipped on computers without Chrome or Edge.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import speech_player


def find_browser():
    for name in ("google-chrome", "chromium", "chromium-browser", "chrome", "msedge"):
        if shutil.which(name):
            return shutil.which(name)

    for folder in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        for program in ("Google/Chrome/Application/chrome.exe",
                        "Microsoft/Edge/Application/msedge.exe"):
            path = Path(os.environ.get(folder, "missing")) / program
            if path.is_file():
                return str(path)

    return None


BROWSER = find_browser()

pytestmark = pytest.mark.skipif(BROWSER is None, reason="needs Chrome or Edge")


# Fakes and helpers available to every scenario below.
PAGE = """
<!DOCTYPE html>
<pre id="result">the scenario did not finish</pre>
<script type="module">
const results = [];
const check = (name, actual, expected) => {
    if (JSON.stringify(actual) !== JSON.stringify(expected))
        results.push({ name, actual, expected });
};
const wait = (ms) => new Promise((done) => setTimeout(done, ms));

let player;              // the one audio player the code creates
let playersCreated = 0;
let blockPlay = false;   // act like a browser that forbids autoplay
window.Audio = class extends EventTarget {
    constructor() {
        super(); player = this; playersCreated += 1;
        this.paused = true; this.currentTime = 0; this.src = "";
    }
    play() {
        if (blockPlay) return Promise.reject(new DOMException("", "NotAllowedError"));
        this.paused = false;
        this.dispatchEvent(new Event("play"));
        return Promise.resolve();
    }
    pause() {
        if (this.paused) return;
        this.paused = true;
        this.dispatchEvent(new Event("pause"));
    }
    load() {}
    removeAttribute() { this.src = ""; }
};

const code = __CODE__;
const module = await import(
    URL.createObjectURL(new Blob([code], { type: "text/javascript" })));

const calls = [];        // every message sent to Python
class Answer {           // one assistant answer's buttons
    constructor(key, clip, audio = null, attempts = 0) {
        this.key = key;
        this.root = document.createElement("div");
        this.root.innerHTML = __HTML__;
        this.update(clip, audio, attempts);
    }
    // A Streamlit rerun. Like Streamlit, it does NOT call cleanup here.
    update(clip, audio = null, attempts = 0) {
        this.cleanup = module.default({
            key: this.key,
            data: { clip, audio: audio && btoa(audio), attempts },
            parentElement: this.root,
            setTriggerValue: (name, value) => calls.push([name, value]),
        });
    }
    remove() { this.cleanup?.(); }
    get main() { return this.root.querySelector(".main"); }
    get stop() { return this.root.querySelector(".stop"); }
    get state() { return [this.main.textContent, !this.stop.hidden]; }
}
const playing = async () => (await fetch(player.src)).text();

try {
    __SCENARIO__
} catch (error) {
    results.push({ name: "crash", actual: String(error) });
}
document.getElementById("result").textContent = "DONE" + JSON.stringify(results);
</script>
"""


def run(tmp_path, scenario):
    page = PAGE.replace("__CODE__", json.dumps(speech_player.JS))
    page = page.replace("__HTML__", json.dumps(speech_player.HTML).replace("</", "<\\/"))
    page = page.replace("__SCENARIO__", scenario)
    file = tmp_path / "page.html"
    file.write_text(page, encoding="utf-8")

    output = subprocess.run(
        [BROWSER, "--headless=new", "--disable-gpu", "--no-first-run",
         f"--user-data-dir={tmp_path / 'profile'}",
         "--virtual-time-budget=10000", "--dump-dom", file.as_uri()],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    ).stdout

    result = output.split('<pre id="result">')[1].split("</pre>")[0]
    assert result == "DONE[]"


def test_pause_resume_stop_and_replay_never_call_python(tmp_path):
    run(tmp_path, """
        const one = new Answer("k1", "clip1", "AUDIO ONE");
        check("start", one.state, ["Listen", false]);

        one.main.click();
        check("playing", one.state, ["Pause", true]);
        check("right audio", await playing(), "AUDIO ONE");

        player.currentTime = 7;
        one.main.click();
        check("paused", [one.state, player.paused], [["Resume", true], true]);
        one.main.click();
        check("resumed", [one.state, player.paused], [["Pause", true], false]);
        check("same position", player.currentTime, 7);

        one.stop.click();
        check("stopped", [one.state, player.paused, player.currentTime],
              [["Listen", false], true, 0]);

        one.main.click();
        check("replay", [one.state, await playing()], [["Pause", true], "AUDIO ONE"]);

        player.dispatchEvent(new Event("ended"));
        check("finished", one.state, ["Listen", false]);
        check("no calls", calls, []);
    """)


def test_starting_one_answer_stops_the_other(tmp_path):
    run(tmp_path, """
        const one = new Answer("k1", "clip1", "AUDIO ONE");
        const two = new Answer("k2", "clip2", "AUDIO TWO");
        one.main.click();
        player.currentTime = 5;
        two.main.click();
        check("only two plays", [one.state, two.state],
              [["Listen", false], ["Pause", true]]);
        check("audio two from the start", [await playing(), player.currentTime],
              ["AUDIO TWO", 0]);
        check("one shared player", playersCreated, 1);

        // Pause works on the answer that is playing.
        two.main.click();
        check("two paused", [one.state, two.state],
              [["Listen", false], ["Resume", true]]);

        two.stop.click();
        check("nothing starts by itself", [one.state, two.state, player.paused],
              [["Listen", false], ["Listen", false], true]);
        one.main.click();
        check("one again", await playing(), "AUDIO ONE");
        check("no calls", calls, []);
    """)


def test_first_listen_asks_python_once_then_plays_by_itself(tmp_path):
    run(tmp_path, """
        const one = new Answer("k1", "clip1");
        one.main.click();
        one.main.click();       // an impatient second click
        check("waiting", one.state, ["Preparing audio...", true]);
        check("one call", calls, [["listen", "clip1"]]);

        one.update("clip1");    // an unrelated rerun changes nothing
        check("still waiting", one.state, ["Preparing audio...", true]);

        one.update("clip1", "AUDIO ONE", 1);
        check("plays", [one.state, await playing()], [["Pause", true], "AUDIO ONE"]);

        player.currentTime = 3;
        one.update("clip1", "AUDIO ONE", 1);    // a rerun while playing
        await wait(1000);
        check("keeps playing", [one.state, player.currentTime], [["Pause", true], 3]);
    """)


def test_stop_or_another_answer_cancels_waiting(tmp_path):
    run(tmp_path, """
        const one = new Answer("k1", "clip1");
        const two = new Answer("k2", "clip2", "AUDIO TWO");
        one.main.click();
        one.stop.click();
        check("cancelled", one.state, ["Listen", false]);
        one.update("clip1", "AUDIO ONE", 1);
        check("no surprise sound", player.paused, true);

        const three = new Answer("k3", "clip3");
        three.main.click();
        two.main.click();
        three.update("clip3", "AUDIO THREE", 1);
        check("two keeps playing", [three.state, two.state, await playing()],
              [["Listen", false], ["Pause", true], "AUDIO TWO"]);
    """)


def test_failure_and_blocked_autoplay_return_to_listen(tmp_path):
    run(tmp_path, """
        const one = new Answer("k1", "clip1");
        one.main.click();
        one.update("clip1", null, 1);           // Python tried and failed
        check("failed", one.state, ["Listen", false]);

        one.main.click();                       // the user can try again
        blockPlay = true;
        one.update("clip1", "AUDIO ONE", 2);
        await wait(10);
        check("blocked", one.state, ["Listen", false]);

        blockPlay = false;
        one.main.click();
        check("a click plays it", one.state, ["Pause", true]);
        check("calls", calls.length, 2);
    """)


def test_audio_stops_when_its_answer_disappears(tmp_path):
    run(tmp_path, """
        const one = new Answer("k1", "clip1", "AUDIO ONE");
        const two = new Answer("k2", "clip2", "AUDIO TWO");
        one.main.click();
        two.remove();
        await wait(1000);
        check("other answer removed", player.paused, false);

        one.update("clip1-hindi");              // another language chosen
        await wait(1000);
        check("language changed", [player.paused, one.state], [true, ["Listen", false]]);

        one.update("clip1", "AUDIO ONE");
        one.main.click();
        one.remove();                           // Clear Chat or logout
        await wait(1000);
        check("removed", player.paused, true);
    """)
