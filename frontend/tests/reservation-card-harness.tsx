import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ReservationView } from "../components/dashboard/reservation-view";

export async function mountReservationView(): Promise<{
  container: HTMLDivElement;
  root: Root;
  client: QueryClient;
}> {
  const client = new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
        gcTime: 0,
        refetchOnWindowFocus: false,
      },
    },
  });
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  await act(async () => {
    root.render(
      <QueryClientProvider client={client}>
        <ReservationView flightNumber="2057" origin="BOM" date="2026-03-18" />
      </QueryClientProvider>,
    );
  });
  return { container, root, client };
}

export async function flushView() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 20));
  });
}

export async function clickElement(element: Element) {
  await act(async () => {
    element.dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
  });
}

export async function unmountView(root: Root, client: QueryClient) {
  client.clear();
  await act(async () => {
    root.unmount();
  });
}
