"use client";

import { ArrowLeft } from "lucide-react";
import type { OthersSummary, TripReportPassenger } from "@/lib/types";
import type { OtherPopulation, PanelFilter } from "@/components/dashboard/state-panels";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

interface Props {
  population: OtherPopulation;
  others: OthersSummary | undefined;
  onShowManifest: () => void;
  onFilterClick: (filter: PanelFilter) => void;
}

const TITLES: Record<OtherPopulation, string> = {
  offloaded: "Offloaded passengers",
  noShow: "No-show passengers",
  jumpSeat: "Jump seats in use",
  others: "Other passengers",
};

const SOURCES: Record<OtherPopulation, string> = {
  offloaded: "Cancelled passengers from the Sabre trip report (MLX)",
  noShow: "Ever-booked passengers (Sabre trip report MLC) who are no longer on the manifest",
  jumpSeat: "Flight status (ACS_FlightDetailRS) jump-seat counts",
  others: "Jump seats from flight status + non-revenue passengers from the manifest",
};

/**
 * Lists the people behind an Other Passengers figure that is not a subset of
 * the current manifest. Never falls back to the manifest: if the trip report
 * did not name anyone, nobody is listed.
 */
export function OtherPassengerList({ population, others, onShowManifest, onFilterClick }: Props) {
  return (
    <div className="space-y-4" data-testid="opened-passenger-population">
      <div className="flex flex-wrap items-center gap-3">
        <button
          type="button"
          onClick={onShowManifest}
          className="flex items-center gap-1 rounded-md border px-2.5 py-1.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground transition-colors"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Full manifest
        </button>
        <div>
          <h3 className="text-sm font-semibold">{TITLES[population]}</h3>
          <p className="text-[11px] text-muted-foreground">{SOURCES[population]}</p>
        </div>
      </div>
      <PopulationBody population={population} others={others} onFilterClick={onFilterClick} />
    </div>
  );
}

function PopulationBody({
  population,
  others,
  onFilterClick,
}: {
  population: OtherPopulation;
  others: OthersSummary | undefined;
  onFilterClick: (filter: PanelFilter) => void;
}) {
  if (population === "offloaded") {
    if (!others?.offloadedAvailable) {
      return <Notice>No trip report for this flight, so there is no authoritative offloaded list.</Notice>;
    }
    return <TripReportTable passengers={others.offloadedPassengers} empty="No cancelled passengers in the trip report." />;
  }

  if (population === "noShow") {
    if (!others?.noShowAvailable) {
      return <Notice>No-shows are only known once the flight is closed and a trip report is available.</Notice>;
    }
    return <TripReportTable passengers={others.noShowPassengers} empty="Every ever-booked passenger is still on the manifest." />;
  }

  const jumpSeat = <JumpSeatSummary others={others} />;
  if (population === "jumpSeat") return jumpSeat;

  return (
    <div className="space-y-3">
      {jumpSeat}
      <div className="flex items-center justify-between rounded-md border p-3 text-xs">
        <span>
          Non-revenue passengers on the manifest:{" "}
          <span className="font-semibold">{others?.nonRevenue ?? 0}</span>
        </span>
        <button
          type="button"
          onClick={() => onFilterClick({ type: "nonRevenue" })}
          className="rounded-md border px-2.5 py-1 text-xs hover:bg-muted transition-colors"
        >
          Show non-revenue passengers
        </button>
      </div>
    </div>
  );
}

function JumpSeatSummary({ others }: { others: OthersSummary | undefined }) {
  return (
    <div className="rounded-md border p-3 text-xs space-y-1">
      <div>
        Jump seats in use: <span className="font-semibold">{others?.jumpSeat ?? 0}</span>
        {others?.jumpSeatCockpit != null && others?.jumpSeatCabin != null && (
          <span className="text-muted-foreground"> (cockpit {others.jumpSeatCockpit} · cabin {others.jumpSeatCabin})</span>
        )}
      </div>
      <p className="text-muted-foreground">
        Jump-seat occupants are a flight-status count. Sabre does not name them, so there is no passenger list for this figure.
      </p>
    </div>
  );
}

function Notice({ children }: { children: React.ReactNode }) {
  return <p className="rounded-md border p-4 text-center text-xs text-muted-foreground">{children}</p>;
}

function TripReportTable({ passengers, empty }: { passengers: TripReportPassenger[] | null | undefined; empty: string }) {
  if (!passengers) {
    return <Notice>The trip report count is available but the passenger names were not returned.</Notice>;
  }
  return (
    <div className="rounded-md border">
      <div className="px-3 py-2 text-xs text-muted-foreground border-b">
        {passengers.length} {passengers.length === 1 ? "passenger" : "passengers"}
      </div>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Name</TableHead>
            <TableHead>PNR</TableHead>
            <TableHead>Type</TableHead>
            <TableHead>Cabin</TableHead>
            <TableHead>Class</TableHead>
            <TableHead>Seat</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {passengers.length === 0 ? (
            <TableRow>
              <TableCell colSpan={6} className="text-center py-8 text-muted-foreground">{empty}</TableCell>
            </TableRow>
          ) : (
            passengers.map((p, i) => (
              <TableRow key={`${p.pnr}-${p.lastName}-${p.firstName}-${i}`}>
                <TableCell className="font-medium">{p.lastName}, {p.firstName}</TableCell>
                <TableCell className="font-mono text-xs">{p.pnr}</TableCell>
                <TableCell>{p.passengerType}</TableCell>
                <TableCell>{p.cabin}</TableCell>
                <TableCell>{p.bookingClass}</TableCell>
                <TableCell>{p.seat}</TableCell>
              </TableRow>
            ))
          )}
        </TableBody>
      </Table>
    </div>
  );
}
