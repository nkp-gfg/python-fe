// Travelers on one booking share a record locator, so passenger detail and
// history must be requested and shown for PNR + last name + first name.
//
// Run from frontend/: node --experimental-strip-types --test tests/passenger-identity.test.mjs
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";

import {
  fetchPassengerChanges,
  fetchPassengerDetail,
  fetchPassengerTimeline,
} from "../lib/api.ts";
import { isSameTraveler } from "../lib/traveler.ts";

const realFetch = globalThis.fetch;

function captureFetch() {
  const urls = [];
  globalThis.fetch = async (input) => {
    urls.push(new URL(String(input)));
    return new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
  };
  return urls;
}

afterEach(() => {
  globalThis.fetch = realFetch;
});

test("timeline request names the selected traveler", async () => {
  const urls = captureFetch();
  await fetchPassengerTimeline("072", "SHARE1", "ALI", "SARA", "BAH", "2026-04-01");
  const [url] = urls;
  assert.equal(url.pathname, "/flights/072/passengers/SHARE1/timeline");
  assert.equal(url.searchParams.get("last_name"), "ALI");
  assert.equal(url.searchParams.get("first_name"), "SARA");
  assert.equal(url.searchParams.get("origin"), "BAH");
  assert.equal(url.searchParams.get("date"), "2026-04-01");
});

test("detail request names the selected traveler", async () => {
  const urls = captureFetch();
  await fetchPassengerDetail("072", "SHARE1", "ALI", "SARA", "BAH", "2026-04-01");
  const [url] = urls;
  assert.equal(url.pathname, "/flights/072/passengers/SHARE1/detail");
  assert.equal(url.searchParams.get("last_name"), "ALI");
  assert.equal(url.searchParams.get("first_name"), "SARA");
});

test("passenger changes request names the selected traveler", async () => {
  const urls = captureFetch();
  await fetchPassengerChanges("072", "SHARE1", "ALI", "SARA", "2026-04-01");
  const [url] = urls;
  assert.equal(url.pathname, "/flights/072/changes/passenger/SHARE1");
  assert.equal(url.searchParams.get("last_name"), "ALI");
  assert.equal(url.searchParams.get("first_name"), "SARA");
});

test("history payload for another traveler on the locator is not accepted", () => {
  const ahmed = { pnr: "SHARE1", lastName: "ALI", firstName: "AHMED" };
  const sara = { pnr: "SHARE1", lastName: "ALI", firstName: "SARA" };
  assert.equal(isSameTraveler(ahmed, "SHARE1", "ALI", "SARA"), false);
  assert.equal(isSameTraveler({ pnr: "SHARE1", lastName: "HASSAN", firstName: "SARA" }, "SHARE1", "ALI", "SARA"), false);
  assert.equal(isSameTraveler({ ...sara, pnr: "OTHER1" }, "SHARE1", "ALI", "SARA"), false);
  assert.equal(isSameTraveler(undefined, "SHARE1", "ALI", "SARA"), false);
  assert.equal(isSameTraveler({ pnr: "SHARE1" }, "SHARE1", "", ""), false);
  assert.equal(isSameTraveler(sara, "SHARE1", "ALI", "SARA"), true);
  assert.equal(isSameTraveler({ lastName: " ali ", firstName: "sara" }, "SHARE1", "ALI", "SARA"), true);
});
