// Starts the tests (npm test). VS Code on Windows may open the terminal in
// "d:\..." instead of "D:\...". Vitest then loads itself twice and fails, so
// the folder's real spelling is used here.
import { spawnSync } from "node:child_process";
import { realpathSync } from "node:fs";

const folder = realpathSync.native(process.cwd());
const { status } = spawnSync(
  process.execPath,
  ["node_modules/vitest/vitest.mjs", "run", ...process.argv.slice(2)],
  { cwd: folder, stdio: "inherit" }
);
process.exit(status ?? 1);
