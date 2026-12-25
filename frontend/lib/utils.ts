import { clsx, type ClassValue } from "clsx"
import { twMerge } from "tailwind-merge"

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

/** Sabre SSR action codes that mean the airline has confirmed the service. */
export function isConfirmedSsr(actionCode?: string) {
  return actionCode === "HK" || actionCode === "KK"
}
