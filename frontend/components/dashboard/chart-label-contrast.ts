/**
 * Contrast checks for flight-chart text that ECharts paints on the card.
 *
 * The light card is `--card: oklch(1 0 0)` and the dark card is
 * `--card: oklch(0.17 0.02 257)` from frontend/app/globals.css.
 * ECharts 6.0.0 leaves the chart background transparent unless an option
 * sets one, then paints `style.fill` onto the canvas and into SVG.
 */
import * as echarts from "echarts"

export const LIGHT_CARD = oklchToSrgb(1, 0, 0)
export const DARK_CARD = oklchToSrgb(0.17, 0.02, 257)

type Rgb = [number, number, number]

type TextNode = {
  text: string
  fill: string
  fontSize: number
  fontWeight: number
  anchor: string | null
}

export function paintChart(option: unknown): string {
  const chart = echarts.init(null, null, {
    renderer: "svg",
    ssr: true,
    width: 800,
    height: 420,
  })
  chart.setOption(option as echarts.EChartsOption)
  const svg = chart.renderToSVGString()
  chart.dispose()
  return svg
}

export function assertCardShowsThrough(svg: string) {
  const opening = svg.match(/<rect\b([^>]*)>/)
  if (!opening) {
    throw new Error("ECharts SVG has no background rect, so the card relationship cannot be checked")
  }
  const fill = /fill="([^"]*)"/.exec(opening[1])?.[1] ?? ""
  if (fill !== "none" && fill !== "transparent") {
    throw new Error(
      `Chart paints its own background (${fill}). Labels must sit on the theme card, which is only visible while this rect stays transparent.`,
    )
  }
}

export function textNodes(svg: string): TextNode[] {
  return [...svg.matchAll(/<text\b([^>]*)>([^<]*)<\/text>/g)].map((match) => {
    const attrs = match[1]
    const style = /style="([^"]*)"/.exec(attrs)?.[1] ?? ""
    return {
      text: match[2],
      fill: /fill="([^"]*)"/.exec(attrs)?.[1] ?? "",
      fontSize: Number(/font-size:([0-9.]+)px/.exec(style)?.[1] ?? 12),
      fontWeight: Number(/font-weight:([0-9]+)/.exec(style)?.[1] ?? 400),
      anchor: /text-anchor="([^"]*)"/.exec(attrs)?.[1] ?? null,
    }
  })
}

/** WCAG 2.1 AA: 4.5:1, or 3:1 for text that is 18pt+ or 14pt+ and bold. */
export function minimumContrast(fontSizePx: number, fontWeight: number) {
  const points = fontSizePx * 0.75
  const large = points >= 18 || (points >= 14 && fontWeight >= 700)
  return large ? 3 : 4.5
}

export function contrastRatio(foreground: string, background: Rgb) {
  const fg = luminance(parseColor(foreground))
  const bg = luminance(background)
  const lighter = Math.max(fg, bg)
  const darker = Math.min(fg, bg)
  return (lighter + 0.05) / (darker + 0.05)
}

export function assertPaintedTextReadable(option: unknown, color: string, card: Rgb, role: string) {
  const svg = paintChart(option)
  assertCardShowsThrough(svg)
  const painted = textNodes(svg).filter((node) => colorsEqual(node.fill, color))
  if (painted.length === 0) {
    throw new Error(`${role} color ${color} was not painted into the chart SVG`)
  }
  const required = Math.max(...painted.map((node) => minimumContrast(node.fontSize, node.fontWeight)))
  const ratio = contrastRatio(color, card)
  if (ratio < required) {
    const sample = painted[0]
    throw new Error(
      `${role} is painted as ${color} (${sample.text}, ${sample.fontSize}px). Contrast on the ${card === LIGHT_CARD ? "light" : "dark"} card is ${ratio.toFixed(2)}:1 and must be at least ${required}:1.`,
    )
  }
}

type SeriesOption = {
  type?: string
  color?: string
  lineStyle?: { color?: string }
  itemStyle?: { color?: string }
  label?: { show?: boolean; color?: string; position?: string }
  data?: Array<{ itemStyle?: { color?: string } }>
}

function labelUsesSeriesInk(series: SeriesOption, color: string) {
  const inks = [series.color, series.lineStyle?.color, series.itemStyle?.color].filter(
    (ink): ink is string => typeof ink === "string",
  )
  return inks.some((ink) => colorsEqual(ink, color))
}

type AxisOption = {
  type?: string
  axisLabel?: { color?: string; fontWeight?: number }
}

type GraphicText = { style?: { fill?: string; fontSize?: number } }

function asArray<T>(value: T | T[] | undefined): T[] {
  if (value == null) return []
  return Array.isArray(value) ? value : [value]
}

/**
 * Colors of text drawn on the card by the shared flight builders:
 * donut totals, weighted category names, bar-end values, and sankey names.
 * Numeric axis ticks and legends stay on the slate axis color and are not
 * part of this check.
 */
export function onCardLabelColors(option: {
  graphic?: GraphicText[]
  series?: SeriesOption | SeriesOption[]
  xAxis?: AxisOption | AxisOption[]
  yAxis?: AxisOption | AxisOption[]
}): string[] {
  const colors: string[] = []
  for (const graphic of option.graphic ?? []) {
    if ((graphic.style?.fontSize ?? 0) >= 18 && graphic.style?.fill) colors.push(graphic.style.fill)
  }
  for (const series of asArray(option.series)) {
    if (series.type === "sankey" && series.label?.color) colors.push(series.label.color)
    const position = series.label?.position
    if (
      series.label?.show !== false &&
      series.label?.color &&
      !labelUsesSeriesInk(series, series.label.color) &&
      (position === "right" || position === "top" || position === "outside")
    ) {
      colors.push(series.label.color)
    }
  }
  for (const axis of [...asArray(option.xAxis), ...asArray(option.yAxis)]) {
    if (axis.type === "category" && (axis.axisLabel?.fontWeight ?? 0) >= 600 && axis.axisLabel?.color) {
      colors.push(axis.axisLabel.color)
    }
  }
  return colors
}

export function assertOnCardLabels(option: Parameters<typeof onCardLabelColors>[0], card: Rgb) {
  const colors = onCardLabelColors(option)
  if (colors.length === 0) {
    const svg = paintChart(option)
    assertCardShowsThrough(svg)
    return
  }
  colors.forEach((color, index) => {
    assertPaintedTextReadable(option, color, card, `on-card label ${index + 1}`)
  })
}

export function assertFunnelLabelsContrastWithSegments(option: { series?: SeriesOption | SeriesOption[] }) {
  const series = asArray(option.series).find((item) => item.type === "funnel")
  if (!series?.label?.color) {
    throw new Error("Funnel chart has no label color")
  }
  const svg = paintChart(option)
  const painted = textNodes(svg).filter((node) => colorsEqual(node.fill, series.label!.color!))
  if (painted.length === 0) {
    throw new Error("Funnel label color was not painted")
  }
  const fills = (series.data ?? []).map((item) => item.itemStyle?.color).filter((color): color is string => Boolean(color))
  if (fills.length === 0) throw new Error("Funnel has no segment colors")
  for (const fill of fills) {
    const ratio = contrastRatio(series.label.color, parseColor(fill) as unknown as Rgb)
    if (ratio < 4.5) {
      throw new Error(
        `Funnel label ${series.label.color} on segment ${fill} is ${ratio.toFixed(2)}:1. Inside labels must stay at least 4.5:1 against the segment they are drawn on.`,
      )
    }
  }
}

export function assertTooltipStaysReadable(option: {
  tooltip?: { backgroundColor?: string; textStyle?: { color?: string } }
}) {
  const background = option.tooltip?.backgroundColor
  const foreground = option.tooltip?.textStyle?.color
  if (!background || !foreground) {
    throw new Error("Chart tooltip is missing a background or text color")
  }
  const parsed = parseCssColor(background)
  if (parsed.alpha >= 0.99) {
    const ratio = contrastRatio(foreground, parsed.rgb)
    if (ratio < 4.5) {
      throw new Error(`Tooltip text ${foreground} on ${background} is ${ratio.toFixed(2)}:1`)
    }
    return
  }
  // Tooltip HTML is a translucent layer. Composite it on white, the lighter card.
  const composited = parsed.rgb.map((channel, index) => channel * parsed.alpha + LIGHT_CARD[index] * (1 - parsed.alpha)) as Rgb
  const ratio = contrastRatio(foreground, composited)
  if (ratio < 4.5) {
    throw new Error(
      `Tooltip text ${foreground} on ${background} is ${ratio.toFixed(2)}:1. Tooltip copy stays on the dark tooltip, not the card.`,
    )
  }
}

export function colorsEqual(left: string, right: string) {
  if (left === right) return true
  try {
    const a = parseColor(left)
    const b = parseColor(right)
    return a.every((channel, index) => Math.abs(channel - b[index]) < 1 / 255)
  } catch {
    return false
  }
}

function luminance(rgb: Rgb) {
  const linear = rgb.map((channel) => (channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4))
  return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]
}

function parseColor(input: string): Rgb {
  return parseCssColor(input).rgb
}

function parseCssColor(input: string): { rgb: Rgb; alpha: number } {
  const value = input.trim()
  const hex = /^#([0-9a-f]{6})$/i.exec(value)
  if (hex) return { rgb: hexToRgb(hex[1]), alpha: 1 }
  const short = /^#([0-9a-f]{3})$/i.exec(value)
  if (short) {
    const [r, g, b] = short[1].split("")
    return { rgb: hexToRgb(`${r}${r}${g}${g}${b}${b}`), alpha: 1 }
  }
  const rgb = /^rgba?\(\s*([0-9.]+)\s*,\s*([0-9.]+)\s*,\s*([0-9.]+)(?:\s*,\s*([0-9.]+))?\s*\)$/i.exec(value)
  if (rgb) {
    return {
      rgb: [Number(rgb[1]) / 255, Number(rgb[2]) / 255, Number(rgb[3]) / 255],
      alpha: rgb[4] == null ? 1 : Number(rgb[4]),
    }
  }
  const oklch = /^oklch\(\s*([0-9.]+)\s+([0-9.]+)\s+([0-9.]+)\s*\)$/i.exec(value)
  if (oklch) return { rgb: oklchToSrgb(Number(oklch[1]), Number(oklch[2]), Number(oklch[3])), alpha: 1 }
  throw new Error(`Cannot parse color ${input}`)
}

function hexToRgb(hex: string): Rgb {
  const value = Number.parseInt(hex, 16)
  return [((value >> 16) & 255) / 255, ((value >> 8) & 255) / 255, (value & 255) / 255]
}

/** CSS Color 4 OKLab conversion. oklch(1 0 0) is white. */
export function oklchToSrgb(L: number, C: number, H: number): Rgb {
  const hue = (H * Math.PI) / 180
  const a = C * Math.cos(hue)
  const b = C * Math.sin(hue)
  const l_ = L + 0.3963377774 * a + 0.2158037573 * b
  const m_ = L - 0.1055613458 * a - 0.0638541728 * b
  const s_ = L - 0.0894841775 * a - 1.291485548 * b
  const l = l_ ** 3
  const m = m_ ** 3
  const s = s_ ** 3
  const red = 4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s
  const green = -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s
  const blue = -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s
  const encode = (channel: number) => {
    const clamped = Math.min(1, Math.max(0, channel))
    return clamped <= 0.0031308 ? 12.92 * clamped : 1.055 * clamped ** (1 / 2.4) - 0.055
  }
  return [encode(red), encode(green), encode(blue)]
}
