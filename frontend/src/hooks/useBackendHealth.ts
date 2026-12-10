import { useCallback, useEffect, useState } from 'react';

import { fetchBackendHealth } from '../services/healthService';
import type { ConnectionState, HealthResponse } from '../types/health';

export interface BackendHealthHookResult {
  connectionState: ConnectionState;
  health: HealthResponse | null;
  error: string | null;
  lastChecked: Date | null;
  roundTripMs: number | null;
  isRefreshing: boolean;
  refresh: () => void;
}

const POLL_INTERVAL_MS = 30_000;

export function useBackendHealth(): BackendHealthHookResult {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [lastChecked, setLastChecked] = useState<Date | null>(null);
  const [roundTripMs, setRoundTripMs] = useState<number | null>(null);
  const [isRefreshing, setIsRefreshing] = useState<boolean>(true);

  const checkHealth = useCallback(async (signal?: AbortSignal) => {
    setIsRefreshing(true);
    const started = performance.now();
    try {
      const data = await fetchBackendHealth(signal);
      setRoundTripMs(Math.round((performance.now() - started) * 10) / 10);
      setHealth(data);
      setError(null);
      setLastChecked(new Date());
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') {
        return;
      }
      setHealth(null);
      setRoundTripMs(null);
      setError(
        err instanceof Error ? err.message : 'Unable to reach FastAPI backend',
      );
      setLastChecked(new Date());
    } finally {
      setIsRefreshing(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void checkHealth(controller.signal);

    const intervalId = window.setInterval(() => {
      void checkHealth();
    }, POLL_INTERVAL_MS);

    return () => {
      controller.abort();
      window.clearInterval(intervalId);
    };
  }, [checkHealth]);

  let connectionState: ConnectionState = 'checking';
  if (!isRefreshing || health || error) {
    if (!health) {
      connectionState = error ? 'offline' : 'checking';
    } else if (health.status === 'healthy') {
      connectionState = 'connected';
    } else {
      connectionState = 'degraded';
    }
  }

  return {
    connectionState,
    health,
    error,
    lastChecked,
    roundTripMs,
    isRefreshing,
    refresh: () => {
      void checkHealth();
    },
  };
}
