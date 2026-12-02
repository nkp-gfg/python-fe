import { act, createElement, type ReactNode } from "react"
import { createRoot, type Root } from "react-dom/client"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { ThemeProvider } from "next-themes"

import { ThemeToggle } from "@/components/theme-toggle"
import { CommercialInsightsTab, ExceptionsInsightsTab, ReadinessInsightsTab } from "@/components/dashboard/flight-insight-tabs"
import { HistoryOverview } from "@/components/dashboard/history-overview"
import { PhaseTransitionChart } from "@/components/dashboard/phase-transition-chart"
import { RevenueTab } from "@/components/dashboard/revenue-tab"
import {
  DARK_CARD,
  LIGHT_CARD,
  assertFunnelLabelsContrastWithSegments,
  assertOnCardLabels,
  assertTooltipStaysReadable,
} from "@/components/dashboard/chart-label-contrast"

/**
 * These tests fail while chart labels are painted in the near-white color
 * `#e2e8f0` on the light card. They pass once on-card labels follow the
 * active theme and funnel labels stay readable on their segments.
 *
 * The theme class is applied by next-themes in an effect, after the render
 * that sees the new theme. Reading `documentElement.classList` during that
 * render still sees the previous theme, so a fix that does that stays red.
 */

type Captured = { aria?: string; option: Record<string, unknown> }

const captured = vi.hoisted(() => [] as Captured[])

vi.mock("@/components/ui/echarts", () => ({
  EChart: (props: { option: Record<string, unknown>; ariaLabel?: string }) => {
    captured.push({ aria: props.ariaLabel, option: props.option })
    return null
  },
}))

const insights = {
  bookingChannels: {
    channels: { Web: 120, Agent: 40 },
    categories: { online: 120, agent: 40, corporate: 0, other: 0 },
  },
  paymentMethods: { Card: 90, Cash: 30 },
  revenueClassMix: { Q: 100, S: 20, C: 15 },
  bookingLeadTime: null,
  corporateTravel: { companies: { Acme: 12 }, corporatePct: 10, totalCorporate: 12 },
  ticketStatus: { withTicket: 80, ticketPct: 50, withoutTicket: 80 },
  boardingPasses: { issued: 40, issuedPct: 25, notIssued: 120 },
  boardingRate: { checkedIn: 50, checkedInPct: 30, boarded: 20, boardedPct: 12 },
  documentCompliance: {
    DOCS: { count: 10, pct: 6 },
    DOCV: { count: 4, pct: 2 },
    DOCA: { count: 3, pct: 2 },
  },
  operationalReadiness: {
    readinessPct: 40,
    noSeat: 2,
    checkedInNoBP: 3,
    notCheckedIn: 4,
    thruNoSeat: 1,
  },
  seatOccupancy: { seated: 140, unseated: 20, seatPct: 87 },
  baggage: {
    withBags: 50,
    withoutBags: 110,
    totalBags: 70,
    avgBags: 0.4,
    dataAvailablePct: 30,
    withBagRoutes: 2,
  },
  baggageRouting: { destinations: { LHR: 8 } },
  checkInTimeline: { hourDistribution: { "9": 6 }, coveragePct: 20 },
  wheelchairTypes: {},
  mealCodes: {},
  standbyUpgrade: { standbyCabins: { Y: 6, J: 2 }, standbyTotal: 8, upgradeTotal: 3 },
  priorityPassengers: { codes: {} },
  passengerTypes: { ADULT: 150, CHILD: 10 },
  connectionRisk: { atRiskCount: 2, riskPct: 20, totalConnecting: 10 },
  connectingPassengers: { connecting: 10 },
  classMismatch: { total: 3, upgrades: 2, downgrades: 1 },
}

function phase(label: string) {
  return {
    label,
    summary: {
      booked: { totalPassengers: 40 },
      checkedIn: { totalPassengers: 25 },
      boarded: { totalPassengers: 10 },
      totalMale: 30,
      totalFemale: 28,
      totalChildren: 4,
      totalInfants: 2,
      cabinTotals: { economy: { passengers: 90 }, business: { passengers: 15 } },
    },
  }
}

function cardNow() {
  return document.documentElement.classList.contains("dark") ? DARK_CARD : LIGHT_CARD
}

function latestOption(aria: string) {
  const matches = captured.filter((entry) => entry.aria === aria)
  const found = matches[matches.length - 1]
  expect(found, `chart "${aria}" was not passed to EChart`).toBeTruthy()
  return found!.option
}

function assertChart(option: Record<string, unknown>) {
  assertTooltipStaysReadable(option as Parameters<typeof assertTooltipStaysReadable>[0])
  assertOnCardLabels(option as Parameters<typeof assertOnCardLabels>[0], cardNow())
}

async function mount(node: ReactNode) {
  captured.length = 0
  window.localStorage.clear()
  document.documentElement.className = ""
  const host = document.createElement("div")
  document.body.appendChild(host)
  const root: Root = createRoot(host)
  await act(async () => {
    root.render(
      createElement(
        ThemeProvider,
        { attribute: "class", defaultTheme: "dark", enableSystem: true, disableTransitionOnChange: true },
        node,
        createElement(ThemeToggle),
      ),
    )
  })
  expect(document.documentElement.classList.contains("dark"), "default theme should paint the dark card").toBe(true)
  return {
    async toggleTheme() {
      const button = document.querySelector('button[aria-label="Toggle theme"]')
      expect(button, "header theme toggle").toBeTruthy()
      await act(async () => {
        ;(button as HTMLButtonElement).click()
      })
    },
    async clickButton(label: string) {
      const button = [...document.querySelectorAll("button")].find((candidate) => candidate.textContent?.includes(label))
      expect(button, `button ${label}`).toBeTruthy()
      await act(async () => {
        ;(button as HTMLButtonElement).click()
      })
    },
    unmount() {
      act(() => {
        root.unmount()
      })
      host.remove()
    },
  }
}

beforeEach(() => {
  captured.length = 0
  window.localStorage.clear()
  document.body.innerHTML = ""
})

describe("flight charts keep labels readable after the theme toggle", () => {
  it("commercial insight donut, cabin names, bar values, and funnel labels", async () => {
    const view = await mount(
      createElement(CommercialInsightsTab, {
        insights: insights as never,
        totalPassengers: 160,
      }),
    )
    for (const aria of ["Booking Channels", "Revenue Class Mix", "Payment Methods", "Corporate Accounts", "Passenger Progress Funnel"]) {
      assertChart(latestOption(aria))
    }

    await view.toggleTheme()
    expect(document.documentElement.classList.contains("dark")).toBe(false)
    expect(cardNow()).toEqual(LIGHT_CARD)
    for (const aria of ["Booking Channels", "Revenue Class Mix", "Payment Methods", "Corporate Accounts", "Passenger Progress Funnel"]) {
      assertChart(latestOption(aria))
    }
    view.unmount()
  })

  it("funnel labels stay readable against the segment they are drawn on", async () => {
    const view = await mount(
      createElement(CommercialInsightsTab, {
        insights: insights as never,
        totalPassengers: 160,
      }),
    )
    assertFunnelLabelsContrastWithSegments(
      latestOption("Passenger Progress Funnel") as Parameters<typeof assertFunnelLabelsContrastWithSegments>[0],
    )
    await view.toggleTheme()
    assertFunnelLabelsContrastWithSegments(
      latestOption("Passenger Progress Funnel") as Parameters<typeof assertFunnelLabelsContrastWithSegments>[0],
    )
    view.unmount()
  })

  it("readiness and exception ranked-bar values stay readable in both themes", async () => {
    const readiness = await mount(
      createElement(ReadinessInsightsTab, { insights: insights as never, totalPassengers: 160 }),
    )
    assertChart(latestOption("Bag Routing Destinations"))
    await readiness.toggleTheme()
    expect(document.documentElement.classList.contains("dark")).toBe(false)
    assertChart(latestOption("Bag Routing Destinations"))
    readiness.unmount()

    const exceptions = await mount(
      createElement(ExceptionsInsightsTab, { insights: insights as never, totalPassengers: 160 }),
    )
    assertChart(latestOption("Standby Pressure by Cabin"))
    assertChart(latestOption("Passenger Type Mix"))
    await exceptions.toggleTheme()
    assertChart(latestOption("Standby Pressure by Cabin"))
    assertChart(latestOption("Passenger Type Mix"))
    exceptions.unmount()
  })

  it("revenue booking-channel total stays readable in both themes", async () => {
    const view = await mount(
      createElement(RevenueTab, {
        dashboard: {
          insights,
          stateSummary: { others: { noShow: 3 } },
          passengerSummary: { totalPassengers: 160 },
          analysis: { revenue: 1000, nonRevenue: 0, loyaltyCounts: { GLD: 4 } },
        } as never,
      }),
    )
    const donut = captured.map((entry) => entry.option).find((option) => {
      const series = (option.series as { type?: string }[]) ?? []
      return series.some((item) => item.type === "pie")
    })
    expect(donut, "revenue donut").toBeTruthy()
    assertChart(donut!)

    await view.toggleTheme()
    const lightDonut = [...captured].reverse().find((entry) => {
      const series = (entry.option.series as { type?: string }[]) ?? []
      return series.some((item) => item.type === "pie")
    })
    expect(lightDonut, "revenue donut after theme toggle").toBeTruthy()
    assertChart(lightDonut!.option)
    view.unmount()
  })

  it("phase journey names stay readable on the stacked, demographic, cabin, and flow charts", async () => {
    const view = await mount(
      createElement(PhaseTransitionChart, {
        phases: [phase("Check-in"), phase("Boarding")] as never,
        transitions: [
          {
            fromPhase: "checkin",
            toPhase: "boarding",
            fromLabel: "Check-in",
            toLabel: "Boarding",
            addedCount: 1,
            removedCount: 0,
            flows: [{ fromState: "booked", toState: "checkedIn", count: 8 }],
          },
        ] as never,
      }),
    )

    assertChart(latestOption("Phase stacked bar comparison"))
    await view.clickButton("Demographics")
    assertChart(latestOption("Passenger demographics breakdown"))
    await view.clickButton("Cabin")
    assertChart(latestOption("Cabin distribution chart"))
    await view.clickButton("Flow")
    assertChart(latestOption("Phase transition Sankey flow"))

    await view.toggleTheme()
    expect(document.documentElement.classList.contains("dark")).toBe(false)
    await view.clickButton("Status")
    assertChart(latestOption("Phase stacked bar comparison"))
    await view.clickButton("Demographics")
    assertChart(latestOption("Passenger demographics breakdown"))
    await view.clickButton("Cabin")
    assertChart(latestOption("Cabin distribution chart"))
    await view.clickButton("Flow")
    assertChart(latestOption("Phase transition Sankey flow"))
    view.unmount()
  })

  it("history hotspot values stay readable in both themes", async () => {
    const view = await mount(
      createElement(HistoryOverview, {
        historySeries: [
          { key: "a", label: "09:00", timestamp: "09:00", booked: 10, onBoard: 0, boardingPasses: 0 },
          { key: "b", label: "10:00", timestamp: "10:00", booked: 20, onBoard: 4, boardingPasses: 6 },
        ],
        changeHotspots: [{ label: "Seat", count: 14 }],
        snapshots: [],
        compareMode: false,
        compareLoading: false,
      }),
    )
    assertChart(latestOption("Change Hotspots"))
    await view.toggleTheme()
    assertChart(latestOption("Change Hotspots"))
    view.unmount()
  })
})
