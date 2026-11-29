/**
 * Measures the passenger-progression chart ECharts actually draws.
 *
 * Booked, boarding-pass, and on-board counts are separate Sabre cabin
 * counters. The history tab sums each counter across cabins and plots the
 * three totals. While those series share one stack, the drawn height is
 * their sum. These assertions fail in that state and pass once each series
 * is drawn on its own.
 *
 * Run via backend/tests/test_passenger_progression_inflation.py, which feeds
 * the status-history API payload on stdin.
 */
import assert from "node:assert/strict"
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { dirname, join, resolve } from "node:path"
import { fileURLToPath, pathToFileURL } from "node:url"

import * as echarts from "echarts"

import { buildHistoryStackedAreaOption } from "../components/dashboard/echarts-option-builders.ts"

const HERE = dirname(fileURLToPath(import.meta.url))
const STATUS_HISTORY = resolve(HERE, "../components/dashboard/status-history.tsx")

type ClassCounts = {
  booked?: number
  onBoard?: number
  boardingPasses?: number
}

type FlightStatusRecord = {
  fetchedAt: string
  passengerCounts?: Record<string, ClassCounts>
}

type HistoryPoint = {
  label: string
  timestamp: string
  booked: number
  onBoard: number
  boardingPasses: number
}

type PaxTotals = { booked: number; onBoard: number; bp: number }

/**
 * Run the totalPax function from status-history.tsx. The function is loaded
 * from that file so a change to the cabin sum is what this test executes.
 */
async function loadTotalPax(source: string): Promise<(counts: Record<string, ClassCounts> | undefined) => PaxTotals> {
  const start = source.indexOf("function totalPax(")
  if (start < 0) {
    throw new Error("totalPax is not defined in status-history.tsx")
  }
  const close = source.indexOf("\n}", start)
  if (close < 0) {
    throw new Error("totalPax function body was not closed")
  }
  const dir = mkdtempSync(join(tmpdir(), "total-pax-"))
  const file = join(dir, "total-pax.ts")
  writeFileSync(file, `${source.slice(start, close + 2)}\nexport { totalPax }\n`)
  const loaded = await import(pathToFileURL(file).href)
  return loaded.totalPax as (counts: Record<string, ClassCounts> | undefined) => PaxTotals
}

/**
 * Same numeric mapping StatusHistory uses for the progression chart:
 * history arrives newest-first, is reversed, and each point keeps the three
 * cabin totals from totalPax.
 */
function historySeries(records: FlightStatusRecord[], totalPax: (counts: FlightStatusRecord["passengerCounts"]) => PaxTotals): HistoryPoint[] {
  return [...records].reverse().map((rec, index) => {
    const pax = totalPax(rec.passengerCounts)
    return {
      label: `S${index + 1}`,
      timestamp: rec.fetchedAt,
      booked: pax.booked,
      onBoard: pax.onBoard,
      boardingPasses: pax.bp,
    }
  })
}

type DrawnSeries = {
  name: string
  raw: number[]
  stacked: number[]
}

function drawnSeries(option: echarts.EChartsOption): { series: DrawnSeries[]; heights: number[] } {
  const chart = echarts.init(null, null, {
    renderer: "svg",
    ssr: true,
    width: 640,
    height: 360,
  })
  try {
    chart.setOption(option)
    const series: DrawnSeries[] = []
    chart.getModel().eachSeries((seriesModel) => {
      const data = seriesModel.getData()
      const yDim = data.mapDimension("y")
      const stackDim = data.getCalculationInfo("stackResultDimension") as string | undefined
      const raw: number[] = []
      const stacked: number[] = []
      for (let i = 0; i < data.count(); i++) {
        const y = Number(data.get(yDim, i))
        raw.push(y)
        // stackResultDimension is the cumulative height echarts 6 writes in
        // lib/processor/dataStack.js. Without a stack, the drawn value is y.
        stacked.push(stackDim ? Number(data.get(stackDim, i)) : y)
      }
      series.push({ name: String(seriesModel.name), raw, stacked })
    })
    const count = series[0]?.raw.length ?? 0
    const heights = Array.from({ length: count }, (_, index) =>
      Math.max(...series.map((item) => item.stacked[index])),
    )
    return { series, heights }
  } finally {
    chart.dispose()
  }
}

function assertIndependentHeights(records: FlightStatusRecord[], totalPax: (counts: FlightStatusRecord["passengerCounts"]) => PaxTotals) {
  const points = historySeries(records, totalPax)
  assert.ok(points.length > 0, "history payload had no points")
  const option = buildHistoryStackedAreaOption({ data: points })
  const drawn = drawnSeries(option)
  const byName = Object.fromEntries(drawn.series.map((item) => [item.name, item]))

  for (const name of ["Booked", "Boarding Passes", "On Board"]) {
    assert.ok(byName[name], `passenger progression is missing the ${name} series`)
  }

  points.forEach((point, index) => {
    assert.equal(byName.Booked.raw[index], point.booked, `Booked series point ${index}`)
    assert.equal(byName["Boarding Passes"].raw[index], point.boardingPasses, `Boarding Passes series point ${index}`)
    assert.equal(byName["On Board"].raw[index], point.onBoard, `On Board series point ${index}`)

    const independentPeak = Math.max(point.booked, point.onBoard, point.boardingPasses)
    assert.equal(
      drawn.heights[index],
      independentPeak,
      `drawn height at ${point.label} is ${drawn.heights[index]}, which stacks booked ${point.booked} + boarding passes ${point.boardingPasses} + on board ${point.onBoard}; the height of independent series is ${independentPeak}`,
    )
    assert.ok(
      drawn.heights[index] <= point.booked,
      `drawn height ${drawn.heights[index]} exceeds Sabre booked passengers ${point.booked}`,
    )
  })
}

async function main() {
  const source = readFileSync(STATUS_HISTORY, "utf8")
  const totalPax = await loadTotalPax(source)
  const stdin = readFileSync(0, "utf8")
  const payload = JSON.parse(stdin) as FlightStatusRecord[][]
  assert.ok(Array.isArray(payload) && payload.length > 0, "expected a list of history responses on stdin")
  for (const records of payload) {
    assertIndependentHeights(records, totalPax)
  }
}

main()
  .then(() => {
    process.exit(0)
  })
  .catch((err) => {
    console.error(err instanceof Error ? err.stack ?? err.message : err)
    process.exit(1)
  })
