import { act, createElement } from "react"
import { createRoot } from "react-dom/client"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { ThemeProvider } from "next-themes"

import { ThemeToggle } from "@/components/theme-toggle"
import {
  DARK_CARD,
  LIGHT_CARD,
  assertOnCardLabels,
  assertPaintedTextReadable,
  assertTooltipStaysReadable,
  contrastRatio,
} from "@/components/dashboard/chart-label-contrast"

/**
 * Network analytics keeps its own copies of the donut, bar, and horizontal
 * bar builders. They paint the same near-white labels on the card.
 */

const captured = vi.hoisted(() => [] as Array<Record<string, unknown>>)

vi.mock("@/components/ui/echarts", () => ({
  EChart: (props: { option: Record<string, unknown> }) => {
    captured.push(props.option)
    return null
  },
}))

vi.mock("next/navigation", () => ({
  useSearchParams: () => ({ get: () => "" }),
}))

vi.mock("@tanstack/react-query", () => ({
  useQuery: ({ queryKey }: { queryKey: unknown[] }) => {
    if (queryKey[0] === "flights") {
      return { data: [], isLoading: false, isFetching: false, refetch: () => {} }
    }
    return {
      data: analyticsData,
      isLoading: false,
      isFetching: false,
      error: null,
      refetch: () => {},
    }
  },
}))

const analyticsData = {
  dateRange: { from: "2026-01-01", to: "2026-01-02" },
  filters: { origin: null, cabin: null, flightNumber: null },
  overview: {
    totalFlights: 4,
    uniqueRoutes: 2,
    uniqueStations: 3,
    daysTracked: 2,
    totalPassengers: 180,
    totalSouls: 190,
    avgPassengersPerFlight: 45,
    maxPassengersOnFlight: 100,
    economyPassengers: 150,
    businessPassengers: 30,
    avgLoadFactor: 70,
  },
  routePerformance: [{ origin: "BAH", totalPassengers: 150, flightCount: 3, avgPassengers: 50 }],
  bookingClassDistribution: [
    { cabin: "Y", bookingClass: "Q", count: 80 },
    { cabin: "J", bookingClass: "C", count: 20 },
  ],
  nationalityDistribution: [{ nationality: "BH", count: 40 }],
  loyaltyDistribution: [{ tier: "GLD", tierName: "Gold", count: 12 }],
  mealDistribution: [{ mealCode: "VGML", count: 6 }],
  wheelchairDistribution: [{ code: "WCHR", count: 2 }],
  changeDistribution: [{ changeType: "SEAT_CHANGE", count: 9 }],
  totalChanges: 9,
  dailyTrends: [{ date: "2026-01-01", flights: 2, passengers: 80, changes: 3 }],
  partySizeDistribution: [{ partySize: 1, count: 40 }],
  pointOfSaleDistribution: [{ country: "BH", count: 25 }],
  operationalRates: {
    totalPassengers: 180,
    checkedIn: 100,
    boarded: 40,
    revenue: 170,
    standby: 4,
    checkInRate: 55,
    boardingRate: 22,
  },
  upgradeAnalytics: { cabinChanges: 3, upgradesConfirmed: 1 },
  bookingLeadTime: { sameDay: 5, within7d: 10, within30d: 20, within90d: 8, over90d: 2 },
}

function cardNow() {
  return document.documentElement.classList.contains("dark") ? DARK_CARD : LIGHT_CARD
}

function assertAnalyticsOption(option: Record<string, unknown>) {
  assertTooltipStaysReadable(option as Parameters<typeof assertTooltipStaysReadable>[0])
  assertOnCardLabels(option as Parameters<typeof assertOnCardLabels>[0], cardNow())
  const axes = [option.xAxis, option.yAxis].flatMap((axis) => (Array.isArray(axis) ? axis : axis ? [axis] : []))
  for (const axis of axes) {
    const category = axis as { type?: string; axisLabel?: { color?: string; fontWeight?: number } }
    if (category.type !== "category" || !category.axisLabel?.color || (category.axisLabel.fontWeight ?? 0) >= 600) {
      continue
    }
    // Horizontal-bar names on this page are painted in the near-white text
    // color. Slate tick labels stay above this cutoff and are not the bug.
    if (contrastRatio(category.axisLabel.color, LIGHT_CARD) < 2) {
      assertPaintedTextReadable(option, category.axisLabel.color, cardNow(), "analytics category name")
    }
  }
}

beforeEach(() => {
  captured.length = 0
  window.localStorage.clear()
  document.body.innerHTML = ""
  document.documentElement.className = ""
})

describe("network analytics charts keep labels readable after the theme toggle", () => {
  it("donut totals, outside labels, bar values, and category names", async () => {
    const { default: AnalyticsPage } = await import("@/app/analytics/page")
    const host = document.createElement("div")
    document.body.appendChild(host)
    const root = createRoot(host)
    await act(async () => {
      root.render(
        createElement(
          ThemeProvider,
          { attribute: "class", defaultTheme: "dark", enableSystem: true, disableTransitionOnChange: true },
          createElement(AnalyticsPage),
          createElement(ThemeToggle),
        ),
      )
    })
    expect(document.documentElement.classList.contains("dark")).toBe(true)
    expect(captured.length).toBeGreaterThan(0)
    for (const option of captured) assertAnalyticsOption(option)

    const button = document.querySelector('button[aria-label="Toggle theme"]')
    expect(button).toBeTruthy()
    const mark = captured.length
    await act(async () => {
      ;(button as HTMLButtonElement).click()
    })
    expect(document.documentElement.classList.contains("dark")).toBe(false)
    const rebuilt = captured.slice(mark)
    const displayed = rebuilt.length > 0 ? rebuilt : captured
    for (const option of displayed) assertAnalyticsOption(option)
    act(() => {
      root.unmount()
    })
  })
})
