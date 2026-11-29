/**
 * The reservations table must show a seated child as CHD.
 *
 * Sabre stores that traveler as nameType S with a reference number that
 * starts with C. The table currently prints nameType, so this fails until
 * the Type cell uses the child marker.
 *
 * Run from frontend/ after installing dependencies:
 *
 *   npm ci
 *   npm install --no-save --ignore-scripts esbuild happy-dom
 *   node --test --test-force-exit components/dashboard/reservation-view.child.test.mjs
 */

import assert from "node:assert/strict";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";
import test from "node:test";
import * as esbuild from "esbuild";
import { Window } from "happy-dom";

const frontendRoot = path.resolve(import.meta.dirname, "..", "..");

const reservation = {
  airline: "GF",
  flightNumber: "2057",
  departureAirport: "BOM",
  departureDate: "2026-03-19",
  fetchedAt: "2026-03-19T13:55:50Z",
  totalResults: 1,
  reservations: [
    {
      pnr: "NDXQDR",
      numberInParty: 2,
      numberOfInfants: 0,
      createdAt: "2026-03-19T02:06:00",
      updatedAt: "2026-03-19T04:11:41",
      passengers: [
        {
          lastName: "ADULT",
          firstName: "ONE",
          nameId: "01.01",
          nameType: "S",
          referenceNumber: "A01",
          isChild: false,
          gender: "",
          dateOfBirth: "",
          nationality: "",
          seatNumber: "",
          frequentFlyerNumber: "",
          frequentFlyerAirline: "",
        },
        {
          lastName: "CHILD",
          firstName: "TWO",
          nameId: "02.01",
          nameType: "S",
          referenceNumber: "C02",
          isChild: true,
          gender: "",
          dateOfBirth: "",
          nationality: "",
          seatNumber: "",
          frequentFlyerNumber: "",
          frequentFlyerAirline: "",
        },
      ],
      segments: [],
      tickets: [],
    },
  ],
};

let domWindow;

function installDom() {
  const window = new Window({ url: "http://127.0.0.1:3000/" });
  domWindow = window;
  const names = [
    "window",
    "document",
    "navigator",
    "HTMLElement",
    "Element",
    "Node",
    "DocumentFragment",
    "SVGElement",
    "HTMLButtonElement",
    "HTMLInputElement",
    "Event",
    "MouseEvent",
    "KeyboardEvent",
    "customElements",
    "getComputedStyle",
    "requestAnimationFrame",
    "cancelAnimationFrame",
    "MutationObserver",
  ];
  for (const name of names) {
    const value = name === "window" ? window : window[name];
    try {
      Object.defineProperty(globalThis, name, {
        value,
        configurable: true,
        writable: true,
      });
    } catch {
      // Node already exposes a read-only global for this name.
    }
  }
  globalThis.IS_REACT_ACT_ENVIRONMENT = true;
  globalThis.fetch = async (url) => {
    const href = String(url);
    if (!href.includes("/flights/2057/reservations")) {
      throw new Error(`unexpected fetch ${href}`);
    }
    return new Response(JSON.stringify(reservation), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  };
  return window;
}

async function bundleView() {
  const dir = mkdtempSync(path.join(tmpdir(), "reservation-view-"));
  const outfile = path.join(dir, "view.mjs");
  const source = `
    import { createRoot } from "react-dom/client";
    import { act } from "react";
    import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
    import { ReservationView } from "./reservation-view";

    export async function renderExpanded() {
      const host = document.createElement("div");
      document.body.appendChild(host);
      const root = createRoot(host);
      const client = new QueryClient({
        defaultOptions: { queries: { retry: false } },
      });
      await act(async () => {
        root.render(
          <QueryClientProvider client={client}>
            <ReservationView flightNumber="2057" origin="BOM" date="2026-03-19" />
          </QueryClientProvider>
        );
      });
      for (let i = 0; i < 20; i += 1) {
        if (document.body.textContent.includes("NDXQDR")) break;
        await act(async () => {
          await new Promise((resolve) => setTimeout(resolve, 25));
        });
      }
      const button = [...document.querySelectorAll("button")].find((node) =>
        node.textContent.includes("NDXQDR")
      );
      if (!button) {
        throw new Error(document.body.textContent.slice(0, 500));
      }
      await act(async () => {
        button.click();
      });
      return { root, client };
    }
  `;
  await esbuild.build({
    absWorkingDir: frontendRoot,
    stdin: {
      contents: source,
      resolveDir: path.join(frontendRoot, "components", "dashboard"),
      sourcefile: "reservation-child-marker.entry.tsx",
      loader: "tsx",
    },
    bundle: true,
    format: "esm",
    platform: "browser",
    target: "es2022",
    outfile,
    jsx: "automatic",
    alias: { "@": frontendRoot },
    define: {
      "process.env.NODE_ENV": '"test"',
      "process.env.NEXT_PUBLIC_API_URL": '"http://127.0.0.1:8000"',
    },
  });
  return pathToFileURL(outfile).href;
}

function typeTextFor(rowLabel) {
  const row = [...document.querySelectorAll("tbody tr")].find((node) =>
    node.textContent.includes(rowLabel)
  );
  assert.ok(row, `missing row ${rowLabel}`);
  const cells = [...row.querySelectorAll("td")];
  assert.ok(cells.length >= 2, `row ${rowLabel} has no type cell`);
  return cells[1].textContent.trim();
}

test("reservations table marks a standard name type with reference C as CHD", async () => {
  installDom();
  let rendered;
  try {
    const href = await bundleView();
    const view = await import(href);
    rendered = await view.renderExpanded();
    assert.equal(typeTextFor("CHILD, TWO"), "CHD");
    assert.equal(typeTextFor("ADULT, ONE"), "S");
  } finally {
    try {
      rendered?.client.clear();
      rendered?.root.unmount();
    } catch {
      // Unmount is best-effort; the assertion above is the result.
    }
    void domWindow?.happyDOM?.abort();
  }
});
