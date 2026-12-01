/**
 * Render the flight-board standby tab the way the workbench opens it:
 * live data (snapshot sequence null) through fetchStandbyList and StandbyPanel.
 *
 * The standby-list JSON is read from stdin. This file does not decide whether
 * the seat is visible; the pytest spec reads the HTML this prints to stdout.
 */
import { createElement } from "react";
import { renderToString } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StandbyPanel } from "@/components/dashboard/standby-panel";
import { fetchStandbyList } from "@/lib/api";

type StandbyPayload = {
  flightNumber: string;
  origin: string;
  departureDate: string;
};

async function readStdin(): Promise<string> {
  const chunks: Buffer[] = [];
  for await (const chunk of process.stdin) {
    chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
  }
  return Buffer.concat(chunks).toString("utf8");
}

async function main(): Promise<void> {
  const payload = JSON.parse(await readStdin()) as StandbyPayload;
  const requested: string[] = [];

  globalThis.fetch = async (input: RequestInfo | URL) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
    requested.push(url);
    return new Response(JSON.stringify(payload), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };

  const queryClient = new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        retry: 2,
        retryDelay: (attempt) => Math.min(1000 * 2 ** attempt, 10_000),
        refetchOnWindowFocus: false,
      },
    },
  });

  // flight-workbench passes snapshotSequence=null until a historical view is selected.
  // StandbyPanel puts that value on the query key and only then calls fetchStandbyList.
  await queryClient.prefetchQuery({
    queryKey: ["standby", payload.flightNumber, payload.origin, payload.departureDate, null],
    queryFn: () => fetchStandbyList(payload.flightNumber, payload.origin, payload.departureDate, null),
  });

  const html = renderToString(
    createElement(
      QueryClientProvider,
      { client: queryClient },
      createElement(StandbyPanel, {
        flightNumber: payload.flightNumber,
        origin: payload.origin,
        date: payload.departureDate,
        snapshotSequence: null,
      }),
    ),
  );

  process.stderr.write(`${requested.join("\n")}\n`);
  process.stdout.write(html);
}

main().catch((error: unknown) => {
  const message = error instanceof Error ? error.stack ?? error.message : String(error);
  process.stderr.write(`${message}\n`);
  process.exit(1);
});
