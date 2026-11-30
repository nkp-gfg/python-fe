/**
 * Renders the flight-board surfaces that classify booking class Z and
 * prints what an operator would see. Observations only — expectations
 * live in backend/tests/test_revenue_class_z_cabin.py.
 */
const fs = require("node:fs");
const runtime = require("react/jsx-runtime");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

const chartOptions: any[] = [];

function watchChart(orig: any) {
  return function (this: unknown, type: any, props: any, key: any) {
    if (props && props.ariaLabel === "Revenue Class Mix" && props.option) {
      chartOptions.push(props.option);
    }
    return orig.call(this, type, props, key);
  };
}

runtime.jsx = watchChart(runtime.jsx);
runtime.jsxs = watchChart(runtime.jsxs);

const { RevenueTab } = require("../components/dashboard/revenue-tab");
const { CommercialInsightsTab } = require("../components/dashboard/flight-insight-tabs");
const { DecisionBriefing } = require("../components/dashboard/decision-briefing");

function must(html: string, re: RegExp, label: string): RegExpMatchArray {
  const match = html.match(re);
  if (!match) {
    throw new Error(`missing ${label}`);
  }
  return match;
}

function classCounts(slice: string): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const match of slice.matchAll(/>([A-Z0-9]+): (\d+)</g)) {
    counts[match[1]] = Number(match[2]);
  }
  return counts;
}

function revenueCabin(html: string, label: "J Cabin" | "Y Cabin") {
  const start = html.indexOf(`>${label}</span>`);
  if (start < 0) throw new Error(`missing ${label}`);
  const endLabel = label === "J Cabin" ? ">Y Cabin</span>" : ">Passenger Value Segmentation<";
  const end = html.indexOf(endLabel, start);
  const slice = html.slice(start, end < 0 ? start + 4000 : end);
  const countText = must(
    slice,
    /tabular-nums text-muted-foreground">([^<]+)</,
    `${label} count`,
  )[1];
  return { countText, classes: classCounts(slice) };
}

function commercialCabin(html: string, label: "J Class" | "Y Class") {
  const token = `>${label}</div>`;
  const start = html.indexOf(token);
  if (start < 0) throw new Error(`missing ${label}`);
  const slice = html.slice(start, start + 4000);
  const total = Number(
    must(slice, /tabular-nums">(\d+)</, `${label} total`)[1],
  );
  const classes: Record<string, number> = {};
  for (const match of slice.matchAll(
    /Class ([A-Z0-9]+)<\/span><\/div><span class="font-medium tabular-nums">(\d+)<\/span>/g,
  )) {
    classes[match[1]] = Number(match[2]);
  }
  return { total, classes };
}

function chartSummary(option: any) {
  const categories: string[] = option?.yAxis?.data ?? [];
  return (option?.series ?? []).map((series: any) => {
    const byCabin: Record<string, number> = {};
    categories.forEach((category: string, index: number) => {
      const cabin = String(category).replace(/ Class$/, "");
      byCabin[cabin] = Number(series.data?.[index] ?? 0);
    });
    return { name: series.name, stack: series.stack, byCabin };
  });
}

function observe(dashboard: any) {
  const before = chartOptions.length;
  const revenueHtml = renderToStaticMarkup(
    React.createElement(RevenueTab, { dashboard }),
  );
  const commercialHtml = renderToStaticMarkup(
    React.createElement(CommercialInsightsTab, {
      insights: dashboard.insights,
      totalPassengers: dashboard.passengerSummary.totalPassengers,
    }),
  );
  const briefingHtml = renderToStaticMarkup(
    React.createElement(DecisionBriefing, { dashboard }),
  );
  const option = chartOptions[before];
  const premiumSliceStart = revenueHtml.indexOf(">Premium</span>");
  const premiumSlice = revenueHtml.slice(premiumSliceStart, premiumSliceStart + 1200);
  const premiumCount = must(
    premiumSlice,
    /tabular-nums text-muted-foreground">([^<]+)</,
    "premium count",
  )[1];
  const recommendation = premiumSlice.match(
    /(\d+ business class passengers — ensure premium service levels)/,
  );

  return {
    yieldMix: must(
      revenueHtml,
      /Yield Mix<\/p><p class="mt-1 text-2xl font-semibold tabular-nums">([^<]+)/,
      "yield mix",
    )[1],
    businessLoad: must(
      revenueHtml,
      /Business Load<\/span><span>([^<]+)<\/span>/,
      "business load",
    )[1],
    upgradePrompt: must(
      revenueHtml,
      /Business Load<\/span><span>[^<]+<\/span><\/div><\/div><p class="text-xs text-muted-foreground">([^<]*)<\/p>/,
      "upgrade prompt",
    )[1],
    revenueJ: revenueCabin(revenueHtml, "J Cabin"),
    revenueY: revenueCabin(revenueHtml, "Y Cabin"),
    premiumCount,
    premiumRecommendation: recommendation ? recommendation[1] : null,
    commercialDescription: must(
      commercialHtml,
      /Fare buckets[^<]*/,
      "revenue class description",
    )[0],
    commercialJ: commercialCabin(commercialHtml, "J Class"),
    commercialY: commercialCabin(commercialHtml, "Y Class"),
    chart: option ? chartSummary(option) : [],
    briefingUpsell:
      briefingHtml.match(
        /Business cabin has \d+ passengers — \d+ upgrade candidates available/,
      )?.[0] ?? null,
  };
}

const raw = fs.readFileSync(0, "utf8");
const cases = JSON.parse(raw);
const observed: Record<string, unknown> = {};
for (const [name, dashboard] of Object.entries(cases)) {
  observed[name] = observe(dashboard);
}
process.stdout.write(JSON.stringify(observed));
