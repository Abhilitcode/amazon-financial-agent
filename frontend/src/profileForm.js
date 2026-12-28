// Converts between the saved profile (numbers) and the form (typed text).

export const CATEGORIES = [
  { field: "fixed_expenses", title: "Fixed expenses", hint: "The same every month", example: "e.g. Rent, Internet, Loan EMI" },
  { field: "essential_expenses", title: "Essential expenses", hint: "Things you need", example: "e.g. Groceries, Electricity" },
  { field: "flexible_expenses", title: "Flexible expenses", hint: "Things you could cut back on", example: "e.g. Dining out, Gym" },
  { field: "other_expenses", title: "Other expenses", hint: "Anything else", example: "e.g. Gifts, Donations" },
];

export const NUMBER_FIELDS = [
  "monthly_salary",
  "other_income",
  "current_savings",
  "monthly_savings_goal",
  "minimum_buffer",
];

let nextRowId = 1;

export function newRow(name = "", amount = "") {
  return { id: nextRowId++, name, amount: String(amount) };
}

export function profileToForm(profile) {
  const form = {};
  for (const field of NUMBER_FIELDS) {
    form[field] = profile[field] ? String(profile[field]) : "";
  }
  for (const { field } of CATEGORIES) {
    form[field] = Object.entries(profile[field]).map(([name, amount]) => newRow(name, amount));
  }
  return form;
}

// Throws an Error with a message for the user if a row is incomplete.
export function formToProfile(form) {
  const profile = {};
  for (const field of NUMBER_FIELDS) profile[field] = Number(form[field]);

  const seen = new Set();
  for (const { field, title } of CATEGORIES) {
    const entries = [];
    for (const row of form[field]) {
      const name = row.name.trim();
      if (!name && row.amount === "") continue; // an empty row is ignored
      if (!name) throw new Error(`${title}: enter a name for the ${rupees(row.amount)} expense, or remove that row.`);
      if (row.amount === "") throw new Error(`${title}: enter a monthly amount for “${name}”, or remove that row.`);
      if (seen.has(name.toLowerCase())) throw new Error(`“${name}” appears more than once. Use each expense name only once.`);
      seen.add(name.toLowerCase());
      entries.push([name, Number(row.amount)]);
    }
    profile[field] = Object.fromEntries(entries);
  }
  return profile;
}

export function sameProfile(a, b) {
  const text = (profile) =>
    JSON.stringify([
      NUMBER_FIELDS.map((field) => profile[field]),
      CATEGORIES.map(({ field }) => Object.entries(profile[field]).sort()),
    ]);
  return text(a) === text(b);
}

export function hasUnsavedEdits(form, savedProfile) {
  try {
    return !sameProfile(formToProfile(form), savedProfile);
  } catch {
    return true; // an incomplete row is an edit
  }
}

export function isEmptyProfile(profile) {
  return (
    NUMBER_FIELDS.every((field) => !profile[field]) &&
    CATEGORIES.every(({ field }) => Object.keys(profile[field]).length === 0)
  );
}

export function rupees(amount) {
  return Number(amount).toLocaleString("en-IN", {
    style: "currency",
    currency: "INR",
    minimumFractionDigits: Number.isInteger(Number(amount)) ? 0 : 2,
    maximumFractionDigits: 2,
  });
}
