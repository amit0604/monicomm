// Where people moved devices on the map, per arrangement. Shared: kept on the server, so every user
// sees the same layout. Technicians and admins move devices; viewers only look.
import { useCallback, useEffect, useRef, useState } from "react";
import { request } from "../../lib/api";
import type { Point } from "./layout";

export type Arrangement = "hierarchy" | "mesh";
export const ARRANGEMENTS: Arrangement[] = ["mesh", "hierarchy"];
export type Positions = Record<Arrangement, Map<string, Point>>;

const URL = "/api/v1/mapper/positions";
const REFRESH_MS = 30_000;
/** Before v1.5 positions were kept in each browser. Moved to the server once, then removed. */
export const LEGACY_KEY = "monicomm.mapper.positions";

const empty = (): Positions => ({ mesh: new Map(), hierarchy: new Map() });

function toMap(one: unknown): Map<string, Point> {
  const out = new Map<string, Point>();
  if (!one || typeof one !== "object") return out;
  for (const [id, p] of Object.entries(one as Record<string, Partial<Point> | null>)) {
    if (p && Number.isFinite(p.x) && Number.isFinite(p.y)) out.set(id, { x: p.x!, y: p.y! });
  }
  return out;
}

/** Anything without both arrangements (a proxy's error page, an old server) isn't positions. */
export function parsePositions(body: unknown): Positions | null {
  const b = body as Record<string, unknown> | null;
  if (!b || typeof b !== "object" || Array.isArray(b)) return null;
  if (!ARRANGEMENTS.every((a) => b[a] && typeof b[a] === "object")) return null;
  return { mesh: toMap(b.mesh), hierarchy: toMap(b.hierarchy) };
}

/** What this browser kept before positions were shared. */
export function readLegacy(): Positions {
  try {
    const saved = JSON.parse(localStorage.getItem(LEGACY_KEY) ?? "{}") as Record<string, unknown>;
    if (!saved || typeof saved !== "object") return empty();
    return { mesh: toMap(saved.mesh), hierarchy: toMap(saved.hierarchy) };
  } catch {
    return empty();
  }
}

function dropLegacy() {
  try {
    localStorage.removeItem(LEGACY_KEY);
  } catch {
    // storage blocked: nothing was kept there either
  }
}

export const putPositions = (arrangement: Arrangement, moved: Map<string, Point>) =>
  request<void>(URL, {
    method: "PUT",
    body: JSON.stringify({ arrangement, positions: Object.fromEntries(moved) }),
  });

export const deletePositions = (arrangement: Arrangement) =>
  request<void>(`${URL}/${arrangement}`, { method: "DELETE" });

export interface SharedPositions {
  /** null until the first answer (or until the server is found unreachable). */
  positions: Positions | null;
  /** The server couldn't be read: the map shows what this browser kept, if anything. */
  offline: boolean;
  /** The last move or reset didn't reach the server: others don't see it. */
  saveFailed: boolean;
  move: (arrangement: Arrangement, id: string, at: Point) => void;
  reset: (arrangement: Arrangement) => void;
}

/**
 * The shared positions, refreshed every 30 seconds so moves by others show up. A move or reset
 * shows at once; a refresh that started before it is dropped, so it can't put a device back.
 * An editor's positions from the old per-browser storage are moved to the server once.
 */
export function useSharedPositions(canEdit: boolean): SharedPositions {
  const [positions, setPositions] = useState<Positions | null>(null);
  const [offline, setOffline] = useState(false);
  const [saveFailed, setSaveFailed] = useState(false);
  const edits = useRef(0); // bumps on every local change
  const saving = useRef(0); // saves in flight
  const migrated = useRef(false);
  const editable = useRef(canEdit);
  editable.current = canEdit;

  const save = useCallback((call: Promise<unknown>) => {
    saving.current += 1;
    call
      .then(() => setSaveFailed(false))
      .catch(() => setSaveFailed(true))
      .finally(() => {
        saving.current -= 1;
      });
  }, []);

  const migrate = useCallback(
    (server: Positions) => {
      if (migrated.current || !editable.current) return;
      migrated.current = true;
      const legacy = readLegacy();
      const take = ARRANGEMENTS.filter((a) => legacy[a].size > 0 && server[a].size === 0);
      if (take.length === 0) return dropLegacy(); // nothing, or the server's layout wins
      edits.current += 1;
      setPositions({ ...server, ...Object.fromEntries(take.map((a) => [a, legacy[a]])) });
      save(Promise.all(take.map((a) => putPositions(a, legacy[a]))).then(dropLegacy));
    },
    [save],
  );

  useEffect(() => {
    let alive = true;
    const load = async () => {
      const at = edits.current;
      let got: Positions | null = null;
      try {
        got = parsePositions(await request<unknown>(URL));
      } catch {
        // unreachable or refused: below
      }
      if (!alive || at !== edits.current || saving.current > 0) return;
      if (got) {
        setPositions(got);
        setOffline(false);
        migrate(got);
      } else {
        setOffline(true);
        setPositions((p) => p ?? readLegacy());
      }
    };
    void load();
    const timer = setInterval(() => void load(), REFRESH_MS);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [migrate]);

  const move = useCallback(
    (arrangement: Arrangement, id: string, at: Point) => {
      if (!editable.current) return;
      edits.current += 1;
      setPositions((p) => {
        const next = p ?? empty();
        return { ...next, [arrangement]: new Map(next[arrangement]).set(id, at) };
      });
      save(putPositions(arrangement, new Map([[id, at]])));
    },
    [save],
  );

  const reset = useCallback(
    (arrangement: Arrangement) => {
      if (!editable.current) return;
      edits.current += 1;
      setPositions((p) => ({ ...(p ?? empty()), [arrangement]: new Map() }));
      save(deletePositions(arrangement));
    },
    [save],
  );

  return { positions, offline, saveFailed, move, reset };
}
