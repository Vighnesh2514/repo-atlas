"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { fetchHealth, type HealthResponse } from "@/lib/api/health";

export type ApiHealthState =
  | { status: "loading" }
  | { status: "online"; data: HealthResponse; latencyMs: number }
  | { status: "offline"; message: string };

export interface ApiHealthResult {
  state: ApiHealthState;
  refresh: () => Promise<void>;
  lastChecked: Date | null;
}

/**
 * Fetches `/api/v1/health` once on mount and on demand.
 *
 * A request counter guards against out-of-order responses when the user hits
 * retry while a previous request is still in flight. The initial request is
 * started from the effect while state updates happen only after `await`, so no
 * state is set synchronously during render or effect setup.
 */
export function useApiHealthSource(): ApiHealthResult {
  const [state, setState] = useState<ApiHealthState>({ status: "loading" });
  const [lastChecked, setLastChecked] = useState<Date | null>(null);
  const requestId = useRef(0);

  const run = useCallback(async (id: number) => {
    const startedAt = performance.now();
    try {
      const data = await fetchHealth();
      if (requestId.current !== id) {
        return;
      }
      setLastChecked(new Date());
      setState({
        status: "online",
        data,
        latencyMs: Math.max(1, Math.round(performance.now() - startedAt)),
      });
    } catch (error) {
      if (requestId.current !== id) {
        return;
      }
      setLastChecked(new Date());
      setState({
        status: "offline",
        message: error instanceof Error ? error.message : "Unknown connection error.",
      });
    }
  }, []);

  const refresh = useCallback(async () => {
    const id = requestId.current + 1;
    requestId.current = id;
    setState({ status: "loading" });
    await run(id);
  }, [run]);

  useEffect(() => {
    const id = requestId.current + 1;
    requestId.current = id;
    void run(id);
  }, [run]);

  return { state, refresh, lastChecked };
}
