import { createClient } from "@supabase/supabase-js";

const STORAGE_KEY = "finance-login";

// Used ONLY for login. All financial data goes through our own API.
// Supabase keeps the login in this browser and renews it automatically.
export const supabase =
  __SUPABASE_URL__ && __SUPABASE_KEY__
    ? createClient(__SUPABASE_URL__, __SUPABASE_KEY__, {
        auth: { flowType: "pkce", storageKey: STORAGE_KEY },
      })
    : null;

// "local" logs out this browser only, not the user's other devices.
export async function logOut() {
  const { error } = await supabase.auth.signOut({ scope: "local" });
  if (error) {
    // Supabase could not be reached: still forget the login here.
    localStorage.removeItem(STORAGE_KEY);
    window.location.reload();
  }
}
