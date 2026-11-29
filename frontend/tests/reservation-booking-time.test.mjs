/**
 * The reservation card must show Sabre creation and update clocks.
 *
 * Times are station-local date-times with no offset. Formatting them with a
 * calendar-day pattern makes a booking filed at 02:27 and one updated at
 * 02:33 look identical. Date of birth stays date-only.
 *
 * This fails until createdAt and updatedAt render with that station clock
 * in every time zone the process runs in.
 */
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import test from "node:test";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  clickElement,
  flushView,
  mountReservationView,
  unmountView,
} from "./reservation-card-harness.tsx";

const frontendRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(frontendRoot, "..");

const MONTHS = [
  "Jan", "Feb", "Mar", "Apr", "May", "Jun",
  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
];

function loadPayload() {
  const py = spawnSync(
    "python3",
    [
      path.join(repoRoot, "backend/tests/test_reservation_booking_time.py"),
      "--emit-card-payload",
    ],
    { cwd: repoRoot, encoding: "utf8" },
  );
  if (py.status !== 0) {
    throw new Error(py.stderr || py.stdout || "payload script failed");
  }
  return JSON.parse(py.stdout);
}

function reservationFrom(seed) {
  return {
    pnr: seed.pnr,
    numberInParty: seed.numberInParty,
    numberOfInfants: seed.numberOfInfants,
    createdAt: seed.createdAt,
    updatedAt: seed.updatedAt,
    passengers: [
      {
        lastName: "HOLDER",
        firstName: "BOOKING",
        nameId: "01.01",
        nameType: "S",
        gender: "M",
        dateOfBirth: seed.dateOfBirth,
        nationality: "BH",
        seatNumber: "",
        frequentFlyerNumber: "",
        frequentFlyerAirline: "",
      },
    ],
    segments: [],
    tickets: [],
  };
}

function assertStationStamp(label, rendered, iso) {
  const match = iso.match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}:\d{2})(?::\d{2})?$/);
  assert.ok(match, `${label} source is not a station date-time: ${iso}`);
  const [, year, month, day, clock] = match;
  const monthName = MONTHS[Number(month) - 1];
  assert.ok(
    rendered.includes(clock),
    `${label} dropped the station clock ${clock} from ${iso}; card shows ${JSON.stringify(rendered)}`,
  );
  const keepsStationDay =
    (rendered.includes(day) &&
      rendered.includes(monthName) &&
      rendered.includes(year)) ||
    rendered.includes(`${year}-${month}-${day}`);
  assert.ok(
    keepsStationDay,
    `${label} shifted the station day of ${iso}; card shows ${JSON.stringify(rendered)}`,
  );
  assert.doesNotMatch(
    rendered,
    /^\d{2} [A-Za-z]{3} \d{4}$/,
    `${label} is still date-only: ${JSON.stringify(rendered)}`,
  );
}

function assertDateOnly(label, rendered) {
  assert.match(
    rendered,
    /^\d{2} [A-Za-z]{3} \d{4}$/,
    `${label} should stay a calendar date, got ${JSON.stringify(rendered)}`,
  );
  assert.doesNotMatch(rendered, /\d:\d/);
}

test("reservation card keeps station clocks for createdAt and updatedAt", async () => {
  const payload = loadPayload();

  const requested = [];
  globalThis.fetch = async (input) => {
    const url = String(input);
    requested.push(url);
    const body = {
      airline: "GF",
      flightNumber: "2057",
      departureAirport: "BOM",
      departureDate: "2026-03-18",
      fetchedAt: "2026-03-18T02:54:37Z",
      totalResults: 2,
      reservations: [
        reservationFrom(payload.wufold),
        reservationFrom(payload.modificationFallback),
      ],
    };
    return new Response(JSON.stringify(body), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };

  const mounted = await mountReservationView();
  const { container } = mounted;

  try {
    const deadline = Date.now() + 4000;
    while (!container.textContent?.includes(payload.wufold.pnr)) {
      if (Date.now() > deadline) {
        throw new Error(
          `reservation list did not render. requests=${JSON.stringify(requested)} text=${container.textContent}`,
        );
      }
      await flushView();
    }

    assert.deepEqual(requested, [
      "http://127.0.0.1:8000/flights/2057/reservations?origin=BOM&date=2026-03-18",
    ]);

    for (const seed of [payload.wufold, payload.modificationFallback]) {
      const button = [...container.querySelectorAll("button")].find((el) =>
        el.textContent?.includes(seed.pnr),
      );
      assert.ok(button, `missing reservation card for ${seed.pnr}`);
      await clickElement(button);

      const card = [...container.querySelectorAll("[data-slot='card']")].find(
        (el) => el.textContent?.includes(seed.pnr),
      );
      assert.ok(card, `missing card body for ${seed.pnr}`);
      const text = card.textContent ?? "";
      const created = text.split("Created:")[1]?.split("Updated:")[0]?.trim() ?? "";
      const updated =
        text.split("Updated:")[1]?.split(/Agent:|Channel:|POS:|PCC:/)[0]?.trim() ??
        "";
      const dobCell = card.querySelectorAll("tbody tr td")[3];
      assert.ok(dobCell, `${seed.pnr} is missing the date-of-birth cell`);
      assertDateOnly(`${seed.pnr} date of birth`, dobCell.textContent?.trim() ?? "");
      assertStationStamp(`${seed.pnr} created`, created, seed.createdAt);
      assertStationStamp(`${seed.pnr} updated`, updated, seed.updatedAt);
      assert.notEqual(
        created,
        updated,
        `${seed.pnr} created and updated collapsed to ${JSON.stringify(created)}`,
      );
    }
  } finally {
    await unmountView(mounted.root, mounted.client);
  }
});
