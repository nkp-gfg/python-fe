/**
 * Records the ingest payload the panel hands to the API client.
 * JSON.stringify matches frontend/lib/api.ts post(), which sends the object
 * unchanged. No date is rewritten here.
 */

export type CapturedIngest = {
  op: "single" | "batch";
  payload: {
    airline?: string;
    flightNumber: string;
    origin: string;
    departureDate: string;
    departureDateTime: string;
    flights?: Array<{
      airline?: string;
      flightNumber: string;
      origin: string;
      departureDate: string;
      departureDateTime: string;
    }>;
  };
};

const globalStore = globalThis as typeof globalThis & { __ingestCaptured?: CapturedIngest[] };
if (!globalStore.__ingestCaptured) {
  globalStore.__ingestCaptured = [];
}
export const captured: CapturedIngest[] = globalStore.__ingestCaptured;

export function resetCaptured(): void {
  captured.length = 0;
}

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

export async function ingestFlight(payload: CapturedIngest["payload"]): Promise<{
  message: string;
  processedFlights: number;
  result: {
    flight: { airline: string; flightNumber: string; origin: string; departureDate: string };
    success: boolean;
    apis: {
      flightStatus: { status: "success" };
      passengerList: { status: "success" };
      reservations: { status: "success" };
    };
  };
}> {
  const saved = clone(payload);
  captured.push({ op: "single", payload: saved });
  return {
    message: "Sabre ingestion completed",
    processedFlights: 1,
    result: {
      flight: {
        airline: saved.airline ?? "GF",
        flightNumber: saved.flightNumber,
        origin: saved.origin,
        departureDate: saved.departureDate,
      },
      success: true,
      apis: {
        flightStatus: { status: "success" },
        passengerList: { status: "success" },
        reservations: { status: "success" },
      },
    },
  };
}

export async function ingestBatch(payload: { flights: CapturedIngest["payload"][] }): Promise<{
  jobId: string;
  status: "accepted";
  flightsQueued: number;
  message: string;
  pollUrl: string;
}> {
  const saved = clone(payload);
  captured.push({
    op: "batch",
    payload: {
      airline: saved.flights[0]?.airline,
      flightNumber: saved.flights[0]?.flightNumber ?? "",
      origin: saved.flights[0]?.origin ?? "",
      departureDate: saved.flights[0]?.departureDate ?? "",
      departureDateTime: saved.flights[0]?.departureDateTime ?? "",
      flights: saved.flights,
    },
  });
  return {
    jobId: "job-test",
    status: "accepted",
    flightsQueued: saved.flights.length,
    message: "queued",
    pollUrl: "/flights/ingest/jobs/job-test",
  };
}

export async function fetchJobStatus(): Promise<{
  jobId: string;
  status: "completed";
  flightsQueued: number;
  flightsProcessed: number;
  submittedAt: string;
  results: [];
}> {
  return {
    jobId: "job-test",
    status: "completed",
    flightsQueued: 0,
    flightsProcessed: 0,
    submittedAt: "2026-11-29T00:00:00Z",
    results: [],
  };
}

export function getIngestFailureMessage(): string {
  return "failed";
}
