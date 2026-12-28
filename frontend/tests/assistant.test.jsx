import { screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { startRecording } from "../src/recorder.js";
import { ask, openAssistant } from "./helpers.jsx";

vi.mock("../src/recorder.js", () => ({ startRecording: vi.fn() }));

let microphone;
beforeEach(() => {
  microphone = { stop: vi.fn(async () => new Blob(["WAV"])), cancel: vi.fn() };
  startRecording.mockReset().mockResolvedValue(microphone);
});

const button = (name) => screen.getByRole("button", { name });
const press = async (user, name) => user.click(await screen.findByRole("button", { name }));

test("the first message starts a conversation, later ones continue it, Clear chat restarts", async () => {
  const user = await openAssistant();
  await ask(user, "One");
  await screen.findByText("Fake answer");
  await ask(user, "Two");
  await waitFor(() => expect(screen.getAllByText("Fake answer")).toHaveLength(2));
  await press(user, "Clear chat");
  expect(screen.queryByText("Fake answer")).toBeNull();
  await ask(user, "Three");
  await screen.findByText("Fake answer");
  expect(server.sent("/api/chat").map(({ body }) => body)).toEqual([
    { message: "One", new_conversation: true, language: "English" },
    { message: "Two", new_conversation: false, language: "English" },
    { message: "Three", new_conversation: true, language: "English" },
  ]);
});

test("a chat error shows the server's safe message", async () => {
  server.fail["/api/chat"] = { status: 500, detail: "Something went wrong while processing your message." };
  const user = await openAssistant();
  await ask(user, "Hello");
  expect((await screen.findByRole("alert")).textContent).toMatch("while processing your message");
});

test("answers cannot add HTML or load pictures from other sites", async () => {
  server.onChat = () => "Safe **text** <script>x</script> ![p](https://evil.test/p.png)";
  const user = await openAssistant();
  await ask(user, "Hello");
  await screen.findByText("text");
  expect(document.querySelector(".bubble script, .bubble img")).toBeNull();
});

test("an example fills the message box without sending it", async () => {
  const user = await openAssistant();
  await press(user, /Find My Limit/);
  expect(screen.getByLabelText("Your message").value).toMatch("most I can safely spend");
  expect(server.sent("/api/chat")).toEqual([]);
});

test("speaking Marathi: choose, speak, check the words, then send", async () => {
  const user = await openAssistant();
  await user.click(screen.getByRole("radio", { name: /मराठी Marathi/ }));
  await press(user, /Speak in Marathi/);
  await press(user, "Done speaking");
  const review = await screen.findByLabelText("Check your message before sending");
  expect(review.value).toBe("माझी बचत किती आहे?");
  expect(server.sent("/api/speech/transcribe")).toHaveLength(1);
  expect(server.sent("/api/chat")).toEqual([]); // not sent yet

  await user.type(review, " OK");
  await press(user, "Send");
  await screen.findByText("Fake answer");
  expect(server.sent("/api/chat")[0].body.message).toBe("माझी बचत किती आहे? OK");
});

test("Hinglish is sent with the message, and Listen reads the exact answer in Hinglish", async () => {
  const answer = "आपकी monthly income ₹60,000 है।";
  server.onChat = () => answer;
  const user = await openAssistant();
  await user.click(screen.getByRole("radio", { name: "Hinglish" }));
  screen.getByText("Answers will also be written in Hinglish.");
  await ask(user, "मेरी income कितनी है?");
  await screen.findByText(answer);
  expect(server.sent("/api/chat")[0].body.language).toBe("Hinglish");
  await press(user, /Listen/);
  await screen.findByRole("button", { name: "Pause" });
  expect(server.sent("/api/speech/speak").map(({ body }) => body)).toEqual([
    { text: answer, language: "Hinglish" },
  ]);
});

test("Kannada is used for speaking, chatting and listening", async () => {
  const user = await openAssistant();
  await user.click(screen.getByRole("radio", { name: /ಕನ್ನಡ Kannada/ }));
  await press(user, /Speak in Kannada/);
  await press(user, "Done speaking");
  await screen.findByLabelText("Check your message before sending");
  await press(user, "Send");
  await screen.findByText("Fake answer");
  await press(user, /Listen/);
  await screen.findByRole("button", { name: "Pause" });
  expect(server.sent("/api/speech/transcribe")[0].language).toBe("Kannada");
  expect(server.sent("/api/chat")[0].body.language).toBe("Kannada");
  expect(server.sent("/api/speech/speak")[0].body.language).toBe("Kannada");
});

test("the chosen language is remembered", async () => {
  localStorage.setItem("voice-language:id-alice", "Marathi");
  await openAssistant();
  expect(screen.getByRole("radio", { name: /Marathi/ }).checked).toBe(true);
});

test("cancelling a recording, or leaving the page, turns the microphone off", async () => {
  const user = await openAssistant();
  await press(user, /Speak in English/);
  await press(user, "Cancel");
  expect(microphone.cancel).toHaveBeenCalledTimes(1);
  await press(user, /Speak in English/);
  await screen.findByText(/Listening in English/);
  await user.click(screen.getByRole("link", { name: "My Profile" }));
  await waitFor(() => expect(microphone.cancel).toHaveBeenCalledTimes(2));
  expect(server.sent("/api/speech/transcribe")).toEqual([]);
});

test("a blocked microphone is explained", async () => {
  startRecording.mockRejectedValue(new Error("NotAllowedError"));
  const user = await openAssistant();
  await press(user, /Speak in English/);
  expect((await screen.findByRole("alert")).textContent).toMatch("Allow microphone access");
});

test("Listen, Pause, Resume, Stop; replaying does not pay again", async () => {
  const user = await openAssistant();
  await ask(user, "Hello");
  await press(user, /Listen/);
  await press(user, "Pause");
  await press(user, "Resume");
  await press(user, "Stop");
  await press(user, /Listen/);
  await screen.findByRole("button", { name: "Pause" });
  expect(server.sent("/api/speech/speak").map(({ body }) => body)).toEqual([
    { text: "Fake answer", language: "English" },
  ]);

  // Another language stops the sound and needs its own audio.
  await user.click(screen.getByRole("radio", { name: /Marathi/ }));
  expect(screen.queryByRole("button", { name: "Pause" })).toBeNull();
  await press(user, /Listen/);
  await screen.findByRole("button", { name: "Pause" });
  expect(server.sent("/api/speech/speak")[1].body.language).toBe("Marathi");
});

test("only one answer plays at a time", async () => {
  const user = await openAssistant();
  await ask(user, "One");
  await screen.findByText("Fake answer");
  await ask(user, "Two");
  await waitFor(() => expect(screen.getAllByRole("button", { name: /Listen/ })).toHaveLength(2));
  await user.click(screen.getAllByRole("button", { name: /Listen/ })[0]);
  await screen.findByRole("button", { name: "Pause" });
  await user.click(button(/Listen/));
  await screen.findByRole("button", { name: "Pause" });
  expect(screen.getAllByRole("button", { name: "Stop" })).toHaveLength(1);
});

test("an audio failure is explained and can be tried again", async () => {
  server.fail["/api/speech/speak"] = { status: 422, detail: "This answer is too long to read aloud." };
  const user = await openAssistant();
  await ask(user, "Hello");
  await press(user, /Listen/);
  await screen.findByText("This answer is too long to read aloud.");
  server.fail = {};
  await press(user, /Listen/);
  await screen.findByRole("button", { name: "Pause" });
});
