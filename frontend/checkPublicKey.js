// Stops the build if a secret Supabase key was put in the public setting.
// Same rule as src/engine/supabase_config.py.
export function checkPublicKey(key) {
  if (key.startsWith("sb_publishable_")) return;

  let role = null;
  try {
    role = JSON.parse(Buffer.from(key.split(".")[1], "base64url").toString()).role;
  } catch {
    // Not an old-style key: refused below.
  }
  if (role !== "anon") {
    throw new Error(
      "SUPABASE_PUBLISHABLE_KEY is not a public key. Never use a secret or service_role key here."
    );
  }
}
