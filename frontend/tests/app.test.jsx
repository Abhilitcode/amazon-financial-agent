import { screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { checkPublicKey } from "../checkPublicKey.js";
import { FEATURES } from "../src/features.js";
import { EMPTY_PROFILE } from "./fakeServer.js";
import { ask, logIn, openApp, openAssistant, openSignedIn } from "./helpers.jsx";

test("a wrong password shows a simple message and no financial screen", async () => {
  const user = await openApp();
  await logIn(user, "alice", "wrong-password");
  expect((await screen.findByRole("alert")).textContent).toBe("Invalid email or password.");
  expect(server.sent("/api/profile")).toEqual([]);
});

test("sign-up asks the user to check their email", async () => {
  const user = await openApp();
  await user.click(await screen.findByRole("button", { name: "Create account" }));
  await user.type(screen.getByLabelText("Email"), "new@example.test");
  await user.type(screen.getByLabelText(/Password/), "long-enough");
  await user.click(screen.getByRole("button", { name: "Create my account" }));
  expect((await screen.findByRole("status")).textContent).toMatch("Check your email");
});

test.each(["Log in", "Create account"])("the eye button shows and hides the password: %s", async (tab) => {
  const user = await openApp();
  await user.click(await screen.findByRole("button", { name: tab }));
  const password = screen.getByLabelText("Password");
  await user.type(password, "my secret 123");
  expect(password.type).toBe("password"); // hidden by default

  const showButton = screen.getByRole("button", { name: "Show password" });
  const eye = showButton.innerHTML;
  await user.click(showButton);
  expect(password.type).toBe("text");
  expect(password.value).toBe("my secret 123");

  const hideButton = screen.getByRole("button", { name: "Hide password" });
  expect(hideButton.innerHTML).not.toBe(eye); // the crossed-out eye
  await user.click(hideButton);
  expect(password.type).toBe("password");
  expect(password.value).toBe("my secret 123");
  expect(server.sent("/auth/v1/token")).toEqual([]); // the form was not sent
  expect(server.sent("/auth/v1/signup")).toEqual([]);
});

test("a visible password can be used to log in", async () => {
  const user = await openApp();
  await user.click(await screen.findByRole("button", { name: "Show password" }));
  await logIn(user);
  await screen.findByRole("dialog");
});

test("the welcome guide shows once per user and can be reopened", async () => {
  const user = await openApp();
  await logIn(user);
  const guide = await screen.findByRole("dialog");
  expect(within(guide).getAllByText("Example:")).toHaveLength(FEATURES.length);
  expect(guide.textContent).not.toMatch(/\b(MCP|LLM|API|orchestration|simulation engine)\b/i);
  await user.click(within(guide).getByRole("button", { name: "Got it" }));
  expect(screen.queryByRole("dialog")).toBeNull();

  await user.click(screen.getByRole("button", { name: "How to use" }));
  await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Got it" }));

  await user.click(screen.getByRole("button", { name: "Log out" }));
  await logIn(user);
  await screen.findByRole("heading", { name: "My Profile" });
  expect(screen.queryByRole("dialog")).toBeNull();

  await user.click(screen.getByRole("button", { name: "Log out" }));
  await logIn(user, "bob"); // a different person sees it
  await screen.findByRole("dialog");
});

test("each guide feature has exactly one example", () => {
  for (const feature of FEATURES) {
    expect(Boolean(feature.ask) !== Boolean(feature.example)).toBe(true);
  }
});

test("navigation keeps unsaved text on both pages", async () => {
  const user = await openSignedIn();
  await user.type(screen.getByLabelText("Monthly salary (₹)"), "500");
  await user.click(screen.getByRole("link", { name: "AI Assistant" }));
  await screen.findByRole("heading", { name: "AI Assistant" });
  await user.type(screen.getByLabelText("Your message"), "draft");
  await user.click(screen.getByRole("link", { name: "My Profile" }));
  await screen.findByRole("heading", { name: "My Profile" });
  expect(screen.getByLabelText("Monthly salary (₹)").value).toBe("500");
  expect(screen.getByLabelText("Your message").value).toBe("draft");
});

test("after logout the next user sees nothing from the previous one", async () => {
  server.profiles.alice = { ...EMPTY_PROFILE, monthly_salary: 98765, fixed_expenses: { AliceRent: 1 } };
  server.onChat = (name) => `Private answer for ${name}`;
  const user = await openAssistant("alice");
  await ask(user, "Alice question");
  await screen.findByText("Private answer for alice");

  await user.click(screen.getByRole("button", { name: "Log out" }));
  expect((await screen.findByRole("status")).textContent).toMatch("logged out");
  const before = server.requests.length;
  await logIn(user, "bob");
  await user.click(await screen.findByRole("button", { name: "Got it" }));
  await screen.findByRole("heading", { name: "My Profile" });

  expect(document.body.textContent).not.toMatch(/alice/i);
  expect(screen.queryByDisplayValue("98765")).toBeNull();
  expect(screen.queryByDisplayValue("AliceRent")).toBeNull();
  const afterLogin = server.requests.slice(before).filter(({ path }) => path.startsWith("/api"));
  expect(afterLogin.every(({ token }) => token === "token-bob")).toBe(true);
});

test("an expired login returns to the login page", async () => {
  const user = await openAssistant();
  server.fail["/api/chat"] = { status: 401, detail: "Invalid or expired access token." };
  await ask(user, "Hello");
  expect((await screen.findByRole("status")).textContent).toMatch("session has expired");
  await waitFor(() => expect(localStorage.getItem("finance-login")).toBeNull());
});

test("secret Supabase keys are refused", () => {
  const oldKey = (role) => `x.${btoa(JSON.stringify({ role }))}.x`;
  expect(() => checkPublicKey("sb_secret_x")).toThrow();
  expect(() => checkPublicKey(oldKey("service_role"))).toThrow();
  checkPublicKey("sb_publishable_x");
  checkPublicKey(oldKey("anon"));
});
