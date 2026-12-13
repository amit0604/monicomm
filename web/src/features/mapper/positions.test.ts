import { clearPositions, loadPositions, savePositions } from "./positions";

beforeEach(() => localStorage.clear());

describe("moved device positions", () => {
  it("are kept per arrangement and can be forgotten", () => {
    savePositions("mesh", new Map([["r1", { x: 10, y: 20 }]]));
    savePositions("hierarchy", new Map([["r1", { x: 1, y: 2 }]]));
    expect(loadPositions("mesh").get("r1")).toEqual({ x: 10, y: 20 });
    expect(loadPositions("hierarchy").get("r1")).toEqual({ x: 1, y: 2 });
    clearPositions("mesh");
    expect(loadPositions("mesh").size).toBe(0);
    expect(loadPositions("hierarchy").size).toBe(1);
  });

  it("ignore broken saved data", () => {
    localStorage.setItem("monicomm.mapper.positions", "{not json");
    expect(loadPositions("mesh").size).toBe(0);
    localStorage.setItem(
      "monicomm.mapper.positions",
      JSON.stringify({ mesh: { a: { x: "1", y: 2 }, b: null, c: { x: 3, y: 4 } } }),
    );
    expect([...loadPositions("mesh").keys()]).toEqual(["c"]);
  });
});
