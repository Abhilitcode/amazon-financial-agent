import { useEffect, useState } from "react";
import AssistantPage from "./AssistantPage.jsx";
import LoginPage from "./LoginPage.jsx";
import ProfilePage from "./ProfilePage.jsx";
import WelcomeGuide from "./WelcomeGuide.jsx";
import { logOut, supabase } from "./supabase.js";

export default function App() {
  const [session, setSession] = useState(undefined); // undefined = still checking

  useEffect(() => {
    if (!supabase) return;
    // Also called straight away with the saved login, if there is one.
    const { data } = supabase.auth.onAuthStateChange((_event, newSession) =>
      setSession(newSession)
    );
    return () => data.subscription.unsubscribe();
  }, []);

  if (!supabase) {
    return <p className="alert error page">Login is not set up. Please contact the administrator.</p>;
  }
  if (session === undefined) return <p className="loading">Loading…</p>;
  if (!session) return <LoginPage />;

  // key: a different user always starts with fresh screens, so nothing from
  // the previous user (chat, form, audio) can remain.
  return <SignedIn key={session.user.id} user={session.user} />;
}

function currentPage() {
  return window.location.hash === "#assistant" ? "assistant" : "profile";
}

function SignedIn({ user }) {
  const welcomeKey = `welcome-seen:${user.id}`;
  const [page, setPage] = useState(currentPage);
  const [guideOpen, setGuideOpen] = useState(() => !localStorage.getItem(welcomeKey));
  const [profile, setProfile] = useState(null);
  const [chatCount, setChatCount] = useState(0);

  // The page is part of the address, so the browser's Back button works.
  useEffect(() => {
    const update = () => {
      setPage(currentPage());
      window.scrollTo(0, 0);
    };
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);

  function closeGuide() {
    localStorage.setItem(welcomeKey, "yes");
    setGuideOpen(false);
  }

  function leave() {
    sessionStorage.setItem("login-notice", "You have been logged out.");
    window.location.hash = "";
    logOut();
  }

  const link = (name, label) => (
    <a href={`#${name}`} aria-current={page === name ? "page" : undefined}>
      {label}
    </a>
  );

  return (
    <>
      <header className="topbar">
        <div className="topbar-inner">
          <span className="brand"><span className="logo">₹</span> Smart Finance Hub</span>
          <nav aria-label="Main">
            {link("profile", "My Profile")}
            {link("assistant", "AI Assistant")}
          </nav>
          <div className="account">
            <button className="quiet" onClick={() => setGuideOpen(true)}>How to use</button>
            <span className="email" title={user.email}>{user.email}</span>
            <button className="quiet" onClick={leave}>Log out</button>
          </div>
        </div>
      </header>

      {/* Both pages stay loaded, so typed text and the chat are kept. */}
      <main className="page" hidden={page !== "profile"}>
        <ProfilePage
          active={page === "profile"}
          chatCount={chatCount}
          onProfile={setProfile}
          onSaved={() => (window.location.hash = "assistant")}
        />
      </main>
      <main className="page" hidden={page !== "assistant"}>
        <AssistantPage
          active={page === "assistant"}
          profile={profile}
          userId={user.id}
          onChat={() => setChatCount((count) => count + 1)}
        />
      </main>

      <footer>Results are estimates to help you plan. They are not professional financial advice.</footer>
      {guideOpen && <WelcomeGuide onClose={closeGuide} />}
    </>
  );
}
