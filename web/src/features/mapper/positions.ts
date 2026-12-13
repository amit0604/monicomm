// Where the user moved devices on the map, per arrangement, kept in this browser.
import type { Point } from "./layout";

const KEY = "monicomm.mapper.positions";

type Saved = Record<string, Record<string, Point>>;

function read(): Saved {
  try {
    const value = JSON.parse(localStorage.getItem(KEY) ?? "{}");
    return value && typeof value === "object" ? (value as Saved) : {};
  } catch {
    return {};
  }
}

function write(saved: Saved) {
  try {
    localStorage.setItem(KEY, JSON.stringify(saved));
  } catch {
    // storage full or blocked: the map still works, it just won't remember
  }
}

export function loadPositions(arrangement: string): Map<string, Point> {
  const one = read()[arrangement] ?? {};
  const out = new Map<string, Point>();
  for (const [id, p] of Object.entries(one)) {
    if (p && Number.isFinite(p.x) && Number.isFinite(p.y)) out.set(id, { x: p.x, y: p.y });
  }
  return out;
}

export function savePositions(arrangement: string, positions: Map<string, Point>) {
  write({ ...read(), [arrangement]: Object.fromEntries(positions) });
}

export function clearPositions(arrangement: string) {
  const saved = read();
  delete saved[arrangement];
  write(saved);
}
