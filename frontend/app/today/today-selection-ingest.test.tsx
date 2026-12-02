/**
 * Spec for Today's Flights batch ingest selection.
 *
 * The checked set is sequence numbers. It must be scoped to the flights
 * currently shown for the selected day and status filter.
 *
 * - Changing the day clears that set. A flight loaded for the new day is not
 *   checked, counted, or submitted merely because it reuses a sequence number
 *   from the previous day.
 * - Changing the status filter drops flights that are no longer shown. The
 *   ingest offer, the select-all checkbox, and both submit actions (the bar
 *   button and "Ingest Anyway") describe and send only the flights still
 *   checked on screen. Clearing the whole set on a filter change satisfies
 *   this, because nothing hidden remains checked.
 * - Select-all adds or removes only rows in the filtered table.
 *
 * These tests drive the real page and the real API client. The network is
 * the boundary: GET /otp/flights supplies the board, and POST
 * /flights/ingest/batch is the request the operator would send.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ThemeProvider } from "next-themes";
import { addDays, format, subDays } from "date-fns";

import TodayPage from "./page";
import { ToastProvider } from "@/components/ui/toast";
import type { OtpFlight } from "@/lib/types";

const API_BASE = "http://127.0.0.1:8000";
const nativeSetTimeout = globalThis.setTimeout.bind(globalThis);

type IngestIdentity = {
  airline: string;
  flightNumber: string;
  origin: string;
  departureDate: string;
  flightSequenceNumber: number;
};

const postedBatches: IngestIdentity[][] = [];

function iso(day: Date): string {
  return format(day, "yyyy-MM-dd");
}

function flight(
  fields: Pick<OtpFlight, "flightSequenceNumber" | "flightNumber" | "flightStatus" | "flightDate" | "origin"> &
    Partial<OtpFlight>,
): OtpFlight {
  return {
    carrierCode: "GF",
    destination: "DXB",
    isCancelled: fields.flightStatus.toUpperCase() === "CANCELLED",
    scheduledDepartureUtc: `${fields.flightDate}T09:55:00`,
    scheduledArrivalUtc: `${fields.flightDate}T13:10:00`,
    serviceTypeCode: "J",
    totalPax: 40,
    ...fields,
  };
}

function codeOf(entry: OtpFlight): string {
  return `${entry.carrierCode ?? "GF"}${entry.flightNumber}`;
}

function identityOf(entry: OtpFlight): IngestIdentity {
  return {
    airline: entry.carrierCode ?? "GF",
    flightNumber: entry.flightNumber,
    origin: entry.origin,
    departureDate: entry.flightDate,
    flightSequenceNumber: entry.flightSequenceNumber,
  };
}

function sortIdentities(list: IngestIdentity[]): IngestIdentity[] {
  return [...list].sort((a, b) =>
    `${a.flightNumber}:${a.origin}:${a.departureDate}:${a.flightSequenceNumber}`.localeCompare(
      `${b.flightNumber}:${b.origin}:${b.departureDate}:${b.flightSequenceNumber}`,
    ),
  );
}

function installFetch(flightsByDate: Record<string, OtpFlight[]>) {
  postedBatches.length = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === "string" ? input : input instanceof URL ? input.href : input.url);
      if (url.origin + url.pathname === `${API_BASE}/otp/flights`) {
        const date = url.searchParams.get("date") ?? "";
        return Response.json(flightsByDate[date] ?? []);
      }
      if (url.origin + url.pathname === `${API_BASE}/flights/ingest/batch` && init?.method === "POST") {
        const body = JSON.parse(String(init.body)) as { flights: IngestIdentity[] };
        postedBatches.push(body.flights.map((item) => ({
          airline: item.airline,
          flightNumber: item.flightNumber,
          origin: item.origin,
          departureDate: item.departureDate,
          flightSequenceNumber: item.flightSequenceNumber,
        })));
        return Response.json({
          jobId: "job-under-test",
          status: "accepted",
          flightsQueued: body.flights.length,
          message: "accepted",
          pollUrl: "/flights/ingest/jobs/job-under-test",
        });
      }
      if (url.pathname === "/flights/ingest/jobs/job-under-test") {
        return Response.json({
          jobId: "job-under-test",
          status: "completed",
          flightsQueued: 0,
          flightsProcessed: 0,
          submittedAt: "2026-12-02T00:00:00Z",
          startedAt: "2026-12-02T00:00:00Z",
          completedAt: "2026-12-02T00:00:01Z",
          results: [],
          error: null,
        });
      }
      throw new Error(`unexpected request ${init?.method ?? "GET"} ${url.href}`);
    }),
  );
}

function renderToday() {
  const client = new QueryClient({
    defaultOptions: {
      queries: { retry: false, refetchOnWindowFocus: false, staleTime: Infinity },
    },
  });
  return render(
    <ThemeProvider attribute="class" defaultTheme="light" enableSystem={false}>
      <QueryClientProvider client={client}>
        <ToastProvider>
          <TodayPage />
        </ToastProvider>
      </QueryClientProvider>
    </ThemeProvider>,
  );
}

function checkedCodes(): string[] {
  return screen
    .queryAllByRole("checkbox", { name: /^Select flight / })
    .filter((element): element is HTMLInputElement => element instanceof HTMLInputElement && element.checked)
    .map((element) => element.getAttribute("aria-label")!.replace(/^Select flight /, ""));
}

function visibleFlightCodes(): string[] {
  return screen
    .queryAllByRole("checkbox", { name: /^Select flight / })
    .map((element) => element.getAttribute("aria-label")!.replace(/^Select flight /, ""));
}

function ingestOfferCount(): number {
  const button = screen.queryByRole("button", { name: /^Ingest \d+ flight/ });
  if (!button) return 0;
  const match = button.textContent?.match(/Ingest (\d+) flight/);
  if (!match) throw new Error(`ingest button has no count: ${button.textContent}`);
  return Number(match[1]);
}

function selectionSummaryCount(): number {
  const summary = screen.queryByText(/^\d+ flights? selected$/);
  if (!summary?.textContent) return 0;
  return Number(summary.textContent.match(/^(\d+)/)![1]);
}

async function checkFlight(user: ReturnType<typeof userEvent.setup>, code: string) {
  const box = await screen.findByRole("checkbox", { name: `Select flight ${code}` });
  if (!(box as HTMLInputElement).checked) {
    await user.click(box);
  }
}

async function submitOfferedIngest(user: ReturnType<typeof userEvent.setup>) {
  const button = screen.queryByRole("button", { name: /^Ingest \d+ flight/ });
  if (!button) return { dialogCount: null as number | null };
  await user.click(button);
  const anyway = screen.queryByRole("button", { name: "Ingest Anyway" });
  const dialogCount = anyway
    ? Number((document.body.textContent ?? "").match(/of (\d+) selected/)?.[1])
    : null;
  if (anyway) await user.click(anyway);
  return { dialogCount };
}

beforeEach(() => {
  vi.spyOn(globalThis, "setTimeout").mockImplementation(((handler: TimerHandler, timeout?: number, ...args: unknown[]) => {
    const delay = timeout === 3_000 ? 0 : timeout;
    return nativeSetTimeout(handler, delay, ...(args as []));
  }) as typeof globalThis.setTimeout);
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("Today's Flights stale selection ingest", () => {
  it("does not count or submit flights hidden by the status filter", async () => {
    const today = iso(new Date());
    const scheduled = flight({
      flightSequenceNumber: 101,
      flightNumber: "100",
      origin: "BAH",
      flightStatus: "SCHEDULED",
      flightDate: today,
    });
    const departed = flight({
      flightSequenceNumber: 102,
      flightNumber: "200",
      origin: "AUH",
      flightStatus: "DEPARTED",
      flightDate: today,
    });
    installFetch({ [today]: [scheduled, departed] });
    const user = userEvent.setup();
    renderToday();

    await checkFlight(user, "GF100");
    await checkFlight(user, "GF200");
    await user.click(screen.getByRole("button", { name: "SCHEDULED (1)" }));

    const checked = checkedCodes();
    const offer = ingestOfferCount();
    const summary = selectionSummaryCount();
    const { dialogCount } = await submitOfferedIngest(user);
    const loaded = new Map([scheduled, departed].map((entry) => [codeOf(entry), entry]));

    expect({
      offer,
      summary,
      dialogCount,
      posted: sortIdentities(postedBatches.flat()),
    }).toEqual({
      offer: checked.length,
      summary: checked.length,
      dialogCount: null,
      posted: sortIdentities(checked.map((code) => identityOf(loaded.get(code)!))),
    });
    expect(postedBatches.flat().map((item) => item.flightNumber)).not.toContain(departed.flightNumber);
  });

  it("does not confirm a hidden cancelled flight through Ingest Anyway", async () => {
    const today = iso(new Date());
    const scheduled = flight({
      flightSequenceNumber: 201,
      flightNumber: "100",
      origin: "BAH",
      flightStatus: "SCHEDULED",
      flightDate: today,
    });
    const cancelled = flight({
      flightSequenceNumber: 202,
      flightNumber: "200",
      origin: "AUH",
      flightStatus: "CANCELLED",
      flightDate: today,
      isCancelled: true,
    });
    const departed = flight({
      flightSequenceNumber: 203,
      flightNumber: "300",
      origin: "MCT",
      flightStatus: "DEPARTED",
      flightDate: today,
    });
    installFetch({ [today]: [scheduled, cancelled, departed] });
    const user = userEvent.setup();
    renderToday();

    await user.click(await screen.findByRole("checkbox", { name: "Select all flights" }));
    await user.click(screen.getByRole("button", { name: "SCHEDULED (1)" }));

    const selectAll = screen.getByRole("checkbox", { name: "Select all flights" }) as HTMLInputElement;
    const selectAllChecked = selectAll.checked;
    const visible = visibleFlightCodes();
    const checked = checkedCodes();
    const offer = ingestOfferCount();
    const summary = selectionSummaryCount();
    const { dialogCount } = await submitOfferedIngest(user);
    const allowed = new Map([scheduled, cancelled, departed].map((entry) => [codeOf(entry), entry]));
    const checkedCancelled = checked.filter((code) => allowed.get(code)?.isCancelled).length;

    expect({
      offer,
      summary,
      selectAllCountsOnlyVisibleRows: !selectAllChecked || offer === visible.length,
      dialogCount,
      posted: sortIdentities(postedBatches.flat()),
    }).toEqual({
      offer: checked.length,
      summary: checked.length,
      selectAllCountsOnlyVisibleRows: true,
      dialogCount: checkedCancelled > 0 ? checked.length : null,
      posted: sortIdentities(checked.map((code) => identityOf(allowed.get(code)!))),
    });
    for (const hidden of [cancelled.flightNumber, departed.flightNumber]) {
      expect(postedBatches.flat().map((item) => item.flightNumber)).not.toContain(hidden);
    }
  });

  it("select-all on the filtered table submits only the rows on screen", async () => {
    const today = iso(new Date());
    const scheduled = flight({
      flightSequenceNumber: 301,
      flightNumber: "100",
      origin: "BAH",
      flightStatus: "SCHEDULED",
      flightDate: today,
    });
    const alsoScheduled = flight({
      flightSequenceNumber: 302,
      flightNumber: "150",
      origin: "BAH",
      flightStatus: "SCHEDULED",
      flightDate: today,
    });
    const cancelled = flight({
      flightSequenceNumber: 303,
      flightNumber: "200",
      origin: "AUH",
      flightStatus: "CANCELLED",
      flightDate: today,
      isCancelled: true,
    });
    installFetch({ [today]: [scheduled, alsoScheduled, cancelled] });
    const user = userEvent.setup();
    renderToday();

    await screen.findByRole("button", { name: "SCHEDULED (2)" });
    await user.click(screen.getByRole("button", { name: "SCHEDULED (2)" }));
    await user.click(screen.getByRole("checkbox", { name: "Select all flights" }));

    const checked = checkedCodes();
    const offer = ingestOfferCount();
    await submitOfferedIngest(user);

    expect({ offer, checked, posted: sortIdentities(postedBatches.flat()) }).toEqual({
      offer: 2,
      checked: ["GF100", "GF150"],
      posted: sortIdentities([identityOf(scheduled), identityOf(alsoScheduled)]),
    });
  });

  it("clears the previous day's count when the next day shares no sequence numbers", async () => {
    const today = iso(new Date());
    const tomorrow = iso(addDays(new Date(), 1));
    const morning = flight({
      flightSequenceNumber: 401,
      flightNumber: "100",
      origin: "BAH",
      flightStatus: "SCHEDULED",
      flightDate: today,
    });
    const evening = flight({
      flightSequenceNumber: 402,
      flightNumber: "200",
      origin: "AUH",
      flightStatus: "SCHEDULED",
      flightDate: today,
    });
    const otherDay = flight({
      flightSequenceNumber: 901,
      flightNumber: "900",
      origin: "BAH",
      flightStatus: "SCHEDULED",
      flightDate: tomorrow,
    });
    installFetch({ [today]: [morning, evening], [tomorrow]: [otherDay] });
    const user = userEvent.setup();
    renderToday();

    await checkFlight(user, "GF100");
    await checkFlight(user, "GF200");
    await user.click(screen.getByRole("button", { name: "Next day" }));
    await screen.findByRole("checkbox", { name: "Select flight GF900" });

    const checked = checkedCodes();
    const offer = ingestOfferCount();
    if (offer > 0) await submitOfferedIngest(user);

    expect({ offer, checked, posted: postedBatches.flat() }).toEqual({
      offer: 0,
      checked: [],
      posted: [],
    });
  });

  it("does not ingest the next day's flight that only reuses a checked sequence number", async () => {
    const today = iso(new Date());
    const tomorrow = iso(addDays(new Date(), 1));
    const selected = flight({
      flightSequenceNumber: 501,
      flightNumber: "100",
      origin: "BAH",
      flightStatus: "SCHEDULED",
      flightDate: today,
    });
    const otherSelected = flight({
      flightSequenceNumber: 502,
      flightNumber: "200",
      origin: "AUH",
      flightStatus: "DEPARTED",
      flightDate: today,
    });
    const reusedSequence = flight({
      flightSequenceNumber: 501,
      flightNumber: "777",
      origin: "MCT",
      flightStatus: "SCHEDULED",
      flightDate: tomorrow,
    });
    installFetch({
      [today]: [selected, otherSelected],
      [tomorrow]: [reusedSequence],
    });
    const user = userEvent.setup();
    renderToday();

    await checkFlight(user, "GF100");
    await checkFlight(user, "GF200");
    await user.click(screen.getByRole("button", { name: "Next day" }));
    await screen.findByRole("checkbox", { name: "Select flight GF777" });

    const checked = checkedCodes();
    const offer = ingestOfferCount();
    if (offer > 0) await submitOfferedIngest(user);

    expect(postedBatches.flat()).toEqual([]);
    expect(checked).toEqual([]);
    expect(offer).toBe(0);
  });

  it("does not ingest the previous day's flight that only reuses a checked sequence number", async () => {
    const today = iso(new Date());
    const yesterday = iso(subDays(new Date(), 1));
    const selected = flight({
      flightSequenceNumber: 601,
      flightNumber: "100",
      origin: "BAH",
      flightStatus: "SCHEDULED",
      flightDate: today,
    });
    const reusedSequence = flight({
      flightSequenceNumber: 601,
      flightNumber: "777",
      origin: "MCT",
      flightStatus: "SCHEDULED",
      flightDate: yesterday,
    });
    installFetch({ [today]: [selected], [yesterday]: [reusedSequence] });
    const user = userEvent.setup();
    renderToday();

    await checkFlight(user, "GF100");
    await user.click(screen.getByRole("button", { name: "Previous day" }));
    await screen.findByRole("checkbox", { name: "Select flight GF777" });

    const checked = checkedCodes();
    const offer = ingestOfferCount();
    if (offer > 0) await submitOfferedIngest(user);

    expect({ offer, checked, posted: postedBatches.flat() }).toEqual({
      offer: 0,
      checked: [],
      posted: [],
    });
  });

  it("does not keep a selection made on another day after Reset to today", async () => {
    const today = iso(new Date());
    const tomorrow = iso(addDays(new Date(), 1));
    const todayFlight = flight({
      flightSequenceNumber: 701,
      flightNumber: "100",
      origin: "BAH",
      flightStatus: "SCHEDULED",
      flightDate: today,
    });
    const tomorrowFlight = flight({
      flightSequenceNumber: 701,
      flightNumber: "777",
      origin: "MCT",
      flightStatus: "SCHEDULED",
      flightDate: tomorrow,
    });
    const tomorrowOther = flight({
      flightSequenceNumber: 702,
      flightNumber: "888",
      origin: "AUH",
      flightStatus: "SCHEDULED",
      flightDate: tomorrow,
    });
    installFetch({
      [today]: [todayFlight],
      [tomorrow]: [tomorrowFlight, tomorrowOther],
    });
    const user = userEvent.setup();
    renderToday();

    await screen.findByRole("checkbox", { name: "Select flight GF100" });
    await user.click(screen.getByRole("button", { name: "Next day" }));
    await checkFlight(user, "GF777");
    await checkFlight(user, "GF888");
    await user.click(screen.getByRole("button", { name: "Reset to today" }));
    await screen.findByRole("checkbox", { name: "Select flight GF100" });

    const checked = checkedCodes();
    const offer = ingestOfferCount();
    if (offer > 0) await submitOfferedIngest(user);

    expect({ offer, checked, posted: postedBatches.flat() }).toEqual({
      offer: 0,
      checked: [],
      posted: [],
    });
  });

  it("does not keep a selection after a calendar date change", async () => {
    const today = iso(new Date());
    const tomorrow = iso(addDays(new Date(), 1));
    const todayFlight = flight({
      flightSequenceNumber: 801,
      flightNumber: "100",
      origin: "BAH",
      flightStatus: "SCHEDULED",
      flightDate: today,
    });
    const tomorrowFlight = flight({
      flightSequenceNumber: 801,
      flightNumber: "777",
      origin: "MCT",
      flightStatus: "SCHEDULED",
      flightDate: tomorrow,
    });
    installFetch({ [today]: [todayFlight], [tomorrow]: [tomorrowFlight] });
    const user = userEvent.setup();
    renderToday();

    await checkFlight(user, "GF100");
    await user.click(screen.getByRole("button", { name: new RegExp(today) }));
    const cell = document.querySelector(`[data-day="${tomorrow}"]`);
    const dayButton = cell?.querySelector("button");
    if (!dayButton) throw new Error(`calendar day ${tomorrow} was not rendered`);
    await user.click(dayButton);
    await screen.findByRole("checkbox", { name: "Select flight GF777" });

    const checked = checkedCodes();
    const offer = ingestOfferCount();
    if (offer > 0) await submitOfferedIngest(user);

    expect({ offer, checked, posted: postedBatches.flat() }).toEqual({
      offer: 0,
      checked: [],
      posted: [],
    });
  });
});
