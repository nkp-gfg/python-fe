import { build } from "esbuild";
import { createRequire } from "node:module";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(here, "../..");
const outfile = path.join(mkdtempSync(path.join(tmpdir(), "briefing-score-")), "bundle.cjs");

await build({
  entryPoints: [path.join(here, "entry.tsx")],
  bundle: true,
  platform: "node",
  format: "cjs",
  outfile,
  jsx: "automatic",
  absWorkingDir: here,
  nodePaths: [path.join(here, "node_modules")],
  alias: {
    "@": frontendRoot,
  },
  logLevel: "silent",
});

await import(pathToFileURL(outfile).href);
