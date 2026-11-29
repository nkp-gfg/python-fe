/**
 * Spec: a selected flight is labeled with the airline stored on that flight.
 *
 * The flight list already prints `airline` + `flightNumber` from the flight
 * record returned by GET /flights. The active analytics filter, the comparison
 * headers, and the workbench title must use that same stored airline.
 * They fail today because those labels prefix the literal "GF".
 *
 * These tests fail while that prefix is hardcoded and pass once each label
 * uses the airline on the selected flight record.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { ThemeProvider } from "next-themes";
import { format, subDays } from "date-fns";
import type { ReactElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { FlightListItem } from "@/lib/types";
import { ToastProvider } from "@/components/ui/toast";

const harness = vi.hoisted(() => {
  function dashboardFromFlight(flight: FlightListItem) {
    const passengers = { male: 0, female: 0, children: 0, infants: 0 };
    return {
      flightStatus: flight,
      route: {
        origin: flight.origin,
        destination: flight.destination ?? "",
        departureDate: flight.departureDate,
      },
      passengerSummary: {
        totalPassengers: 1,
        adultCount: 1,
        childCount: 0,
        infantCount: 0,
        totalSouls: 1,
        cabinSummary: [],
      },
      analysis: {
        economy: { passengers, staff: { total: 0, male: 0, female: 0 }, total: 0 },
        business: { passengers, total: 0 },
        revenue: 0,
        nonRevenue: 0,
        totalMale: 0,
        totalFemale: 0,
        totalChildren: 0,
        checkedIn: 0,
        boarded: 0,
      },
      changeSummary: {},
      overview: {
        soulsOnBoard: 0,
        economySouls: 0,
        businessSouls: 0,
        manifestRecords: 1,
        totalSouls: 1,
        trackedChanges: 0,
      },
      dataIntegrity: { valid: true, checks: 0, warnings: [] },
      fetchedAt: flight.fetchedAt,
      flightPhase: flight.flightPhase ?? { phase: "SCHEDULED", label: "Scheduled" },
      tree: null,
      schedule: flight.schedule,
      stateSummary: {
        booked: { totalPassengers: 0 },
        checkedIn: { totalPassengers: 0 },
        boarded: { totalPassengers: 0 },
        others: { nonRevenue: 0 },
      },
      groupBookingSummary: null,
      specialRequestsSummary: null,
      codeshareInfo: [],
      freeTextRemarks: [],
      departureGate: flight.gate,
      insights: null,
      flightSequenceNumber: flight.flightSequenceNumber ?? null,
    };
  }

  return {
    params: new URLSearchParams(),
    flights: [] as FlightListItem[],
    dashboardFromFlight,
  };
});

vi.mock("next/navigation", () => ({
  useSearchParams: () => harness.params,
  usePathname: () => "/",
  useRouter: () => ({
    push: () => {},
    replace: () => {},
    prefetch: () => {},
    back: () => {},
  }),
}));

vi.mock("next/link", () => ({
  default: ({
    children,
    href,
  }: {
    children?: React.ReactNode;
    href: string;
  }) => <a href={href}>{children}</a>,
}));

vi.mock("next/dynamic", () => ({
  default: () =>
    function DynamicStub() {
      return null;
    },
}));

vi.mock("@/lib/api", () => ({
  fetchFlights: async () => harness.flights,
  fetchNetworkAnalytics: async () => null,
  fetchDashboard: async (flightNumber: string, origin?: string, date?: string) => {
    const flight = harness.flights.find(
      (item) =>
        item.flightNumber === flightNumber &&
        (origin == null || item.origin === origin) &&
        (date == null || item.departureDate === date),
    );
    if (!flight) {
      throw new Error(`no stored flight for ${flightNumber} ${origin ?? ""} ${date ?? ""}`);
    }
    return harness.dashboardFromFlight(flight);
  },
  fetchFlightTree: async () => null,
  fetchJobStatus: async () => ({ status: "completed", results: [] }),
  ingestFlight: async () => ({}),
  ingestBatch: async () => ({ jobId: "job", status: "accepted", flightsQueued: 0 }),
  getIngestFailureMessage: () => "",
}));

import AnalyticsPage from "@/app/analytics/page";
import ComparePage from "@/app/compare/page";
import { FlightWorkbench } from "@/components/dashboard/flight-workbench";

function departureDateInDefaultRange(): string {
  return format(subDays(new Date(), 1), "yyyy-MM-dd");
}

function storedFlight(overrides: Partial<FlightListItem> & Pick<FlightListItem, "airline" | "flightNumber" | "origin">): FlightListItem {
  const departureDate = overrides.departureDate ?? departureDateInDefaultRange();
  return {
    destination: "BAH",
    departureDate,
    status: "SCHEDULED",
    gate: "A1",
    aircraft: { type: "789", registration: "A9C-TEST" },
    schedule: {
      scheduledDeparture: `${departureDate}T08:00:00`,
      estimatedDeparture: `${departureDate}T08:00:00`,
      scheduledArrival: `${departureDate}T12:00:00`,
      estimatedArrival: `${departureDate}T12:00:00`,
      durationMinutes: 240,
    },
    passengerCounts: {},
    jumpSeat: { cockpit: 0, cabin: 0, cockpitInUse: false, cabinInUse: false },
    flightPhase: { phase: "SCHEDULED", label: "Scheduled" },
    fetchedAt: `${departureDate}T00:00:00Z`,
    ...overrides,
  };
}

function renderWithProviders(ui: ReactElement) {
  const client = new QueryClient({
    defaultOptions: {
      queries: { retry: false, gcTime: 0 },
    },
  });
  const view = render(
    <ThemeProvider attribute="class" defaultTheme="light" enableSystem={false}>
      <QueryClientProvider client={client}>
        <ToastProvider>{ui}</ToastProvider>
      </QueryClientProvider>
    </ThemeProvider>,
  );
  return { ...view, client };
}

function analyticsFilterText(): string {
  const heading = screen.getByText("Active Filters");
  const section = heading.parentElement;
  if (!section) {
    throw new Error("Active Filters section is missing");
  }
  const label = within(section).getByText("Flight");
  const row = label.parentElement;
  if (!row) {
    throw new Error("Flight filter row is missing");
  }
  return (row.textContent ?? "").replace(/\s+/g, "");
}

function storedLabel(flight: FlightListItem): string {
  return `${flight.airline}${flight.flightNumber}`;
}

describe("stored airline on flight labels", () => {
  let view: ReturnType<typeof renderWithProviders> | undefined;

  beforeEach(() => {
    harness.params = new URLSearchParams();
    harness.flights = [];
  });

  afterEach(() => {
    view?.unmount();
    view?.client.clear();
    view = undefined;
  });

  it("prints the selected flight's stored airline in the analytics filter", async () => {
    const gulf = storedFlight({ airline: "GF", flightNumber: "2006", origin: "BAH" });
    const qatar = storedFlight({ airline: "QR", flightNumber: "142", origin: "DOH", destination: "LHR" });
    harness.flights = [gulf, qatar];

    view = renderWithProviders(<AnalyticsPage />);

    const row = await screen.findByRole("button", { name: /QR142/ });
    expect(row.textContent ?? "").toContain(storedLabel(qatar));
    fireEvent.click(row);

    await waitFor(() => {
      expect(analyticsFilterText()).toBe(`Flight${storedLabel(qatar)}`);
    });
    expect(screen.queryByText("GF142")).toBeNull();
  });

  it("prints a second non-Gulf Air airline in the analytics filter", async () => {
    const oman = storedFlight({ airline: "WY", flightNumber: "77", origin: "MCT", destination: "BAH" });
    harness.flights = [oman];

    view = renderWithProviders(<AnalyticsPage />);

    const row = await screen.findByRole("button", { name: /WY77/ });
    fireEvent.click(row);

    await waitFor(() => {
      expect(analyticsFilterText()).toBe(`Flight${storedLabel(oman)}`);
    });
    expect(screen.queryByText("GF77")).toBeNull();
  });

  it("keeps Gulf Air on the analytics filter when that is the stored airline", async () => {
    const gulf = storedFlight({ airline: "GF", flightNumber: "2006", origin: "BAH" });
    harness.flights = [gulf];

    view = renderWithProviders(<AnalyticsPage />);

    const row = await screen.findByRole("button", { name: /GF2006/ });
    fireEvent.click(row);

    await waitFor(() => {
      expect(analyticsFilterText()).toBe("FlightGF2006");
    });
  });

  it("uses the stored airline when the analytics page is opened with the flight already selected", async () => {
    const qatar = storedFlight({ airline: "QR", flightNumber: "142", origin: "DOH", destination: "LHR" });
    const sameNumber = storedFlight({ airline: "GF", flightNumber: "142", origin: "BAH", destination: "LHR" });
    harness.flights = [sameNumber, qatar];
    harness.params = new URLSearchParams({
      flight: qatar.flightNumber,
      origin: qatar.origin,
      destination: qatar.destination ?? "",
    });

    view = renderWithProviders(<AnalyticsPage />);

    await screen.findByRole("button", { name: /QR142/ });
    await waitFor(() => {
      expect(analyticsFilterText()).toBe(`Flight${storedLabel(qatar)}`);
    });
    expect(screen.queryByText("GF142")).toBeNull();
  });

  it("prints the stored airline on both comparison headers after the flight is selected", async () => {
    const qatar = storedFlight({ airline: "QR", flightNumber: "142", origin: "DOH", destination: "LHR" });
    const gulf = storedFlight({ airline: "GF", flightNumber: "2006", origin: "BAH" });
    harness.flights = [gulf, qatar];

    view = renderWithProviders(<ComparePage />);

    const row = await screen.findByRole("button", { name: /QR142/ });
    expect(row.textContent ?? "").toContain(storedLabel(qatar));
    fireEvent.click(row);

    await screen.findByText("SOB");
    expect(screen.queryAllByText("GF142")).toEqual([]);
    const labels = screen.getAllByText(storedLabel(qatar));
    expect(labels.length).toBeGreaterThanOrEqual(3);
  });

  it("prints the stored airline in the workbench flight title", async () => {
    const oman = storedFlight({ airline: "WY", flightNumber: "77", origin: "MCT" });
    const qatar = storedFlight({ airline: "QR", flightNumber: "142", origin: "DOH", destination: "LHR" });
    harness.flights = [oman, qatar];

    view = renderWithProviders(<FlightWorkbench />);

    await waitFor(() => {
      const heading = screen.getByRole("heading", { level: 1 });
      const text = (heading.textContent ?? "").replace(/\s+/g, "");
      expect(text.startsWith(storedLabel(oman)), `heading text: ${text}`).toBe(true);
      expect(text.includes("GF77"), `heading text: ${text}`).toBe(false);
    });

    const qatarRow = screen.getAllByRole("button", { name: /QR142/ })[0];
    fireEvent.click(qatarRow);

    await waitFor(() => {
      const heading = screen.getByRole("heading", { level: 1 });
      const text = (heading.textContent ?? "").replace(/\s+/g, "");
      expect(text.startsWith(storedLabel(qatar))).toBe(true);
      expect(text.includes("GF142")).toBe(false);
    });
  });
});
