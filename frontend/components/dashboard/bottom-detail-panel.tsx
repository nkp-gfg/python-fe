"use client";

import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { fetchPassengers } from "@/lib/api";
import type { PassengerRecord, FlightDashboard, OthersSummary, TripReportPassenger } from "@/lib/types";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  Users,
  UserCheck,
  PlaneTakeoff,
  Info,
  Loader2,
  X,
  Baby,
  Briefcase,
  ShieldCheck,
  ChevronUp,
  ChevronDown,
  ArrowUpDown,
  UserX,
  UserMinus,
  Armchair,
} from "lucide-react";

export type DetailView =
  | "booked"
  | "checkedIn"
  | "boarded"
  | "others"     // Other Passengers card: non-revenue manifest rows
  | "jumpSeat"   // Jump-seat occupants (count only; not on the manifest)
  | "nonRevenue"
  | "offloaded"  // MLX trip-report names, or checked-in-not-boarded when MLX is not loaded
  | "noShow"     // MLC names absent from the manifest, or not-checked-in when unavailable
  | "sob"       // Souls on board (boarded passengers + infants)
  | "souls"     // All souls on manifest
  | "records";  // All manifest records

interface BottomDetailPanelProps {
  view: DetailView;
  flightNumber: string;
  origin: string;
  date: string;
  snapshotSequence?: number | null;
  dashboard: FlightDashboard;
  onClose: () => void;
  onSelectPassenger?: (pnr: string) => void;
}

type ViewConfig = { title: string; icon: React.ReactNode; description: string };

const VIEW_CONFIG: Record<DetailView, ViewConfig> = {
  booked: {
    title: "Booked Passengers",
    icon: <Users className="h-4 w-4 text-blue-500" />,
    description: "Passengers who are booked but have not yet checked in.",
  },
  checkedIn: {
    title: "Checked-In Passengers",
    icon: <UserCheck className="h-4 w-4 text-amber-500" />,
    description: "Passengers who have checked in but not yet boarded.",
  },
  boarded: {
    title: "Boarded Passengers",
    icon: <PlaneTakeoff className="h-4 w-4 text-emerald-500" />,
    description: "Passengers who have boarded the aircraft.",
  },
  others: {
    title: "Other Passengers",
    icon: <Info className="h-4 w-4 text-muted-foreground" />,
    description: "Non-revenue passengers on the current manifest.",
  },
  jumpSeat: {
    title: "Jump Seat",
    icon: <Armchair className="h-4 w-4 text-muted-foreground" />,
    description: "Cockpit and cabin jump-seat occupants reported by Sabre flight status.",
  },
  nonRevenue: {
    title: "Non-Revenue Passengers",
    icon: <Briefcase className="h-4 w-4 text-purple-500" />,
    description: "Passengers on the current manifest without a revenue indicator.",
  },
  offloaded: {
    title: "Offloaded Passengers",
    icon: <UserX className="h-4 w-4 text-rose-500" />,
    description: "Passengers in the Sabre MLX (cancelled) trip report.",
  },
  noShow: {
    title: "No-Show Passengers",
    icon: <UserMinus className="h-4 w-4 text-orange-500" />,
    description: "Passengers in the Sabre MLC (ever-booked) trip report who are not on the current manifest.",
  },
  sob: {
    title: "Passengers on Board (POB)",
    icon: <ShieldCheck className="h-4 w-4 text-emerald-500" />,
    description: "All souls physically on board: boarded passengers + their lap infants.",
  },
  souls: {
    title: "Total Souls on Manifest",
    icon: <Users className="h-4 w-4 text-blue-500" />,
    description: "All passengers on manifest plus their lap infants (totalPassengers + infantCount).",
  },
  records: {
    title: "Manifest Records",
    icon: <Briefcase className="h-4 w-4 text-muted-foreground" />,
    description: "All seated passenger records on the manifest (excludes lap infants who share a seat).",
  },
};

type SortKey = "lastName" | "pnr" | "nationality" | "cabin" | "seat" | "status" | "ticketNumber" | "bagCount";
type SortDir = "asc" | "desc";

function sortPassengers(list: PassengerRecord[], key: SortKey, dir: SortDir): PassengerRecord[] {
  return [...list].sort((a, b) => {
    const m = dir === "asc" ? 1 : -1;
    if (key === "status") {
      const sa = a.isBoarded ? 3 : a.isCheckedIn ? 2 : 1;
      const sb = b.isBoarded ? 3 : b.isCheckedIn ? 2 : 1;
      return (sa - sb) * m;
    }
    if (key === "bagCount") return ((a.bagCount ?? 0) - (b.bagCount ?? 0)) * m;
    const va = key === "lastName" ? `${a.lastName}, ${a.firstName}` : String(a[key] ?? "");
    const vb = key === "lastName" ? `${b.lastName}, ${b.firstName}` : String(b[key] ?? "");
    return va.localeCompare(vb) * m;
  });
}

type ManifestFilter = Exclude<DetailView, "others" | "jumpSeat" | "offloaded" | "noShow">;

/**
 * What a view lists. Jump-seat occupants and the trip-report offloads and
 * no-shows are not rows of the current manifest, so those views never fall
 * back to a manifest filter that would show a different set of people.
 */
type ResolvedView = ViewConfig & (
  | { kind: "manifest"; filter: ManifestFilter; notice?: string }
  | { kind: "tripReport"; passengers: TripReportPassenger[]; notice: string }
  | { kind: "notice"; notice: string }
);

function plural(n: number, word: string) {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

function resolveView(view: DetailView, others: OthersSummary | undefined): ResolvedView {
  const config = VIEW_CONFIG[view];
  switch (view) {
    case "others":
      return {
        ...config,
        kind: "manifest",
        filter: "nonRevenue",
        notice:
          "Jump seat occupants, offloaded passengers and no-show passengers are not on the current manifest, " +
          "so they are not in this list. Click their figures on the Other Passengers card to see them.",
      };
    case "jumpSeat": {
      const n = others?.jumpSeat ?? 0;
      return {
        ...config,
        kind: "notice",
        notice: `Sabre reports ${plural(n, "jump seat occupant")}. Jump seat occupants are not on the current manifest, so no names are available.`,
      };
    }
    case "offloaded": {
      if (!others?.offloadedAvailable) {
        return {
          ...config,
          title: "Checked In, Not Boarded",
          description: "Possible offloads inferred from the current manifest: checked in but not boarded. The MLX trip report is not loaded.",
          kind: "manifest",
          filter: "checkedIn",
        };
      }
      const names = others.offloadedPassengers;
      if (!names) {
        return {
          ...config,
          kind: "notice",
          notice: `The MLX trip report lists ${plural(others.offloaded ?? 0, "offloaded passenger")}. Their names are not on the current manifest and were not included in this dashboard data.`,
        };
      }
      return { ...config, kind: "tripReport", passengers: names, notice: "These passengers are not on the current manifest." };
    }
    case "noShow": {
      if (!others?.noShowAvailable) {
        return {
          ...config,
          title: "Not Checked In",
          description: others?.flightClosed
            ? "Possible no-shows inferred from the current manifest: never checked in. No-show names from the MLC trip report are not available."
            : "Passengers on the current manifest who have not checked in.",
          kind: "manifest",
          filter: "booked",
        };
      }
      const names = others.noShowPassengers;
      if (!names) {
        return {
          ...config,
          kind: "notice",
          notice: `The MLC trip report shows ${plural(others.noShow ?? 0, "no-show passenger")}. Their names are not on the current manifest and were not included in this dashboard data.`,
        };
      }
      return { ...config, kind: "tripReport", passengers: names, notice: "These passengers are not on the current manifest." };
    }
    default:
      return { ...config, kind: "manifest", filter: view };
  }
}

function filterPassengers(passengers: PassengerRecord[], view: ManifestFilter): PassengerRecord[] {
  switch (view) {
    case "booked":
      return passengers.filter((p) => !p.isCheckedIn && !p.isBoarded);
    case "checkedIn":
      return passengers.filter((p) => p.isCheckedIn && !p.isBoarded);
    case "boarded":
      return passengers.filter((p) => p.isBoarded);
    case "nonRevenue":
      // Same rule as analysis.nonRevenue on the backend
      return passengers.filter((p) => !p.isRevenue);
    case "sob":
      // Souls on board = boarded passengers (infants are flagged via hasInfant)
      return passengers.filter((p) => p.isBoarded);
    case "souls":
      // All passengers on manifest
      return passengers;
    case "records":
      // All manifest records (same as full list)
      return passengers;
    default:
      return passengers;
  }
}

function getStatusBadge(p: PassengerRecord) {
  if (p.isBoarded)
    return (
      <div className="flex items-center gap-1">
        <Badge className="bg-emerald-500/15 text-emerald-600 border-transparent text-[10px]">Boarded</Badge>
        {p.boardingPassIssued && <span className="text-[9px] text-emerald-500" title="Boarding pass issued">BP</span>}
      </div>
    );
  if (p.isCheckedIn)
    return (
      <div className="flex items-center gap-1">
        <Badge className="bg-blue-500/15 text-blue-600 border-transparent text-[10px]">Checked-In</Badge>
        {p.boardingPassIssued && <span className="text-[9px] text-emerald-500" title="Boarding pass issued">BP</span>}
      </div>
    );
  return <Badge className="bg-amber-500/15 text-amber-600 border-transparent text-[10px]">Booked</Badge>;
}

function getCabinLabel(cabin: string) {
  return cabin === "J" ? "Business" : "Economy";
}

function getTypeBadge(p: PassengerRecord) {
  const badges: React.ReactNode[] = [];
  if (p.passengerType === "E")
    badges.push(<Badge key="staff" className="bg-purple-500/15 text-purple-600 border-transparent text-[10px]">Staff</Badge>);
  if (!p.isRevenue && p.passengerType !== "E")
    badges.push(<Badge key="nr" className="bg-purple-500/15 text-purple-600 border-transparent text-[10px]">Non-Rev</Badge>);
  if (p.isChild)
    badges.push(<Badge key="chd" className="bg-amber-500/15 text-amber-600 border-transparent text-[10px]">Child</Badge>);
  if (p.hasInfant)
    badges.push(<Badge key="inf" className="bg-teal-500/15 text-teal-600 border-transparent text-[10px]">+Infant</Badge>);
  if (p.isStandby)
    badges.push(<Badge key="sb" className="bg-rose-500/15 text-rose-600 border-transparent text-[10px]">Standby</Badge>);
  if (p.corpId)
    badges.push(<Badge key="corp" className="bg-cyan-500/15 text-cyan-600 border-transparent text-[10px]" title={`Corporate ID: ${p.corpId}`}>Corp</Badge>);
  return badges.length > 0 ? <div className="flex gap-1 flex-wrap">{badges}</div> : null;
}

export function BottomDetailPanel({
  view,
  flightNumber,
  origin,
  date,
  snapshotSequence,
  dashboard,
  onClose,
  onSelectPassenger,
}: BottomDetailPanelProps) {
  const othersSummary = dashboard.stateSummary?.others;
  const config = resolveView(view, othersSummary);
  const manifestFilter = config.kind === "manifest" ? config.filter : null;
  const tripPassengers = config.kind === "tripReport" ? config.passengers : null;

  const { data, isLoading } = useQuery({
    queryKey: ["passengers", flightNumber, origin, date, snapshotSequence],
    queryFn: () => fetchPassengers(flightNumber, origin, date, snapshotSequence),
    enabled: manifestFilter !== null,
  });

  const [sortKey, setSortKey] = useState<SortKey>("lastName");
  const [sortDir, setSortDir] = useState<SortDir>("asc");

  function toggleSort(key: SortKey) {
    if (sortKey === key) setSortDir(sortDir === "asc" ? "desc" : "asc");
    else { setSortKey(key); setSortDir("asc"); }
  }

  function renderSortHeader(label: string, field: SortKey, className?: string) {
    const active = sortKey === field;
    return (
      <button className={cn("flex items-center gap-0.5 hover:text-foreground", className)} onClick={() => toggleSort(field)}>
        {label}
        {active
          ? (sortDir === "asc" ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />)
          : <ArrowUpDown className="h-3 w-3 opacity-30" />}
      </button>
    );
  }

  const allPassengers = useMemo(() => data?.passengers ?? [], [data]);
  const filtered = useMemo(() => {
    if (manifestFilter === null) return [];
    const base = filterPassengers(allPassengers, manifestFilter);
    return sortPassengers(base, sortKey, sortDir);
  }, [allPassengers, manifestFilter, sortKey, sortDir]);

  // Summary counts for the filtered set
  const summary = useMemo(() => {
    const adults = filtered.filter((p) => !p.isChild).length;
    const children = filtered.filter((p) => p.isChild).length;
    const infants = filtered.filter((p) => p.hasInfant).length;
    const revenue = filtered.filter((p) => p.isRevenue).length;
    const nonRevenue = filtered.filter((p) => !p.isRevenue).length;
    const staff = filtered.filter((p) => p.passengerType === "E").length;
    const economy = filtered.filter((p) => p.cabin !== "J").length;
    const business = filtered.filter((p) => p.cabin === "J").length;
    const souls = filtered.length + infants;
    return { adults, children, infants, revenue, nonRevenue, staff, economy, business, souls, total: filtered.length };
  }, [filtered]);

  // For "others" view, also show jump seat and offloaded/no-show counts from dashboard
  const othersInfo = view === "others" ? {
    jumpSeat: othersSummary?.jumpSeat ?? 0,
    offloaded: othersSummary?.offloaded ?? 0,
    noShow: othersSummary?.noShow ?? 0,
    offloadedAvailable: othersSummary?.offloadedAvailable ?? false,
    noShowAvailable: othersSummary?.noShowAvailable ?? false,
  } : null;

  return (
    <div className="rounded-lg border bg-card shadow-sm mt-3 overflow-hidden">
      {/* Header */}
      <div className="flex items-center justify-between px-4 py-2 border-b bg-muted/30">
        <div className="flex items-center gap-2">
          {config.icon}
          <div>
            <h3 className="text-sm font-semibold">{config.title}</h3>
            <p className="text-[10px] text-muted-foreground">{config.description}</p>
          </div>
        </div>
        <div className="flex items-center gap-3">
          {/* Quick stats */}
          {tripPassengers && (
            <div className="hidden sm:flex items-center gap-3 text-[10px] text-muted-foreground">
              <span><span className="font-medium text-foreground">{tripPassengers.length}</span> passengers</span>
            </div>
          )}
          {manifestFilter !== null && (
          <div className="hidden sm:flex items-center gap-3 text-[10px] text-muted-foreground">
            <span><span className="font-medium text-foreground">{summary.total}</span> passengers</span>
            {summary.infants > 0 && <span><span className="font-medium text-teal-600">+{summary.infants}</span> infants</span>}
            <span><span className="font-medium text-foreground">{summary.souls}</span> souls</span>
            <span className="text-muted-foreground/50">|</span>
            <span><span className="font-medium text-foreground">{summary.economy}</span> Y</span>
            <span><span className="font-medium text-foreground">{summary.business}</span> J</span>
            {summary.staff > 0 && <span><span className="font-medium text-purple-600">{summary.staff}</span> staff</span>}
          </div>
          )}
          <button
            onClick={onClose}
            className="flex h-6 w-6 items-center justify-center rounded-full hover:bg-muted text-muted-foreground hover:text-foreground transition-colors"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* Others-specific info bar */}
      {othersInfo && (
        <div className="px-4 py-1.5 bg-muted/20 border-b flex items-center gap-4 text-xs">
          <span className="text-muted-foreground">
            Jump Seat: <span className="font-medium text-foreground">{othersInfo.jumpSeat}</span>
          </span>
          <span className="text-muted-foreground">
            Offloaded: <span className={cn("font-medium", (othersInfo.offloaded ?? 0) > 0 ? "text-rose-500" : "text-foreground")}>
              {othersInfo.offloadedAvailable ? othersInfo.offloaded : "N/A"}
            </span>
          </span>
          <span className="text-muted-foreground">
            No Show: <span className={cn("font-medium", (othersInfo.noShow ?? 0) > 0 ? "text-orange-500" : "text-foreground")}>
              {othersInfo.noShowAvailable ? othersInfo.noShow : "N/A"}
            </span>
          </span>
        </div>
      )}

      {"notice" in config && config.notice && (
        <div className="px-4 py-1.5 border-b flex items-center gap-1.5 text-xs text-muted-foreground">
          <Info className="h-3.5 w-3.5 shrink-0" />
          <span>{config.notice}</span>
        </div>
      )}

      {/* SOB-specific info bar */}
      {view === "sob" && (
        <div className="px-4 py-1.5 bg-emerald-50/50 dark:bg-emerald-950/20 border-b flex items-center gap-4 text-xs">
          <span className="text-muted-foreground">
            Boarded passengers: <span className="font-semibold text-foreground">{summary.total}</span>
          </span>
          <span className="text-muted-foreground">
            Lap infants aboard: <span className="font-semibold text-teal-600">{summary.infants}</span>
          </span>
          <span className="text-emerald-600 dark:text-emerald-400 font-semibold">
            Total Passengers on Board: {summary.souls}
          </span>
        </div>
      )}

      {/* Content */}
      <div className="max-h-[280px] overflow-y-auto">
        {config.kind === "notice" ? null : tripPassengers ? (
          tripPassengers.length === 0 ? (
            <div className="flex items-center justify-center py-8 text-muted-foreground text-sm">
              No passengers in this category.
            </div>
          ) : (
            <Table>
              <TableHeader>
                <TableRow className="text-[10px]">
                  <TableHead className="py-1.5 px-2">#</TableHead>
                  <TableHead className="py-1.5 px-2">Name</TableHead>
                  <TableHead className="py-1.5 px-2">PNR</TableHead>
                  <TableHead className="py-1.5 px-2">Cabin</TableHead>
                  <TableHead className="py-1.5 px-2">Class</TableHead>
                  <TableHead className="py-1.5 px-2">Seat</TableHead>
                  <TableHead className="py-1.5 px-2">Type</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {tripPassengers.map((p, idx) => (
                  <TableRow key={`${p.pnr}-${p.lastName}-${p.firstName}-${idx}`} className="text-xs">
                    <TableCell className="py-1 px-2 text-muted-foreground">{idx + 1}</TableCell>
                    <TableCell className="py-1 px-2 font-medium">{p.lastName}, {p.firstName}</TableCell>
                    <TableCell className="py-1 px-2 font-mono text-muted-foreground">{p.pnr || "—"}</TableCell>
                    <TableCell className="py-1 px-2">{p.cabin ? getCabinLabel(p.cabin) : "—"}</TableCell>
                    <TableCell className="py-1 px-2 font-mono">{p.bookingClass || "—"}</TableCell>
                    <TableCell className="py-1 px-2 font-mono">{p.seat || "—"}</TableCell>
                    <TableCell className="py-1 px-2 text-muted-foreground">{p.passengerType || "—"}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )
        ) : isLoading ? (
          <div className="flex items-center justify-center py-8 text-muted-foreground">
            <Loader2 className="mr-2 h-4 w-4 animate-spin" />
            Loading passenger data...
          </div>
        ) : filtered.length === 0 ? (
          <div className="flex items-center justify-center py-8 text-muted-foreground text-sm">
            No passengers in this category.
          </div>
        ) : (
          <Table>
            <TableHeader>
              <TableRow className="text-[10px]">
                <TableHead className="py-1.5 px-2">#</TableHead>
                <TableHead className="py-1.5 px-2">{renderSortHeader("Name", "lastName")}</TableHead>
                <TableHead className="py-1.5 px-2">{renderSortHeader("PNR", "pnr")}</TableHead>
                <TableHead className="py-1.5 px-2">{renderSortHeader("Nat.", "nationality")}</TableHead>
                <TableHead className="py-1.5 px-2">{renderSortHeader("Cabin", "cabin")}</TableHead>
                <TableHead className="py-1.5 px-2">{renderSortHeader("Seat", "seat")}</TableHead>
                <TableHead className="py-1.5 px-2">{renderSortHeader("Status", "status")}</TableHead>
                <TableHead className="py-1.5 px-2">Type</TableHead>
                <TableHead className="py-1.5 px-2">Check-In</TableHead>
                <TableHead className="py-1.5 px-2">{renderSortHeader("Ticket", "ticketNumber")}</TableHead>
                <TableHead className="py-1.5 px-2 text-right">{renderSortHeader("Bags", "bagCount", "ml-auto")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {filtered.map((p, idx) => (
                <TableRow
                  key={`${p.pnr}-${p.passengerId}`}
                  className={cn(
                    "text-xs cursor-pointer hover:bg-muted/50 transition-colors",
                    p.hasInfant && "bg-teal-50/30 dark:bg-teal-950/10"
                  )}
                  onClick={() => onSelectPassenger?.(p.pnr)}
                >
                  <TableCell className="py-1 px-2 text-muted-foreground">{idx + 1}</TableCell>
                  <TableCell className="py-1 px-2 font-medium">
                    {p.lastName}, {p.firstName}
                    {p.hasInfant && (
                      <Baby className="inline ml-1 h-3 w-3 text-teal-500" />
                    )}
                  </TableCell>
                  <TableCell className="py-1 px-2 font-mono text-muted-foreground">{p.pnr}</TableCell>
                  <TableCell className="py-1 px-2 text-muted-foreground">{p.nationality || "—"}</TableCell>
                  <TableCell className="py-1 px-2">
                    <span className={cn(
                      "text-[10px] font-medium px-1.5 py-0.5 rounded",
                      p.cabin === "J" ? "bg-amber-500/10 text-amber-600" : "bg-emerald-500/10 text-emerald-600"
                    )}>
                      {getCabinLabel(p.cabin)}
                    </span>
                  </TableCell>
                  <TableCell className="py-1 px-2 font-mono">{p.seat || "—"}</TableCell>
                  <TableCell className="py-1 px-2">{getStatusBadge(p)}</TableCell>
                  <TableCell className="py-1 px-2">{getTypeBadge(p)}</TableCell>
                  <TableCell className="py-1 px-2 text-[10px] text-muted-foreground">
                    {p.checkInSequence ? (
                      <span title={`${p.checkInDate || ""} ${p.checkInTime || ""}`.trim()}>
                        #{p.checkInSequence}
                        {p.checkInTime && <span className="ml-0.5">{p.checkInTime}</span>}
                      </span>
                    ) : "—"}
                  </TableCell>
                  <TableCell className="py-1 px-2 font-mono text-muted-foreground">
                    {p.vcrType && <span className="text-[9px] mr-0.5" title={`VCR Type: ${p.vcrType}`}>{p.vcrType}</span>}
                    {p.ticketNumber || "—"}
                  </TableCell>
                  <TableCell className="py-1 px-2 text-right">{p.bagCount}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </div>

      {/* Footer summary */}
      {filtered.length > 0 && (
        <div className="px-4 py-1.5 border-t bg-muted/20 flex items-center gap-4 text-[10px] text-muted-foreground">
          <span>Adults: <span className="font-medium text-foreground">{summary.adults}</span></span>
          <span>Children: <span className="font-medium text-amber-600">{summary.children}</span></span>
          <span>Infants: <span className="font-medium text-teal-600">{summary.infants}</span></span>
          <span className="text-muted-foreground/50">|</span>
          <span>Revenue: <span className="font-medium text-blue-600">{summary.revenue}</span></span>
          <span>Non-Revenue: <span className="font-medium text-purple-600">{summary.nonRevenue}</span></span>
        </div>
      )}
    </div>
  );
}
