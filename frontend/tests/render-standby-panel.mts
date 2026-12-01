/**
 * Render the real StandbyPanel for a standby-list payload.
 *
 * This file does not decide whether a priority code is visible. It seeds the
 * same query the panel issues and prints the markup the component returns.
 *
 * Usage:
 *   npx --yes tsx --tsconfig tests/tsconfig.json tests/render-standby-panel.mts <input.json> <output.html>
 */
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { StandbyPanel } from "../components/dashboard/standby-panel";

// StandbyPanel is transpiled to CommonJS, so it loads its own copy of
// React Query unless this renderer uses that same require cache.
const require = createRequire(import.meta.url);
const React = require("react") as typeof import("react");
const { renderToStaticMarkup } = require("react-dom/server") as typeof import("react-dom/server");
const { QueryClient, QueryClientProvider } = require("@tanstack/react-query") as typeof import("@tanstack/react-query");
const { createElement } = React;

interface RenderInput {
  flightNumber: string;
  origin: string;
  date: string;
  snapshotSequence: number | null;
  response: unknown;
}

const inputPath = process.argv[2];
const outputPath = process.argv[3];
if (!inputPath || !outputPath) {
  process.stderr.write("usage: render-standby-panel.mts <input.json> <output.html>\n");
  process.exit(2);
}

const payload = JSON.parse(readFileSync(inputPath, "utf8")) as RenderInput;
const client = new QueryClient({
  defaultOptions: { queries: { retry: false } },
});
client.setQueryData(
  ["standby", payload.flightNumber, payload.origin, payload.date, payload.snapshotSequence],
  payload.response,
);

const html = renderToStaticMarkup(
  createElement(QueryClientProvider, {
    client,
    children: createElement(StandbyPanel, {
      flightNumber: payload.flightNumber,
      origin: payload.origin,
      date: payload.date,
      snapshotSequence: payload.snapshotSequence,
    }),
  }),
);

writeFileSync(outputPath, html);
