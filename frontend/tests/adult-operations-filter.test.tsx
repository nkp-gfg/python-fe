/**
 * Operations-card adult counts must open the passenger rows that produced
 * the number.
 *
 * The card footer "Adults" figure and the Economy / Business "Adults"
 * figures are economyDetail.adults and businessDetail.adults from
 * _analyze_passengers. Those counters skip staff (passengerType "E" or not
 * revenue) and skip children (isChild, set from the CHD edit code). The
 * per-cabin figure also restricts the cabin. Clicking the figure applies
 * that same status, cabin, and adult selection in the passenger table.
 *
 * These tests fail while the adult buttons leave the type filter unset,
 * because the table then keeps CHD children and staff in that status.
 */
import { execFileSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { useState, type ComponentProps } from "react";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { StatePanels, type PanelFilter } from "@/components/dashboard/state-panels";
import {
  PassengerTable,
  type FilterCabin,
  type FilterLoyalty,
  type FilterNationality,
  type FilterStatus,
  type FilterType,
} from "@/components/dashboard/passenger-table";
import type { PassengerRecord } from "@/lib/types";

const passengersRef: { current: PassengerRecord[] } = { current: [] };

vi.mock("@/lib/api", () => ({
  fetchPassengers: async () => ({ passengers: passengersRef.current }),
  fetchAudit: async () => ({ passengerAlerts: {} }),
}));

interface AdultClick {
  card: "Booked" | "Checked-In" | "Boarded";
  target: "footer" | "cabin";
  cabin?: "Economy" | "Business";
  shownCount: number;
  expectedNames: string[];
}

interface Scenario {
  id: string;
  flightNumber: string;
  origin: string;
  date: string;
  passengers: PassengerRecord[];
  stateSummary: ComponentProps<typeof StatePanels>["stateSummary"];
  adultClicks: AdultClick[];
  childNames: string[];
  staffNames: string[];
}

let scenarios: Scenario[] = [];

afterEach(() => {
  cleanup();
});

beforeAll(() => {
  const here = path.dirname(fileURLToPath(import.meta.url));
  const repoRoot = path.resolve(here, "../..");
  const raw = execFileSync("python3", ["backend/tests/adult_filter_fixture.py"], {
    cwd: repoRoot,
    encoding: "utf-8",
    maxBuffer: 64 * 1024 * 1024,
  });
  scenarios = JSON.parse(raw).scenarios;
});

function OperationsBoard({ scenario }: { scenario: Scenario }) {
  const [filterCabin, setFilterCabin] = useState<FilterCabin>("all");
  const [filterStatus, setFilterStatus] = useState<FilterStatus>("all");
  const [filterType, setFilterType] = useState<FilterType>("all");
  const [filterLoyalty, setFilterLoyalty] = useState<FilterLoyalty>("all");
  const [filterNationality, setFilterNationality] = useState<FilterNationality>("all");
  const [activeTab, setActiveTab] = useState<"overview" | "passengers">("overview");
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: { queries: { retry: false } },
      }),
  );

  // Same assignments as FlightWorkbench.handlePanelFilter.
  const handlePanelFilter = (filter: PanelFilter) => {
    setFilterStatus(filter.status ?? "all");
    setFilterCabin((filter.cabin ?? "all") as FilterCabin);
    setFilterType((filter.type ?? "all") as FilterType);
    setFilterLoyalty("all");
    setFilterNationality("all");
    setActiveTab("passengers");
  };

  return (
    <QueryClientProvider client={queryClient}>
      <StatePanels
        stateSummary={scenario.stateSummary}
        phase="SCHEDULED"
        focusCard="booked"
        onInfoClick={() => {}}
        onFilterClick={handlePanelFilter}
      />
      {activeTab === "passengers" ? (
        <PassengerTable
          flightNumber={scenario.flightNumber}
          origin={scenario.origin}
          date={scenario.date}
          filterCabin={filterCabin}
          setFilterCabin={setFilterCabin}
          filterStatus={filterStatus}
          setFilterStatus={setFilterStatus}
          filterType={filterType}
          setFilterType={setFilterType}
          filterLoyalty={filterLoyalty}
          setFilterLoyalty={setFilterLoyalty}
          filterNationality={filterNationality}
          setFilterNationality={setFilterNationality}
        />
      ) : null}
    </QueryClientProvider>
  );
}

function cardByTitle(title: string): HTMLElement {
  const label = screen.getByText(title, { selector: "span" });
  const card = label.closest("[data-slot=card]");
  if (!card) {
    throw new Error(`no card for ${title}`);
  }
  return card as HTMLElement;
}

function footerAdultsButton(card: HTMLElement): HTMLElement {
  const label = within(card).getByText("Adults", { selector: "span" });
  const button = label.parentElement?.querySelector("button");
  if (!button) {
    throw new Error("footer Adults button missing");
  }
  return button;
}

function cabinAdultsButton(card: HTMLElement, cabin: "Economy" | "Business"): HTMLElement {
  const label = within(card).getByText(cabin, { selector: "span" });
  const breakdown = label.parentElement?.nextElementSibling;
  const button = breakdown?.querySelector("button");
  if (!button) {
    throw new Error(`${cabin} Adults button missing`);
  }
  return button;
}

function cabinTotalButton(card: HTMLElement, cabin: "Economy" | "Business"): HTMLElement {
  const label = within(card).getByText(cabin, { selector: "span" });
  const button = label.parentElement?.querySelector("button");
  if (!button) {
    throw new Error(`${cabin} total button missing`);
  }
  return button;
}

function cabinKindButton(
  card: HTMLElement,
  cabin: "Economy" | "Business",
  kindIndex: number,
): HTMLElement {
  const label = within(card).getByText(cabin, { selector: "span" });
  const breakdown = label.parentElement?.nextElementSibling;
  const buttons = breakdown?.querySelectorAll("button");
  const button = buttons?.[kindIndex];
  if (!button) {
    throw new Error(`${cabin} breakdown button ${kindIndex} missing`);
  }
  return button;
}

async function visibleNames(): Promise<string[]> {
  await waitFor(() => {
    expect(screen.queryByText(/of .* passengers/)).not.toBeNull();
  });
  const body = document.querySelector("[data-slot=table-body]");
  if (!body) {
    return [];
  }
  return Array.from(body.querySelectorAll("tr"))
    .map((row) => row.querySelector("td span")?.textContent?.trim() ?? "")
    .filter((name) => name.length > 0 && !name.startsWith("Unnamed"))
    .sort();
}

function nameCounts(names: string[]): Map<string, number> {
  const counts = new Map<string, number>();
  for (const name of names) {
    counts.set(name, (counts.get(name) ?? 0) + 1);
  }
  return counts;
}

function expectSameNames(actual: string[], expected: string[]) {
  const actualCounts = nameCounts(actual);
  const expectedCounts = nameCounts(expected);
  const extra: string[] = [];
  const missing: string[] = [];
  for (const [name, count] of actualCounts) {
    const allowed = expectedCounts.get(name) ?? 0;
    for (let i = 0; i < count - allowed; i += 1) extra.push(name);
  }
  for (const [name, count] of expectedCounts) {
    const present = actualCounts.get(name) ?? 0;
    for (let i = 0; i < count - present; i += 1) missing.push(name);
  }
  expect({
    shown: actual.length,
    counted: expected.length,
    extra: extra.slice(0, 12),
    extraCount: extra.length,
    missing: missing.slice(0, 12),
    missingCount: missing.length,
  }).toEqual({
    shown: expected.length,
    counted: expected.length,
    extra: [],
    extraCount: 0,
    missing: [],
    missingCount: 0,
  });
}

function renderScenario(scenario: Scenario) {
  passengersRef.current = scenario.passengers;
  return render(<OperationsBoard scenario={scenario} />);
}

describe("adult count clicks open only the rows counted as adults", () => {
  it("loads CHD children and staff from the product parser", () => {
    const sample = scenarios.find((item) => item.id === "gf2056-sample");
    const synthetic = scenarios.find((item) => item.id === "synthetic-every-card");
    expect(sample).toBeTruthy();
    expect(synthetic).toBeTruthy();
    expect(sample!.childNames.length).toBeGreaterThan(0);
    expect(synthetic!.staffNames.length).toBeGreaterThan(0);
    expect(synthetic!.childNames.length).toBeGreaterThan(0);
  });

  it.each([
    ["gf2056-sample", "Booked", "footer", "all cabins"],
    ["gf2056-sample", "Checked-In", "footer", "all cabins"],
    ["gf2056-sample", "Boarded", "footer", "all cabins"],
    ["gf2056-sample", "Boarded", "cabin", "Economy"],
    ["gf2056-sample", "Boarded", "cabin", "Business"],
    ["synthetic-every-card", "Booked", "footer", "all cabins"],
    ["synthetic-every-card", "Booked", "cabin", "Economy"],
    ["synthetic-every-card", "Booked", "cabin", "Business"],
    ["synthetic-every-card", "Checked-In", "footer", "all cabins"],
    ["synthetic-every-card", "Checked-In", "cabin", "Economy"],
    ["synthetic-every-card", "Checked-In", "cabin", "Business"],
    ["synthetic-every-card", "Boarded", "footer", "all cabins"],
    ["synthetic-every-card", "Boarded", "cabin", "Economy"],
    ["synthetic-every-card", "Boarded", "cabin", "Business"],
  ] as const)(
    "%s %s %s %s adult click lists the counted adults",
    async (scenarioId, cardTitle, target, cabinLabel) => {
      const scenario = scenarios.find((item) => item.id === scenarioId)!;
      const click = scenario.adultClicks.find((item) => {
        if (item.card !== cardTitle || item.target !== target) {
          return false;
        }
        if (target === "cabin") {
          return item.cabin === cabinLabel;
        }
        return true;
      });
      expect(click).toBeTruthy();
      const user = userEvent.setup();
      renderScenario(scenario);
      const card = cardByTitle(cardTitle);
      const button =
        target === "footer"
          ? footerAdultsButton(card)
          : cabinAdultsButton(card, cabinLabel as "Economy" | "Business");
      expect(Number(button.textContent)).toBe(click!.shownCount);
      expect(click!.shownCount).toBe(click!.expectedNames.length);
      await user.click(button);
      const names = await visibleNames();
      expectSameNames(names, click!.expectedNames);
      for (const child of scenario.childNames) {
        if (click!.expectedNames.includes(child)) {
          continue;
        }
        expect(names).not.toContain(child);
      }
      for (const staff of scenario.staffNames) {
        expect(names).not.toContain(staff);
      }
    },
  );

  it("keeps the cabin and status filters when the adult figure is opened", async () => {
    const scenario = scenarios.find((item) => item.id === "synthetic-every-card")!;
    const user = userEvent.setup();
    renderScenario(scenario);
    const card = cardByTitle("Checked-In");
    await user.click(cabinAdultsButton(card, "Business"));
    const names = await visibleNames();
    expect(names).toEqual(["LAP, J-checkedIn", "REV, J-checkedIn"]);
    expect(names).not.toContain("REV, Y-checkedIn");
    expect(names).not.toContain("REV, J-booked");
    expect(names).not.toContain("REV, J-boarded");
    expect(names).not.toContain("CHD, J-checkedIn");
    expect(names).not.toContain("NR, J-checkedIn");
    expect(names).not.toContain("EMP, J-checkedIn");
  });

  it("still opens only children from the child figure", async () => {
    const scenario = scenarios.find((item) => item.id === "synthetic-every-card")!;
    const user = userEvent.setup();
    renderScenario(scenario);
    const card = cardByTitle("Boarded");
    // Breakdown order is Adults, Child, Infant, Staff.
    await user.click(cabinKindButton(card, "Economy", 1));
    const names = await visibleNames();
    expect(names).toEqual(["CHD, Y-boarded", "EMPCHD, Y-boarded"]);
  });

  it("still opens the whole cabin from the cabin total", async () => {
    const scenario = scenarios.find((item) => item.id === "synthetic-every-card")!;
    const user = userEvent.setup();
    renderScenario(scenario);
    const card = cardByTitle("Booked");
    await user.click(cabinTotalButton(card, "Economy"));
    const names = await visibleNames();
    expect(names).toEqual(
      [
        "CHD, Y-booked",
        "EMP, Y-booked",
        "EMPCHD, Y-booked",
        "LAP, Y-booked",
        "NR, Y-booked",
        "REV, Y-booked",
      ].sort(),
    );
  });
});
