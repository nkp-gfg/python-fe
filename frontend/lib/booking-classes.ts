// Sabre booking classes sold in the J (business) cabin. Keep in sync with the
// upgrade heuristic in backend/api/routes/flights.py.
export const BUSINESS_BOOKING_CLASSES: ReadonlySet<string> = new Set(["J", "C", "D", "I", "Z", "R", "F"]);

export const ECONOMY_BOOKING_CLASSES: ReadonlySet<string> = new Set([
  "Y", "B", "H", "K", "W", "V", "S", "Q", "N", "O", "X", "G", "M", "L", "U", "T",
]);

export function normalizeBookingClass(bookingClass: string): string {
  return bookingClass.trim().toUpperCase();
}

export function isBusinessBookingClass(bookingClass: string): boolean {
  return BUSINESS_BOOKING_CLASSES.has(normalizeBookingClass(bookingClass));
}

export function isEconomyBookingClass(bookingClass: string): boolean {
  return ECONOMY_BOOKING_CLASSES.has(normalizeBookingClass(bookingClass));
}
