/**
 * Render the commercial surfaces that classify revenue class into cabin bars.
 *
 * Reads one dashboard JSON document from stdin (the object returned by
 * backend.api.routes.flights._build_dashboard_payload) and writes a JSON
 * observation of the rendered cabin bars to stdout.
 *
 * Uses the TypeScript already installed for the frontend. No extra test runner.
 */
const Module = require("module");
const fs = require("fs");
const path = require("path");

const frontendRoot = path.resolve(__dirname, "..");
const ts = require(path.join(frontendRoot, "node_modules", "typescript"));

const origResolve = Module._resolveFilename;
Module._resolveFilename = function (request, parent, ...rest) {
  if (request.startsWith("@/")) {
    return origResolve.call(this, path.join(frontendRoot, request.slice(2)), parent, ...rest);
  }
  return origResolve.call(this, request, parent, ...rest);
};

function compileTypeScript(module, filename) {
  const source = fs.readFileSync(filename, "utf8");
  const out = ts.transpileModule(source, {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
      jsx: ts.JsxEmit.ReactJSX,
      esModuleInterop: true,
    },
    fileName: filename,
  }).outputText;
  module._compile(out, filename);
}

Module._extensions[".ts"] = compileTypeScript;
Module._extensions[".tsx"] = compileTypeScript;

const capturedOptions = [];
// Same module id the transpiled components import, so the wrapper sees their jsx calls.
const jsxRuntime = require("react/jsx-runtime");
for (const name of ["jsx", "jsxs"]) {
  const orig = jsxRuntime[name];
  jsxRuntime[name] = function (type, props, key) {
    if (props && props.ariaLabel === "Revenue Class Mix" && props.option) {
      capturedOptions.push(props.option);
    }
    return orig.call(this, type, props, key);
  };
}

const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

function textLines(html) {
  return html
    .replace(/&amp;/g, "&")
    .replace(/<[^>]+>/g, "\n")
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
}

function parseCommercial(lines) {
  const start = lines.indexOf("Revenue Class Mix");
  const description = start >= 0 ? lines[start + 1] : "";
  const cabins = {};
  let current = null;
  for (const line of lines.slice(Math.max(start, 0))) {
    if (line === "Y Class" || line === "J Class") {
      current = line[0];
      cabins[current] = { total: null, classes: {} };
      continue;
    }
    if (!current) continue;
    if (line.startsWith("Booking Window")) break;
    if (/^\d+$/.test(line) && cabins[current].total === null) {
      cabins[current].total = Number(line);
      continue;
    }
    if (line.startsWith("Class ")) {
      cabins[current].pendingClass = line.slice("Class ".length);
      continue;
    }
    if (cabins[current].pendingClass && /^\d+$/.test(line)) {
      cabins[current].classes[cabins[current].pendingClass] = Number(line);
      delete cabins[current].pendingClass;
    }
  }
  return { description, cabins };
}

function parseClassList(lines) {
  const classes = {};
  let pax = "";
  for (const line of lines) {
    if (line.includes("pax")) pax = line;
    const match = line.match(/^([A-Z0-9]+):\s*(\d+)$/);
    if (match) classes[match[1]] = Number(match[2]);
  }
  return { pax, classes };
}

function parseRevenue(lines) {
  const yieldLine = lines.find((line) => /^J:\d+% Y:\d+%$/.test(line)) || "";
  const jIdx = lines.indexOf("J Cabin");
  const yIdx = lines.indexOf("Y Cabin");
  const valueIdx = lines.indexOf("Passenger Value Segmentation");
  const premiumIdx = lines.indexOf("Premium");
  const premiumBlock = premiumIdx >= 0 ? lines.slice(premiumIdx, premiumIdx + 4) : [];
  const premium = premiumBlock.find((line) => line.includes("business class")) || "";
  return {
    yield: yieldLine,
    j: parseClassList(lines.slice(jIdx + 1, yIdx)),
    y: parseClassList(lines.slice(yIdx + 1, valueIdx >= 0 ? valueIdx : lines.length)),
    premium,
  };
}

function seriesPlacement(option) {
  if (!option) return {};
  const categories = option.yAxis.data;
  const placement = {};
  for (const series of option.series) {
    placement[series.name] = {
      stack: series.stack,
      byCategory: Object.fromEntries(categories.map((category, index) => [category, series.data[index]])),
    };
  }
  return placement;
}

function readStdin() {
  return new Promise((resolve, reject) => {
    const chunks = [];
    process.stdin.on("data", (chunk) => chunks.push(chunk));
    process.stdin.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
    process.stdin.on("error", reject);
  });
}

async function main() {
  const dashboard = JSON.parse(await readStdin());
  const commercial = require(path.join(frontendRoot, "components", "dashboard", "flight-insight-tabs.tsx"));
  const revenue = require(path.join(frontendRoot, "components", "dashboard", "revenue-tab.tsx"));
  const briefing = require(path.join(frontendRoot, "components", "dashboard", "decision-briefing.tsx"));

  const commercialHtml = renderToStaticMarkup(
    React.createElement(commercial.CommercialInsightsTab, {
      insights: dashboard.insights,
      totalPassengers: dashboard.passengerSummary.totalPassengers,
    }),
  );
  const revenueHtml = renderToStaticMarkup(
    React.createElement(revenue.RevenueTab, { dashboard }),
  );
  const briefingHtml = renderToStaticMarkup(
    React.createElement(briefing.DecisionBriefing, { dashboard }),
  );

  const commercialLines = textLines(commercialHtml);
  const commercialObs = parseCommercial(commercialLines);
  const option = capturedOptions[0];
  const briefingLines = textLines(briefingHtml);
  const businessCabin = briefingLines.find((line) => line.includes("Business cabin has")) || null;

  const observation = {
    commercial: {
      description: commercialObs.description,
      cabins: commercialObs.cabins,
      series: seriesPlacement(option),
    },
    revenue: parseRevenue(textLines(revenueHtml)),
    briefing: { businessCabin },
  };
  process.stdout.write(JSON.stringify(observation));
}

main().catch((error) => {
  console.error(error && error.stack ? error.stack : String(error));
  process.exit(1);
});
