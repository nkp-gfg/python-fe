/**
 * Operations calendar for departure-date shortcuts.
 *
 * Stored departure dates are Sabre `ScheduledDepartureDate` values, so
 * "today" must come from the operations timezone, never from the browser's
 * local calendar.
 */
export const OPERATIONS_TIME_ZONE = "Asia/Bahrain";

const operationsDateFormatter = new Intl.DateTimeFormat("en-CA", {
  timeZone: OPERATIONS_TIME_ZONE,
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});

/** Operations calendar date (YYYY-MM-DD) at the given instant. */
export function operationsIsoDate(at: Date = new Date()): string {
  const parts: Record<string, string> = {};
  for (const part of operationsDateFormatter.formatToParts(at)) {
    parts[part.type] = part.value;
  }
  return `${parts.year}-${parts.month}-${parts.day}`;
}

/** Shift a YYYY-MM-DD calendar date by whole days, independent of any timezone. */
export function shiftIsoDate(isoDate: string, days: number): string {
  const [year, month, day] = isoDate.split("-").map(Number);
  return new Date(Date.UTC(year, month - 1, day + days)).toISOString().slice(0, 10);
}

/**
 * Browser-local midnight whose calendar fields equal the operations date, for
 * date-fns `format` and calendar widgets that read local date fields.
 */
export function operationsToday(at: Date = new Date()): Date {
  const [year, month, day] = operationsIsoDate(at).split("-").map(Number);
  return new Date(year, month - 1, day);
}

export function operationsRelativeDates(at: Date = new Date()) {
  const today = operationsIsoDate(at);
  return {
    yesterday: shiftIsoDate(today, -1),
    today,
    tomorrow: shiftIsoDate(today, 1),
  };
}
