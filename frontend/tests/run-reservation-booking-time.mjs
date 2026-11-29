/**
 * Run the reservation-card clock test in time zones west and east of UTC.
 * A formatter that shifts the Sabre timestamp through the process zone fails
 * at least one of them. A date-only formatter fails both.
 */
import { spawnSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const frontendRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const testFile = path.join(frontendRoot, "tests", "reservation-booking-time.test.mjs");
const zones = ["Pacific/Honolulu", "Pacific/Kiritimati"];

let failed = false;
for (const tz of zones) {
  process.stdout.write(`\n=== TZ=${tz} ===\n`);
  const result = spawnSync(
    process.execPath,
    ["--import", "tsx", "--import", "./tests/register-dom.mjs", "--test", "--test-force-exit", testFile],
    {
      cwd: frontendRoot,
      env: { ...process.env, TZ: tz, NEXT_PUBLIC_API_URL: "http://127.0.0.1:8000" },
      stdio: "inherit",
    },
  );
  if (result.status !== 0) failed = true;
}

process.exit(failed ? 1 : 0);
