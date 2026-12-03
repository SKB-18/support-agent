import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

afterEach(() => cleanup());

// jsdom lacks these; components use them for scrolling / theme detection
Element.prototype.scrollIntoView = () => undefined;
window.matchMedia = window.matchMedia || ((q: string) => ({
  matches: false, media: q, onchange: null, addListener: () => undefined, removeListener: () => undefined,
  addEventListener: () => undefined, removeEventListener: () => undefined, dispatchEvent: () => false,
}));
