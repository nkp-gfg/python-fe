import { clsx, type ClassValue } from "clsx"
import { twMerge } from "tailwind-merge"

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

// Flight-status documents ingested before AircraftType's change attribute was
// unwrapped store the parsed element ({"@change", "#text"}) instead of a string.
export function aircraftTypeCode(value: unknown): string {
  if (typeof value === "string") return value
  if (value && typeof value === "object") {
    const text = (value as Record<string, unknown>)["#text"]
    if (typeof text === "string") return text
  }
  return ""
}
