/**
 * Spec for per-cabin flight-history highlights.
 *
 * These tests fail while the history timeline decides booked and on-board
 * changes from the sum of every class, then paints that one flag on each
 * badge, and while boarding-pass counts are shown but never compared.
 * They pass once each class is compared with the immediately previous
 * snapshot and only the value that changed is highlighted.
 */
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { format } from "date-fns";

import { StatusHistory } from "@/components/dashboard/status-history";
import type { ClassCounts, FlightStatusRecord } from "@/lib/types";

const CHANGED_CLASS = "text-amber-600";
const BOARDING_PASS_HOTSPOT = /^(?:BP|Boarding Pass(?:es)?(?: Pax)?)$/;

vi.mock("@/components/ui/echarts", () => ({
  EChart: ({
    option,
    ariaLabel,
  }: {
    option: {
      yAxis?: { data?: unknown[] } | Array<{ data?: unknown[] }>;
      series?: { data?: unknown[] } | Array<{ data?: unknown[] }>;
    };
    ariaLabel?: string;
  }) => {
    const yAxis = Array.isArray(option.yAxis) ? option.yAxis[0] : option.yAxis;
    const labels = Array.isArray(yAxis?.data) ? yAxis.data.map((item) => String(item)) : [];
    const series = Array.isArray(option.series) ? option.series[0] : option.series;
    const values = Array.isArray(series?.data)
      ? series.data.map((item) => {
          if (typeof item === "number") return item;
          if (item && typeof item === "object" && "value" in item) {
            return Number((item as { value: unknown }).value);
          }
          return Number(item);
        })
      : [];
    return React.createElement("div", {
      "aria-label": ariaLabel,
      "data-labels": JSON.stringify(labels),
      "data-values": JSON.stringify(values),
    });
  },
}));

function classCounts(booked: number, onBoard: number, boardingPasses: number): ClassCounts {
  return {
    authorized: 0,
    booked,
    available: 0,
    thru: 0,
    local: booked,
    onBoard,
    boardingPasses,
    meals: 0,
    revenue: booked,
    nonRevenue: 0,
  };
}

function historyRecord(
  fetchedAt: string,
  passengerCounts: Record<string, ClassCounts>,
  overrides: Partial<FlightStatusRecord> = {},
): FlightStatusRecord {
  return {
    airline: "GF",
    flightNumber: "2057",
    origin: "BAH",
    departureDate: "2026-04-02",
    fetchedAt,
    status: "Boarding",
    aircraft: { type: "A321", registration: "A9C-NE" },
    schedule: {
      scheduledDeparture: "2026-04-02T14:00:00",
      estimatedDeparture: "2026-04-02T14:00:00",
      scheduledArrival: "2026-04-02T18:00:00",
      estimatedArrival: "2026-04-02T18:00:00",
      durationMinutes: 240,
    },
    gate: "B12",
    terminal: "1",
    boarding: { time: "13:30", indicator: "" },
    legs: [],
    passengerCounts,
    jumpSeat: { cockpit: 0, cabin: 0, cockpitInUse: false, cabinInUse: false },
    ...overrides,
  };
}

function cardForFetchedAt(container: HTMLElement, fetchedAt: string): HTMLElement {
  const label = format(new Date(fetchedAt), "HH:mm:ss · dd MMM");
  const timeNode = Array.from(container.querySelectorAll("span")).find((el) =>
    (el.textContent ?? "").includes(label),
  );
  if (!timeNode) {
    throw new Error(`Missing history time ${label}`);
  }
  let node: HTMLElement | null = timeNode.parentElement;
  while (node && node !== container) {
    if (node.querySelector('[data-slot="badge"] span.font-semibold')) return node;
    node = node.parentElement;
  }
  throw new Error(`Missing history card for ${label}`);
}

function metricSpan(card: HTMLElement, classCode: string, metric: "bkd" | "obd" | "bp"): HTMLElement {
  const badge = Array.from(card.querySelectorAll('[data-slot="badge"]')).find(
    (el) => el.querySelector("span.font-semibold")?.textContent === classCode,
  );
  if (!badge) throw new Error(`Missing ${classCode} badge`);
  const spans = Array.from(badge.children).filter((el): el is HTMLElement => el.tagName === "SPAN");
  const labelIndex = spans.findIndex((el) => el.textContent === metric);
  const value = labelIndex > 0 ? spans[labelIndex - 1] : undefined;
  if (!value) throw new Error(`Missing ${classCode} ${metric} value`);
  return value;
}

function expectMetric(
  card: HTMLElement,
  classCode: string,
  metric: "bkd" | "obd" | "bp",
  value: number,
  highlighted: boolean,
) {
  const span = metricSpan(card, classCode, metric);
  expect(span.textContent, `${classCode} ${metric} value`).toBe(String(value));
  expect(span.classList.contains(CHANGED_CLASS), `${classCode} ${metric} highlight`).toBe(highlighted);
}

function hotspotCounts(container: HTMLElement): Map<string, number> {
  const chart = container.querySelector('[aria-label="Change Hotspots"]');
  if (!chart) return new Map();
  const labels = JSON.parse(chart.getAttribute("data-labels") ?? "[]") as string[];
  const values = JSON.parse(chart.getAttribute("data-values") ?? "[]") as number[];
  return new Map(labels.map((label, index) => [label, values[index]]));
}

function hotspotCount(counts: Map<string, number>, label: string | RegExp): number {
  if (typeof label === "string") return counts.get(label) ?? 0;
  const matches = [...counts.entries()].filter(([key]) => label.test(key));
  if (matches.length > 1) {
    throw new Error(`Multiple hotspot labels matched ${label}: ${matches.map(([key]) => key).join(", ")}`);
  }
  return matches[0]?.[1] ?? 0;
}

function summaryValue(container: HTMLElement, label: string): string {
  const labelEl = Array.from(container.querySelectorAll("div")).find(
    (el) => el.childElementCount === 0 && el.textContent === label,
  );
  const value = labelEl?.parentElement?.querySelector(".text-2xl");
  if (!value?.textContent) throw new Error(`Missing summary ${label}`);
  return value.textContent;
}

async function renderHistory(newestFirst: FlightStatusRecord[]) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const headers = new Headers(init?.headers);
    if (headers.has("Authorization")) {
      throw new Error(`Unexpected Authorization header on ${url}`);
    }
    const body = url.includes("/status/history") ? newestFirst : url.includes("/snapshots") ? [] : null;
    if (body === null) throw new Error(`Unexpected fetch ${url}`);
    return new Response(JSON.stringify(body), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  });
  vi.stubGlobal("fetch", fetchMock);

  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  const view = render(
    React.createElement(
      QueryClientProvider,
      { client },
      React.createElement(StatusHistory, {
        flightNumber: "2057",
        origin: "BAH",
        date: "2026-04-02",
      }),
    ),
  );

  await waitFor(() => {
    expect(view.container.querySelectorAll('[data-slot="badge"] span.font-semibold').length).toBeGreaterThan(0);
  });

  const historyUrl = fetchMock.mock.calls.map(([input]) => String(input)).find((url) => url.includes("/status/history"));
  expect(historyUrl, "history request").toContain("/flights/2057/status/history");
  expect(historyUrl, "history origin").toContain("origin=BAH");
  expect(historyUrl, "history date").toContain("date=2026-04-02");

  return view;
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe("flight history cabin changes", () => {
  it("highlights only the class whose booked count changed against the previous snapshot", async () => {
    const oldest = "2026-04-02T10:00:00Z";
    const middle = "2026-04-02T11:00:00Z";
    const newest = "2026-04-02T12:00:00Z";
    const { container } = await renderHistory([
      historyRecord(newest, {
        Y: classCounts(110, 40, 30),
        J: classCounts(25, 8, 8),
        B: classCounts(12, 4, 4),
      }),
      historyRecord(middle, {
        Y: classCounts(110, 40, 30),
        J: classCounts(20, 8, 8),
        B: classCounts(12, 4, 4),
      }),
      historyRecord(oldest, {
        Y: classCounts(100, 40, 30),
        J: classCounts(20, 8, 8),
        B: classCounts(12, 4, 4),
      }),
    ]);

    const newestCard = cardForFetchedAt(container, newest);
    expectMetric(newestCard, "J", "bkd", 25, true);
    expectMetric(newestCard, "Y", "bkd", 110, false);
    expectMetric(newestCard, "B", "bkd", 12, false);
    expectMetric(newestCard, "J", "obd", 8, false);
    expectMetric(newestCard, "J", "bp", 8, false);

    const middleCard = cardForFetchedAt(container, middle);
    expectMetric(middleCard, "Y", "bkd", 110, true);
    expectMetric(middleCard, "J", "bkd", 20, false);
    expectMetric(middleCard, "B", "bkd", 12, false);
    expectMetric(middleCard, "Y", "obd", 40, false);
    expectMetric(middleCard, "Y", "bp", 30, false);

    const oldestCard = cardForFetchedAt(container, oldest);
    expectMetric(oldestCard, "Y", "bkd", 100, false);
    expectMetric(oldestCard, "J", "bkd", 20, false);
    expectMetric(oldestCard, "B", "bkd", 12, false);

    const hotspots = hotspotCounts(container);
    expect(hotspotCount(hotspots, "Booked Pax")).toBe(2);
    expect(hotspotCount(hotspots, "On Board Pax")).toBe(0);
    expect(hotspotCount(hotspots, BOARDING_PASS_HOTSPOT)).toBe(0);
  });

  it("highlights only the class whose on-board count changed", async () => {
    const previous = "2026-04-02T10:00:00Z";
    const current = "2026-04-02T11:00:00Z";
    const { container } = await renderHistory([
      historyRecord(current, {
        Y: classCounts(100, 40, 30),
        J: classCounts(20, 11, 8),
      }),
      historyRecord(previous, {
        Y: classCounts(100, 40, 30),
        J: classCounts(20, 8, 8),
      }),
    ]);

    const card = cardForFetchedAt(container, current);
    expectMetric(card, "J", "obd", 11, true);
    expectMetric(card, "Y", "obd", 40, false);
    expectMetric(card, "J", "bkd", 20, false);
    expectMetric(card, "Y", "bkd", 100, false);
    expectMetric(card, "J", "bp", 8, false);
    expectMetric(card, "Y", "bp", 30, false);
    expectMetric(cardForFetchedAt(container, previous), "Y", "obd", 40, false);

    const hotspots = hotspotCounts(container);
    expect(hotspotCount(hotspots, "On Board Pax")).toBe(1);
    expect(hotspotCount(hotspots, "Booked Pax")).toBe(0);
    expect(hotspotCount(hotspots, BOARDING_PASS_HOTSPOT)).toBe(0);
  });

  it("highlights each class when booked changes cancel out of the total", async () => {
    const previous = "2026-04-02T10:00:00Z";
    const current = "2026-04-02T11:00:00Z";
    const { container } = await renderHistory([
      historyRecord(current, {
        Y: classCounts(110, 40, 30),
        J: classCounts(20, 8, 8),
      }),
      historyRecord(previous, {
        Y: classCounts(100, 40, 30),
        J: classCounts(30, 8, 8),
      }),
    ]);

    const card = cardForFetchedAt(container, current);
    expectMetric(card, "Y", "bkd", 110, true);
    expectMetric(card, "J", "bkd", 20, true);
    expectMetric(card, "Y", "obd", 40, false);
    expectMetric(card, "J", "obd", 8, false);
    expectMetric(card, "Y", "bp", 30, false);
    expectMetric(card, "J", "bp", 8, false);
    expect(summaryValue(container, "Passenger Delta")).toBe("+0");

    const hotspots = hotspotCounts(container);
    expect(hotspotCount(hotspots, "Booked Pax")).toBe(1);
    expect(hotspotCount(hotspots, "On Board Pax")).toBe(0);
  });

  it("highlights a boarding-pass change on that class and counts it in the hotspot chart", async () => {
    const oldest = "2026-04-02T10:00:00Z";
    const middle = "2026-04-02T11:00:00Z";
    const newest = "2026-04-02T12:00:00Z";
    const { container } = await renderHistory([
      historyRecord(newest, {
        Y: classCounts(100, 40, 12),
        J: classCounts(20, 8, 7),
      }),
      historyRecord(middle, {
        Y: classCounts(100, 40, 10),
        J: classCounts(20, 8, 7),
      }),
      historyRecord(oldest, {
        Y: classCounts(100, 40, 10),
        J: classCounts(20, 8, 4),
      }),
    ]);

    const newestCard = cardForFetchedAt(container, newest);
    expectMetric(newestCard, "Y", "bp", 12, true);
    expectMetric(newestCard, "J", "bp", 7, false);
    expectMetric(newestCard, "Y", "bkd", 100, false);
    expectMetric(newestCard, "J", "bkd", 20, false);
    expectMetric(newestCard, "Y", "obd", 40, false);
    expectMetric(newestCard, "J", "obd", 8, false);

    const middleCard = cardForFetchedAt(container, middle);
    expectMetric(middleCard, "J", "bp", 7, true);
    expectMetric(middleCard, "Y", "bp", 10, false);
    expectMetric(middleCard, "J", "bkd", 20, false);
    expectMetric(middleCard, "J", "obd", 8, false);

    expectMetric(cardForFetchedAt(container, oldest), "Y", "bp", 10, false);
    expect(summaryValue(container, "BP Delta")).toBe("+5");

    const hotspots = hotspotCounts(container);
    expect(hotspotCount(hotspots, BOARDING_PASS_HOTSPOT)).toBe(2);
    expect(hotspotCount(hotspots, "Booked Pax")).toBe(0);
    expect(hotspotCount(hotspots, "On Board Pax")).toBe(0);
    expect(hotspotCount(hotspots, "Boarding")).toBe(0);
  });

  it("treats a class missing from the previous snapshot as zero without marking unchanged classes", async () => {
    const previous = "2026-04-02T10:00:00Z";
    const current = "2026-04-02T11:00:00Z";
    const previousCounts: Record<string, ClassCounts> = {
      Y: classCounts(100, 40, 30),
    };
    const currentY = classCounts(100, 40, 30);
    delete (currentY as { boardingPasses?: number }).boardingPasses;
    const { container } = await renderHistory([
      historyRecord(current, {
        Y: currentY,
        J: classCounts(4, 1, 1),
      }),
      historyRecord(previous, previousCounts),
    ]);

    const card = cardForFetchedAt(container, current);
    expectMetric(card, "Y", "bkd", 100, false);
    expectMetric(card, "Y", "obd", 40, false);
    const missingPasses = metricSpan(card, "Y", "bp");
    expect(["", "0"], "missing boardingPasses renders blank or zero").toContain(missingPasses.textContent);
    expect(missingPasses.classList.contains(CHANGED_CLASS), "Y bp highlight").toBe(true);
    expectMetric(card, "J", "bkd", 4, true);
    expectMetric(card, "J", "obd", 1, true);
    expectMetric(card, "J", "bp", 1, true);

    const hotspots = hotspotCounts(container);
    expect(hotspotCount(hotspots, "Booked Pax")).toBe(1);
    expect(hotspotCount(hotspots, "On Board Pax")).toBe(1);
    expect(hotspotCount(hotspots, BOARDING_PASS_HOTSPOT)).toBe(1);
  });

  it("counts a boarding-pass change separately from a boarding-time change", async () => {
    const previous = "2026-04-02T10:00:00Z";
    const current = "2026-04-02T11:00:00Z";
    const { container } = await renderHistory([
      historyRecord(
        current,
        {
          Y: classCounts(100, 40, 30),
          J: classCounts(20, 8, 9),
        },
        { boarding: { time: "13:40", indicator: "" } },
      ),
      historyRecord(previous, {
        Y: classCounts(100, 40, 30),
        J: classCounts(20, 8, 8),
      }),
    ]);

    const card = cardForFetchedAt(container, current);
    expectMetric(card, "J", "bp", 9, true);
    expectMetric(card, "Y", "bp", 30, false);
    expectMetric(card, "Y", "bkd", 100, false);
    expectMetric(card, "J", "obd", 8, false);
    expect(card.textContent).toContain("13:40");

    const hotspots = hotspotCounts(container);
    expect(hotspotCount(hotspots, "Boarding")).toBe(1);
    expect(hotspotCount(hotspots, BOARDING_PASS_HOTSPOT)).toBe(1);
    expect(hotspotCount(hotspots, "Booked Pax")).toBe(0);
    expect(hotspotCount(hotspots, "On Board Pax")).toBe(0);
  });
});
