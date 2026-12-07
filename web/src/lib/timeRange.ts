import { useSyncExternalStore } from "react";

// The top bar's time range, shared with the pages that follow it (team dashboards).
// Kept for the browser tab only (sessionStorage), like a filter, not a preference.
export type TopRange = "15m" | "1h" | "6h" | "24h" | "7d" | "30d";
export const TOP_RANGES: TopRange[] = ["15m", "1h", "6h", "24h", "7d", "30d"];

const KEY = "time-range";
const listeners = new Set<() => void>();

function read(): TopRange {
  try {
    const saved = sessionStorage.getItem(KEY);
    return TOP_RANGES.find((r) => r === saved) ?? "24h";
  } catch {
    return "24h";
  }
}

let current: TopRange = read();

export function getTimeRange(): TopRange {
  return current;
}

export function setTimeRange(next: TopRange): void {
  if (next === current) return;
  current = next;
  try {
    sessionStorage.setItem(KEY, next);
  } catch {
    // storage off: the choice lasts until reload
  }
  listeners.forEach((l) => l());
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function useTimeRange(): TopRange {
  return useSyncExternalStore(subscribe, getTimeRange);
}
