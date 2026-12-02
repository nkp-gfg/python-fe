import { JSDOM } from "jsdom";

const dom = new JSDOM("<!DOCTYPE html><html><body></body></html>", {
  url: "http://127.0.0.1:3000/",
  pretendToBeVisual: true,
});

const { window } = dom;

function install(name: string, value: unknown) {
  if (value === undefined) return;
  Object.defineProperty(globalThis, name, {
    configurable: true,
    writable: true,
    value,
  });
}

for (const name of [
  "window",
  "document",
  "navigator",
  "HTMLElement",
  "SVGElement",
  "Element",
  "Node",
  "Document",
  "DocumentFragment",
  "MutationObserver",
  "NodeFilter",
  "DOMParser",
  "getComputedStyle",
  "Event",
  "CustomEvent",
  "MouseEvent",
  "PointerEvent",
  "KeyboardEvent",
]) {
  install(name, (window as unknown as Record<string, unknown>)[name]);
}

window.requestAnimationFrame = (cb: FrameRequestCallback) => window.setTimeout(() => cb(Date.now()), 0);
window.cancelAnimationFrame = (handle: number) => window.clearTimeout(handle);
install("requestAnimationFrame", window.requestAnimationFrame);
install("cancelAnimationFrame", window.cancelAnimationFrame);
install("self", window);

class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
install("ResizeObserver", ResizeObserverStub);
(window as unknown as { ResizeObserver: typeof ResizeObserverStub }).ResizeObserver = ResizeObserverStub;

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
process.env.NEXT_PUBLIC_API_URL = "http://127.0.0.1:8000";
