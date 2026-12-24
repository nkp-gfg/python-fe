import { clsx, type ClassValue } from "clsx"
import { twMerge } from "tailwind-merge"

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

export function formatSnapshotDeltaValue(value: unknown): string {
  if (Array.isArray(value)) {
    const shown = value.slice(0, 3).map(String).join(", ")
    return value.length > 3 ? `${shown} … (${value.length} total)` : `[${shown}]`
  }
  if (typeof value === "string" && /^[0-9a-f]{64}$/.test(value)) {
    return value.slice(0, 12)
  }
  return String(value)
}
