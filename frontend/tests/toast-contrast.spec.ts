import { expect, test, type Locator, type Page, type Route } from "@playwright/test";

/**
 * Spec for the light-theme toast contrast bug.
 *
 * These tests fail while toast titles and messages use the near-white
 * Tailwind 100 shades on a 10% tint, and while a failed flight-board
 * re-ingest is reported only in that toast. They pass once toast text
 * meets WCAG AA (4.5:1) in both themes and the flight board shows the
 * Sabre error on the page itself.
 *
 * The warning toast variant is not exercised: no screen calls pushToast
 * with variant "warning". The today-page batch timeout toast is not
 * exercised: that path waits ten minutes before pushing the same error
 * toast these tests already measure.
 */

const API = "http://127.0.0.1:8000";
const MIN_CONTRAST = 4.5;
const SABRE_ERROR = "GetPassengerListRQ returned HTTP 500: FLIGHT NOT INITIALIZED";
const PASSENGER = "ALMANSOORI, LAYLA";

const flight = {
  airline: "GF",
  flightNumber: "2057",
  origin: "BAH",
  destination: "LHR",
  departureDate: "2026-11-30",
  departureDateTime: "2026-11-30T16:00:00",
};

type JobMode = "sabre-failed" | "completed" | "running" | "submit-failed";

function bucket() {
  return {
    totalPassengers: 1,
    totalSouls: 1,
    economy: 1,
    business: 0,
    economySouls: 1,
    businessSouls: 0,
    adults: 1,
    children: 0,
    infants: 0,
  };
}

function dashboard() {
  return {
    flightStatus: null,
    route: { origin: flight.origin, destination: flight.destination, departureDate: flight.departureDate },
    passengerSummary: {
      totalPassengers: 1,
      adultCount: 1,
      childCount: 0,
      infantCount: 0,
      totalSouls: 1,
      cabinSummary: [{ cabin: "Y", count: 1, authorized: 150, destination: flight.destination }],
    },
    analysis: {
      economy: { total: 1, passengers: { total: 1 }, souls: 1 },
      business: { total: 0, passengers: { total: 0 }, souls: 0 },
      checkedIn: 0,
      boarded: 0,
      notCheckedIn: 1,
      revenue: 1,
      nonRevenue: 0,
      totalMale: 0,
      totalFemale: 1,
      totalChildren: 0,
      totalInfants: 0,
      cabinTotals: {
        economy: { passengers: 1, souls: 1 },
        business: { passengers: 0, souls: 0 },
      },
    },
    changeSummary: {},
    overview: {
      soulsOnBoard: 0,
      manifestRecords: 1,
      totalSouls: 1,
      economySouls: 1,
      businessSouls: 0,
      trackedChanges: 0,
    },
    dataIntegrity: { valid: true, checks: 1, warnings: [] },
    fetchedAt: "2026-11-30T12:00:00Z",
    flightPhase: {
      phase: "SCHEDULED",
      label: "Scheduled",
      focusCard: "booked",
      alertColor: "slate",
      alertIcon: "calendar",
      description: "Flight is scheduled",
    },
    tree: null,
    schedule: null,
    stateSummary: {
      booked: bucket(),
      checkedIn: bucket(),
      boarded: bucket(),
      others: {
        jumpSeat: 0,
        nonRevenue: 0,
        offloaded: 0,
        noShow: 0,
        offloadedAvailable: false,
        noShowAvailable: false,
        notCheckedIn: 1,
        checkedInNotBoarded: 0,
        flightClosed: false,
      },
    },
    groupBookingSummary: null,
    specialRequestsSummary: null,
    codeshareInfo: [],
    freeTextRemarks: [],
    departureGate: "A1",
    insights: null,
    flightSequenceNumber: 4242,
  };
}

function flightListItem() {
  return {
    airline: flight.airline,
    flightNumber: flight.flightNumber,
    origin: flight.origin,
    destination: flight.destination,
    departureDate: flight.departureDate,
    status: "SCHEDULED",
    gate: "A1",
    aircraft: { type: "789", registration: "A9C-XX" },
    schedule: { scheduledDeparture: "2026-11-30T04:00PM" },
    passengerCounts: {},
    jumpSeat: {},
    flightPhase: { phase: "SCHEDULED", label: "Scheduled" },
    flightSequenceNumber: 4242,
    fetchedAt: "2026-11-30T12:00:00Z",
  };
}

function passengers() {
  return {
    airline: flight.airline,
    flightNumber: flight.flightNumber,
    origin: flight.origin,
    destination: flight.destination,
    departureDate: flight.departureDate,
    fetchedAt: "2026-11-30T12:00:00Z",
    aircraftType: "789",
    cabinSummary: [],
    totalPassengers: 1,
    adultCount: 1,
    childCount: 0,
    infantCount: 0,
    totalSouls: 1,
    passengers: [
      {
        lastName: "ALMANSOORI",
        firstName: "LAYLA",
        pnr: "ABC123",
        passengerId: "1",
        lineNumber: 1,
        priorityCode: "",
        bookingClass: "Y",
        desiredBookingClass: "Y",
        cabin: "Y",
        seat: "12A",
        destination: flight.destination,
        passengerType: "ADT",
        isStandby: false,
        corpId: "",
        seniorityDate: "",
        bagCount: 0,
        isCheckedIn: false,
        isBoarded: false,
        boardingPassIssued: false,
        checkInSequence: 0,
        isRevenue: true,
        isThru: false,
        isChild: false,
        hasInfant: false,
        vcrType: "",
        ticketNumber: "",
        editCodes: [],
        nationality: "BH",
      },
    ],
  };
}

function failedJob(id: string) {
  return {
    jobId: id,
    status: "failed",
    flightsQueued: 1,
    flightsProcessed: 1,
    submittedAt: "2026-11-30T12:00:00Z",
    startedAt: "2026-11-30T12:00:01Z",
    completedAt: "2026-11-30T12:00:02Z",
    error: SABRE_ERROR,
    results: [
      {
        flight,
        success: false,
        apis: {
          flightStatus: { status: "error", error: SABRE_ERROR },
          passengerList: { status: "error", error: SABRE_ERROR },
          reservations: { status: "error", error: SABRE_ERROR },
        },
      },
    ],
  };
}

function completedJob(id: string) {
  return {
    jobId: id,
    status: "completed",
    flightsQueued: 1,
    flightsProcessed: 1,
    submittedAt: "2026-11-30T12:00:00Z",
    startedAt: "2026-11-30T12:00:01Z",
    completedAt: "2026-11-30T12:00:02Z",
    error: null,
    results: [
      {
        flight,
        success: true,
        apis: {
          flightStatus: { status: "success" },
          passengerList: { status: "success" },
          reservations: { status: "success" },
        },
      },
    ],
  };
}

function otpFlight() {
  return {
    flightSequenceNumber: 4242,
    carrierCode: "GF",
    flightNumber: "2057",
    origin: "BAH",
    destination: "LHR",
    flightDate: "2026-11-30",
    scheduledDepartureUtc: "2026-11-30T16:00:00Z",
    scheduledArrivalUtc: "2026-11-30T22:00:00Z",
    flightStatus: "SCHEDULED",
    isCancelled: false,
    totalPax: 1,
    serviceTypeCode: "J",
  };
}

async function fulfillJson(route: Route, status: number, body: unknown) {
  await route.fulfill({
    status,
    contentType: "application/json",
    headers: {
      "access-control-allow-origin": "*",
      "access-control-allow-methods": "GET,POST,OPTIONS",
      "access-control-allow-headers": "content-type",
    },
    body: JSON.stringify(body),
  });
}

async function installApi(page: Page, mode: JobMode) {
  await page.route(`${API}/**`, async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    const method = route.request().method();
    if (method === "OPTIONS") {
      await route.fulfill({
        status: 204,
        headers: {
          "access-control-allow-origin": "*",
          "access-control-allow-methods": "GET,POST,OPTIONS",
          "access-control-allow-headers": "content-type",
        },
      });
      return;
    }

    if (method === "POST" && path === "/flights/ingest/batch") {
      if (mode === "submit-failed") {
        await fulfillJson(route, 502, { detail: SABRE_ERROR });
        return;
      }
      await fulfillJson(route, 202, {
        jobId: "job-1",
        status: "accepted",
        flightsQueued: 1,
        message: "Batch ingestion accepted — 1 flight(s) queued",
        pollUrl: "/flights/ingest/jobs/job-1",
      });
      return;
    }

    if (method === "GET" && path === "/flights/ingest/jobs/job-1") {
      if (mode === "completed") {
        await fulfillJson(route, 200, completedJob("job-1"));
        return;
      }
      if (mode === "running") {
        await fulfillJson(route, 200, {
          jobId: "job-1",
          status: "running",
          flightsQueued: 1,
          flightsProcessed: 0,
          submittedAt: "2026-11-30T12:00:00Z",
          startedAt: "2026-11-30T12:00:01Z",
          completedAt: null,
          results: null,
          error: null,
        });
        return;
      }
      await fulfillJson(route, 200, failedJob("job-1"));
      return;
    }

    if (method === "GET" && path === "/flights") {
      await fulfillJson(route, 200, [flightListItem()]);
      return;
    }
    if (method === "GET" && path === "/flights/2057/dashboard") {
      await fulfillJson(route, 200, dashboard());
      return;
    }
    if (method === "GET" && path === "/flights/2057/tree") {
      await fulfillJson(route, 200, {
        title: "GF2057",
        badge: "",
        width: 0,
        height: 0,
        nodes: [],
        edges: [],
        statusCards: [],
      });
      return;
    }
    if (method === "GET" && path === "/flights/2057/passengers") {
      await fulfillJson(route, 200, passengers());
      return;
    }
    if (method === "GET" && path.startsWith("/otp/flights")) {
      await fulfillJson(route, 200, [otpFlight()]);
      return;
    }
    if (method === "GET" && path === "/flights/2057/timeline") {
      await fulfillJson(route, 200, {
        flightNumber: "2057",
        origin: flight.origin,
        departureDate: flight.departureDate,
        events: [],
        eventCount: 0,
        stats: {},
      });
      return;
    }
    if (method === "GET" && path === "/flights/2057/audit") {
      await fulfillJson(route, 200, { passengerAlerts: {} });
      return;
    }

    await fulfillJson(route, 200, {});
  });
}

async function useLightTheme(page: Page) {
  await page.getByRole("button", { name: "Toggle theme" }).click();
  await expect.poll(() => page.evaluate(() => document.documentElement.classList.contains("dark"))).toBe(false);
}

async function openFlightBoard(page: Page, mode: JobMode) {
  await installApi(page, mode);
  await page.goto("/");
  await expect(page.getByText("GF2057").first()).toBeVisible();
  const dark = await page.evaluate(() => document.documentElement.classList.contains("dark"));
  if (!dark) {
    await page.getByRole("button", { name: "Toggle theme" }).click();
    await expect.poll(() => page.evaluate(() => document.documentElement.classList.contains("dark"))).toBe(true);
  }
  await useLightTheme(page);
}

function toastCard(page: Page, title: string) {
  return page
    .locator("div")
    .filter({ has: page.getByRole("button", { name: "Dismiss notification" }) })
    .filter({ hasText: title })
    .last();
}

async function contrastOf(locator: Locator) {
  return locator.evaluate((node) => {
    const canvas = document.createElement("canvas");
    canvas.width = 1;
    canvas.height = 1;
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    if (!ctx) throw new Error("canvas unavailable");
    function parse(input: string) {
      const color = input.trim();
      if (color === "transparent") return { r: 0, g: 0, b: 0, a: 0 };
      ctx.clearRect(0, 0, 1, 1);
      ctx.fillStyle = "#000";
      ctx.fillStyle = color;
      if (ctx.fillStyle === "#000000" && color !== "#000" && color !== "#000000" && color !== "black") {
        return null;
      }
      ctx.fillRect(0, 0, 1, 1);
      const [r, g, b, a] = ctx.getImageData(0, 0, 1, 1).data;
      return { r, g, b, a: a / 255 };
    }
    function over(fg: { r: number; g: number; b: number; a: number }, bg: { r: number; g: number; b: number; a: number }) {
      const a = fg.a + bg.a * (1 - fg.a);
      if (a === 0) return { r: 0, g: 0, b: 0, a: 0 };
      return {
        r: (fg.r * fg.a + bg.r * bg.a * (1 - fg.a)) / a,
        g: (fg.g * fg.a + bg.g * bg.a * (1 - fg.a)) / a,
        b: (fg.b * fg.a + bg.b * bg.a * (1 - fg.a)) / a,
        a,
      };
    }
    function channel(v: number) {
      const s = v / 255;
      return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
    }
    function luminance(c: { r: number; g: number; b: number }) {
      return 0.2126 * channel(c.r) + 0.7152 * channel(c.g) + 0.0722 * channel(c.b);
    }
    const style = getComputedStyle(node);
    const fg = parse(style.color);
    if (!fg) throw new Error(`unparsed foreground ${style.color}`);
    const range = document.createRange();
    range.selectNodeContents(node);
    const rect = range.getBoundingClientRect();
    const x = Math.min(Math.max(rect.left + rect.width / 2, 0), window.innerWidth - 1);
    const y = Math.min(Math.max(rect.top + rect.height / 2, 0), window.innerHeight - 1);
    const stack = document.elementsFromPoint(x, y);
    let bg = { r: 255, g: 255, b: 255, a: 1 };
    for (let i = stack.length - 1; i >= 0; i -= 1) {
      const layer = parse(getComputedStyle(stack[i]).backgroundColor);
      if (!layer || layer.a === 0) continue;
      bg = over(layer, bg);
      if (bg.a >= 0.99) bg.a = 1;
    }
    const painted = fg.a >= 0.999 ? fg : over(fg, bg);
    const lighter = Math.max(luminance(painted), luminance(bg));
    const darker = Math.min(luminance(painted), luminance(bg));
    const ratio = (lighter + 0.05) / (darker + 0.05);
    return {
      ratio,
      color: style.color,
      fontSize: style.fontSize,
      background: `rgb(${Math.round(bg.r)} ${Math.round(bg.g)} ${Math.round(bg.b)} / ${bg.a.toFixed(3)})`,
    };
  });
}

async function expectReadable(locator: Locator, label: string) {
  await expect(locator, label).toBeVisible();
  const sample = await contrastOf(locator);
  console.log(`${label}: contrast ${sample.ratio.toFixed(2)} color ${sample.color} on ${sample.background} size ${sample.fontSize}`);
  expect.soft(sample.ratio, `${label} contrast ${sample.ratio.toFixed(2)} (${sample.color} on ${sample.background})`).toBeGreaterThanOrEqual(MIN_CONTRAST);
}

test("light-theme flight-board re-ingest keeps the passenger list and hides the Sabre error", async ({ page }) => {
  await openFlightBoard(page, "sabre-failed");
  await page.getByRole("button", { name: "Passengers", exact: true }).click();
  await expect(page.getByText(PASSENGER)).toBeVisible();

  await page.getByTitle("Re-ingest from Sabre").click();
  await page.getByRole("button", { name: "Start Background Ingest" }).click();

  const card = toastCard(page, "Background ingest failed");
  await expect(card).toBeVisible();
  const title = card.locator("div.font-semibold").first();
  const description = card.getByText(SABRE_ERROR);

  await expectReadable(title, "error toast title");
  await expectReadable(description, "error toast Sabre text");

  const copies = page.getByText(SABRE_ERROR);
  const outsideToast = [];
  for (let i = 0; i < await copies.count(); i += 1) {
    const copy = copies.nth(i);
    const inToast = await copy.evaluate((node) => {
      let current: HTMLElement | null = node as HTMLElement;
      while (current) {
        if (current.querySelector?.('[aria-label="Dismiss notification"]')) return true;
        current = current.parentElement;
      }
      return false;
    });
    if (!inToast) outsideToast.push(copy);
  }
  await expect(page.getByText(PASSENGER)).toBeVisible();
  expect(outsideToast.length, "Sabre error shown on the flight board outside the toast").toBeGreaterThan(0);
  await expectReadable(outsideToast[0], "flight-board Sabre error");
});

test("light-theme flight-board success toast text is readable", async ({ page }) => {
  await openFlightBoard(page, "completed");
  await page.getByTitle("Re-ingest from Sabre").click();
  await page.getByRole("button", { name: "Start Background Ingest" }).click();

  const card = toastCard(page, "GF2057 ingest complete");
  await expectReadable(card.locator("div.font-semibold").first(), "success toast title");
  await expectReadable(card.getByText("Background ingestion job completed successfully."), "success toast message");
});

test("light-theme ingestion panel error and info toasts are readable", async ({ page }) => {
  await openFlightBoard(page, "sabre-failed");
  await page.getByRole("button", { name: "Ingest Sabre" }).click();
  await page.getByPlaceholder("e.g. 2006").fill("2057");
  await page.getByPlaceholder("e.g. LHR").fill("BAH");
  await page.getByRole("button", { name: "Start Ingest" }).click();

  const errorCard = toastCard(page, "Ingest failed");
  await expectReadable(errorCard.locator("div.font-semibold").first(), "panel error title");
  await expectReadable(errorCard.getByText(SABRE_ERROR), "panel error Sabre text");
  await page.getByRole("button", { name: "Dismiss notification" }).click();

  await page.getByRole("button", { name: "Add to Batch" }).click();
  await page.unroute(`${API}/**`);
  await installApi(page, "submit-failed");
  await page.getByRole("button", { name: "Run Batch" }).click();
  const submitCard = toastCard(page, "Batch submission failed");
  await expectReadable(submitCard.locator("div.font-semibold").first(), "batch submit error title");
  await expectReadable(submitCard.getByText(SABRE_ERROR), "batch submit error text");
  await page.getByRole("button", { name: "Dismiss notification" }).click();

  await page.getByPlaceholder("e.g. 2006").fill("2058");
  await page.getByPlaceholder("e.g. LHR").fill("BAH");
  await page.getByRole("button", { name: "Add to Batch" }).click();
  await page.unroute(`${API}/**`);
  await installApi(page, "running");
  await page.getByRole("button", { name: "Run Batch" }).click();
  const infoCard = toastCard(page, "Batch submitted");
  await expectReadable(infoCard.locator("div.font-semibold").first(), "info toast title");
  await expectReadable(infoCard.getByText(/queued in the background/), "info toast message");
});

test("light-theme today page ingest toasts are readable", async ({ page }) => {
  await installApi(page, "sabre-failed");
  await page.goto("/today");
  await expect(page.getByText("GF2057").first()).toBeVisible();
  const dark = await page.evaluate(() => document.documentElement.classList.contains("dark"));
  if (!dark) {
    await page.getByRole("button", { name: "Toggle theme" }).click();
    await expect.poll(() => page.evaluate(() => document.documentElement.classList.contains("dark"))).toBe(true);
  }
  await useLightTheme(page);

  await page.getByRole("button", { name: "Ingest flight GF2057" }).click();
  const rowCard = toastCard(page, "Ingest failed for GF2057");
  await expectReadable(rowCard.locator("div.font-semibold").first(), "today row error title");
  await expectReadable(rowCard.getByText(SABRE_ERROR), "today row Sabre text");
  await page.getByRole("button", { name: "Dismiss notification" }).click();

  await page.getByRole("checkbox", { name: "Select flight GF2057" }).check();
  await page.getByRole("button", { name: "Ingest 1 flight" }).click();
  const batchCard = toastCard(page, "Batch ingest failed");
  await expectReadable(batchCard.locator("div.font-semibold").first(), "today batch error title");
  await expectReadable(batchCard.getByText(SABRE_ERROR), "today batch Sabre text");
});

test("dark-theme error toast stays readable", async ({ page }) => {
  await installApi(page, "sabre-failed");
  await page.goto("/");
  await expect(page.getByText("GF2057").first()).toBeVisible();
  await expect.poll(() => page.evaluate(() => document.documentElement.classList.contains("dark"))).toBe(true);

  await page.getByTitle("Re-ingest from Sabre").click();
  await page.getByRole("button", { name: "Start Background Ingest" }).click();
  const card = toastCard(page, "Background ingest failed");
  await expectReadable(card.locator("div.font-semibold").first(), "dark error toast title");
  await expectReadable(card.getByText(SABRE_ERROR), "dark error toast Sabre text");
});
