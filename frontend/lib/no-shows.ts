import type { FlightDashboard } from "@/lib/types";

export const INFERRED_NO_SHOW_LABEL = "Inferred from manifest";

export interface ResolvedNoShows {
  count: number;
  /** True when the trip report is unavailable and the count comes from the manifest. */
  inferred: boolean;
}

/**
 * No-show count for decision views, matching the operations card: the
 * trip-report value when it was computed (a real zero stays zero), otherwise
 * the manifest not-checked-in count once the flight is closed or departed.
 */
export function resolveNoShows(dashboard: FlightDashboard): ResolvedNoShows {
  const others = dashboard.stateSummary.others;
  if (others.noShowAvailable && others.noShow != null) {
    return { count: others.noShow, inferred: false };
  }
  const phase = dashboard.flightPhase?.phase;
  if (others.flightClosed || phase === "CLOSED" || phase === "DEPARTED") {
    return { count: others.notCheckedIn ?? 0, inferred: true };
  }
  return { count: 0, inferred: false };
}
