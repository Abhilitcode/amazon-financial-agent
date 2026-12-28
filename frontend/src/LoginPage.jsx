import { useState } from "react";
import { supabase } from "./supabase.js";

// The same messages as the existing login (streamlit_auth.py).
const RATE_LIMITED = "Too many attempts. Please wait a few minutes and try again.";
const ACCOUNT_EXISTS = "An account may already exist for this email address. Please try logging in instead.";
const MESSAGES = {
  invalid_credentials: "Invalid email or password.",
  email_not_confirmed: "Please confirm your email address first. Check your inbox for the confirmation link.",
  email_address_invalid: "Please enter a valid email address.",
  validation_failed: "Please enter a valid email address.",
  weak_password: "That password does not meet the password requirements. Please choose a longer or stronger password.",
  user_already_exists: ACCOUNT_EXISTS,
  email_exists: ACCOUNT_EXISTS,
  signup_disabled: "New sign-ups are currently disabled.",
  over_request_rate_limit: RATE_LIMITED,
  over_email_send_rate_limit: RATE_LIMITED,
};

function loginErrorText(error, creating) {
  if (error.name === "AuthRetryableFetchError") {
    return "The sign-in service could not be reached. Please try again shortly.";
  }
  return MESSAGES[error.code] ?? (creating ? "Sign-up failed. Please try again." : "Login failed. Please try again.");
}

function takeNotice() {
  return sessionStorage.getItem("login-notice");
}

export default function LoginPage() {
  const [creating, setCreating] = useState(false);
  const [notice, setNotice] = useState(takeNotice);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  function switchTo(value) {
    setCreating(value);
    setError(null);
    setNotice(null);
  }

  async function submit(event) {
    event.preventDefault();
    const { email: emailInput, password: passwordInput } = event.target.elements;
    const email = emailInput.value.trim();
    const password = passwordInput.value;

    setBusy(true);
    setError(null);
    setNotice(null);
    sessionStorage.removeItem("login-notice");
    try {
      const { data, error: failure } = creating
        ? await supabase.auth.signUp({ email, password })
        : await supabase.auth.signInWithPassword({ email, password });

      if (failure) {
        setError(loginErrorText(failure, creating));
      } else if (!data.session) {
        // The same message whether or not the address is already registered.
        setCreating(false);
        setNotice("Check your email for a confirmation link. After confirming, come back and log in.");
      }
      // Otherwise App.jsx is told about the new login and changes the screen.
    } catch {
      setError(creating ? "Sign-up failed. Please try again." : "Login failed. Please try again.");
    }
    passwordInput.value = "";
    setBusy(false);
  }

  return (
    <main className="login">
      <div className="login-intro">
        <span className="brand"><span className="logo">₹</span> Smart Finance Hub</span>
        <h1>Plan your money with confidence</h1>
        <p>Add your income and expenses, then ask questions in your own words, by typing or speaking.</p>
      </div>
      <div className="card login-card">
        <div className="tabs">
          <button aria-pressed={!creating} onClick={() => switchTo(false)}>Log in</button>
          <button aria-pressed={creating} onClick={() => switchTo(true)}>Create account</button>
        </div>
        {notice && <p className="alert info" role="status">{notice}</p>}
        {error && <p className="alert error" role="alert">{error}</p>}
        <form onSubmit={submit}>
          <label>
            Email
            <input name="email" type="email" autoComplete="email" required />
          </label>
          <PasswordField key={creating ? "create" : "log-in"} creating={creating} />
          <button className="primary wide" disabled={busy}>
            {busy ? "Please wait…" : creating ? "Create my account" : "Log in to my account"}
          </button>
        </form>
      </div>
    </main>
  );
}

function PasswordField({ creating }) {
  const [visible, setVisible] = useState(false);

  // The button is outside the label, so a screen reader reads the field's
  // name as just "Password". Only the input's type changes, never its text.
  return (
    <div className="password-field">
      <label htmlFor="password">Password</label>
      <div className="password-box">
        <input
          id="password"
          name="password"
          type={visible ? "text" : "password"}
          autoComplete={creating ? "new-password" : "current-password"}
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          minLength={creating ? 8 : undefined}
          aria-describedby={creating ? "password-hint" : undefined}
          required
        />
        <button
          type="button"
          aria-label={visible ? "Hide password" : "Show password"}
          onClick={() => setVisible(!visible)}
        >
          <EyeIcon crossedOut={visible} />
        </button>
      </div>
      {creating && <small id="password-hint">Use at least 8 characters.</small>}
    </div>
  );
}

function EyeIcon({ crossedOut }) {
  return (
    <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor"
      strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z" />
      <circle cx="12" cy="12" r="3" />
      {crossedOut && <path d="M3 3l18 18" />}
    </svg>
  );
}
