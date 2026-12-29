export type ParsedClock = {
  /** Hour and minute as stored, zero-padded ("09:50" for "09:50PM") */
  text: string;
  /** Minutes since midnight on a 24-hour clock */
  minutesOfDay: number;
};

// Accepts the time part of Sabre sws:dateTime values ("03-25T14:30",
// "2026-03-25T14:30:00", "14:30") and ACS date+time values ("2026-03-19T09:50PM").
const CLOCK_PATTERN = /(?:^|T)(\d{1,2}):(\d{2})(?::\d{2}(?:\.\d+)?)?\s*(AM|PM)?(?:Z|[+-]\d{2}:?\d{2})?$/i;

export function parseClock(value?: string | null): ParsedClock | null {
  if (!value) return null;
  const match = CLOCK_PATTERN.exec(value.trim());
  if (!match) return null;

  const hour = Number(match[1]);
  const minute = Number(match[2]);
  const meridiem = match[3]?.toUpperCase();
  if (minute > 59) return null;
  if (meridiem ? hour < 1 || hour > 12 : hour > 23) return null;

  const hour24 = meridiem ? (hour % 12) + (meridiem === "PM" ? 12 : 0) : hour;
  return {
    text: `${String(hour).padStart(2, "0")}:${match[2]}`,
    minutesOfDay: hour24 * 60 + minute,
  };
}

/** Hour and minute of a stored Sabre time, or the fallback when it has no readable clock */
export function formatClock(value?: string | null, fallback = "\u2014"): string {
  return parseClock(value)?.text ?? fallback;
}

/** Minutes from the scheduled to the estimated clock, or null when either has no readable clock */
export function clockDelayMinutes(scheduled?: string | null, estimated?: string | null): number | null {
  const std = parseClock(scheduled);
  const etd = parseClock(estimated);
  if (!std || !etd) return null;
  return etd.minutesOfDay - std.minutesOfDay;
}
