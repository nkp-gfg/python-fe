import { clsx, type ClassValue } from "clsx"
import { twMerge } from "tailwind-merge"

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

/**
 * Key for AuditResponse.passengerAlerts. Several travelers can share one
 * record locator, so the key also carries the traveler's identity.
 * Mirrors passenger_alert_key() in backend/api/audit_rules.py.
 */
export function passengerAlertKey(p: {
  pnr?: string
  passengerId?: string
  lastName?: string
  firstName?: string
}): string | null {
  const name = `${p.lastName ?? ""}/${p.firstName ?? ""}`.replace(/^\/+|\/+$/g, "")
  const ident = p.passengerId || name
  if (!ident) return null
  return `${p.pnr ?? ""}|${ident}`
}
