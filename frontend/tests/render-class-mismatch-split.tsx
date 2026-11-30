import { readFileSync } from "node:fs";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { ExceptionsInsightsTab } from "../components/dashboard/flight-insight-tabs";
import type { FlightInsights } from "../lib/types";

type Payload = {
  insights: FlightInsights;
  totalPassengers: number;
};

const payload = JSON.parse(readFileSync(process.argv[2], "utf8")) as Payload;
const html = renderToStaticMarkup(
  createElement(ExceptionsInsightsTab, {
    insights: payload.insights,
    totalPassengers: payload.totalPassengers,
  }),
);
process.stdout.write(html);
