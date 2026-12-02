/**
 * The Journey tab labels a mutually exclusive remainder "Booked".
 *
 * Passengers who are already checked in or boarded are omitted from that
 * figure. These tests render the phase cards, the phase detail panel, and
 * the phase comparison chart with a payload produced by get_phase_journey.
 * They fail until the remainder is labeled "Not checked in" and any figure
 * still labeled "Booked" is the full manifest.
 *
 *   cd frontend && node --import tsx --test --test-force-exit tests/phase-booked-label.test.tsx
 */
import "./jsdom-setup";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import path from "node:path";
import { afterEach, test } from "node:test";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { PhaseJourney } from "@/components/dashboard/phase-journey";
import { FlightWorkbench } from "@/components/dashboard/flight-workbench";
import { StatePanels } from "@/components/dashboard/state-panels";
import { ToastProvider } from "@/components/ui/toast";
import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime";
import { PathnameContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import type { PhaseJourneyResponse } from "@/lib/types";

interface PhaseExpect {
  total: number;
  notCheckedIn: number;
  checkedInOnly: number;
  boarded: number;
}

interface PhaseCase {
  flightNumber: string;
  origin: string;
  date: string;
  journey: PhaseJourneyResponse;
  expected: Record<string, PhaseExpect>;
  dashboard: {
    flightPhase: { phase: "CHECK_IN" | "BOARDING" | "SCHEDULED" | "CLOSED" | "DEPARTED" };
    stateSummary: Parameters<typeof StatePanels>[0]["stateSummary"];
    analysis: { notCheckedIn: number; checkedIn: number; boarded: number };
  };
}

const NOT_CHECKED_IN = /^not checked in$/;
const BOOKED = /^booked$/;
const CHECKED_IN = /^(chkin|checked in)$/;
const BOARDED = /^(board|boarded)$/;

function normalize(text: string): string {
  return text.replace(/-/g, " ").replace(/\s+/g, " ").trim().toLowerCase();
}

function loadCase(): PhaseCase {
  const python = process.env.PYTHON || "python3";
  const root = path.resolve(import.meta.dirname, "../..");
  const pythonPath = [process.env.PYTHONPATH, "/tmp/pydeps"].filter(Boolean).join(":");
  const stdout = execFileSync(python, ["backend/tests/test_phase_booked_label.py", "--json"], {
    cwd: root,
    env: { ...process.env, PYTHONPATH: pythonPath },
    encoding: "utf8",
    maxBuffer: 32 * 1024 * 1024,
  });
  return JSON.parse(stdout) as PhaseCase;
}

interface Pair {
  label: string;
  value: number;
}

function nearestNumber(labelEl: Element): number | null {
  let scope: Element | null = labelEl.parentElement;
  for (let depth = 0; depth < 3 && scope; depth += 1) {
    const nums = Array.from(scope.querySelectorAll("p, span, button")).filter((el) => {
      if (el === labelEl || labelEl.contains(el) || el.contains(labelEl)) return false;
      return el.children.length === 0 && /^\d+$/.test((el.textContent ?? "").trim());
    });
    if (nums.length === 1) return Number(nums[0].textContent);
    scope = scope.parentElement;
  }
  return null;
}

function labeledPairs(root: ParentNode): Pair[] {
  const pairs: Pair[] = [];
  root.querySelectorAll("p, span, h3").forEach((el) => {
    if (el.children.length > 0) return;
    const label = normalize(el.textContent ?? "");
    if (!label || /^\d+$/.test(label)) return;
    const value = nearestNumber(el);
    if (value === null) return;
    pairs.push({ label, value });
  });
  return pairs;
}

function valuesFor(root: ParentNode, pattern: RegExp): number[] {
  return labeledPairs(root).filter((pair) => pattern.test(pair.label)).map((pair) => pair.value);
}

function assertRemainderIsNotBooked(root: HTMLElement, expected: PhaseExpect, where: string) {
  const booked = valuesFor(root, BOOKED);
  const remainder = valuesFor(root, NOT_CHECKED_IN);
  const checkedIn = valuesFor(root, CHECKED_IN);
  const boarded = valuesFor(root, BOARDED);
  const seen = labeledPairs(root).map((pair) => `${pair.label}=${pair.value}`).join(", ");

  assert.ok(
    remainder.length > 0,
    `${where}: the ${expected.notCheckedIn} passengers who are neither checked in nor boarded must be labeled "Not checked in". Saw: ${seen}`,
  );
  for (const value of remainder) {
    assert.equal(
      value,
      expected.notCheckedIn,
      `${where}: "Not checked in" must be the exclusive remainder ${expected.notCheckedIn}, not another bucket. Saw: ${seen}`,
    );
  }
  for (const value of booked) {
    assert.equal(
      value,
      expected.total,
      `${where}: a figure labeled "Booked" must be the full manifest ${expected.total}. The remainder ${expected.notCheckedIn} omits passengers already checked in or boarded. Saw: ${seen}`,
    );
  }
  assert.ok(checkedIn.length > 0 && checkedIn.every((value) => value === expected.checkedInOnly), `${where}: checked-in count. Saw: ${seen}`);
  assert.ok(boarded.length > 0 && boarded.every((value) => value === expected.boarded), `${where}: boarded count. Saw: ${seen}`);

  const headline = root.querySelector(".text-lg");
  if (headline) {
    assert.equal(
      headline.textContent?.trim(),
      String(expected.total),
      `${where}: the manifest total shown beside the phase must stay ${expected.total}`,
    );
  }
}

function chartOptions(container: HTMLElement): { ariaLabel: string; option: Record<string, unknown> }[] {
  const found: { ariaLabel: string; option: Record<string, unknown> }[] = [];
  const seen = new Set<unknown>();
  const visit = (fiber: { memoizedProps?: { option?: unknown; ariaLabel?: unknown }; child?: unknown; sibling?: unknown } | null) => {
    while (fiber && !seen.has(fiber)) {
      seen.add(fiber);
      const props = fiber.memoizedProps;
      if (props && props.option && typeof props.ariaLabel === "string") {
        found.push({ ariaLabel: props.ariaLabel, option: props.option as Record<string, unknown> });
      }
      if (fiber.child) visit(fiber.child as typeof fiber);
      fiber = (fiber.sibling as typeof fiber) ?? null;
    }
  };
  const roots: Element[] = [container, ...Array.from(container.querySelectorAll("*"))];
  for (const el of roots) {
    const key = Object.keys(el).find((name) => name.startsWith("__reactFiber$") || name.startsWith("__reactContainer$"));
    if (key) visit((el as unknown as Record<string, unknown>)[key] as Parameters<typeof visit>[0]);
  }
  const byLabel = new Map<string, { ariaLabel: string; option: Record<string, unknown> }>();
  for (const item of found) byLabel.set(item.ariaLabel, item);
  return [...byLabel.values()];
}

afterEach(() => {
  cleanup();
});

function renderJourney(phaseCase: PhaseCase) {
  const requests: { url: string; authorization: string | null }[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const headers = new Headers(init?.headers);
    requests.push({ url, authorization: headers.get("authorization") });
    if (url.includes("/phase-journey")) {
      return new Response(JSON.stringify(phaseCase.journey), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    return new Response(JSON.stringify({ detail: "not found" }), { status: 404 });
  }) as typeof fetch;

  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const view = render(
    <QueryClientProvider client={client}>
      <PhaseJourney
        flightNumber={phaseCase.flightNumber}
        origin={phaseCase.origin}
        date={phaseCase.date}
      />
    </QueryClientProvider>,
  );
  return { view, requests, client };
}

async function shownJourney(phaseCase: PhaseCase) {
  const rendered = renderJourney(phaseCase);
  await waitFor(() => {
    assert.ok(screen.getByText("Flight Phase Journey"));
  });
  assert.ok(rendered.requests.length > 0, "opening Journey must request the phase-journey payload");
  assert.equal(rendered.requests[0].authorization, null, "the phase-journey request sends no credential");
  assert.match(rendered.requests[0].url, /\/flights\/2057\/phase-journey\?/);
  for (const phase of phaseCase.journey.phases) {
    const expected = phaseCase.expected[phase.phase];
    assert.notEqual(expected.notCheckedIn, expected.total);
  }
  return rendered;
}

function phaseCard(label: string): HTMLElement {
  const card = screen.getAllByRole("button").find(
    (button) => button.textContent?.includes(label) && button.querySelector(".text-lg"),
  );
  assert.ok(card, `phase card ${label}`);
  return card;
}

test("phase cards label the not-checked-in remainder Booked", async () => {
  const phaseCase = loadCase();
  await shownJourney(phaseCase);
  for (const phase of phaseCase.journey.phases) {
    assertRemainderIsNotBooked(phaseCard(phase.label), phaseCase.expected[phase.phase], `${phase.label} card`);
  }
});

test("phase detail panel labels the not-checked-in remainder Booked", async () => {
  const phaseCase = loadCase();
  await shownJourney(phaseCase);
  for (const phase of phaseCase.journey.phases) {
    fireEvent.click(phaseCard(phase.label));
    const detailHeading = await screen.findByText(new RegExp(`${phase.label} Phase Detail`));
    const detail = detailHeading.closest("[data-slot='card']");
    assert.ok(detail, `${phase.label} detail`);
    assertRemainderIsNotBooked(detail as HTMLElement, phaseCase.expected[phase.phase], `${phase.label} detail`);
  }
});

test("phase comparison transition rows label the not-checked-in remainder Booked", async () => {
  const phaseCase = loadCase();
  await shownJourney(phaseCase);
  const chartRoot = screen.getByText("Phase Comparison").parentElement?.parentElement;
  assert.ok(chartRoot, "phase comparison chart");
  const transitionCopy = chartRoot.textContent ?? "";
  assert.match(transitionCopy, /not checked in/i, `transition rows must label the remainder "Not checked in". Saw: ${transitionCopy}`);
  assert.doesNotMatch(
    transitionCopy,
    /(?:^|[^a-z])booked(?:[^a-z]|$)/i,
    `transition rows must not label the remainder "Booked". Saw: ${transitionCopy}`,
  );
});

test("phase status chart series labels the not-checked-in remainder Booked", async () => {
  const phaseCase = loadCase();
  const { view } = await shownJourney(phaseCase);
  await waitFor(() => {
    assert.ok(chartOptions(view.container).some((item) => item.ariaLabel === "Phase stacked bar comparison"));
  });
  const stacked = chartOptions(view.container).find((item) => item.ariaLabel === "Phase stacked bar comparison");
  assert.ok(stacked, "stacked status chart option");
  const series = stacked.option.series as { name: string; data: number[] }[];
  const phases = phaseCase.journey.phases;
  const remainderSeries = series.find((item) =>
    phases.every((phase, index) => item.data[index] === phaseCase.expected[phase.phase].notCheckedIn),
  );
  assert.ok(
    remainderSeries,
    `status chart must plot the not-checked-in remainder. Series: ${series.map((item) => `${item.name}=${item.data.join("/")}`).join(", ")}`,
  );
  assert.match(
    normalize(remainderSeries.name),
    NOT_CHECKED_IN,
    `status chart series for the remainder is "${remainderSeries.name}", which reads as reservations`,
  );
  for (const item of series) {
    if (BOOKED.test(normalize(item.name))) {
      phases.forEach((phase, index) => {
        assert.equal(
          item.data[index],
          phaseCase.expected[phase.phase].total,
          `series "${item.name}" on ${phase.label} must be the full manifest when it is labeled Booked`,
        );
      });
    }
  }
  const formatter = (stacked.option.tooltip as { formatter: (params: unknown) => string }).formatter;
  phases.forEach((phase, index) => {
    const params = series.map((item) => ({
      seriesName: item.name,
      value: item.data[index],
      marker: "",
      name: phase.label,
    }));
    const html = formatter(params);
    const total = Number((html.match(/Total:\s*([\d,]+)/)?.[1] ?? "NaN").replace(/,/g, ""));
    assert.equal(total, phaseCase.expected[phase.phase].total, `${phase.label} chart total must stay the full manifest`);
  });
});

test("phase flow chart labels the not-checked-in remainder Booked", async () => {
  const phaseCase = loadCase();
  const { view } = await shownJourney(phaseCase);
  fireEvent.click(screen.getByRole("button", { name: "Flow" }));
  await waitFor(() => {
    assert.ok(chartOptions(view.container).some((item) => item.ariaLabel === "Phase transition Sankey flow"));
  });
  const sankey = chartOptions(view.container).find((item) => item.ariaLabel === "Phase transition Sankey flow");
  assert.ok(sankey);
  const nodes = ((sankey.option.series as { data?: { name?: string }[] }[])[0].data ?? []).map((node) => node.name ?? "");
  assert.ok(nodes.some((name) => /not checked in/i.test(name)), `sankey nodes must name the remainder. Saw: ${nodes.join(" | ")}`);
  assert.ok(
    nodes.every((name) => !/(?:^|[^a-z])booked(?:[^a-z]|$)/i.test(name)),
    `sankey nodes still say Booked: ${nodes.join(" | ")}`,
  );
});

test("live operations cards already rename that remainder once check-in has started", () => {
  const phaseCase = loadCase();
  assert.equal(phaseCase.dashboard.flightPhase.phase, "BOARDING");
  assert.equal(phaseCase.dashboard.analysis.notCheckedIn, phaseCase.expected.BOARDING.notCheckedIn);
  const view = render(
    <StatePanels
      stateSummary={phaseCase.dashboard.stateSummary}
      phase={phaseCase.dashboard.flightPhase.phase}
      focusCard="boarded"
      onInfoClick={() => {}}
    />,
  );
  const titles = labeledPairs(view.container).map((pair) => pair.label);
  assert.ok(titles.includes("not checked in"), `live cards should already say Not Checked In. Saw: ${titles.join(", ")}`);
  assert.ok(!titles.includes("booked"), `live cards must not keep the Booked label during boarding. Saw: ${titles.join(", ")}`);
  for (const value of valuesFor(view.container, NOT_CHECKED_IN)) {
    assert.equal(value, phaseCase.expected.BOARDING.notCheckedIn);
  }
});

test("flight board status strip labels the not-checked-in remainder Booked", async () => {
  const phaseCase = loadCase();
  const expected = phaseCase.expected.BOARDING;
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("/dashboard")) {
      return new Response(JSON.stringify(phaseCase.dashboard), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    if (url.includes("/tree")) {
      return new Response(JSON.stringify({ nodes: [], edges: [] }), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    if (url.endsWith("/flights") || url.includes("/flights?")) {
      return new Response(JSON.stringify([{
        airline: "GF",
        flightNumber: phaseCase.flightNumber,
        origin: phaseCase.origin,
        destination: "LHR",
        departureDate: phaseCase.date,
        status: "OPENCI",
        flightPhase: { phase: "BOARDING", label: "Boarding" },
      }]), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    return new Response(JSON.stringify({ detail: "not found" }), { status: 404 });
  }) as typeof fetch;

  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = {
    back() {},
    forward() {},
    prefetch() {},
    push() {},
    refresh() {},
    replace() {},
  };
  render(
    <QueryClientProvider client={client}>
      <AppRouterContext.Provider value={router}>
        <PathnameContext.Provider value="/flights">
          <ToastProvider>
            <FlightWorkbench initialSelection={{
              flightNumber: phaseCase.flightNumber,
              origin: phaseCase.origin,
              date: phaseCase.date,
            }} />
          </ToastProvider>
        </PathnameContext.Provider>
      </AppRouterContext.Provider>
    </QueryClientProvider>,
  );

  const status = await screen.findByText("Status");
  const strip = status.parentElement?.parentElement;
  assert.ok(strip, "status strip");
  assertRemainderIsNotBooked(strip, expected, "flight board status strip");
});
