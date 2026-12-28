import { screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { EMPTY_PROFILE } from "./fakeServer.js";
import { ask, logIn, openApp, openAssistant, openSignedIn } from "./helpers.jsx";

const group = (name) => within(screen.getByRole("group", { name }));
const save = (user) => user.click(screen.getByRole("button", { name: "Save and continue" }));

test("saves the profile, updates the summary and opens the assistant", async () => {
  const user = await openSignedIn();
  await user.type(screen.getByLabelText("Monthly salary (₹)"), "60000.50");
  await user.click(group("Fixed expenses").getByRole("button", { name: "+ Add expense" }));
  await user.type(group("Fixed expenses").getByLabelText("Expense name"), "Rent");
  await user.type(group("Fixed expenses").getByLabelText(/Monthly amount/), "15000");
  expect(screen.getByText("₹45,000.50")).toBeTruthy(); // left each month
  await save(user);

  await screen.findByRole("heading", { name: "AI Assistant" });
  expect(server.sent("/api/profile").find(({ body }) => body).body).toEqual({
    profile: { ...EMPTY_PROFILE, monthly_salary: 60000.5, fixed_expenses: { Rent: 15000 } },
    loaded_profile: EMPTY_PROFILE,
  });
});

test("incomplete and repeated expenses are explained and not saved", async () => {
  const user = await openSignedIn();
  const add = (name) => user.click(group(name).getByRole("button", { name: "+ Add expense" }));
  await add("Fixed expenses");
  await user.type(group("Fixed expenses").getByLabelText("Expense name"), "Rent");
  await save(user);
  expect(screen.getByRole("alert").textContent).toMatch("enter a monthly amount for “Rent”");

  await user.type(group("Fixed expenses").getByLabelText(/Monthly amount/), "1");
  await add("Other expenses");
  await user.type(group("Other expenses").getByLabelText("Expense name"), " rent ");
  await user.type(group("Other expenses").getByLabelText(/Monthly amount/), "2");
  await save(user);
  expect(screen.getByRole("alert").textContent).toMatch("more than once");
  expect(server.sent("/api/profile").some(({ body }) => body)).toBe(false);
});

test("a saved expense can be removed", async () => {
  server.profiles.alice = { ...EMPTY_PROFILE, fixed_expenses: { Rent: 5, Loan: 7 } };
  const user = await openSignedIn();
  await user.click(screen.getByRole("button", { name: "Remove Rent" }));
  await save(user);
  await waitFor(() => expect(server.profiles.alice.fixed_expenses).toEqual({ Loan: 7 }));
});

test("if the profile cannot be loaded, no empty form is offered", async () => {
  server.fail["/api/profile"] = { status: 503, detail: "The database is unavailable." };
  const user = await openApp();
  await logIn(user);
  await user.click(await screen.findByRole("button", { name: "Got it" }));
  expect((await screen.findByRole("alert")).textContent).toMatch("The database is unavailable.");
  expect(screen.queryByRole("button", { name: "Save and continue" })).toBeNull();

  server.fail = {};
  await user.click(screen.getByRole("button", { name: "Try again" }));
  await screen.findByRole("button", { name: "Save and continue" });
});

test("changes made by the assistant appear in the form", async () => {
  server.onChat = (name) => {
    server.profiles[name] = { ...EMPTY_PROFILE, flexible_expenses: { Gym: 1500 } };
    return "Added";
  };
  const user = await openAssistant();
  await ask(user, "Add gym");
  await screen.findByText("Added");
  expect(await screen.findByDisplayValue("Gym")).toBeTruthy();
});

test("unsaved edits are kept, but may not overwrite the assistant's changes", async () => {
  server.onChat = (name) => {
    server.profiles[name] = { ...EMPTY_PROFILE, flexible_expenses: { Gym: 1500 } };
    return "Added";
  };
  const user = await openSignedIn();
  await user.type(screen.getByLabelText("Monthly salary (₹)"), "500");
  await user.click(screen.getByRole("link", { name: "AI Assistant" }));
  await screen.findByRole("heading", { name: "AI Assistant" });
  await ask(user, "Add gym");
  await user.click(screen.getByRole("link", { name: "My Profile" }));

  const load = await screen.findByRole("button", { name: "Load latest profile" });
  expect(screen.getByLabelText("Monthly salary (₹)").value).toBe("500");
  expect(screen.getByRole("button", { name: "Save and continue" }).disabled).toBe(true);
  await user.click(load);
  expect(await screen.findByDisplayValue("Gym")).toBeTruthy();
  expect(screen.getByLabelText("Monthly salary (₹)").value).toBe("");
});

test("a save refused by the server as out of date is explained", async () => {
  const user = await openSignedIn();
  server.fail["/api/profile"] = { status: 409, detail: "changed" };
  await save(user);
  await screen.findByRole("button", { name: "Load latest profile" });
});
