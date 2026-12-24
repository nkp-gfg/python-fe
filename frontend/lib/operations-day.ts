import { parse } from "date-fns";

/**
 * Gulf Air's operating calendar. Stored departure dates are Sabre calendar
 * dates (YYYY-MM-DD), so Today/Yesterday/Tomorrow must be computed in this
 * zone, never from the browser's local calendar.
 */
export const OPERATIONS_TIME_ZONE = "Asia/Bahrain";

const opsDateFormatter = new Intl.DateTimeFormat("en-US", {
  timeZone: OPERATIONS_TIME_ZONE,
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});

/** Operations calendar date (YYYY-MM-DD) of the given instant. */
export function operationsDate(instant: Date = new Date()): string {
  const parts = opsDateFormatter.formatToParts(instant);
  const part = (type: Intl.DateTimeFormatPartTypes) =>
    parts.find((p) => p.type === type)?.value ?? "";
  return `${part("year")}-${part("month")}-${part("day")}`;
}

/** Shift a YYYY-MM-DD calendar date by whole days. */
export function shiftIsoDate(iso: string, days: number): string {
  const [year, month, day] = iso.split("-").map(Number);
  const shifted = new Date(Date.UTC(year, month - 1, day + days));
  const yyyy = shifted.getUTCFullYear();
  const mm = String(shifted.getUTCMonth() + 1).padStart(2, "0");
  const dd = String(shifted.getUTCDate()).padStart(2, "0");
  return `${yyyy}-${mm}-${dd}`;
}

export type OperationsRelativeDates = {
  yesterday: string;
  today: string;
  tomorrow: string;
};

export function operationsRelativeDates(instant: Date = new Date()): OperationsRelativeDates {
  const today = operationsDate(instant);
  return {
    yesterday: shiftIsoDate(today, -1),
    today,
    tomorrow: shiftIsoDate(today, 1),
  };
}

/**
 * Local-midnight Date for a YYYY-MM-DD calendar date, for date pickers and
 * date-fns formatting that operate on the browser's local fields.
 */
export function calendarDateToLocal(iso: string): Date {
  return parse(iso, "yyyy-MM-dd", new Date());
}

/** Local-midnight Date carrying the operations calendar's current date. */
export function operationsTodayAsLocalDate(instant: Date = new Date()): Date {
  return calendarDateToLocal(operationsDate(instant));
}
