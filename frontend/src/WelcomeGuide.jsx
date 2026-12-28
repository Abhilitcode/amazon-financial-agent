import { useEffect, useRef } from "react";
import { FEATURES } from "./features.js";

export default function WelcomeGuide({ onClose }) {
  const dialog = useRef(null);

  // showModal() keeps the keyboard inside the popup and lets Escape close it.
  useEffect(() => dialog.current.showModal(), []);

  return (
    <dialog ref={dialog} className="guide" aria-labelledby="guide-title" onClose={onClose}>
      <div className="guide-body">
        <h2 id="guide-title">Welcome! Here is how to use the app</h2>
        <ol className="steps">
          <li><strong>First, fill in My Profile.</strong> Enter your income, savings and monthly expenses, then save.</li>
          <li><strong>Then open AI Assistant.</strong> Ask questions in your own words. The answers use the details in your profile.</li>
        </ol>
        <h3>What you can do</h3>
        <ul className="features">
          {FEATURES.map((feature) => (
            <li key={feature.title}>
              <strong>{feature.title}</strong>
              <p>{feature.text}</p>
              <p className="example">
                <b>Example:</b> {feature.ask ? `“${feature.ask}”` : feature.example}
              </p>
            </li>
          ))}
        </ul>
      </div>
      <div className="guide-actions">
        <span>You can open this again from “How to use”.</span>
        <button className="primary" autoFocus onClick={() => dialog.current.close()}>Got it</button>
      </div>
    </dialog>
  );
}
