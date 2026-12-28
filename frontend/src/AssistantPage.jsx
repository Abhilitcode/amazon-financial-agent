import { useEffect, useRef, useState } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { errorText, getVoiceLanguages, sendChat, transcribe } from "./api.js";
import { FEATURES } from "./features.js";
import { isEmptyProfile } from "./profileForm.js";
import { startRecording } from "./recorder.js";
import { useSpeechPlayer } from "./useSpeechPlayer.js";

const MAX_SECONDS = 29; // the voice service accepts up to 30
const EXAMPLES = FEATURES.filter((feature) => feature.ask);

// The name in the language's own letters, so its speakers recognise it.
const OWN_NAMES = { Hindi: "हिन्दी", Marathi: "मराठी", Gujarati: "ગુજરાતી", Odia: "ଓଡ଼ିଆ", Kannada: "ಕನ್ನಡ" };

export default function AssistantPage({ active, profile, userId, onChat }) {
  const languageKey = `voice-language:${userId}`;
  const [languages, setLanguages] = useState([]);
  const [language, setLanguage] = useState(() => localStorage.getItem(languageKey) ?? "English");
  const [messages, setMessages] = useState([]); // { id, role, content }
  const [text, setText] = useState("");
  const [transcript, setTranscript] = useState(null); // spoken words to check
  const [voice, setVoice] = useState("ready"); // ready | starting | recording | converting
  const [seconds, setSeconds] = useState(0);
  const [waiting, setWaiting] = useState(false);
  const [error, setError] = useState(null);

  const player = useSpeechPlayer();
  const conversationStarted = useRef(false);
  const recording = useRef(null);
  const voiceAttempt = useRef(0); // changes when a recording is cancelled
  const end = useRef(null);
  const input = useRef(null);

  function loadLanguages() {
    getVoiceLanguages().then(setLanguages, () => setLanguages([]));
  }
  useEffect(loadLanguages, []);

  // Leaving the page turns off the microphone and the sound.
  useEffect(() => {
    if (!active) {
      cancelRecording();
      player.stop();
    }
  }, [active]);
  useEffect(() => cancelRecording, []);

  useEffect(() => {
    if (messages.length > 0) end.current?.scrollIntoView({ block: "end", behavior: "smooth" });
  }, [messages, waiting]);

  useEffect(() => {
    if (voice !== "recording") return;
    const timer = setInterval(() => setSeconds((value) => value + 1), 1000);
    return () => clearInterval(timer);
  }, [voice]);
  useEffect(() => {
    if (voice === "recording" && seconds >= MAX_SECONDS) finishRecording();
  }, [seconds]);

  function chooseLanguage(name) {
    player.stop();
    setLanguage(name);
    localStorage.setItem(languageKey, name);
  }

  async function send(content) {
    content = content.trim();
    if (!content || waiting) return;
    setText("");
    setTranscript(null);
    setError(null);
    setMessages((old) => [...old, { id: crypto.randomUUID(), role: "user", content }]);
    setWaiting(true);
    try {
      const answer = await sendChat(content, !conversationStarted.current, language);
      conversationStarted.current = true;
      setMessages((old) => [...old, { id: crypto.randomUUID(), role: "assistant", content: answer }]);
    } catch (failure) {
      setError(errorText(failure));
    }
    setWaiting(false);
    onChat(); // the assistant may have changed the profile, even after an error
  }

  function clearChat() {
    player.clear();
    cancelRecording();
    setMessages([]);
    setTranscript(null);
    setError(null);
    conversationStarted.current = false;
  }

  function cancelRecording() {
    voiceAttempt.current++;
    recording.current?.cancel();
    recording.current = null;
    setVoice("ready");
  }

  async function beginRecording() {
    player.stop();
    setError(null);
    setSeconds(0);
    setVoice("starting");
    const attempt = ++voiceAttempt.current;
    try {
      const started = await startRecording();
      if (attempt !== voiceAttempt.current) return started.cancel();
      recording.current = started;
      setVoice("recording");
    } catch {
      if (attempt !== voiceAttempt.current) return;
      setVoice("ready");
      setError("The microphone could not be used. Allow microphone access in your browser, or type your message.");
    }
  }

  async function finishRecording() {
    const current = recording.current;
    if (!current) return;
    recording.current = null;
    setVoice("converting");
    const attempt = voiceAttempt.current;
    try {
      const words = await transcribe(await current.stop(), language);
      if (attempt === voiceAttempt.current) setTranscript(words);
    } catch (failure) {
      if (attempt === voiceAttempt.current) setError(errorText(failure));
    }
    if (attempt === voiceAttempt.current) setVoice("ready");
  }

  return (
    <div className="assistant">
      <div className="title-row">
        <h1>AI Assistant</h1>
        {messages.length > 0 && <button onClick={clearChat} disabled={waiting}>Clear chat</button>}
      </div>

      {profile && isEmptyProfile(profile) && (
        <p className="alert warning">
          Your profile is empty. <a href="#profile">Fill in your profile first</a> to get useful answers.
        </p>
      )}

      <section className="card voice">
        <fieldset disabled={voice !== "ready"}>
          <legend>Voice language</legend>
          <div className="languages">
            {languages.map((name) => (
              <label key={name}>
                <input
                  type="radio"
                  name="voice-language"
                  checked={language === name}
                  onChange={() => chooseLanguage(name)}
                />
                <span>{OWN_NAMES[name] && <b>{OWN_NAMES[name]}</b>} {name}</span>
              </label>
            ))}
          </div>
          {languages.length === 0 && <button onClick={loadLanguages}>Load languages</button>}
        </fieldset>
        <p>
          To talk, press <b>Speak in {language}</b> below. To hear an answer, press <b>Listen</b> under it.{" "}
          <small>
            {language === "Hinglish"
              ? "Answers will also be written in Hinglish."
              : "This changes the voice only. It does not translate answers."}
          </small>
        </p>
      </section>

      <div className="chat" aria-live="polite">
        {messages.length === 0 && (
          <div className="examples">
            <h2>What would you like to know?</h2>
            <p>Choose an example to start. You can change it before sending.</p>
            <div>
              {EXAMPLES.map(({ title, ask }) => (
                <button key={title} onClick={() => { setText(ask); input.current?.focus(); }}>
                  <strong>{title}</strong>
                  <span>{ask}</span>
                </button>
              ))}
            </div>
          </div>
        )}

        {messages.map((message) =>
          message.role === "user" ? (
            <div key={message.id} className="bubble user">{message.content}</div>
          ) : (
            <div key={message.id} className="bubble answer">
              <Markdown remarkPlugins={[remarkGfm]} disallowedElements={["img"]}>{message.content}</Markdown>
              <ListenButtons
                player={player}
                clip={`${message.id}|${language}`}
                onListen={() => player.listen(`${message.id}|${language}`, message.content, language)}
              />
            </div>
          )
        )}
        {waiting && <div className="bubble answer thinking">Looking at your finances…</div>}
      </div>

      <div className="composer" ref={end}>
        {error && <p className="alert error" role="alert">{error}</p>}

        {transcript !== null ? (
          <form className="card" onSubmit={(event) => { event.preventDefault(); send(transcript); }}>
            <label>
              Check your message before sending
              <textarea rows={3} autoFocus value={transcript} onChange={(event) => setTranscript(event.target.value)} />
            </label>
            <div className="actions">
              <button type="button" onClick={() => setTranscript(null)}>Cancel</button>
              <button className="primary" disabled={!transcript.trim() || waiting}>Send</button>
            </div>
          </form>
        ) : voice === "recording" ? (
          <div className="card recording">
            <span role="status"><i /> Listening in {language}…</span>
            <span>{seconds} of {MAX_SECONDS} seconds</span>
            <div className="actions">
              <button onClick={cancelRecording}>Cancel</button>
              <button className="primary" onClick={finishRecording}>Done speaking</button>
            </div>
          </div>
        ) : (
          <form className="card" onSubmit={(event) => { event.preventDefault(); send(text); }}>
            <textarea
              ref={input}
              rows={2}
              aria-label="Your message"
              placeholder="Type your question here…"
              value={text}
              onChange={(event) => setText(event.target.value)}
              onKeyDown={(event) => {
                // Enter sends; Shift+Enter starts a new line. isComposing:
                // Enter is being used to choose a word on an Indic keyboard.
                if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                  event.preventDefault();
                  send(text);
                }
              }}
            />
            <div className="actions">
              <button type="button" className="speak" onClick={beginRecording} disabled={waiting || voice !== "ready"}>
                {voice === "converting" ? "Writing your words…" : `🎤 Speak in ${language}`}
              </button>
              <button className="primary" disabled={!text.trim() || waiting}>Send</button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}

function ListenButtons({ player, clip, onListen }) {
  const status = player.current?.clip === clip ? player.current.status : null;
  return (
    <div className="listen">
      {status === null && <button onClick={onListen}>🔊 Listen</button>}
      {status === "preparing" && <button disabled>Preparing audio…</button>}
      {status === "playing" && <button onClick={player.pause}>Pause</button>}
      {status === "paused" && <button onClick={player.resume}>Resume</button>}
      {status !== null && <button onClick={player.stop}>Stop</button>}
      {player.error?.clip === clip && <span role="alert">{player.error.text}</span>}
    </div>
  );
}
