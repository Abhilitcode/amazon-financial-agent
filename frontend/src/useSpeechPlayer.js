import { useEffect, useRef, useState } from "react";
import { ApiError, speak } from "./api.js";

// One audio player for all answers, so two can never play together.
// A "clip" is the ID of one answer in one language.
export function useSpeechPlayer() {
  const [current, setCurrent] = useState(null); // { clip, status: preparing | playing | paused }
  const [error, setError] = useState(null); // { clip, text }
  const audioRef = useRef(null);
  const wanted = useRef(null); // the clip the user asked for last
  // clip -> audio address. Replaying never pays for the same audio twice.
  const savedAudio = useRef(new Map());

  if (!audioRef.current) audioRef.current = new Audio();
  const audio = audioRef.current;

  function stop() {
    wanted.current = null;
    audio.pause();
    setCurrent(null);
  }

  function clear() {
    stop();
    setError(null);
    for (const address of savedAudio.current.values()) {
      address.then(URL.revokeObjectURL, () => {});
    }
    savedAudio.current.clear();
  }

  useEffect(() => {
    const setStatus = (status) =>
      setCurrent((old) => old && (old.status !== "preparing" || status === "playing") ? { ...old, status } : old);
    audio.onplay = () => setStatus("playing");
    audio.onpause = () => setStatus("paused");
    audio.onended = stop;
    return clear; // leaving the app (for example, logging out) stops the sound
  }, []);

  function getAudio(clip, text, language) {
    const saved = savedAudio.current;
    if (!saved.has(clip)) {
      const address = speak(text, language).then((blob) => URL.createObjectURL(blob));
      saved.set(clip, address);
      address.catch(() => saved.delete(clip)); // a failure may be tried again
    }
    return saved.get(clip);
  }

  async function listen(clip, text, language) {
    stop(); // the previous answer stops first
    setError(null);
    wanted.current = clip;
    setCurrent({ clip, status: "preparing" });

    // Touch the player during the click: some browsers only allow sound
    // later if the player was used in a real click.
    audio.removeAttribute("src");
    audio.load();

    try {
      const address = await getAudio(clip, text, language);
      if (wanted.current !== clip) return; // stopped, or another answer chosen
      audio.src = address;
      await audio.play();
    } catch (failure) {
      // "AbortError" only means another action replaced this one.
      if (wanted.current !== clip || failure.name === "AbortError") return;
      stop();
      setError({
        clip,
        text: failure instanceof ApiError
          ? failure.message
          : "Audio is unavailable right now. You can still read the answer.",
      });
    }
  }

  return {
    current,
    error,
    listen,
    stop,
    clear,
    pause: () => audio.pause(),
    resume: () => audio.play().catch(() => {}),
  };
}
