/**
 * Spec: the flight-board Sabre ingest panel must not take the departure date
 * from the browser clock.
 *
 * These tests fail while IngestionPanel seeds departureDate from
 * Date#getDate / getMonth / getFullYear and then posts that day as
 * departureDate and as the date half of departureDateTime. Start Ingest and
 * Add to Batch both use that value as soon as a flight number and origin are
 * typed.
 *
 * A fix passes when, with no extra props, the date field starts empty and
 * neither action sends a request until the user enters an operating date.
 * An operating date the user does enter is the date the feeder queries and
 * stores, including when that date is not the browser's local day.
 */
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, before, test } from "node:test";
import { createElement, act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { JSDOM } from "jsdom";

import { IngestionPanel } from "../components/dashboard/ingestion-panel";
import { ToastProvider } from "../components/ui/toast";
import { captured, resetCaptured, type CapturedIngest } from "@/lib/api";

const INSTANT = process.env.INGEST_TEST_INSTANT ?? "2026-11-29T14:00:00.000Z";
const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const PYTHON = process.env.PYTHON ?? "python3";

class FixedDate extends Date {
  constructor(...args: ConstructorParameters<typeof Date>) {
    if (args.length === 0) {
      super(INSTANT);
    } else {
      super(...args);
    }
  }

  static now(): number {
    return new Date(INSTANT).getTime();
  }
}

function localIso(date: Date): string {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function localDisplay(date: Date): string {
  const [year, month, day] = localIso(date).split("-");
  return `${day}/${month}/${year}`;
}

const browserLocalIso = localIso(new FixedDate());
const browserLocalDisplay = localDisplay(new FixedDate());
const utcIso = new Date(INSTANT).toISOString().slice(0, 10);

function installDom(): void {
  const dom = new JSDOM("<!doctype html><html><body></body></html>", {
    url: "http://127.0.0.1:3000",
    pretendToBeVisual: true,
  });
  const windowRef = dom.window;
  const globals: Record<string, unknown> = {
    window: windowRef,
    document: windowRef.document,
    HTMLElement: windowRef.HTMLElement,
    HTMLInputElement: windowRef.HTMLInputElement,
    Element: windowRef.Element,
    Node: windowRef.Node,
    Event: windowRef.Event,
    DocumentFragment: windowRef.DocumentFragment,
    getComputedStyle: windowRef.getComputedStyle.bind(windowRef),
    requestAnimationFrame: windowRef.requestAnimationFrame.bind(windowRef),
    cancelAnimationFrame: windowRef.cancelAnimationFrame.bind(windowRef),
    IS_REACT_ACT_ENVIRONMENT: true,
  };
  for (const [key, value] of Object.entries(globals)) {
    Object.defineProperty(globalThis, key, { value, configurable: true, writable: true });
  }
  windowRef.Date = FixedDate as DateConstructor;
  globalThis.Date = FixedDate as DateConstructor;
  Object.defineProperty(globalThis, "self", { value: windowRef, configurable: true, writable: true });
}

type ReactNodeProps = {
  onChange?: (event: { target: HTMLInputElement; currentTarget: HTMLInputElement }) => void;
  onClick?: (event: {
    preventDefault: () => void;
    stopPropagation: () => void;
    target: HTMLButtonElement;
    currentTarget: HTMLButtonElement;
  }) => void;
};

function reactProps(node: Element): ReactNodeProps {
  const record = node as unknown as Record<string, unknown>;
  const keys = Object.keys(record).filter((item) => item.startsWith("__reactProps$"));
  const propKey = keys[keys.length - 1];
  if (!propKey) {
    throw new Error(`React props missing on ${node.tagName}`);
  }
  return record[propKey] as ReactNodeProps;
}

function setNativeValue(input: HTMLInputElement, value: string): void {
  const setter = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(input), "value")?.set;
  if (!setter) {
    throw new Error(`no value setter for ${input.name}`);
  }
  setter.call(input, value);
  // The panel's onChange handlers are the functions React attached to this
  // input. Invoking that prop runs handleInputChange / handleDateChange.
  const onChange = reactProps(input).onChange;
  if (!onChange) {
    throw new Error(`onChange missing on ${input.name}`);
  }
  onChange({ target: input, currentTarget: input });
}

function clickButton(button: HTMLButtonElement): void {
  if (button.disabled) return;
  const onClick = reactProps(button).onClick;
  if (!onClick) {
    throw new Error(`onClick missing on ${button.textContent}`);
  }
  onClick({
    preventDefault() {},
    stopPropagation() {},
    target: button,
    currentTarget: button,
  });
}

function buttonByText(label: string): HTMLButtonElement {
  const button = [...document.querySelectorAll("button")].find((candidate) =>
    candidate.textContent?.includes(label),
  );
  assert.ok(button, `missing button ${label}`);
  return button as HTMLButtonElement;
}

function propagate(payload: CapturedIngest["payload"]): unknown {
  const script = path.join(REPO_ROOT, "backend/tests/test_ingest_browser_departure_date.py");
  const pythonPath = [process.env.PYTHONPATH, "/tmp/pydeps", REPO_ROOT].filter(Boolean).join(":");
  const result = spawnSync(PYTHON, [script, "--propagate"], {
    input: JSON.stringify(payload),
    encoding: "utf8",
    cwd: REPO_ROOT,
    env: { ...process.env, PYTHONPATH: pythonPath },
  });
  const marked = (result.stdout ?? "").split("\n").find((line) => line.startsWith("__INGEST_EFFECT__"));
  if (result.status !== 0 || !marked) {
    throw new Error(
      `feeder propagation failed status=${result.status}\n${result.stdout}\n${result.stderr}`,
    );
  }
  return JSON.parse(marked.slice("__INGEST_EFFECT__".length));
}

let root: Root | null = null;
let container: HTMLDivElement | null = null;

function mountPanel(): void {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  act(() => {
    root?.render(
      createElement(
        QueryClientProvider,
        { client: queryClient },
        createElement(ToastProvider, null, createElement(IngestionPanel)),
      ),
    );
  });
}

before(() => {
  installDom();
});

afterEach(() => {
  resetCaptured();
  if (root) {
    act(() => root?.unmount());
  }
  container?.remove();
  root = null;
  container = null;
});

function fillFlightAndOrigin(): { date: HTMLInputElement; start: HTMLButtonElement; batch: HTMLButtonElement } {
  const flight = document.querySelector<HTMLInputElement>('input[name="flightNumber"]');
  const origin = document.querySelector<HTMLInputElement>('input[name="origin"]');
  const date = document.querySelector<HTMLInputElement>('input[name="departureDate"]');
  assert.ok(flight && origin && date);
  act(() => {
    setNativeValue(flight, "2006");
    setNativeValue(origin, "LHR");
  });
  return {
    flight,
    origin,
    date,
    start: buttonByText("Start Ingest"),
    batch: buttonByText("Add to Batch"),
  };
}

test(`untouched Start Ingest in ${process.env.TZ} does not submit the browser-local day`, () => {
  assert.notEqual(
    browserLocalIso,
    utcIso,
    `fixture TZ=${process.env.TZ} instant=${INSTANT} must differ from UTC`,
  );
  mountPanel();
  const { date, start } = fillFlightAndOrigin();
  const startEnabled = !start.disabled;
  act(() => {
    clickButton(start);
  });

  const problems: string[] = [];
  if (date.value !== "") {
    problems.push(
      `departure date was prefilled with ${date.value}; browser-local display is ${browserLocalDisplay} (${browserLocalIso}), UTC day is ${utcIso}`,
    );
  }
  if (startEnabled) {
    problems.push("Start Ingest is enabled after only a flight number and origin");
  }
  if (captured.length > 0) {
    const payload = captured[0].payload;
    const effect = propagate(payload);
    problems.push(
      `Start Ingest posted ${JSON.stringify(payload)} and the feeder stored and queried ${JSON.stringify(effect)}`,
    );
  }
  assert.deepEqual(problems, []);
});

test(`untouched Add to Batch in ${process.env.TZ} does not queue the browser-local day`, () => {
  assert.notEqual(browserLocalIso, utcIso);
  mountPanel();
  const { date, batch } = fillFlightAndOrigin();
  const batchEnabled = !batch.disabled;
  act(() => {
    clickButton(batch);
  });
  const run = [...document.querySelectorAll("button")].find((candidate) =>
    candidate.textContent?.includes("Run Batch"),
  );
  if (run) {
    act(() => {
      clickButton(run as HTMLButtonElement);
    });
  }

  const problems: string[] = [];
  if (date.value !== "") {
    problems.push(`departure date was prefilled with ${date.value}; browser-local day is ${browserLocalIso}`);
  }
  if (batchEnabled) {
    problems.push("Add to Batch is enabled after only a flight number and origin");
  }
  if (document.body.textContent?.includes(`${browserLocalIso}T`)) {
    problems.push(`batch queue shows browser-local timestamp ${browserLocalIso}`);
  }
  const posted = captured
    .map((item) => item.payload.flights?.[0] ?? item.payload)
    .find((item) => item.flightNumber);
  if (posted) {
    const effect = propagate(posted);
    problems.push(
      `batch posted ${JSON.stringify(posted)} and the feeder stored and queried ${JSON.stringify(effect)}`,
    );
  }
  assert.deepEqual(problems, []);
});
