import { useEffect, useRef, useState } from "react";
import { errorText, getProfile, saveProfile } from "./api.js";
import {
  CATEGORIES,
  formToProfile,
  hasUnsavedEdits,
  newRow,
  profileToForm,
  rupees,
  sameProfile,
} from "./profileForm.js";

const OUTDATED =
  "The assistant changed your saved profile, and this page has edits you have not saved. " +
  "Load the latest profile before saving. This replaces your unsaved edits.";

export default function ProfilePage({ active, chatCount, onProfile, onSaved }) {
  const [form, setForm] = useState(null); // what the user sees
  const [message, setMessage] = useState(null); // { type, text }
  const [outdated, setOutdated] = useState(false);
  const [saving, setSaving] = useState(false);

  const saved = useRef(null); // the saved profile this form came from
  const latestForm = useRef(null); // the newest form, for use after waiting
  const latestCheck = useRef(0); // answers to older checks are ignored
  latestForm.current = form;

  function show(profile) {
    saved.current = profile;
    setForm(profileToForm(profile));
    setOutdated(false);
    onProfile(profile);
  }

  // Load the profile, or check whether the assistant changed it.
  async function refresh({ replaceEdits = false } = {}) {
    const check = ++latestCheck.current;
    try {
      const profile = await getProfile();
      if (check !== latestCheck.current) return;

      if (!saved.current || replaceEdits) {
        show(profile);
        setMessage(null);
      } else if (!sameProfile(profile, saved.current)) {
        if (hasUnsavedEdits(latestForm.current, saved.current)) {
          setOutdated(true);
        } else {
          show(profile);
          setMessage({ type: "info", text: "Your profile now shows the latest changes made by the assistant." });
        }
      }
    } catch (error) {
      if (check === latestCheck.current) setMessage({ type: "error", text: errorText(error) });
    }
  }

  useEffect(() => {
    refresh();
  }, [active, chatCount]);

  async function submit(event) {
    event.preventDefault();
    let profile;
    try {
      profile = formToProfile(form);
    } catch (error) {
      setMessage({ type: "error", text: error.message });
      return;
    }

    latestCheck.current++; // a check still in progress would be out of date
    setSaving(true);
    setMessage(null);
    try {
      show(await saveProfile(profile, saved.current));
      setMessage({ type: "success", text: "Your profile is saved." });
      onSaved();
    } catch (error) {
      if (error.status === 409) setOutdated(true);
      else setMessage({ type: "error", text: errorText(error) });
    }
    setSaving(false);
  }

  if (!form) {
    if (!message) return <p className="loading">Loading your profile…</p>;
    // No form without the saved values: saving it could erase them.
    return (
      <div className="alert error" role="alert">
        {message.text}{" "}
        <button onClick={() => { setMessage(null); refresh(); }}>Try again</button>
      </div>
    );
  }

  const setField = (field, value) => setForm((old) => ({ ...old, [field]: value }));
  const setRow = (field, id, change) =>
    setForm((old) => ({
      ...old,
      [field]: old[field].map((row) => (row.id === id ? { ...row, ...change } : row)),
    }));

  const money = (field, label, hint) => (
    <label>
      {label}
      <MoneyInput value={form[field]} placeholder="0" onChange={(value) => setField(field, value)} />
      {hint && <small>{hint}</small>}
    </label>
  );

  const total = (rows) => rows.reduce((sum, row) => sum + Number(row.amount), 0);
  const income = Number(form.monthly_salary) + Number(form.other_income);
  const expenses = CATEGORIES.reduce((sum, { field }) => sum + total(form[field]), 0);
  const left = income - expenses;

  return (
    <>
      <h1>My Profile</h1>
      <p className="lead">Fill in your details and press <b>Save and continue</b>. The assistant uses them to answer your questions.</p>

      <div className="summary" aria-label="Monthly summary">
        <div className="card"><span>Monthly income</span><strong>{rupees(income)}</strong></div>
        <div className="card"><span>Monthly expenses</span><strong>{rupees(expenses)}</strong></div>
        <div className="card">
          <span>Left each month</span>
          <strong className={left < 0 ? "negative" : "positive"}>{rupees(left)}</strong>
        </div>
      </div>

      <form onSubmit={submit}>
        <fieldset disabled={saving}>
          <section className="card">
            <h2>1. Income and savings</h2>
            <div className="fields">
              {money("monthly_salary", "Monthly salary (₹)")}
              {money("other_income", "Other monthly income (₹)", "For example, rent you receive")}
              {money("current_savings", "Current savings (₹)")}
            </div>
          </section>

          <section className="card">
            <h2>2. Monthly expenses</h2>
            <div className="categories">
              {CATEGORIES.map(({ field, title, hint, example }) => (
                <div className="category" key={field} role="group" aria-label={title}>
                  <h3>{title} <span>{rupees(total(form[field]))}</span></h3>
                  <small>{hint}</small>
                  {form[field].map((row) => (
                    <div className="expense" key={row.id}>
                      <input
                        aria-label="Expense name"
                        placeholder={example}
                        maxLength={100}
                        value={row.name}
                        onChange={(event) => setRow(field, row.id, { name: event.target.value })}
                      />
                      <MoneyInput
                        label="Monthly amount in rupees"
                        placeholder="₹ a month"
                        value={row.amount}
                        onChange={(amount) => setRow(field, row.id, { amount })}
                      />
                      <button
                        type="button"
                        className="remove"
                        aria-label={`Remove ${row.name || "expense"}`}
                        onClick={() => setField(field, form[field].filter((other) => other.id !== row.id))}
                      >
                        ✕
                      </button>
                    </div>
                  ))}
                  <button type="button" onClick={() => setField(field, [...form[field], newRow()])}>
                    + Add expense
                  </button>
                </div>
              ))}
            </div>
          </section>

          <section className="card">
            <h2>3. Savings targets</h2>
            <div className="fields">
              {money("monthly_savings_goal", "Monthly savings goal (₹)", "How much you want to save each month")}
              {money("minimum_buffer", "Emergency money (₹)", "Savings you never want to go below")}
            </div>
          </section>
        </fieldset>

        {message && (
          <p className={`alert ${message.type}`} role={message.type === "error" ? "alert" : "status"}>{message.text}</p>
        )}
        {outdated && (
          <div className="alert warning" role="alert">
            {OUTDATED}{" "}
            <button type="button" onClick={() => refresh({ replaceEdits: true })}>Load latest profile</button>
          </div>
        )}
        <button className="primary wide" disabled={saving || outdated}>
          {saving ? "Saving…" : "Save and continue"}
        </button>
      </form>
    </>
  );
}

function MoneyInput({ label, value, placeholder, onChange }) {
  return (
    <input
      type="number"
      inputMode="decimal"
      min="0"
      max="999999999999.99"
      step="0.01"
      aria-label={label}
      placeholder={placeholder}
      value={value}
      onChange={(event) => onChange(event.target.value)}
      // Otherwise scrolling the page could change the amount by accident.
      onWheel={(event) => event.target.blur()}
    />
  );
}
