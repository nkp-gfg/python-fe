import { readFileSync } from "node:fs";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { BriefingTab } from "@/components/dashboard/briefing-tab";
import { DecisionBriefing } from "@/components/dashboard/decision-briefing";
import type { FlightDashboard, FlightInsights } from "@/lib/types";

type Metric = { text: number; width: number | null };

function readinessSection(html: string): string {
  const start = html.indexOf("Departure Readiness");
  if (start < 0) {
    throw new Error("Departure Readiness section was not rendered");
  }
  const nextHeading = html.indexOf("<h3", start + "Departure Readiness".length);
  return nextHeading < 0 ? html.slice(start) : html.slice(start, nextHeading);
}

function metricRow(sectionHtml: string, label: string): Metric | null {
  const re = new RegExp(
    `>${label}</span>([\\s\\S]*?)<span[^>]*>([\\d.]+)%</span>`,
    "i",
  );
  const match = sectionHtml.match(re);
  if (!match) return null;
  const widthMatch = match[1].match(/width:\s*([\d.]+)%/);
  return {
    text: Number(match[2]),
    width: widthMatch ? Number(widthMatch[1]) : null,
  };
}

function labeledPercent(html: string, labelPattern: string): number | null {
  const re = new RegExp(
    `>([^<]*${labelPattern}[^<]*)</(?:span|p)>([\\s\\S]{0,600}?)([\\d.]+)%`,
    "i",
  );
  const match = html.match(re);
  return match ? Number(match[3]) : null;
}

function snapshotPercent(html: string, label: string): number | null {
  const re = new RegExp(`>${label}</(?:p|span)>([\\s\\S]{0,400}?)([\\d.]+)%`);
  const match = html.match(re);
  return match ? Number(match[2]) : null;
}

function overallPercent(html: string): number {
  const match = html.match(/aria-label="Departure readiness ([\d.]+)%"/);
  if (!match) {
    throw new Error("Departure readiness gauge was not rendered");
  }
  return Number(match[1]);
}

/**
 * Spec for the departure gauge: the 25% boarding weight is the share of
 * passengers with isBoarded set, not the share with a boarding pass.
 */
function expectedOverall(insights: FlightInsights): number {
  return Math.round(
    insights.seatOccupancy.seatPct * 0.3 +
      insights.boardingRate.boardedPct * 0.25 +
      insights.ticketStatus.ticketPct * 0.2 +
      insights.documentCompliance.DOCS.pct * 0.15 +
      insights.baggage.dataAvailablePct * 0.1,
  );
}

function readView(html: string, insights: FlightInsights) {
  const section = readinessSection(html);
  const boarding = metricRow(section, "Boarding");
  return {
    boardingBar: boarding?.text ?? null,
    boardingBarWidth: boarding?.width ?? null,
    overall: overallPercent(html),
    expectedOverall: expectedOverall(insights),
    boardedSnapshot: snapshotPercent(html, "Boarded"),
    passesIssued: labeledPercent(html, "passes issued"),
  };
}

function renderScores(dashboard: FlightDashboard) {
  if (!dashboard.insights) {
    throw new Error("dashboard.insights is required");
  }
  const briefingHtml = renderToStaticMarkup(
    createElement(BriefingTab, { dashboard }),
  );
  const decisionHtml = renderToStaticMarkup(
    createElement(DecisionBriefing, { dashboard }),
  );
  return {
    briefing: readView(briefingHtml, dashboard.insights),
    decisionBriefing: readView(decisionHtml, dashboard.insights),
  };
}

const dashboard = JSON.parse(readFileSync(0, "utf8")) as FlightDashboard;
process.stdout.write(JSON.stringify(renderScores(dashboard)));
