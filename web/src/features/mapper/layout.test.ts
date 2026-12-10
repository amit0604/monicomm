import { describe, expect, it } from "vitest";
import type { MapLink, MapNode } from "./api";
import { hierarchy } from "./layout";
import { TOPOLOGY } from "./testData";

const node = (id: string): MapNode => ({ ...TOPOLOGY.nodes[1], id, name: id });
const link = (a: string, b: string): MapLink => ({
  ...TOPOLOGY.links[0],
  id: `${a}|${b}`,
  a: { device_id: a, port: "1" },
  b: { device_id: b, port: "2" },
});
const size = (values: number[]) => Math.max(...values) - Math.min(...values);

describe("map hierarchy", () => {
  it("puts the core on top, and spreads a network with no routers over the canvas", () => {
    const access = Array.from({ length: 20 }, (_, i) => `sw${i}`);
    const servers = Array.from({ length: 15 }, (_, i) => `srv${i}`);
    const spare = Array.from({ length: 40 }, (_, i) => `alone${i}`);
    const nodes = ["core", ...access, ...servers, ...spare].map(node);
    const links = [
      ...access.map((s) => link("core", s)),
      ...servers.map((s) => link("sw3", s)),
      ...access.slice(0, 4).map((s, i) => link(s, `sw${i + 5}`)),
    ];
    const at = hierarchy(nodes, links);
    expect(at.size).toBe(nodes.length);
    expect(new Set([...at.values()].map((p) => `${p.x},${p.y}`)).size).toBe(nodes.length);

    const y = (id: string) => at.get(id)!.y;
    expect(Math.min(...[...at.values()].map((p) => p.y))).toBe(y("core"));
    for (const s of servers) expect(y(s)).toBeGreaterThan(y("sw3"));
    const lowest = Math.max(...[...access, ...servers].map(y));
    for (const s of spare) expect(y(s)).toBeGreaterThan(lowest);

    const points = [...at.values()];
    const ratio = size(points.map((p) => p.x)) / size(points.map((p) => p.y));
    expect(ratio).toBeLessThan(4); // was one long line
    expect(ratio).toBeGreaterThan(0.8);
  });

  it("starts at the router, and copes with loops, unknown ends and no devices", () => {
    const at = hierarchy(TOPOLOGY.nodes, [...TOPOLOGY.links, link("sw", "ap"), link("sw", "gone")]);
    expect(at.get("rtr")!.y).toBeLessThan(at.get("sw")!.y);
    expect(at.size).toBe(5);
    expect(hierarchy([], []).size).toBe(0);
  });
});
