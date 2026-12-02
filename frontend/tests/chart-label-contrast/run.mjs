/**
 * Chart labels must stay readable on the card when the theme changes.
 *
 * The network analytics page starts dark and exposes the theme toggle.
 * Category names, bar counts, and donut totals are painted by ECharts onto
 * the card. Those colors have to follow the active theme. Tooltip text sits
 * on the dark tooltip and may stay light.
 *
 * Run from frontend/:
 *   npm run test:chart-labels
 *
 * The assertions fail while on-card chart text stays a fixed light color.
 */
import { spawn } from "node:child_process";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { setTimeout as delay } from "node:timers/promises";

const here = path.dirname(fileURLToPath(import.meta.url));
const frontend = path.resolve(here, "../..");
const require = createRequire(path.join(frontend, "package.json"));
const { chromium } = require("playwright-core");

const PORT = 4178;
const MIN_CONTRAST = 4.5;

const pageHelpers = `(() => {
  function parseColor(input) {
    const value = String(input).trim();
    if (!value || value === "transparent") return [0, 0, 0, 0];
    const canvas = window.__swatch || (window.__swatch = Object.assign(document.createElement("canvas"), { width: 1, height: 1 }));
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    ctx.clearRect(0, 0, 1, 1);
    ctx.fillStyle = "#010203";
    ctx.fillStyle = value;
    ctx.clearRect(0, 0, 1, 1);
    ctx.fillRect(0, 0, 1, 1);
    const pixel = ctx.getImageData(0, 0, 1, 1).data;
    if (pixel[0] === 1 && pixel[1] === 2 && pixel[2] === 3 && pixel[3] === 255) return null;
    return [pixel[0], pixel[1], pixel[2], pixel[3] / 255];
  }
  function composite(fg, bg) {
    const a = fg[3];
    return [fg[0] * a + bg[0] * (1 - a), fg[1] * a + bg[1] * (1 - a), fg[2] * a + bg[2] * (1 - a), 1];
  }
  function channel(c) {
    const s = c / 255;
    return s <= 0.04045 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  }
  function luminance(rgb) {
    return 0.2126 * channel(rgb[0]) + 0.7152 * channel(rgb[1]) + 0.0722 * channel(rgb[2]);
  }
  function contrast(a, b) {
    const l1 = luminance(a);
    const l2 = luminance(b);
    const lighter = Math.max(l1, l2);
    const darker = Math.min(l1, l2);
    return (lighter + 0.05) / (darker + 0.05);
  }
  function backgroundBehind(canvas) {
    const chain = [];
    let node = canvas.parentElement;
    while (node) {
      chain.push(node);
      node = node.parentElement;
    }
    chain.reverse();
    let color = [255, 255, 255, 1];
    for (const el of chain) {
      const parsed = parseColor(getComputedStyle(el).backgroundColor);
      if (!parsed || parsed[3] === 0) continue;
      color = composite(parsed, color);
    }
    return color.map((n) => Math.round(n));
  }
  function textMatches(paintText, marker) {
    if (paintText === marker) return true;
    const lines = paintText.split("\\n");
    if (lines.some((line) => line === marker || line.startsWith(marker + " ") || line.startsWith(marker + "\\n"))) return true;
    if (paintText.includes(marker)) return true;
    const truncated = paintText.match(/^(.*?)(?:\\.\\.\\.|…)$/);
    return Boolean(truncated && truncated[1].length >= 4 && marker.startsWith(truncated[1]));
  }
  function latestPaints(text) {
    const found = new Map();
    for (const paint of window.__chartTextPaints || []) {
      if (!paint.canvas || !paint.canvas.isConnected) continue;
      if (!textMatches(paint.text, text)) continue;
      if (!paint.canvas.__paintId) paint.canvas.__paintId = "c" + (window.__paintSerial = (window.__paintSerial || 0) + 1);
      found.set(paint.canvas.__paintId + "|" + text, paint);
    }
    return [...found.values()];
  }
  window.__chartContrast = function chartContrast(texts) {
    const rows = [];
    for (const text of texts) {
      const paints = latestPaints(text);
      if (paints.length === 0) {
        rows.push({ text, missing: true });
        continue;
      }
      for (const paint of paints) {
        const fill = parseColor(paint.fill);
        const bg = backgroundBehind(paint.canvas);
        rows.push({
          text,
          fill: paint.fill,
          background: "rgb(" + bg[0] + ", " + bg[1] + ", " + bg[2] + ")",
          contrast: fill ? contrast(fill, bg) : 0,
        });
      }
    }
    return {
      themeClass: document.documentElement.className,
      rows,
    };
  };
  window.__htmlTextContrast = function htmlTextContrast(text) {
    const el = [...document.querySelectorAll("span, div, p, strong")].find((node) => {
      if (node.closest("canvas")) return false;
      return node.childNodes.length > 0 && [...node.childNodes].some((child) => child.nodeType === Node.TEXT_NODE && child.textContent.includes(text));
    });
    if (!el) return { missing: true, text };
    const fill = parseColor(getComputedStyle(el).color);
    const chain = [];
    let node = el;
    while (node) {
      chain.push(node);
      node = node.parentElement;
    }
    chain.reverse();
    let bg = [255, 255, 255, 1];
    for (const item of chain) {
      const parsed = parseColor(getComputedStyle(item).backgroundColor);
      if (!parsed || parsed[3] === 0) continue;
      bg = composite(parsed, bg);
    }
    bg = bg.map((n) => Math.round(n));
    return {
      text,
      fill: getComputedStyle(el).color,
      background: "rgb(" + bg[0] + ", " + bg[1] + ", " + bg[2] + ")",
      contrast: fill ? contrast(fill, bg) : 0,
    };
  };
  window.__tooltipContrast = function tooltipContrast(text) {
    const candidates = [...document.querySelectorAll("div")].filter((el) => el.textContent && el.textContent.includes(text));
    const tip = candidates.find((el) => {
      const bg = getComputedStyle(el).backgroundColor;
      const parsed = parseColor(bg);
      return parsed && parsed[3] > 0.5 && getComputedStyle(el).position === "absolute";
    }) || candidates.find((el) => {
      const parsed = parseColor(getComputedStyle(el).backgroundColor);
      return parsed && parsed[3] > 0.5;
    });
    if (!tip) return { missing: true, text };
    const fill = parseColor(getComputedStyle(tip).color);
    const bgParsed = parseColor(getComputedStyle(tip).backgroundColor);
    const page = backgroundBehind(tip);
    const bg = composite(bgParsed, page).map((n) => Math.round(n));
    return {
      text,
      fill: getComputedStyle(tip).color,
      background: "rgb(" + bg[0] + ", " + bg[1] + ", " + bg[2] + ")",
      contrast: fill ? contrast(fill, bg) : 0,
    };
  };
})()`;

function assertContrast(report, label) {
  const failures = [];
  for (const row of report.rows) {
    if (row.missing) {
      failures.push(`${row.text} was not painted`);
      continue;
    }
    if (row.contrast < MIN_CONTRAST) {
      failures.push(
        `${row.text} contrast ${row.contrast.toFixed(2)} (${row.fill} on ${row.background}) is below ${MIN_CONTRAST}`,
      );
    }
  }
  if (failures.length) {
    const error = new Error(`${label}\n` + failures.map((line) => `  - ${line}`).join("\n"));
    error.failures = failures;
    throw error;
  }
}

async function waitForTexts(page, texts) {
  const deadline = Date.now() + 20000;
  let last = null;
  while (Date.now() < deadline) {
    last = await page.evaluate((expected) => window.__chartContrast(expected), texts);
    if (last.rows.every((row) => !row.missing)) return last;
    await delay(200);
  }
  const missing = last?.rows.filter((row) => row.missing).map((row) => row.text) ?? texts;
  throw new Error(`Timed out waiting for chart text: ${missing.join(", ")}`);
}

function startVite() {
  const child = spawn(
    process.execPath,
    [path.join(frontend, "node_modules/vite/bin/vite.js"), "--config", path.join(here, "vite.config.ts"), "--host", "127.0.0.1", "--port", String(PORT)],
    { cwd: frontend, stdio: ["ignore", "pipe", "pipe"] },
  );
  let log = "";
  child.stdout.on("data", (chunk) => {
    log += chunk;
  });
  child.stderr.on("data", (chunk) => {
    log += chunk;
  });
  child.log = () => log;
  return child;
}

async function waitForServer(child) {
  const deadline = Date.now() + 40000;
  while (Date.now() < deadline) {
    if (child.exitCode != null) {
      throw new Error(`Vite exited ${child.exitCode}\n${child.log()}`);
    }
    try {
      const response = await fetch(`http://127.0.0.1:${PORT}/`);
      if (response.ok) return;
    } catch {
      /* server still starting */
    }
    await delay(200);
  }
  throw new Error(`Vite did not start\n${child.log()}`);
}

async function main() {
  const vite = startVite();
  let browser;
  try {
    await waitForServer(vite);
    browser = await chromium.launch({
      executablePath: "/usr/bin/google-chrome",
      headless: true,
      args: ["--no-sandbox", "--disable-dev-shm-usage"],
    });
    const page = await browser.newPage({ viewport: { width: 1680, height: 1200 } });
    const pageErrors = [];
    page.on("pageerror", (error) => pageErrors.push(String(error)));
    page.on("console", (msg) => {
      if (msg.type() === "error") pageErrors.push(msg.text());
    });
    await page.addInitScript(() => {
      const paints = [];
      const original = CanvasRenderingContext2D.prototype.fillText;
      CanvasRenderingContext2D.prototype.fillText = function fillText(text, x, y, maxWidth) {
        paints.push({ text: String(text), fill: String(this.fillStyle), canvas: this.canvas });
        return original.call(this, text, x, y, maxWidth);
      };
      window.__chartTextPaints = paints;
    });
    await page.addInitScript(pageHelpers);
    await page.goto(`http://127.0.0.1:${PORT}/`, { waitUntil: "networkidle" });
    await page.waitForFunction(() => document.documentElement.classList.contains("dark"));

    const texts = await page.evaluate(() => window.__onCardTexts.filter((text) => !["ZZFROM: Booked", "ZZTO: Checked-In"].includes(text)));
    const darkReport = await waitForTexts(page, texts);
    assertContrast(darkReport, "Dark theme on-card chart text is not readable");
    console.log(`dark theme: ${darkReport.rows.length} painted labels contrast at least ${MIN_CONTRAST}:1`);

    await page.getByRole("button", { name: "Toggle theme" }).click();
    await page.waitForFunction(() => !document.documentElement.classList.contains("dark"));
    await delay(800);

    const legend = await page.evaluate(() => window.__htmlTextContrast("ZZLOYALTY"));
    if (legend.missing || legend.contrast < MIN_CONTRAST) {
      throw new Error(`Light-theme HTML legend for ZZLOYALTY is not readable: ${JSON.stringify(legend)}`);
    }
    console.log(`light theme HTML legend contrast ${legend.contrast.toFixed(2)} (${legend.fill} on ${legend.background})`);

    const lightReport = await page.evaluate((expected) => window.__chartContrast(expected), texts);
    assertContrast(lightReport, "Light theme hides on-card chart text");

    for (const view of ["Demographics", "Cabin", "Flow"]) {
      await page.getByRole("button", { name: view, exact: true }).click();
      await delay(600);
    }
    const sankeyReport = await waitForTexts(page, ["ZZFROM: Booked", "ZZTO: Checked-In", "ZZPHASE"]);
    assertContrast(sankeyReport, "Light theme hides phase-chart labels");

    const nationality = page.getByRole("heading", { name: "Passenger Nationalities — Top 15" });
    await nationality.scrollIntoViewIfNeeded();
    const canvas = nationality.locator("xpath=ancestor::div[contains(@class,'rounded-xl')][1]//canvas").first();
    await canvas.hover({ position: { x: 40, y: 40 } });
    await delay(400);
    const tooltip = await page.evaluate(() => window.__tooltipContrast("ZZNAT"));
    if (tooltip.missing || tooltip.contrast < MIN_CONTRAST) {
      throw new Error(`Tooltip text is not readable on the tooltip background: ${JSON.stringify(tooltip)}`);
    }
    console.log(`tooltip contrast ${tooltip.contrast.toFixed(2)} (${tooltip.fill} on ${tooltip.background})`);
    console.log("chart label contrast passed");
  } catch (error) {
    if (vite.log) console.error(vite.log());
    throw error;
  } finally {
    await browser?.close();
    vite.kill("SIGTERM");
  }
}

main().catch((error) => {
  console.error(error?.stack || error);
  process.exit(1);
});
