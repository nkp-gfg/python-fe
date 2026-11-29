/**
 * Renders PhaseTransitionChart, opens Demographics, and checks the option
 * passed to the chart. Male, female, child, and unknown-gender passengers
 * share one stack whose values sum to the manifest. Lap infants are their
 * own series and are not on that stack.
 *
 * Run from the repo root (the Python test does this):
 *   node frontend/tests/phase-demographic-headcount.test.mjs payload.json
 */
import { createRequire } from "node:module"
import { execFileSync } from "node:child_process"
import { existsSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import path from "node:path"
import { fileURLToPath } from "node:url"

const frontendDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..")
const requireFromFrontend = createRequire(path.join(frontendDir, "package.json"))

function canResolve(name) {
  try {
    requireFromFrontend.resolve(name)
    return true
  } catch {
    return false
  }
}

// Install together. A later `npm install` of one package not listed in
// package.json would prune the other.
if (!canResolve("esbuild") || !canResolve("jsdom")) {
  execFileSync("npm", ["install", "--no-save", "esbuild@0.25.12", "jsdom@26.1.0"], {
    cwd: frontendDir,
    stdio: "inherit",
  })
}

const esbuild = requireFromFrontend("esbuild")
const { JSDOM } = requireFromFrontend("jsdom")

const payloadPath = process.argv[2]
if (!payloadPath) {
  console.error("usage: node phase-demographic-headcount.test.mjs payload.json")
  process.exit(2)
}
const payload = JSON.parse(readFileSync(payloadPath, "utf8"))

const scratch = mkdtempSync(path.join(tmpdir(), "phase-demographics-"))
writeFileSync(
  path.join(scratch, "echarts-stub.tsx"),
  `import React from "react"
export function EChart(props) {
  const bucket = globalThis.__echartOptions || (globalThis.__echartOptions = [])
  bucket.push({ option: props.option, ariaLabel: props.ariaLabel })
  return React.createElement("div", { "data-echart": props.ariaLabel || "" })
}
`,
)
writeFileSync(
  path.join(scratch, "dialog-stub.tsx"),
  `import React from "react"
export function Dialog(props) { return props.children ?? null }
export function DialogContent(props) { return props.children ?? null }
export function DialogHeader(props) { return props.children ?? null }
export function DialogTitle(props) { return props.children ?? null }
`,
)
writeFileSync(
  path.join(scratch, "utils-stub.ts"),
  `export function cn(...inputs) { return inputs.filter(Boolean).join(" ") }
`,
)
writeFileSync(
  path.join(scratch, "lucide-stub.tsx"),
  `import React from "react"
function Icon(props) { return React.createElement("span", props) }
export const ArrowRightLeft = Icon
export const BarChart3 = Icon
export const GitBranch = Icon
export const Users = Icon
export const Plane = Icon
export const Maximize2 = Icon
`,
)
writeFileSync(
  path.join(scratch, "entry.tsx"),
  `import React from "react"
import { act } from "react"
import { createRoot } from "react-dom/client"
import { PhaseTransitionChart } from "@/components/dashboard/phase-transition-chart"

export async function openDemographics(phases, transitions, container) {
  globalThis.__echartOptions = []
  const root = createRoot(container)
  await act(async () => {
    root.render(React.createElement(PhaseTransitionChart, { phases, transitions }))
  })
  const button = Array.from(container.querySelectorAll("button")).find((node) =>
    (node.textContent || "").includes("Demographics"),
  )
  if (!button) {
    throw new Error("Demographics control was not rendered")
  }
  await act(async () => {
    button.click()
  })
  root.unmount()
  return globalThis.__echartOptions
}
`,
)

const outfile = path.join(scratch, "bundle.cjs")
await esbuild.build({
  absWorkingDir: frontendDir,
  entryPoints: [path.join(scratch, "entry.tsx")],
  bundle: true,
  platform: "node",
  format: "cjs",
  outfile,
  jsx: "automatic",
  define: { "process.env.NODE_ENV": '"test"' },
  nodePaths: [path.join(frontendDir, "node_modules")],
  plugins: [
    {
      name: "stubs-and-alias",
      setup(build) {
        const stubs = {
          "@/components/ui/echarts": path.join(scratch, "echarts-stub.tsx"),
          "@/components/ui/dialog": path.join(scratch, "dialog-stub.tsx"),
          "@/lib/utils": path.join(scratch, "utils-stub.ts"),
          "lucide-react": path.join(scratch, "lucide-stub.tsx"),
        }
        build.onResolve({ filter: /.*/ }, (args) => {
          if (stubs[args.path]) {
            return { path: stubs[args.path] }
          }
          if (args.path.startsWith("@/")) {
            const base = path.join(frontendDir, args.path.slice(2))
            if (existsSync(base) && statSync(base).isFile()) {
              return { path: base }
            }
            for (const ext of [".tsx", ".ts", ".jsx", ".js"]) {
              if (existsSync(base + ext)) {
                return { path: base + ext }
              }
            }
            return { path: base }
          }
          return null
        })
      },
    },
  ],
})

const dom = new JSDOM("<!doctype html><html><body><div id=\"root\"></div></body></html>", {
  url: "http://localhost/",
  pretendToBeVisual: true,
})
const { window } = dom
globalThis.window = window
globalThis.document = window.document
globalThis.HTMLElement = window.HTMLElement
globalThis.SVGElement = window.SVGElement
globalThis.Element = window.Element
globalThis.Node = window.Node
globalThis.IS_REACT_ACT_ENVIRONMENT = true
globalThis.requestAnimationFrame = (callback) => setTimeout(callback, 0)
globalThis.cancelAnimationFrame = (id) => clearTimeout(id)

const { openDemographics } = requireFromFrontend(outfile)
const container = window.document.getElementById("root")
let recorded
try {
  recorded = await openDemographics(payload.phases, payload.transitions ?? [], container)
} finally {
  rmSync(scratch, { recursive: true, force: true })
}

function seriesName(series) {
  return String(series.name ?? "")
}

function findSeries(seriesList, pattern) {
  return seriesList.find((series) => pattern.test(seriesName(series)))
}

const demographicOptions = (recorded ?? []).filter((entry) => {
  const names = (entry.option?.series ?? []).map((series) => seriesName(series).toLowerCase())
  return names.some((name) => name.includes("male")) && names.some((name) => name.includes("female"))
})

if (demographicOptions.length === 0) {
  const seen = (recorded ?? []).map((entry) => ({
    ariaLabel: entry.ariaLabel,
    series: (entry.option?.series ?? []).map((series) => ({
      name: series.name,
      stack: series.stack,
      data: series.data,
    })),
  }))
  console.error("Demographics option was not passed to the chart. Recorded options:", JSON.stringify(seen, null, 2))
  process.exit(1)
}

const option = demographicOptions[demographicOptions.length - 1].option
const categories = option.xAxis?.data ?? []
const failures = []

for (const expected of payload.expected) {
  const index = categories.indexOf(expected.label)
  if (index < 0) {
    failures.push(`missing phase category ${expected.label}; categories=${JSON.stringify(categories)}`)
    continue
  }
  const seriesList = option.series ?? []
  const male = findSeries(seriesList, /^males?$/i)
  const female = findSeries(seriesList, /^females?$/i)
  const children = findSeries(seriesList, /child/i)
  const unknown = findSeries(seriesList, /unknown|no document gender|ungendered|unspecified gender/i)
  const infants = findSeries(seriesList, /infant/i)
  const described = seriesList.map((series) => ({
    name: series.name,
    stack: series.stack ?? null,
    value: series.data?.[index],
  }))

  if (!male || !female || !children || !unknown || !infants) {
    failures.push(
      `phase ${expected.label} needs male, female, child, unknown-gender, and infant series; got ${JSON.stringify(described)}`,
    )
    continue
  }

  const value = (series) => Number(series.data?.[index] ?? NaN)
  if (value(male) !== expected.male) failures.push(`${expected.label} male ${value(male)} != ${expected.male}`)
  if (value(female) !== expected.female) failures.push(`${expected.label} female ${value(female)} != ${expected.female}`)
  if (value(children) !== expected.children) failures.push(`${expected.label} children ${value(children)} != ${expected.children}`)
  if (value(unknown) !== expected.unknown) failures.push(`${expected.label} unknown ${value(unknown)} != ${expected.unknown}`)
  if (value(infants) !== expected.infants) failures.push(`${expected.label} infants ${value(infants)} != ${expected.infants}`)

  const passengerStack = male.stack
  if (!passengerStack) {
    failures.push(`${expected.label} male/female/child/unknown must share one non-empty stack`)
  } else if (female.stack !== passengerStack || children.stack !== passengerStack || unknown.stack !== passengerStack) {
    failures.push(
      `${expected.label} passenger series must share one stack; got ${JSON.stringify(described)}`,
    )
  }
  if (infants.stack === passengerStack) {
    failures.push(`${expected.label} lap infants are stacked into the passenger bar (${passengerStack})`)
  }

  const stackedHeight = seriesList
    .filter((series) => passengerStack && series.stack === passengerStack)
    .reduce((sum, series) => sum + Number(series.data?.[index] ?? 0), 0)
  if (stackedHeight !== expected.totalPassengers) {
    failures.push(
      `${expected.label} passenger stack height is ${stackedHeight}, manifest is ${expected.totalPassengers}; series ${JSON.stringify(described)}`,
    )
  }
}

if (failures.length > 0) {
  console.error(failures.join("\n"))
  process.exit(1)
}

console.log("demographics chart matches the manifest")
