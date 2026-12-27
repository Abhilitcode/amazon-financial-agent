import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "../src/App.jsx";
import { supabase } from "../src/supabase.js";

export async function openApp() {
  await supabase.auth.signOut({ scope: "local" }); // forget the previous test's login
  render(<App />);
  return userEvent.setup();
}

export async function logIn(user, name = "alice", password = "correct-password") {
  await user.type(await screen.findByLabelText("Email"), `${name}@example.test`);
  await user.type(screen.getByLabelText("Password"), password);
  await user.click(screen.getByRole("button", { name: "Log in to my account" }));
}

export async function openSignedIn(name = "alice") {
  const user = await openApp();
  await logIn(user, name);
  await user.click(await screen.findByRole("button", { name: "Got it" }));
  await screen.findByRole("heading", { name: "My Profile" });
  return user;
}

export async function openAssistant(name) {
  const user = await openSignedIn(name);
  await user.click(screen.getByRole("link", { name: "AI Assistant" }));
  await screen.findByRole("radio", { name: /Marathi/ });
  return user;
}

export async function ask(user, text) {
  await user.type(screen.getByLabelText("Your message"), text);
  await user.click(screen.getByRole("button", { name: "Send" }));
}
