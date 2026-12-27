import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import { loadEnv } from "vite";
import { defineConfig } from "vitest/config";
import { checkPublicKey } from "./checkPublicKey.js";

const projectRoot = fileURLToPath(new URL("..", import.meta.url));

// Fictional. Tests never read the real .env file.
const TEST_SETTINGS = {
  SUPABASE_URL: "https://example-test-project.supabase.co",
  SUPABASE_PUBLISHABLE_KEY: "sb_publishable_FAKE_TEST_KEY_123",
};

export default defineConfig(({ mode }) => {
  // Reads ONLY these two settings from the project's .env file. Everything
  // in the frontend is visible to visitors, so the OpenAI and Sarvam keys
  // must never be added here.
  const names = ["SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY"];
  const env = mode === "test" ? TEST_SETTINGS : loadEnv(mode, projectRoot, names);
  const key = (env.SUPABASE_PUBLISHABLE_KEY ?? "").trim();
  if (key) checkPublicKey(key);

  return {
    plugins: [react()],
    define: {
      __SUPABASE_URL__: JSON.stringify((env.SUPABASE_URL ?? "").trim().replace(/\/+$/, "")),
      __SUPABASE_KEY__: JSON.stringify(key),
    },
    server: {
      // /api/chat -> http://127.0.0.1:8000/chat, the same rule as Nginx.
      proxy: {
        "/api": {
          target: "http://127.0.0.1:8000",
          rewrite: (path) => path.replace(/^\/api/, ""),
        },
      },
    },
    test: {
      environment: "jsdom",
      include: ["tests/**/*.test.{js,jsx}"],
      setupFiles: "tests/setup.js",
    },
  };
});
