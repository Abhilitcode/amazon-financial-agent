import { logOut, supabase } from "./supabase.js";

// An error whose message is safe and useful to show to the user.
export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

export function errorText(error) {
  return error instanceof ApiError
    ? error.message
    : "Something went wrong. Please try again.";
}

async function request(path, options = {}) {
  // getSession() renews the login first if it is about to expire.
  const { data } = await supabase.auth.getSession();
  const token = data.session?.access_token;
  if (!token) throw new ApiError("Please log in again.", 401);

  let response;
  try {
    response = await fetch(`/api${path}`, {
      ...options,
      headers: { ...options.headers, Authorization: `Bearer ${token}` },
    });
  } catch {
    throw new ApiError("The app could not be reached. Check your internet connection and try again.");
  }

  if (response.ok) return response;

  if (response.status === 401) {
    sessionStorage.setItem("login-notice", "Your session has expired. Please log in again.");
    await logOut();
  }
  const body = await response.json().catch(() => null);
  throw new ApiError(
    typeof body?.detail === "string" ? body.detail : "Something went wrong. Please try again.",
    response.status
  );
}

function sendJson(method, body) {
  return {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
}

export async function getProfile() {
  return (await request("/profile")).json();
}

export async function saveProfile(profile, loadedProfile) {
  const body = { profile, loaded_profile: loadedProfile };
  return (await request("/profile", sendJson("PUT", body))).json();
}

export async function sendChat(message, newConversation, language) {
  const body = { message, new_conversation: newConversation, language };
  return (await (await request("/chat", sendJson("POST", body))).json()).answer;
}

export async function getVoiceLanguages() {
  return (await request("/speech/languages")).json();
}

export async function transcribe(recording, language) {
  const response = await request(
    `/speech/transcribe?language=${encodeURIComponent(language)}`,
    { method: "POST", headers: { "Content-Type": "audio/wav" }, body: recording }
  );
  return (await response.json()).text;
}

export async function speak(text, language) {
  return (await request("/speech/speak", sendJson("POST", { text, language }))).blob();
}
