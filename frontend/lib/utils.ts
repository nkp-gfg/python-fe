import { clsx, type ClassValue } from "clsx"
import { twMerge } from "tailwind-merge"

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

interface EventPassengerFields {
  passengerName?: string
  pnr?: string
  passenger?: { pnr?: string; lastName?: string; firstName?: string } | null
}

// Timeline and activity routes send the traveler as a nested `passenger`;
// the flat `passengerName` / `pnr` fields are kept as a fallback.
export function eventPassengerIdentity(event: EventPassengerFields): {
  name?: string
  pnr?: string
} {
  const nestedName = [event.passenger?.lastName, event.passenger?.firstName]
    .filter(Boolean)
    .join(", ")
  return {
    name: nestedName || event.passengerName || undefined,
    pnr: event.passenger?.pnr || event.pnr || undefined,
  }
}
