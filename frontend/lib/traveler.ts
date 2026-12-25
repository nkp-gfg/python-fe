export interface TravelerIdentity {
  pnr?: string;
  lastName?: string;
  firstName?: string;
}

function normalizeName(value: string | undefined | null): string {
  return (value ?? "").trim().toUpperCase();
}

/**
 * A record locator is shared by every traveler on the booking, so a payload
 * only belongs to the selected traveler when it carries the same last and
 * first name (and, when present, the same locator).
 */
export function isSameTraveler(
  passenger: TravelerIdentity | undefined | null,
  pnr: string,
  lastName: string,
  firstName: string,
): boolean {
  if (!passenger) return false;
  if (!normalizeName(lastName) || !normalizeName(firstName)) return false;
  if (passenger.pnr !== undefined && passenger.pnr !== pnr) return false;
  return (
    normalizeName(passenger.lastName) === normalizeName(lastName) &&
    normalizeName(passenger.firstName) === normalizeName(firstName)
  );
}
