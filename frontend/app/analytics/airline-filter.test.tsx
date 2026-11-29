/**
 * Selecting a flight on the network analytics page must send that row's airline.
 *
 * The page already renders the airline on each flight row. These tests render
 * that page, choose a row, and read the /analytics/network request the page
 * issues. They fail while the request leaves the airline out.
 */
import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { format, subDays } from "date-fns";
import { ThemeProvider } from "next-themes";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";

import AnalyticsPage from "./page";

const DAY = format(subDays(new Date(), 1), "yyyy-MM-dd");

function flight(airline: string) {
  return {
    airline,
    flightNumber: "2057",
    origin: "BAH",
    destination: "LHR",
    departureDate: DAY,
    status: "ON TIME",
    gate: "A1",
    fetchedAt: "2026-11-20T08:00:00Z",
  };
}

function jsonResponse(body: unknown) {
  return {
    ok: true,
    status: 200,
    statusText: "OK",
    json: async () => body,
  };
}

function renderPage(search: string, flights: ReturnType<typeof flight>[]) {
  const analyticsUrls: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/flights")) {
        return Promise.resolve(jsonResponse(flights));
      }
      if (url.includes("/analytics/network")) {
        analyticsUrls.push(url);
        return new Promise(() => {});
      }
      return Promise.reject(new Error(`unexpected request ${url}`));
    }),
  );

  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  function Wrapper({ children }: { children: ReactNode }) {
    return (
      <SearchParamsContext.Provider value={new URLSearchParams(search)}>
        <ThemeProvider attribute="class" defaultTheme="dark" enableSystem>
          <QueryClientProvider client={client}>{children}</QueryClientProvider>
        </ThemeProvider>
      </SearchParamsContext.Provider>
    );
  }

  render(<AnalyticsPage />, { wrapper: Wrapper });
  return analyticsUrls;
}

describe("network analytics flight selection", () => {
  beforeEach(() => {
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: (query: string) => ({
        matches: false,
        media: query,
        onchange: null,
        addEventListener: () => {},
        removeEventListener: () => {},
        addListener: () => {},
        removeListener: () => {},
        dispatchEvent: () => false,
      }),
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("sends the clicked row's airline with the flight number", async () => {
    const analyticsUrls = renderPage("", [flight("GF"), flight("XX")]);

    const row = await screen.findByRole("button", { name: /XX2057/ });
    row.click();

    await waitFor(() => {
      const latest = analyticsUrls.at(-1) ?? "";
      expect(latest).toContain("flight_number=2057");
      expect(latest).toContain("origin=BAH");
      expect(latest).toContain("destination=LHR");
      expect(latest).toContain("airline=XX");
      expect(latest).not.toContain("airline=GF");
    });
  });

  it("sends the airline of the flight selected from the page query", async () => {
    const analyticsUrls = renderPage(
      `flight=2057&origin=BAH&destination=LHR&date=${DAY}`,
      [flight("XX")],
    );

    await screen.findByRole("button", { name: /XX2057/ });

    await waitFor(() => {
      const latest = analyticsUrls.at(-1) ?? "";
      expect(latest).toContain("flight_number=2057");
      expect(latest).toContain("airline=XX");
    });
  });
});
