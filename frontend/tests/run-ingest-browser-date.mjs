/**
 * Bundle the ingest-panel tests and run them in two browser timezones whose
 * local calendar day is not the UTC day.
 *
 *   cd frontend && npm install && npm install --no-save jsdom esbuild
 *   python3 -m pip install --target /tmp/pydeps pydantic fastapi structlog requests tenacity xmltodict python-dotenv pymongo redis
 *   node tests/run-ingest-browser-date.mjs
 */
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import esbuild from "esbuild";

const frontendRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const outfile = path.join(frontendRoot, "tests/.tmp-ingest-browser-date.test.mjs");

const cases = [
  {
    tz: "Pacific/Auckland",
    instant: "2026-11-29T14:00:00.000Z",
  },
  {
    tz: "America/Los_Angeles",
    instant: "2026-11-29T07:00:00.000Z",
  },
];

await esbuild.build({
  absWorkingDir: frontendRoot,
  entryPoints: ["tests/ingest-browser-date.test.tsx"],
  bundle: true,
  format: "esm",
  platform: "node",
  outfile,
  jsx: "automatic",
  target: "node22",
  external: ["jsdom"],
  alias: {
    "@": frontendRoot,
  },
  plugins: [
    {
      name: "capture-api-client",
      setup(build) {
        const capture = path.join(frontendRoot, "tests/api-capture.ts");
        const redirect = (args) => (args.path.includes("api-capture") ? undefined : { path: capture });
        build.onResolve({ filter: /^@\/lib\/api$/ }, redirect);
        build.onResolve({ filter: /\/lib\/api(?:\.ts)?$/ }, redirect);
      },
    },
  ],
});

let failed = 0;
for (const item of cases) {
  process.stderr.write(`\n== ${item.tz} at ${item.instant} ==\n`);
  const result = spawnSync(process.execPath, ["--test", outfile], {
    cwd: frontendRoot,
    encoding: "utf8",
    env: {
      ...process.env,
      TZ: item.tz,
      INGEST_TEST_INSTANT: item.instant,
    },
  });
  process.stdout.write(result.stdout ?? "");
  process.stderr.write(result.stderr ?? "");
  if (result.status !== 0) failed += 1;
}

fs.rmSync(outfile, { force: true });
process.exit(failed === 0 ? 0 : 1);
