import { clsx, type ClassValue } from "clsx"
import { twMerge } from "tailwind-merge"
import type { InsightsBaggage } from "./types"

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

/**
 * Share of passengers with at least one checked bag. Never use
 * `dataAvailablePct` for this: it counts stored zeros as present.
 */
export function checkedBagPct(baggage: InsightsBaggage, totalPassengers: number): number {
  if (typeof baggage.checkedBagPct === "number") return baggage.checkedBagPct
  if (!totalPassengers) return 0
  return Math.round((baggage.withBags / totalPassengers) * 1000) / 10
}
