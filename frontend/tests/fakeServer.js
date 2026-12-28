// Stands in for Supabase login and for our FastAPI backend. No network.
// The real Supabase library runs against it.

export const EMPTY_PROFILE = {
  monthly_salary: 0, other_income: 0, current_savings: 0,
  fixed_expenses: {}, essential_expenses: {}, flexible_expenses: {}, other_expenses: {},
  monthly_savings_goal: 0, minimum_buffer: 0,
};

const reply = (body, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

export function createFakeServer() {
  const server = {
    requests: [], // { path, token, body, language } (language: from the address)
    profiles: { alice: EMPTY_PROFILE, bob: EMPTY_PROFILE },
    fail: {}, // path -> { status, detail }
    onChat: () => "Fake answer",
    async fetch(url, options = {}) {
      const { pathname, searchParams } = new URL(url, "http://localhost");
      const token = new Headers(options.headers).get("Authorization")?.replace("Bearer ", "");
      const body = typeof options.body === "string" ? JSON.parse(options.body) : options.body;
      server.requests.push({ path: pathname, token, body, language: searchParams.get("language") });

      if (pathname === "/auth/v1/token") {
        const name = body.email.split("@")[0];
        if (body.password !== "correct-password") {
          return reply({ code: 400, error_code: "invalid_credentials", msg: "internal text" }, 400);
        }
        return reply({
          access_token: `token-${name}`, refresh_token: `refresh-${name}`,
          token_type: "bearer", expires_in: 3600,
          expires_at: Math.floor(Date.now() / 1000) + 3600,
          user: { id: `id-${name}`, email: body.email },
        });
      }
      if (pathname === "/auth/v1/signup") return reply({ id: "new", email: body.email });
      if (pathname === "/auth/v1/logout") return new Response(null, { status: 204 });

      const user = token?.replace("token-", "");
      if (!(user in server.profiles)) return reply({ detail: "Invalid or expired access token." }, 401);
      const failure = server.fail[pathname];
      if (failure) return reply({ detail: failure.detail }, failure.status);

      if (pathname === "/api/profile") {
        if (body) server.profiles[user] = body.profile;
        return reply(server.profiles[user]);
      }
      if (pathname === "/api/chat") return reply({ answer: await server.onChat(user, body), response_id: "r" });
      if (pathname === "/api/speech/languages") {
        return reply(["English", "Hindi", "Hinglish", "Marathi", "Gujarati", "Odia", "Kannada"]);
      }
      if (pathname === "/api/speech/transcribe") return reply({ text: "माझी बचत किती आहे?" });
      if (pathname === "/api/speech/speak") return new Response("RIFF");
      throw new Error(`Unexpected request: ${pathname}`);
    },
    sent: (path) => server.requests.filter((request) => request.path === path),
  };
  return server;
}
