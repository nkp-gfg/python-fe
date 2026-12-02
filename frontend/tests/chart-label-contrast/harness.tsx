import { createRoot } from "react-dom/client";
import { BoardingProgress } from "@/components/dashboard/boarding-progress";
import {
  CommercialInsightsTab,
  ExceptionsInsightsTab,
  ReadinessInsightsTab,
} from "@/components/dashboard/flight-insight-tabs";
import { HistoryOverview } from "@/components/dashboard/history-overview";
import { PhaseTransitionChart } from "@/components/dashboard/phase-transition-chart";
import { RevenueTab } from "@/components/dashboard/revenue-tab";
import { Providers } from "@/components/providers";
import AnalyticsPage from "@/app/analytics/page";
import type {
  FlightDashboard,
  FlightInsights,
  NetworkAnalyticsResponse,
  PhaseSnapshot,
  PhaseTransition,
} from "@/lib/types";
import "../../app/globals.css";

const analytics: NetworkAnalyticsResponse = {
  dateRange: { from: "2026-01-01", to: "2026-12-02" },
  filters: { origin: null, cabin: null, flightNumber: null },
  overview: {
    totalFlights: 4,
    uniqueRoutes: 2,
    uniqueStations: 3,
    daysTracked: 2,
    totalPassengers: 1000,
    totalSouls: 1000,
    avgPassengersPerFlight: 250,
    maxPassengersOnFlight: 400,
    economyPassengers: 640,
    businessPassengers: 360,
    avgLoadFactor: 80,
  },
  routePerformance: [{ origin: "ZZROUTE", totalPassengers: 151, flightCount: 2, avgPassengers: 75 }],
  bookingClassDistribution: [
    { cabin: "Y", bookingClass: "QQY", count: 161 },
    { cabin: "J", bookingClass: "JJB", count: 171 },
  ],
  nationalityDistribution: [{ nationality: "ZZNAT", count: 811 }],
  loyaltyDistribution: [{ tier: "G", tierName: "ZZLOYALTY", count: 77 }],
  mealDistribution: [{ mealCode: "ZZMEAL", count: 822 }],
  wheelchairDistribution: [{ code: "WCHR", count: 3 }],
  changeDistribution: [{ changeType: "ZZCHANGE", count: 833 }],
  totalChanges: 833,
  dailyTrends: [{ date: "2099-03-17", flights: 2, passengers: 100, changes: 4 }],
  partySizeDistribution: [{ partySize: 1, count: 88 }],
  pointOfSaleDistribution: [{ country: "ZZPOS", count: 844 }],
  operationalRates: {
    totalPassengers: 130,
    checkedIn: 70,
    boarded: 40,
    revenue: 100,
    standby: 2,
    checkInRate: 54,
    boardingRate: 31,
  },
  upgradeAnalytics: { cabinChanges: 5, upgradesConfirmed: 2 },
  bookingLeadTime: { sameDay: 10, within7d: 11, within30d: 12, within90d: 13, over90d: 9 },
};

const insights: FlightInsights = {
  connectingPassengers: { connecting: 10, local: 90, connectingPct: 10 },
  bookingChannels: {
    channels: { ZZCHANNEL: 501 },
    categories: { online: 501, agent: 0, corporate: 0, other: 0 },
  },
  paymentMethods: { ZZPAY: 502 },
  documentCompliance: {
    DOCS: { count: 1, pct: 1 },
    DOCV: { count: 1, pct: 1 },
    DOCA: { count: 1, pct: 1 },
  },
  checkInSequence: { total: 1, earliest: 1, latest: 2, median: 1 },
  bookingLeadTime: {
    avgDays: 3,
    minDays: 0,
    maxDays: 10,
    medianDays: 3,
    distribution: { sameDay: 1, within7d: 2, within30d: 3, within90d: 4, over90d: 5 },
  },
  seatOccupancy: { seated: 10, unseated: 2, seatPct: 80 },
  baggage: { withBags: 4, withoutBags: 6, totalBags: 5, avgBags: 1, dataAvailablePct: 50, withBagRoutes: 1 },
  editCodes: { uniqueCodes: 0, topCodes: [] },
  multiSegment: { distribution: {}, multiSegmentPct: 0 },
  pnrPartySize: { distribution: {}, avgSize: 1 },
  infantTracking: { total: 0, details: [] },
  wheelchairTypes: {},
  mealCodes: {},
  boardingRate: { boarded: 3, checkedIn: 4, notCheckedIn: 5, boardedPct: 30, checkedInPct: 40 },
  changeVelocity: { totalChanges: 0, changeTypes: {} },
  revenueClassMix: { Q: 12, J: 8 },
  ticketStatus: { vcrTypes: {}, withTicket: 6, withoutTicket: 2, ticketPct: 75 },
  flightInfo: null,
  corporateTravel: { totalCorporate: 4, corporatePct: 10, companies: { ZZCORP: 503 } },
  priorityPassengers: { total: 0, codes: {} },
  seniority: { withSeniority: 0, pct: 0 },
  connectionRisk: { atRiskCount: 1, totalConnecting: 10, riskPct: 10 },
  classMismatch: { total: 1, upgrades: 1, downgrades: 0 },
  passengerTypes: { ZZTYPE: 504 },
  boardingPasses: { issued: 3, notIssued: 7, issuedPct: 30 },
  reservationRecency: null,
  equipment: { aircraftType: "320", seatConfig: "Y" },
  checkInTimeline: { totalWithTime: 1, hourDistribution: { "23": 6 }, peakHour: "23", coveragePct: 10 },
  emergencyContacts: { withContact: 0, withoutContact: 1, coveragePct: 0 },
  nationalityBreakdown: { countries: {}, uniqueCountries: 0, unknown: 0, coveragePct: 0 },
  baggageRouting: { destinations: { ZZBAG: 505 }, paxWithRoutes: 1, coveragePct: 10 },
  standbyUpgrade: { standbyTotal: 2, upgradeTotal: 1, standbyCabins: { Y: 506 }, standbyPct: 2 },
  operationalReadiness: { noSeat: 1, checkedInNoBP: 1, notCheckedIn: 2, thruNoSeat: 0, readinessPct: 70 },
};

const boardingStamp = "2026-06-15T04:15:00.000Z";

function json(data: unknown) {
  return new Response(JSON.stringify(data), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

window.fetch = async (input) => {
  const url = String(input);
  if (url.includes("/analytics/network")) return json(analytics);
  if (url.includes("/boarding-progress")) {
    return json({
      flightNumber: "ZZ1",
      origin: "BAH",
      departureDate: "2026-06-15",
      totalPassengers: 40,
      checkinProgress: {
        current: 10,
        total: 40,
        percentage: 25,
        data: [{ timestamp: boardingStamp, count: 10, cumulativeCount: 10 }],
      },
      boardingProgress: {
        current: 4,
        total: 40,
        percentage: 10,
        data: [{ timestamp: boardingStamp, count: 4, cumulativeCount: 4 }],
      },
      milestones: [],
    });
  }
  if (url.includes("/flights")) return json([]);
  return json({});
};

const phase = (label: string): PhaseSnapshot =>
  ({
    phase: label,
    label,
    sequenceNumber: 1,
    capturedAt: boardingStamp,
    summary: {
      totalPassengers: 10,
      adultCount: 8,
      childCount: 1,
      infantCount: 1,
      totalSouls: 11,
      booked: { totalPassengers: 10 },
      checkedIn: { totalPassengers: 6 },
      boarded: { totalPassengers: 4 },
      economy: { total: 8 },
      business: { total: 2 },
      cabinTotals: { economy: { passengers: 8 }, business: { passengers: 2 } },
      totalMale: 5,
      totalFemale: 4,
      totalChildren: 1,
      totalInfants: 1,
    },
  }) as PhaseSnapshot;

const phases = [phase("ZZPHASE"), phase("ZZNEXT")];
const transitions: PhaseTransition[] = [
  {
    fromPhase: "a",
    toPhase: "b",
    fromLabel: "ZZFROM",
    toLabel: "ZZTO",
    flows: [{ fromState: "booked", toState: "checkedIn", count: 6 }],
    addedCount: 0,
    removedCount: 0,
  },
];

const revenueDashboard = {
  insights,
  stateSummary: { others: { noShow: 1 } },
  passengerSummary: { totalPassengers: 200 },
  analysis: { loyaltyCounts: { Gold: 40 }, revenue: 180, nonRevenue: 20 },
} as FlightDashboard;

declare global {
  interface Window {
    __onCardTexts: string[];
    __boardingAxisLabel: string;
  }
}

window.__boardingAxisLabel = new Date(boardingStamp).toLocaleString("en-US", {
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

window.__onCardTexts = [
  "ZZNAT",
  "811",
  "ZZMEAL",
  "822",
  "ZZCHANGE",
  "833",
  "ZZPOS",
  "844",
  "ZZROUTE",
  "151",
  "QQY",
  "161",
  "JJB",
  "171",
  "03-17",
  "Economy",
  "Business",
  "1,000",
  "Passengers",
  "Boarded",
  "Not Checked In",
  "130",
  "Status",
  "ZZLOYALTY",
  "77",
  "FF Members",
  "Solo",
  "88",
  "Bookings",
  "Same Day",
  "55",
  "Lead Time",
  "ZZHIST",
  "Boarding Passes",
  "ZZHOT",
  "909",
  "ZZPHASE",
  "ZZFROM: Booked",
  "ZZTO: Checked-In",
  "501",
  "Channels",
  "ZZPAY",
  "502",
  "Y Class",
  "J Class",
  "90d+",
  "ZZCORP",
  "503",
  "ZZTYPE",
  "504",
  "23:00",
  "ZZBAG",
  "505",
  "Cabin Y",
  "506",
  window.__boardingAxisLabel,
];

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section data-chart-surface={title} className="space-y-3 border-t border-border px-6 py-6">
      <h2 className="text-sm font-semibold text-foreground">{title}</h2>
      {children}
    </section>
  );
}

createRoot(document.getElementById("root")!).render(
  <Providers>
    <AnalyticsPage />
    <Section title="History charts">
      <HistoryOverview
        historySeries={[
          { key: "a", label: "ZZHIST", timestamp: "t0", booked: 10, onBoard: 4, boardingPasses: 6 },
          { key: "b", label: "ZZHIST2", timestamp: "t1", booked: 12, onBoard: 5, boardingPasses: 7 },
        ]}
        changeHotspots={[{ label: "ZZHOT", count: 909 }]}
        snapshots={[]}
        selectedSnapshotSequence={null}
        compareMode={false}
        compareLoading={false}
      />
    </Section>
    <Section title="Phase charts">
      <PhaseTransitionChart phases={phases} transitions={transitions} />
    </Section>
    <Section title="Commercial insight charts">
      <CommercialInsightsTab insights={insights} totalPassengers={20} />
    </Section>
    <Section title="Readiness insight charts">
      <ReadinessInsightsTab insights={insights} totalPassengers={20} />
    </Section>
    <Section title="Exception insight charts">
      <ExceptionsInsightsTab insights={insights} totalPassengers={20} />
    </Section>
    <Section title="Revenue charts">
      <RevenueTab dashboard={revenueDashboard} />
    </Section>
    <Section title="Boarding progress chart">
      <BoardingProgress flightNumber="ZZ1" origin="BAH" date="2026-06-15" />
    </Section>
  </Providers>,
);
