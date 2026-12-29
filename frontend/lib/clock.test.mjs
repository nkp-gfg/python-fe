import assert from "node:assert/strict";
import { test } from "node:test";

import { clockDelayMinutes, formatClock, parseClock } from "./clock.ts";

test("Verify Flight Details sws:dateTime spellings render hour and minute", () => {
  for (const value of [
    "03-25T14:30",
    "03-25T14:30:00",
    "2026-03-25T14:30",
    "2026-03-25T14:30:00",
    "2026-03-25T14:30:00.000",
    "2026-03-25T14:30:00Z",
    "2026-03-25T14:30:00+03:00",
    "14:30",
  ]) {
    assert.equal(formatClock(value), "14:30", value);
  }
  assert.equal(formatClock("03-26T02:05"), "02:05");
  assert.equal(formatClock("03-26T2:05"), "02:05");
});

test("ACS date and 12-hour time keeps the stored clock and converts for arithmetic", () => {
  assert.deepEqual(parseClock("2026-03-19T09:50PM"), { text: "09:50", minutesOfDay: 21 * 60 + 50 });
  assert.deepEqual(parseClock("2026-03-19T12:05AM"), { text: "12:05", minutesOfDay: 5 });
  assert.deepEqual(parseClock("2026-03-19T12:05PM"), { text: "12:05", minutesOfDay: 12 * 60 + 5 });
});

test("delay is the minute gap between parsed clocks", () => {
  assert.equal(clockDelayMinutes("2026-03-19T09:50PM", "2026-03-19T10:20PM"), 30);
  assert.equal(clockDelayMinutes("2026-03-19T11:50AM", "2026-03-19T12:10PM"), 20);
  assert.equal(clockDelayMinutes("03-25T14:30", "03-25T14:15"), -15);
  assert.equal(clockDelayMinutes("2026-03-19T09:50PM", "2026-03-19T09:50PM"), 0);
});

test("values without a readable clock fall back instead of showing a slice", () => {
  for (const value of [undefined, null, "", "03-25", "2026-03-25", "03-25T25:00", "03-25T14:75", "T14", "2026-03-19T13:00PM", "garbage"]) {
    assert.equal(parseClock(value), null, String(value));
    assert.equal(formatClock(value), "\u2014", String(value));
  }
  assert.equal(clockDelayMinutes("03-25T14:30", undefined), null);
  assert.equal(clockDelayMinutes("03-25T14:30", "garbage"), null);
});
