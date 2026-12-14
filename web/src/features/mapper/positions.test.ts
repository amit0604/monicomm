import { act, renderHook, waitFor } from "@testing-library/react";
import { LEGACY_KEY, parsePositions, readLegacy, useSharedPositions } from "./positions";

const URL = "/api/v1/mapper/positions";

/** A stand-in server: GET answers `stored`; PUT and DELETE change it, as the api does. */
function server(stored: Record<string, Record<string, { x: number; y: number }>>, status = 200) {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (status !== 200) return new Response("{}", { status });
    if (method === "PUT") {
      const body = JSON.parse(String(init!.body)) as {
        arrangement: string;
        positions: Record<string, { x: number; y: number }>;
      };
      stored[body.arrangement] = { ...stored[body.arrangement], ...body.positions };
      return new Response(null, { status: 204 });
    }
    if (method === "DELETE") {
      stored[url.split("/").pop()!] = {};
      return new Response(null, { status: 204 });
    }
    return new Response(JSON.stringify(stored), { status: 200 });
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

const calls = (f: ReturnType<typeof server>, method: string) =>
  f.mock.calls.filter(([, init]) => (init?.method ?? "GET") === method);

beforeEach(() => localStorage.clear());
afterEach(() => vi.unstubAllGlobals());

describe("shared positions", () => {
  it("parse only an answer with both arrangements, skipping broken points", () => {
    expect(parsePositions({ nodes: [], links: [] })).toBeNull();
    expect(parsePositions([])).toBeNull();
    const p = parsePositions({
      mesh: { a: { x: "1", y: 2 }, b: null, c: { x: 3, y: 4 } },
      hierarchy: {},
    });
    expect([...p!.mesh.keys()]).toEqual(["c"]);
  });

  it("load from the server, save a moved device and reset, for everyone", async () => {
    const stored = { mesh: { r1: { x: 1, y: 2 } }, hierarchy: {} };
    const f = server(stored);
    const { result } = renderHook(() => useSharedPositions(true));
    await waitFor(() => expect(result.current.positions?.mesh.get("r1")).toEqual({ x: 1, y: 2 }));
    act(() => result.current.move("mesh", "r2", { x: 5, y: 6 }));
    expect(result.current.positions!.mesh.get("r2")).toEqual({ x: 5, y: 6 }); // at once
    await waitFor(() => expect(calls(f, "PUT")).toHaveLength(1));
    // only the device that moved is sent
    expect(JSON.parse(String(calls(f, "PUT")[0][1]!.body))).toEqual({
      arrangement: "mesh",
      positions: { r2: { x: 5, y: 6 } },
    });
    act(() => result.current.reset("mesh"));
    expect(result.current.positions!.mesh.size).toBe(0);
    await waitFor(() => expect(calls(f, "DELETE")[0][0]).toBe(`${URL}/mesh`));
    expect(stored.mesh).toEqual({});
  });

  it("let viewers look but not move or reset", async () => {
    const f = server({ mesh: {}, hierarchy: {} });
    const { result } = renderHook(() => useSharedPositions(false));
    await waitFor(() => expect(result.current.positions).not.toBeNull());
    act(() => {
      result.current.move("mesh", "r1", { x: 1, y: 1 });
      result.current.reset("mesh");
    });
    expect(result.current.positions!.mesh.size).toBe(0);
    expect(f.mock.calls.every(([, init]) => (init?.method ?? "GET") === "GET")).toBe(true);
  });

  it("move this browser's old positions to the server once, when it has none", async () => {
    localStorage.setItem(
      LEGACY_KEY,
      JSON.stringify({ mesh: { r1: { x: 10, y: 20 } }, hierarchy: { r1: { x: 1, y: 1 } } }),
    );
    const stored = { mesh: {}, hierarchy: { r9: { x: 0, y: 0 } } };
    const f = server(stored);
    const { result } = renderHook(() => useSharedPositions(true));
    await waitFor(() => expect(localStorage.getItem(LEGACY_KEY)).toBeNull());
    expect(calls(f, "PUT")).toHaveLength(1); // the server's hierarchy wins
    expect(stored.mesh).toEqual({ r1: { x: 10, y: 20 } });
    expect(result.current.positions!.mesh.get("r1")).toEqual({ x: 10, y: 20 });
    expect(result.current.positions!.hierarchy.has("r1")).toBe(false);
  });

  it("fall back to this browser's old positions when the server can't be read", async () => {
    localStorage.setItem(LEGACY_KEY, JSON.stringify({ mesh: { r1: { x: 3, y: 4 } } }));
    server({}, 503);
    const { result } = renderHook(() => useSharedPositions(true));
    await waitFor(() => expect(result.current.offline).toBe(true));
    expect(result.current.positions!.mesh.get("r1")).toEqual({ x: 3, y: 4 });
    expect(readLegacy().mesh.size).toBe(1); // kept until it can be moved
  });

  it("say so when a move doesn't reach the server", async () => {
    const stored = { mesh: {}, hierarchy: {} };
    server(stored);
    const { result } = renderHook(() => useSharedPositions(true));
    await waitFor(() => expect(result.current.positions).not.toBeNull());
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("{}", { status: 403 })),
    );
    act(() => result.current.move("mesh", "r1", { x: 1, y: 1 }));
    await waitFor(() => expect(result.current.saveFailed).toBe(true));
  });
});
